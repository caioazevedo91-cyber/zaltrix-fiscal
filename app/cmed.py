"""Guardião do preço máximo de medicamentos (tabela CMED da Anvisa).

- Importa a planilha oficial da CMED (.xlsx ou .csv, como publicada no site da Anvisa).
- Confere cada venda contra o PMC (Preço Máximo ao Consumidor) e cada compra contra o
  PF (Preço Fábrica), na alíquota de ICMS da empresa.
- Mostra o excesso em R$ por produto e por distribuidor, com a cobrança pronta.
- Mostra a "folga" até o teto: produtos vendidos muito abaixo do PMC (margem possível).

Vender acima do PMC ou comprar acima do PF sujeita a farmácia e o distribuidor às
penalidades da Lei 10.742/2003 e da Resolução CMED 2/2018. O sistema aponta o risco;
a conferência final é do farmacêutico responsável e do contador.
"""
from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from collections import defaultdict
from statistics import mean

# Alíquota de ICMS mais comum para medicamentos em cada UF, usada só como ponto de partida.
# Muitos estados têm alíquotas diferentes por tipo (genérico, por exemplo) e adicional de
# fundo de pobreza: a empresa confere e ajusta na tela do Guardião.
ICMS_PADRAO_UF = {
    "AC": 19, "AL": 20, "AM": 20, "AP": 18, "BA": 20.5, "CE": 20, "DF": 20, "ES": 17, "GO": 19,
    "MA": 23, "MG": 18, "MS": 17, "MT": 17, "PA": 19, "PB": 20, "PE": 20.5, "PI": 22.5, "PR": 19.5,
    "RJ": 22, "RN": 20, "RO": 19.5, "RR": 20, "RS": 17, "SC": 17, "SE": 20, "SP": 18, "TO": 20,
}
TOLERANCIA = 0.01      # R$ por unidade (arredondamentos)
FOLGA_MINIMA = 15.0    # % abaixo do PMC para aparecer como margem possível


class ErroCMED(Exception):
    pass


