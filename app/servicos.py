"""Regras de negócio: processar envios de notas e cuidar dos produtos."""
from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from dataclasses import dataclass

from .fiscal.auditor import CRITICO, ATENCAO, Contexto, auditar, status_da_nota
from .fiscal.classificador import classificar
from .fiscal.parser import XMLInvalido, ler_nota
from .fiscal.referencia import Referencia

MAX_ARQUIVOS = 20000
MAX_XML_BYTES = 5 * 1024 * 1024
MAX_ZIP_DESCOMPACTADO = 1024 * 1024 * 1024


class ErroEnvio(Exception):
    pass


@dataclass
class ResultadoLote:
    lote_id: int
    total_notas: int
    notas_criticas: int
    notas_atencao: int
    invalidos: list


def so_digitos(v: str | None) -> str:
    return "".join(ch for ch in (v or "") if ch.isdigit())


def _arquivos_xml(nome: str, conteudo: bytes):
    """Gera (nome, bytes) de cada XML do envio, aceitando .xml ou .zip."""
    if nome.lower().endswith(".zip") or conteudo[:2] == b"PK":
        try:
            z = zipfile.ZipFile(io.BytesIO(conteudo))
        except zipfile.BadZipFile as e:
            raise ErroEnvio("O arquivo .zip está corrompido.") from e
        infos = [i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(".xml")]
        if len(infos) > MAX_ARQUIVOS:
            raise ErroEnvio(f"O .zip tem {len(infos)} XML; o limite por envio é {MAX_ARQUIVOS}.")
        if sum(i.file_size for i in infos) > MAX_ZIP_DESCOMPACTADO:
            raise ErroEnvio("O .zip descompactado passa de 1 GB. Divida em partes menores.")
        for info in infos:
            if info.file_size > MAX_XML_BYTES:
                yield info.filename, None
                continue
            yield info.filename, z.read(info)
    else:
        yield nome, conteudo


def _regime_por_crt(crt: str | None) -> str:
    return "simples" if crt in {"1", "2", "4"} else "presumido"


def _empresa_para_nota(db, escritorio_id, nota, empresa_fixa, cache_empresas):
    if empresa_fixa is not None:
        return empresa_fixa
    cnpj = so_digitos(nota.emit_cnpj)
    if cnpj in cache_empresas:
        return cache_empresas[cnpj]
    emp = db.execute("SELECT * FROM empresas WHERE escritorio_id=? AND cnpj=?", (escritorio_id, cnpj)).fetchone()
    if emp is None:
        esc = db.execute("SELECT limite_cnpjs FROM escritorios WHERE id=?", (escritorio_id,)).fetchone()
        qtd = db.execute("SELECT COUNT(*) FROM empresas WHERE escritorio_id=?", (escritorio_id,)).fetchone()[0]
        if qtd >= esc["limite_cnpjs"]:
            raise ErroEnvio(f"Limite do plano atingido ({esc['limite_cnpjs']} CNPJs). CNPJ {cnpj} não cadastrado.")
        cur = db.execute(
            "INSERT INTO empresas (escritorio_id, cnpj, razao_social, regime, uf) VALUES (?,?,?,?,?)",
            (escritorio_id, cnpj, nota.emit_nome or cnpj, _regime_por_crt(nota.emit_crt), nota.emit_uf))
        emp = db.execute("SELECT * FROM empresas WHERE id=?", (cur.lastrowid,)).fetchone()
    cache_empresas[cnpj] = emp
    return emp


def _aprovados(db, empresa_id) -> dict:
    return {r["codigo"]: (r["cst_aprovado"], r["cclasstrib_aprovado"]) for r in db.execute(
        "SELECT codigo, cst_aprovado, cclasstrib_aprovado FROM produtos WHERE empresa_id=? AND status='aprovado'",
        (empresa_id,))}


