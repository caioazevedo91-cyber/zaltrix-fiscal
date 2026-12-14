"""Operação da farmácia: estoque, validade, reposição, compras e preço.

Ideia central: a farmácia não precisa digitar nada.
- As notas de compra trazem quantidade, preço, lote e validade (grupo rastro) e o PMC (grupo med).
- As notas de venda (NFC-e) trazem o que saiu, por quanto e, quando informado, o CPF do cliente.
Com isso o sistema estima o estoque por lote (o que vence primeiro sai primeiro), mostra o que vai vencer,
o que vai faltar, quanto comprar e de quem. Se a loja mandar a planilha de estoque, ela tem prioridade.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from . import cmed as cm
from .util import PlanilhaInvalida, data_iso, digitos, ler_linhas, mapear_cabecalho, num, periodo_vendas

ALIQUOTA_PADRAO = 18.0


def _r(v) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def chave(ean, codigo) -> str:
    e = digitos(ean)
    return e if len(e) in (8, 12, 13, 14) else f"C:{(codigo or '').strip()}"


def aliquota_loja(e) -> float:
    try:
        v = e["aliquota_icms_med"]
    except (IndexError, KeyError):
        v = None
    return float(v) if v is not None else ALIQUOTA_PADRAO


# ---------------------------------------------------------------- planilha de estoque
COLUNAS_ESTOQUE = {
    "ean": ("EAN", "CODIGO DE BARRAS", "COD BARRAS", "CODBARRAS", "GTIN", "COD BARRA", "CODIGO BARRAS"),
    "codigo": ("CODIGO", "COD", "CODIGO INTERNO", "SKU", "REFERENCIA", "COD INTERNO", "ID"),
    "descricao": ("DESCRICAO", "PRODUTO", "NOME", "DESCRICAO DO PRODUTO", "NOME DO PRODUTO", "DESC"),
    "qtd": ("ESTOQUE", "QTD", "QUANTIDADE", "SALDO", "QTDE", "ESTOQUE ATUAL"),
    "lote": ("LOTE", "N LOTE", "NUMERO DO LOTE"),
    "validade": ("VALIDADE", "VENCIMENTO", "DATA DE VALIDADE", "VAL", "DT VALIDADE"),
    "custo": ("CUSTO", "PRECO CUSTO", "PRECO DE CUSTO", "VALOR CUSTO", "CUSTO UNITARIO", "CUSTO MEDIO"),
    "preco": ("PRECO", "PRECO VENDA", "PRECO DE VENDA", "VENDA", "VALOR VENDA", "PVENDA", "PRECO VAREJO"),
}


def ler_planilha_estoque(nome: str, dados: bytes) -> list[dict]:
    linhas = ler_linhas(nome, dados)
    cab, mapa = mapear_cabecalho(linhas, COLUNAS_ESTOQUE, "descricao")
    if cab is None:
        raise PlanilhaInvalida("Não encontrei a coluna de descrição. Use um cabeçalho como "
                               "'EAN; Código; Descrição; Estoque; Lote; Validade; Custo; Preço'.")
    itens = []
    for row in linhas[cab + 1:]:
        def v(c):
            j = mapa.get(c)
            return row[j] if j is not None and j < len(row) else ""
        desc = str(v("descricao") or "").strip()
        if not desc:
            continue
        ean = digitos(v("ean"))
        cod = str(v("codigo") or "").strip()
        if cod.endswith(".0"):
            cod = cod[:-2]
        itens.append({"ean": ean, "codigo": (cod or ean or desc)[:60], "descricao": desc[:200], "qtd": num(v("qtd")),
                      "lote": str(v("lote") or "").strip()[:30], "validade": data_iso(v("validade")),
                      "custo": num(v("custo")), "preco": num(v("preco"))})
    if not itens:
        raise PlanilhaInvalida("Nenhum produto encontrado abaixo do cabeçalho.")
    return itens


def gravar_estoque(con, escritorio_id, empresa_id, itens, substituir=True) -> int:
    if substituir:
        con.execute("DELETE FROM estoque WHERE empresa_id=?", (empresa_id,))
    con.executemany("""INSERT INTO estoque (escritorio_id, empresa_id, ean, codigo, descricao, qtd, lote, validade, custo, preco)
                       VALUES (?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(empresa_id, codigo, lote) DO UPDATE SET qtd=excluded.qtd, validade=excluded.validade,
                       custo=excluded.custo, preco=excluded.preco, descricao=excluded.descricao,
                       atualizado_em=datetime('now')""",
                    [(escritorio_id, empresa_id, i["ean"], i["codigo"], i["descricao"], i["qtd"], i["lote"], i["validade"],
                      i["custo"], i["preco"]) for i in itens])
    return len(itens)


# ---------------------------------------------------------------- movimento pelas notas
def vendas(con, empresa_id: int, ini: str, fim: str) -> dict:
    out = {}
    for r in con.execute("""SELECT i.ean, i.codigo, i.descricao, SUM(COALESCE(i.qtd,0)) q, SUM(COALESCE(i.v_prod,0)) v,
                            MAX(i.v_unit) pmax, COUNT(*) n
                            FROM itens i JOIN notas n ON n.id=i.nota_id
                            WHERE n.empresa_id=? AND n.tipo='saida' AND substr(n.emissao,1,10) BETWEEN ? AND ?
                            GROUP BY i.ean, i.codigo""", (empresa_id, ini, fim)):
        k = chave(r["ean"], r["codigo"])
        d = out.setdefault(k, {"descricao": r["descricao"], "qtd": 0.0, "valor": 0.0, "preco_max": 0.0, "vezes": 0})
        d["qtd"] += r["q"] or 0
        d["valor"] += r["v"] or 0
        d["preco_max"] = max(d["preco_max"], r["pmax"] or 0)
        d["vezes"] += r["n"]
    return out


def _vendido_total(con, empresa_id) -> dict:
    out = defaultdict(float)
    for r in con.execute("""SELECT i.ean, i.codigo, SUM(COALESCE(i.qtd,0)) q FROM itens i JOIN notas n ON n.id=i.nota_id
                            WHERE n.empresa_id=? AND n.tipo='saida' GROUP BY i.ean, i.codigo""", (empresa_id,)):
        out[chave(r["ean"], r["codigo"])] += r["q"] or 0
    return out


def _compras_por_lote(con, empresa_id) -> dict:
    """{chave: {'descricao', 'custo', 'lotes': [(lote, validade, qtd)]}} pelas notas de entrada."""
    out = {}
    itens = con.execute("""SELECT n.id nota_id, i.n_item, i.ean, i.codigo, i.descricao, COALESCE(i.qtd,0) qtd, i.v_unit,
                           n.emissao FROM itens i JOIN notas n ON n.id=i.nota_id
                           WHERE n.empresa_id=? AND n.tipo='entrada' ORDER BY n.emissao""", (empresa_id,)).fetchall()
    lotes = defaultdict(list)
    for r in con.execute("""SELECT l.nota_id, l.n_item, l.lote, l.validade, l.qtd FROM lotes_nota l JOIN notas n ON n.id=l.nota_id
                            WHERE n.empresa_id=? AND n.tipo='entrada'""", (empresa_id,)):
        lotes[(r["nota_id"], r["n_item"])].append((r["lote"] or "", r["validade"], r["qtd"] or 0))
    for r in itens:
        k = chave(r["ean"], r["codigo"])
        d = out.setdefault(k, {"descricao": r["descricao"], "custo": None, "lotes": []})
        if r["v_unit"]:
            d["custo"] = r["v_unit"]
        ls = lotes.get((r["nota_id"], r["n_item"]))
        if ls:
            d["lotes"].extend(ls)
        else:
            d["lotes"].append(("", None, r["qtd"]))
    return out


def estoque_atual(con, empresa_id: int) -> dict:
    """{chave: {descricao, qtd, custo, preco, fonte, lotes: [{lote, validade, qtd}]}}"""
    rows = con.execute("SELECT * FROM estoque WHERE empresa_id=?", (empresa_id,)).fetchall()
    if rows:
        out = {}
        for r in rows:
            k = chave(r["ean"], r["codigo"])
            d = out.setdefault(k, {"descricao": r["descricao"], "qtd": 0.0, "custo": r["custo"], "preco": r["preco"],
                                   "fonte": "planilha", "lotes": []})
            d["qtd"] += r["qtd"] or 0
            if r["validade"]:
                d["lotes"].append({"lote": r["lote"], "validade": r["validade"], "qtd": r["qtd"] or 0})
        return out
    compras = _compras_por_lote(con, empresa_id)
    vendido = _vendido_total(con, empresa_id)
    out = {}
    for k, c in compras.items():
        restante = vendido.get(k, 0.0)
        lotes = sorted(c["lotes"], key=lambda x: (x[1] is None, x[1] or ""))   # vence primeiro, sai primeiro
        sobra = []
        for lote, val, q in lotes:
            usa = min(q, restante)
            restante -= usa
            if q - usa > 0:
                sobra.append({"lote": lote, "validade": val, "qtd": q - usa})
        total = sum(x["qtd"] for x in sobra)
        out[k] = {"descricao": c["descricao"], "qtd": total, "custo": c["custo"], "preco": None,
                  "fonte": "estimado", "lotes": [x for x in sobra if x["validade"]]}
    return out


# ---------------------------------------------------------------- validade
def vencimentos(con, escritorio_id: int, horizonte: int = 90, hoje: date | None = None) -> list[dict]:
    hoje = hoje or date.today()
    lojas = con.execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (escritorio_id,)).fetchall()
    estoques, ritmo = {}, {}
    for e in lojas:
        estoques[e["id"]] = estoque_atual(con, e["id"])
        ini, fim = periodo_vendas(con, [e["id"]], 60)
        ritmo[e["id"]] = {k: v["qtd"] / 60 for k, v in vendas(con, e["id"], ini, fim).items()}
    out = []
    for e in lojas:
        for k, d in estoques[e["id"]].items():
            for l in d["lotes"]:
                try:
                    dias = (date.fromisoformat(l["validade"]) - hoje).days
                except (TypeError, ValueError):
                    continue
                if dias > horizonte or l["qtd"] <= 0:
                    continue
                vd = ritmo[e["id"]].get(k, 0.0)
                outra = max(((o, ritmo[o["id"]].get(k, 0.0)) for o in lojas if o["id"] != e["id"]),
                            key=lambda x: x[1], default=(None, 0))
                if dias < 0:
                    acao, sev = "Vencido: tirar da área de venda e dar baixa/descarte conforme a norma.", "critico"
                elif vd * dias >= l["qtd"]:
                    acao, sev = f"Deve vender a tempo (vende {vd:.1f}/dia).".replace(".", ",", 1), "ok"
                elif outra[0] is not None and outra[1] * dias >= l["qtd"] and outra[1] > vd:
                    acao, sev = f"Transferir para {outra[0]['razao_social']} (vende {outra[1]:.1f}/dia).", "atencao"
                elif dias <= 30:
                    acao, sev = "Negociar devolução/troca com o distribuidor ou fazer promoção agora.", "critico"
                else:
                    acao, sev = "Promoção ou ponta de gôndola para girar antes de vencer.", "atencao"
                out.append({"loja": e, "chave": k, "descricao": d["descricao"], "lote": l["lote"], "validade": l["validade"],
                            "dias": dias, "qtd": l["qtd"], "valor": round(l["qtd"] * (d["custo"] or 0), 2),
                            "venda_dia": vd, "acao": acao, "sev": sev, "fonte": d["fonte"]})
    out.sort(key=lambda x: x["dias"])
    return out


# ---------------------------------------------------------------- compras e distribuidores
def precos_distribuidores(con, escritorio_id: int, dias: int = 180) -> dict:
    """{chave: {fornecedor_cnpj: {nome, preco, data, anterior}}} com o último preço pago a cada um."""
    out = defaultdict(dict)
    for r in con.execute("""SELECT i.ean, i.codigo, i.v_unit, n.emit_cnpj, n.emit_nome, substr(n.emissao,1,10) d
                            FROM itens i JOIN notas n ON n.id=i.nota_id
                            WHERE n.escritorio_id=? AND n.tipo='entrada' AND i.v_unit > 0
                            AND substr(n.emissao,1,10) >= date('now', ?) ORDER BY n.emissao""",
                         (escritorio_id, f"-{dias} days")):
        k = chave(r["ean"], r["codigo"])
        f = out[k].get(r["emit_cnpj"])
        anterior = f["preco"] if f else None
        out[k][r["emit_cnpj"]] = {"nome": r["emit_nome"], "preco": r["v_unit"], "data": r["d"], "anterior": anterior}
    return out


def reposicao(con, e, dias_alvo: int = 15, janela: int = 30, precos=None) -> list[dict]:
    est = estoque_atual(con, e["id"])
    ini, fim = periodo_vendas(con, [e["id"]], janela)
    vend = vendas(con, e["id"], ini, fim)
    precos = precos if precos is not None else precos_distribuidores(con, e["escritorio_id"])
    out = []
    for k in set(vend) | set(est):
        v = vend.get(k, {"qtd": 0, "descricao": None})
        media = v["qtd"] / janela
        estoque = est.get(k, {}).get("qtd", 0.0)
        if media <= 0:
            continue
        cobertura = estoque / media if media else None
        sugestao = max(0, math.ceil(media * dias_alvo - estoque))
        forn = precos.get(k, {})
        melhor = min(forn.items(), key=lambda x: x[1]["preco"]) if forn else None
        out.append({"chave": k, "descricao": v["descricao"] or est.get(k, {}).get("descricao"), "media_dia": media,
                    "estoque": estoque, "cobertura": cobertura, "sugestao": sugestao, "ruptura": estoque <= 0,
                    "fonte": est.get(k, {}).get("fonte", "estimado"),
                    "melhor": ({"cnpj": melhor[0], **melhor[1]} if melhor else None),
                    "opcoes": len(forn)})
    out.sort(key=lambda x: (not x["ruptura"], x["cobertura"] if x["cobertura"] is not None else 0))
    return out


def alertas_compra(con, escritorio_id: int, dias: int = 90) -> list[dict]:
    """Preço acima do PF da CMED e aumentos fortes de preço do mesmo distribuidor."""
    lojas = {e["id"]: e for e in con.execute("SELECT * FROM empresas WHERE escritorio_id=?", (escritorio_id,))}
    linhas = con.execute("""SELECT n.id nota_id, n.empresa_id, n.numero, n.emit_cnpj, n.emit_nome, substr(n.emissao,1,10) d,
                            i.ean, i.codigo, i.descricao, i.v_unit, i.qtd FROM itens i JOIN notas n ON n.id=i.nota_id
                            WHERE n.escritorio_id=? AND n.tipo='entrada' AND i.v_unit > 0
                            AND substr(n.emissao,1,10) >= date('now', ?) ORDER BY n.emissao""",
                         (escritorio_id, f"-{dias} days")).fetchall()
    tabela = cm.por_ean(con, [r["ean"] for r in linhas])
    out, ultimo = [], {}
    for r in linhas:
        k = chave(r["ean"], r["codigo"])
        reg = tabela.get(digitos(r["ean"]))
        teto = cm.pf(reg, aliquota_loja(lojas[r["empresa_id"]])) if reg else None
        if teto and r["v_unit"] > teto * 1.005:
            out.append({"tipo": "acima_pf", "sev": "critico", "r": r, "ref": teto,
                        "texto": f"Pago {_r(r['v_unit'])}, acima do preço fábrica (PF) da CMED: {_r(teto)}.",
                        "excesso": round((r["v_unit"] - teto) * (r["qtd"] or 0), 2)})
        ant = ultimo.get((k, r["emit_cnpj"]))
        if ant and r["v_unit"] > ant * 1.08:
            out.append({"tipo": "aumento", "sev": "atencao", "r": r, "ref": ant,
                        "texto": f"Preço subiu {((r['v_unit'] / ant) - 1) * 100:.0f}% em relação à compra anterior ({_r(ant)}).",
                        "excesso": round((r["v_unit"] - ant) * (r["qtd"] or 0), 2)})
        ultimo[(k, r["emit_cnpj"])] = r["v_unit"]
    out.sort(key=lambda x: -x["excesso"])
    return out


# ---------------------------------------------------------------- preço de venda
def guardiao_precos(con, e, dias: int = 60) -> dict:
    """Vendas e preços cadastrados acima do PMC, folga até o teto e receita por lista do PIS/Cofins."""
    aliq = aliquota_loja(e)
    ini, fim = periodo_vendas(con, [e["id"]], dias)
    linhas = con.execute("""SELECT i.ean, i.codigo, i.descricao, i.v_unit, i.v_prod, i.qtd, n.id nota_id, n.numero,
                            substr(n.emissao,1,10) d FROM itens i JOIN notas n ON n.id=i.nota_id
                            WHERE n.empresa_id=? AND n.tipo='saida' AND substr(n.emissao,1,10) BETWEEN ? AND ?""",
                         (e["id"], ini, fim)).fetchall()
    est = con.execute("SELECT ean, codigo, descricao, preco FROM estoque WHERE empresa_id=? AND preco > 0", (e["id"],)).fetchall()
    tabela = cm.por_ean(con, [r["ean"] for r in linhas] + [r["ean"] for r in est])
    acima, folga, receita = {}, {}, defaultdict(float)
    sem_cmed = set()
    for r in linhas:
        reg = tabela.get(digitos(r["ean"]))
        if reg is None:
            if (r["descricao"] or "") and digitos(r["ean"]) and str(r["ean"]).isdigit():
                sem_cmed.add(digitos(r["ean"]))
            continue
        receita[reg["lista"] or "Sem lista"] += r["v_prod"] or 0
        teto = cm.pmc(reg, aliq)
        if not teto or not r["v_unit"]:
            continue
        k = digitos(r["ean"])
        if r["v_unit"] > teto * 1.005:
            a = acima.setdefault(k, {"descricao": r["descricao"], "ean": k, "pmc": teto, "preco": 0, "vezes": 0,
                                     "ultima": r["d"], "nota_id": r["nota_id"], "excesso": 0.0, "origem": "venda"})
            a["preco"] = max(a["preco"], r["v_unit"])
            a["vezes"] += 1
            a["excesso"] += (r["v_unit"] - teto) * (r["qtd"] or 1)
            if r["d"] >= a["ultima"]:
                a["ultima"], a["nota_id"] = r["d"], r["nota_id"]
        elif r["v_unit"] < teto * 0.75:
            f = folga.setdefault(k, {"descricao": r["descricao"], "ean": k, "pmc": teto, "preco": r["v_unit"], "qtd": 0})
            f["preco"] = min(f["preco"], r["v_unit"])
            f["qtd"] += r["qtd"] or 0
    cadastrados = []
    for r in est:
        reg = tabela.get(digitos(r["ean"]))
        teto = cm.pmc(reg, aliq)
        if teto and r["preco"] > teto * 1.005:
            cadastrados.append({"descricao": r["descricao"], "ean": digitos(r["ean"]), "preco": r["preco"], "pmc": teto})
    return {"aliquota": aliq, "periodo": (ini, fim), "acima": sorted(acima.values(), key=lambda x: -x["excesso"]),
            "cadastrados": cadastrados, "folga": sorted(folga.values(), key=lambda x: -x["qtd"])[:50],
            "receita_lista": dict(receita), "sem_cmed": len(sem_cmed), "tem_cmed": bool(tabela)}