# ------------------------------------------------------------------ importação
def _norm(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", t).strip()


def _num(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip().replace("R$", "").strip()
    if not t or t in ("-", "--"):
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _chave_aliquota(texto: str) -> str | None:
    """'PF 17,5 %' -> '17.5'; 'PMC 0 %' -> '0'; 'PF SEM IMPOSTOS' -> None; colunas ALC são ignoradas."""
    if "ALC" in texto or "SEM IMPOSTO" in texto:
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", texto)
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return format(v, "g")


def _linhas(nome: str, conteudo: bytes):
    nome = nome.lower()
    if nome.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)
        except Exception as e:
            raise ErroCMED(f"Não consegui abrir a planilha ({type(e).__name__}).") from e
        for row in wb.worksheets[0].iter_rows(values_only=True):
            yield list(row)
        return
    if nome.endswith(".xls"):
        raise ErroCMED("Arquivo .xls antigo: abra no Excel e salve como .xlsx (ou .csv) antes de enviar.")
    for cod in ("utf-8-sig", "latin-1"):
        try:
            texto = conteudo.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    sep = ";" if texto[:5000].count(";") >= texto[:5000].count(",") else ","
    yield from csv.reader(io.StringIO(texto), delimiter=sep)


def ler_tabela(nome: str, conteudo: bytes) -> list[dict]:
    """Lê a lista de preços da CMED. Aceita o arquivo oficial (com linhas de título antes do cabeçalho)."""
    cab, idx, registros = None, {}, []
    for row in _linhas(nome, conteudo):
        cels = [_norm(c) for c in row]
        if cab is None:
            if any(c.startswith("EAN") for c in cels) and any(c.startswith("PMC") for c in cels):
                cab = cels
                for i, c in enumerate(cels):
                    idx.setdefault(c, i)
            continue
        def val(*nomes):
            for n in nomes:
                for c, i in idx.items():
                    if c == n or c.startswith(n):
                        if i < len(row) and row[i] not in (None, ""):
                            return str(row[i]).strip()
            return ""
        eans = []
        for c, i in idx.items():
            if c.startswith("EAN") and i < len(row):
                e = re.sub(r"\D", "", str(row[i] or ""))
                if len(e) in (8, 12, 13, 14) and set(e) != {"0"}:
                    eans.append(e)
        if not eans:
            continue
        precos = {"pf": {}, "pmc": {}}
        for c, i in idx.items():
            tipo = "pmc" if c.startswith("PMC") else "pf" if c.startswith("PF") else None
            if tipo is None or i >= len(row):
                continue
            k = _chave_aliquota(c)
            v = _num(row[i])
            if k is not None and v:
                precos[tipo][k] = round(v, 2)
        if not precos["pmc"] and not precos["pf"]:
            continue
        base = {"substancia": val("SUBSTANCIA"), "laboratorio": val("LABORATORIO"), "produto": val("PRODUTO"),
                "apresentacao": val("APRESENTACAO"), "tipo": val("TIPO DE PRODUTO"), "regime": val("REGIME DE PRECO"),
                "precos": precos}
        for e in dict.fromkeys(eans):
            registros.append(dict(base, ean=e))
    if cab is None:
        raise ErroCMED("Não encontrei o cabeçalho da tabela CMED (colunas EAN e PMC). Envie a lista de preços "
                       "de medicamentos publicada pela Anvisa.")
    if not registros:
        raise ErroCMED("A planilha não tem linhas com EAN e preço.")
    return registros


def importar(db, registros: list[dict], versao: str, substituir: bool = True) -> int:
    if substituir:
        db.execute("DELETE FROM ref_cmed")
    db.executemany(
        """INSERT INTO ref_cmed (ean, substancia, laboratorio, produto, apresentacao, tipo, regime, precos, versao)
           VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(ean) DO UPDATE SET substancia=excluded.substancia,
           laboratorio=excluded.laboratorio, produto=excluded.produto, apresentacao=excluded.apresentacao,
           tipo=excluded.tipo, regime=excluded.regime, precos=excluded.precos, versao=excluded.versao""",
        [(r["ean"], r["substancia"], r["laboratorio"], r["produto"], r["apresentacao"], r["tipo"], r["regime"],
          json.dumps(r["precos"]), versao) for r in registros])
    from .db import definir_parametro
    definir_parametro("cmed_versao", versao, db)
    definir_parametro("cmed_total", str(len(registros)), db)
    return len(registros)


# ------------------------------------------------------------------ preço máximo de um produto
def teto(precos: dict, tipo: str, aliquota: float) -> tuple[float | None, str | None]:
    """Preço máximo na alíquota pedida; se a coluna não existir, usa a maior alíquota abaixo dela."""
    tabela = precos.get(tipo) or {}
    if not tabela:
        return None, None
    k = format(float(aliquota), "g")
    if k in tabela:
        return tabela[k], k
    abaixo = sorted((float(a), a) for a in tabela if float(a) <= float(aliquota))
    if abaixo:
        a = abaixo[-1][1]
        return tabela[a], a
    a = min(tabela, key=lambda x: float(x))
    return tabela[a], a


def aliquota_empresa(empresa) -> float:
    e = dict(empresa)
    if e.get("icms_medicamentos") is not None:
        return float(e["icms_medicamentos"])
    return float(ICMS_PADRAO_UF.get((e.get("uf") or "").upper(), 18))


# ------------------------------------------------------------------ análise da empresa
def analisar(db, empresa, aliquota: float | None = None, dias: int = 365) -> dict:
    """Vendas acima do PMC, compras acima do PF e produtos com folga até o teto."""
    e = dict(empresa)
    aliq = aliquota if aliquota is not None else aliquota_empresa(e)
    total_cmed = db.execute("SELECT COUNT(*) FROM ref_cmed").fetchone()[0]
    rows = db.execute("""
        SELECT n.id nota_id, n.numero, n.emissao, n.tipo, n.emit_cnpj, n.emit_nome, i.ean, i.descricao, i.q_com, i.v_un,
               c.produto, c.apresentacao, c.laboratorio, c.precos
        FROM itens i JOIN notas n ON n.id=i.nota_id JOIN ref_cmed c ON c.ean=i.ean
        WHERE n.empresa_id=? AND i.v_un IS NOT NULL AND i.q_com > 0
          AND (n.emissao IS NULL OR date(substr(n.emissao,1,10)) >= date('now', ?))""",
        (e["id"], f"-{int(dias)} days")).fetchall()
    meds = db.execute("""SELECT COUNT(DISTINCT i.ean) FROM itens i JOIN notas n ON n.id=i.nota_id
                         WHERE n.empresa_id=? AND (i.ncm LIKE '3003%' OR i.ncm LIKE '3004%')
                         AND i.ean IS NOT NULL AND i.ean GLOB '[0-9]*'""", (e["id"],)).fetchone()[0]

    vendas = defaultdict(lambda: {"qtd": 0.0, "receita": 0.0, "excesso": 0.0, "vendas_acima": 0, "maior": 0.0, "notas": []})
    compras = defaultdict(lambda: {"itens": [], "excesso": 0.0, "nome": ""})
    eans_cmed = set()
    for r in rows:
        precos = json.loads(r["precos"])
        eans_cmed.add(r["ean"])
        if r["tipo"] == "saida":
            maximo, col = teto(precos, "pmc", aliq)
            if maximo is None:
                continue
            v = vendas[r["ean"]]
            v.update(ean=r["ean"], produto=r["produto"] or r["descricao"], apresentacao=r["apresentacao"],
                     descricao=r["descricao"], pmc=maximo, coluna=col)
            v["qtd"] += r["q_com"]
            v["receita"] += r["q_com"] * r["v_un"]
            v["maior"] = max(v["maior"], r["v_un"])
            if r["v_un"] > maximo + TOLERANCIA:
                v["vendas_acima"] += 1
                v["excesso"] += (r["v_un"] - maximo) * r["q_com"]
                if len(v["notas"]) < 5:
                    v["notas"].append({"id": r["nota_id"], "numero": r["numero"], "preco": r["v_un"]})
        else:
            maximo, col = teto(precos, "pf", aliq)
            if maximo is None or r["v_un"] <= maximo + TOLERANCIA:
                continue
            f = compras[r["emit_cnpj"]]
            f["nome"] = r["emit_nome"]
            f["cnpj"] = r["emit_cnpj"]
            exc = (r["v_un"] - maximo) * r["q_com"]
            f["excesso"] += exc
            f["itens"].append({"nota_id": r["nota_id"], "numero": r["numero"], "emissao": (r["emissao"] or "")[:10],
                               "ean": r["ean"], "produto": r["produto"] or r["descricao"], "preco": r["v_un"],
                               "pf": maximo, "qtd": r["q_com"], "excesso": round(exc, 2)})

    acima, folga = [], []
    for v in vendas.values():
        v["preco_medio"] = round(v["receita"] / v["qtd"], 2) if v["qtd"] else 0
        v["excesso"] = round(v["excesso"], 2)
        if v["vendas_acima"]:
            acima.append(v)
        elif v["pmc"] and v["preco_medio"] and (1 - v["preco_medio"] / v["pmc"]) * 100 >= FOLGA_MINIMA:
            v["folga_pct"] = round((1 - v["preco_medio"] / v["pmc"]) * 100, 1)
            v["folga_unit"] = round(v["pmc"] - v["preco_medio"], 2)
            folga.append(v)
    acima.sort(key=lambda x: -x["excesso"])
    folga.sort(key=lambda x: -x["folga_pct"])
    forn = sorted(({**f, "excesso": round(f["excesso"], 2)} for f in compras.values()), key=lambda x: -x["excesso"])
    return {"aliquota": aliq, "tabela_carregada": total_cmed > 0, "total_cmed": total_cmed,
            "medicamentos": meds, "encontrados": len(eans_cmed),
            "vendas_acima": acima, "excesso_vendas": round(sum(v["excesso"] for v in acima), 2),
            "compras_acima": forn, "excesso_compras": round(sum(f["excesso"] for f in forn), 2),
            "folga": folga[:30], "produtos_vendidos": len(vendas)}


def mensagem_distribuidor(fornecedor: dict, cliente_nome: str) -> dict:
    from .automacoes import link_email, link_whatsapp
    from .filtros import brl
    linhas = [f"Olá, {fornecedor['nome']}. Aqui é da {cliente_nome}.",
              "Conferimos as notas de compra com a tabela CMED e alguns itens vieram acima do Preço Fábrica (PF):", ""]
    for it in fornecedor["itens"][:12]:
        linhas.append(f"• NF {it['numero']} ({it['emissao']}): {it['produto']} a {brl(it['preco'])} — PF {brl(it['pf'])} "
                      f"({int(it['qtd'])} un., diferença {brl(it['excesso'])})")
    if len(fornecedor["itens"]) > 12:
        linhas.append(f"• e mais {len(fornecedor['itens']) - 12} item(ns).")
    linhas += ["", f"Total cobrado acima do PF: {brl(fornecedor['excesso'])}.",
               "Pedimos a revisão dos preços e o abatimento/crédito da diferença. Obrigado!"]
    texto = "\n".join(linhas)
    return {"texto": texto, "whatsapp": link_whatsapp(texto),
            "email": link_email(f"Preços acima do PF (CMED) — {cliente_nome}", texto)}