def processar_envio(db: sqlite3.Connection, ref: Referencia, escritorio_id: int, usuario_id: int | None,
                    nome: str, conteudo: bytes, empresa_id: int | None = None, origem: str = "web",
                    usar_ia: bool = True) -> ResultadoLote:
    empresa_fixa = None
    if empresa_id:
        empresa_fixa = db.execute("SELECT * FROM empresas WHERE id=? AND escritorio_id=?",
                                  (empresa_id, escritorio_id)).fetchone()
        if empresa_fixa is None:
            raise ErroEnvio("Empresa não encontrada.")

    nome_original = nome
    arquivos = list(_arquivos_xml(nome, conteudo))
    if not arquivos:
        raise ErroEnvio("Nenhum arquivo .xml encontrado no envio.")

    cur = db.execute(
        "INSERT INTO lotes (escritorio_id, empresa_id, usuario_id, arquivo_nome, total_arquivos, origem) VALUES (?,?,?,?,?,?)",
        (escritorio_id, empresa_id, usuario_id, nome[:200], len(arquivos), origem))
    lote_id = cur.lastrowid

    invalidos, total, criticas, atencao = [], 0, 0, 0
    cache_empresas: dict = {}
    cache_aprovados: dict = {}
    classificados: dict = {}

    for arq_nome, dados in arquivos:
        if dados is None:
            invalidos.append({"arquivo": arq_nome, "motivo": "XML maior que 5 MB"})
            continue
        try:
            nota = ler_nota(dados)
        except XMLInvalido as e:
            invalidos.append({"arquivo": arq_nome, "motivo": str(e)[:200]})
            continue
        try:
            emp = _empresa_para_nota(db, escritorio_id, nota, empresa_fixa, cache_empresas)
        except ErroEnvio as e:
            invalidos.append({"arquivo": arq_nome, "motivo": str(e)})
            continue

        tipo = "saida" if so_digitos(nota.emit_cnpj) == emp["cnpj"] else "entrada"
        if emp["id"] not in cache_aprovados:
            cache_aprovados[emp["id"]] = _aprovados(db, emp["id"])
        ctx = Contexto(regime=emp["regime"] if tipo == "saida" else None,
                       produtos_aprovados=cache_aprovados[emp["id"]] if tipo == "saida" else {})
        achados = auditar(nota, ref, ctx)
        status = status_da_nota(achados)
        qc = sum(1 for a in achados if a.severidade == CRITICO)
        qa = sum(1 for a in achados if a.severidade == ATENCAO)

        chave = nota.chave or f"SEM-CHAVE-{arq_nome}"
        db.execute("DELETE FROM notas WHERE empresa_id=? AND chave=?", (emp["id"], chave))
        v_cbs = float(nota.tot_v_cbs) if nota.tot_v_cbs is not None else sum(float(i.v_cbs or 0) for i in nota.itens)
        v_ibs = float(nota.tot_v_ibs) if nota.tot_v_ibs is not None else sum(float(i.v_ibs or 0) for i in nota.itens)
        nid = db.execute(
            """INSERT INTO notas (escritorio_id, empresa_id, lote_id, chave, modelo, numero, serie, emissao, tipo,
               emit_cnpj, emit_nome, dest_doc, dest_nome, valor_total, v_cbs, v_ibs, status, qtd_criticos, qtd_atencao)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (escritorio_id, emp["id"], lote_id, chave, nota.modelo, nota.numero, nota.serie, nota.emissao, tipo,
             so_digitos(nota.emit_cnpj), nota.emit_nome, nota.dest_doc, nota.dest_nome,
             float(nota.v_nf or 0), v_cbs, v_ibs, status, qc, qa)).lastrowid
        db.executemany(
            """INSERT INTO itens (nota_id, n_item, codigo, ean, descricao, ncm, cfop, v_prod, cst, cclasstrib, v_bc,
               p_cbs, v_cbs, p_ibs_uf, v_ibs_uf, p_ibs_mun, v_ibs_mun, qtd, v_unit, unidade, reg_anvisa, v_pmc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(nid, i.n_item, i.codigo, i.ean, i.descricao, i.ncm, i.cfop, _fl(i.v_prod), i.cst, i.cclasstrib, _fl(i.v_bc),
              _fl(i.p_cbs), _fl(i.v_cbs), _fl(i.p_ibs_uf), _fl(i.v_ibs_uf), _fl(i.p_ibs_mun), _fl(i.v_ibs_mun),
              _fl(i.qtd), _fl(i.v_unit), i.unidade, i.reg_anvisa, _fl(i.v_pmc))
             for i in nota.itens])
        db.executemany(
            "INSERT INTO lotes_nota (nota_id, n_item, ean, codigo, descricao, lote, qtd, fabricacao, validade) VALUES (?,?,?,?,?,?,?,?,?)",
            [(nid, i.n_item, i.ean, i.codigo, i.descricao, l["lote"], _fl(l["qtd"]), (l["fabricacao"] or "")[:10] or None,
              (l["validade"] or "")[:10] or None) for i in nota.itens for l in i.lotes])
        db.executemany(
            "INSERT INTO achados (nota_id, n_item, regra, severidade, mensagem, sugestao) VALUES (?,?,?,?,?,?)",
            [(nid, a.n_item, a.regra, a.severidade, a.mensagem, a.sugestao) for a in achados])

        if tipo == "saida":
            for i in nota.itens:
                if i.codigo:
                    _registrar_produto(db, ref, escritorio_id, emp["id"], i, classificados, usar_ia)

        total += 1
        criticas += status == "critico"
        atencao += status == "atencao"

    db.execute(
        "UPDATE lotes SET total_notas=?, notas_criticas=?, notas_atencao=?, arquivos_invalidos=?, empresa_id=COALESCE(empresa_id, ?) WHERE id=?",
        (total, criticas, atencao, json.dumps(invalidos, ensure_ascii=False),
         empresa_id or (next(iter(cache_empresas.values()))["id"] if len(cache_empresas) == 1 else None), lote_id))
    if total:
        from .alertas import criar_alerta
        if empresa_fixa is not None:
            empresa_unica = empresa_fixa
        else:
            empresa_unica = next(iter(cache_empresas.values())) if len(cache_empresas) == 1 else None
        nome = empresa_unica["razao_social"] if empresa_unica else f"{len(cache_empresas)} empresas"
        if criticas:
            criar_alerta(db, escritorio_id, "envio", f"{criticas} nota(s) com erro crítico em {nome}",
                         f"Envio {nome_arquivo_curto(nome_original)}: {total} notas lidas, {criticas} com erro crítico "
                         f"e {atencao} com atenção.",
                         f"/lotes/{lote_id}", empresa_unica["id"] if empresa_unica else None)
        from .gestao import tarefas_automaticas
        ids = [c["id"] for c in cache_empresas.values()] + ([empresa_fixa["id"]] if empresa_fixa is not None else [])
        tarefas_automaticas(db, escritorio_id, ids)
    db.commit()
    return ResultadoLote(lote_id, total, criticas, atencao, invalidos)


def nome_arquivo_curto(nome: str) -> str:
    return nome if len(nome) <= 60 else nome[:57] + "..."


def _fl(v):
    return float(v) if v is not None else None


def _registrar_produto(db, ref, escritorio_id, empresa_id, item, classificados, usar_ia):
    chave = (empresa_id, item.codigo)
    existe = db.execute("SELECT id FROM produtos WHERE empresa_id=? AND codigo=?", chave).fetchone()
    if existe:
        db.execute("""UPDATE produtos SET ocorrencias=ocorrencias+1, cst_usado=?, cclasstrib_usado=?,
                      descricao=COALESCE(?, descricao), ncm=COALESCE(?, ncm) WHERE id=?""",
                   (item.cst, item.cclasstrib, item.descricao, item.ncm, existe["id"]))
        return
    if chave in classificados:
        return
    s = classificar(item.codigo, item.descricao, item.ncm, ref, usar_ia=usar_ia, ean=item.ean)
    classificados[chave] = True
    zero = ref.na_lista_zero(item.ncm, item.ean, item.descricao) is not None
    mono = ref.grupo_monofasico(item.ncm) is not None
    db.execute(
        """INSERT INTO produtos (escritorio_id, empresa_id, codigo, ean, descricao, ncm, cst_sugerido, cclasstrib_sugerido,
           reducao_pct, imposto_seletivo, confianca, fonte, justificativa, cst_usado, cclasstrib_usado, ocorrencias,
           lista_zero, monofasico)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
        (escritorio_id, empresa_id, item.codigo, item.ean, item.descricao, item.ncm, s.cst, s.cclasstrib,
         float(s.reducao_pct), int(s.imposto_seletivo), s.confianca, s.fonte, s.justificativa, item.cst,
         item.cclasstrib, int(zero), int(mono)))
    # redes e franquias: a classificação padrão da central vale para todas as lojas pelo código de barras
    ean = "".join(c for c in str(item.ean or "") if c.isdigit())
    if len(ean) >= 8:
        p = db.execute("SELECT cst, cclasstrib FROM padrao_classificacao WHERE escritorio_id=? AND ean=?",
                       (escritorio_id, ean)).fetchone()
        if p:
            db.execute("""UPDATE produtos SET status='aprovado', cst_aprovado=?, cclasstrib_aprovado=?,
                          aprovado_em=datetime('now') WHERE empresa_id=? AND codigo=?""",
                       (p["cst"], p["cclasstrib"], empresa_id, item.codigo))


def reauditar_empresa(db, ref, empresa_id):
    """Depois de aprovar produtos, recalcula o status das notas guardadas."""
    from .fiscal.parser import ItemNota, Nota
    from decimal import Decimal

    emp = db.execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    aprovados = _aprovados(db, empresa_id)

    def d(v):
        return Decimal(str(v)) if v is not None else None

    for n in db.execute("SELECT * FROM notas WHERE empresa_id=?", (empresa_id,)).fetchall():
        itens = db.execute("SELECT * FROM itens WHERE nota_id=? ORDER BY n_item", (n["id"],)).fetchall()
        nota = Nota(n["chave"], n["modelo"], n["numero"], n["serie"], n["emissao"], None, n["emit_cnpj"],
                    n["emit_nome"], None, None, n["dest_doc"], n["dest_nome"], d(n["valor_total"]), None)
        for r in itens:
            tem = r["cst"] is not None or r["v_bc"] is not None
            v_ibs = None
            if r["v_ibs_uf"] is not None or r["v_ibs_mun"] is not None:
                v_ibs = d((r["v_ibs_uf"] or 0) + (r["v_ibs_mun"] or 0))
            nota.itens.append(ItemNota(r["n_item"], r["codigo"], r["ean"], r["descricao"], r["ncm"], r["cfop"], d(r["v_prod"]),
                                       None, None, None, None, tem, r["cst"], r["cclasstrib"], d(r["v_bc"]),
                                       d(r["p_ibs_uf"]), d(r["v_ibs_uf"]), d(r["p_ibs_mun"]), d(r["v_ibs_mun"]),
                                       v_ibs, d(r["p_cbs"]), d(r["v_cbs"])))
        # Mantém os achados de totais (dependem do XML original) e refaz os de item.
        antigos_totais = db.execute("SELECT * FROM achados WHERE nota_id=? AND regra='R11'", (n["id"],)).fetchall()
        nota.tem_total_ibscbs = True
        nota.tot_v_cbs = sum((i.v_cbs or Decimal(0)) for i in nota.itens)
        nota.tot_v_ibs = sum((i.v_ibs or Decimal(0)) for i in nota.itens)
        ctx = Contexto(regime=emp["regime"] if n["tipo"] == "saida" else None,
                       produtos_aprovados=aprovados if n["tipo"] == "saida" else {})
        achados = [a for a in auditar(nota, ref, ctx) if a.regra != "R11"]
        db.execute("DELETE FROM achados WHERE nota_id=?", (n["id"],))
        db.executemany(
            "INSERT INTO achados (nota_id, n_item, regra, severidade, mensagem, sugestao) VALUES (?,?,?,?,?,?)",
            [(n["id"], a.n_item, a.regra, a.severidade, a.mensagem, a.sugestao) for a in achados]
            + [(n["id"], a["n_item"], a["regra"], a["severidade"], a["mensagem"], a["sugestao"]) for a in antigos_totais])
        sevs = [a.severidade for a in achados] + [a["severidade"] for a in antigos_totais]
        status = "critico" if CRITICO in sevs else "atencao" if ATENCAO in sevs else "ok"
        db.execute("UPDATE notas SET status=?, qtd_criticos=?, qtd_atencao=? WHERE id=?",
                   (status, sevs.count(CRITICO), sevs.count(ATENCAO), n["id"]))
    db.commit()
