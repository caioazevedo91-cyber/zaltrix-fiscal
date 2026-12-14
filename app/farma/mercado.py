"""Preço, margem, reforma e rede para farmácias.

- Comparativo anônimo de preços: preço médio de cada produto em outras farmácias que usam o Zaltrix
  (no Brasil ou só no estado), sem identificar ninguém e só com 3 farmácias ou mais.
- Preço certo pós-reforma por produto e margem da perfumaria depois da reforma.
- Impacto da reforma por categoria (medicamentos 60%, lista zero, higiene 60%, perfumaria cheia...).
- Capital de giro do split payment.
- Margem possível até o teto (PMC).
- Ranking e relatório de risco por loja (redes e franquias).
Tudo é estimativa para orientar decisões: as alíquotas do IBS/CBS ainda são de referência.
"""
from __future__ import annotations

import statistics
from collections import defaultdict

from .. import perfumaria as pf
from ..fiscal.classificador import classificar
from ..fiscal.referencia import eh_medicamento
from . import cmed as cm
from .operacao import aliquota_loja, alertas_compra, chave, guardiao_precos
from .util import digitos, periodo_vendas

MIN_FARMACIAS = 3


# ---------------------------------------------------------------- comparativo anônimo
def comparativo(con, e, regiao: bool = False, so_perfumaria: bool = False, dias: int = 60) -> dict:
    ini, fim = periodo_vendas(con, [e["id"]], dias)
    meus = con.execute("""SELECT i.ean, MAX(i.descricao) descricao, MAX(i.ncm) ncm, AVG(i.v_unit) preco,
                          SUM(COALESCE(i.qtd,1)) qtd FROM itens i JOIN notas n ON n.id=i.nota_id
                          WHERE n.empresa_id=? AND n.tipo='saida' AND i.v_unit > 0 AND length(i.ean) >= 8
                          AND substr(n.emissao,1,10) BETWEEN ? AND ? GROUP BY i.ean""", (e["id"], ini, fim)).fetchall()
    if so_perfumaria:
        meus = [m for m in meus if pf.eh_perfumaria(m["ncm"] or "", m["descricao"] or "")]
    eans = [m["ean"] for m in meus]
    outros = defaultdict(list)
    for i in range(0, len(eans), 400):
        parte = eans[i:i + 400]
        filtro_uf = " AND em.uf=?" if regiao and e["uf"] else ""
        params = [*parte, e["escritorio_id"], ini] + ([e["uf"]] if filtro_uf else [])
        for r in con.execute(f"""SELECT n.empresa_id, i.ean, AVG(i.v_unit) p FROM itens i JOIN notas n ON n.id=i.nota_id
                                 JOIN empresas em ON em.id=n.empresa_id JOIN escritorios es ON es.id=n.escritorio_id
                                 WHERE i.ean IN ({','.join('?' * len(parte))}) AND n.tipo='saida' AND i.v_unit > 0
                                 AND n.escritorio_id != ? AND es.comparativo_anonimo=1
                                 AND substr(n.emissao,1,10) >= ? {filtro_uf} GROUP BY n.empresa_id, i.ean""", params):
            outros[r["ean"]].append(r["p"])
    tabela = cm.por_ean(con, eans)
    aliq = aliquota_loja(e)
    linhas, sem_base = [], 0
    for m in meus:
        precos = sorted(outros.get(m["ean"], []))
        if len(precos) < MIN_FARMACIAS:
            sem_base += 1
            continue
        q = statistics.quantiles(precos, n=4) if len(precos) >= 4 else [precos[0], statistics.median(precos), precos[-1]]
        med = statistics.median(precos)
        linhas.append({"ean": m["ean"], "descricao": m["descricao"], "meu": m["preco"], "mediana": med, "p25": q[0],
                       "p75": q[-1], "n": len(precos), "dif": (m["preco"] / med - 1) * 100 if med else 0,
                       "qtd": m["qtd"], "pmc": cm.pmc(tabela.get(m["ean"]), aliq)})
    linhas.sort(key=lambda x: -abs(x["dif"]) * x["qtd"])
    acima = [l for l in linhas if l["dif"] > 5]
    abaixo = [l for l in linhas if l["dif"] < -5]
    return {"linhas": linhas, "sem_base": sem_base, "acima": len(acima), "abaixo": len(abaixo),
            "periodo": (ini, fim), "regiao": regiao and bool(e["uf"]), "uf": e["uf"], "min": MIN_FARMACIAS}


# ---------------------------------------------------------------- reforma: tratamento e preço
CATEGORIAS = {
    "lista_zero": "Medicamentos da lista zero",
    "medicamento": "Medicamentos (redução de 60%)",
    "higiene60": "Higiene do Anexo VIII (redução de 60%)",
    "menstrual": "Saúde menstrual (alíquota zero)",
    "perfumaria": "Perfumaria e cosméticos (alíquota cheia)",
    "outros": "Outros produtos (alíquota cheia)",
}


def tratamento(ref, ncm, descricao, ean, aprovado: tuple | None = None) -> tuple[str, float]:
    """(categoria, redução %) de um produto pela classificação aprovada ou sugerida."""
    if aprovado and aprovado[1]:
        ct = ref.cclasstrib.get(aprovado[1])
        red = float(ct.reducao_pct) if ct else 0.0
        cclass = aprovado[1]
    else:
        s = classificar("x", descricao or "", ncm or "", ref, usar_ia=False, ean=ean)
        red, cclass = float(s.reducao_pct), s.cclasstrib
    if cclass == "200013":
        return "menstrual", 100.0
    if cclass == "200035":
        return "higiene60", 60.0
    if eh_medicamento(ncm or ""):
        if red >= 100 or ref.na_lista_zero(ncm or "", ean, descricao or "") is not None:
            return "lista_zero", 100.0
        return "medicamento", red or 60.0
    if pf.eh_perfumaria(ncm or "", descricao or ""):
        return "perfumaria", red
    return "outros", red


def _custos(con, e) -> dict:
    out = {}
    for r in con.execute("""SELECT i.ean, i.codigo, i.v_unit FROM itens i JOIN notas n ON n.id=i.nota_id
                            WHERE n.empresa_id=? AND n.tipo='entrada' AND i.v_unit > 0 ORDER BY n.emissao""", (e["id"],)):
        out[chave(r["ean"], r["codigo"])] = r["v_unit"]
    for r in con.execute("SELECT ean, codigo, custo FROM perfumaria_itens WHERE empresa_id=? AND custo > 0", (e["id"],)):
        out.setdefault(chave(r["ean"], r["codigo"]), r["custo"])
    for r in con.execute("SELECT ean, codigo, custo FROM estoque WHERE empresa_id=? AND custo > 0", (e["id"],)):
        out.setdefault(chave(r["ean"], r["codigo"]), r["custo"])
    return out


def preco_pos_reforma(con, ref, e, cfg: dict, imp_hoje: float, regime_pos: str = "simples", dias: int = 90,
                      so_perfumaria: bool = False, limite: int = 300) -> dict:
    """Para cada produto vendido: preço que mantém a margem quando o IBS/CBS estiver cheio (2033)."""
    ini, fim = periodo_vendas(con, [e["id"]], dias)
    vend = con.execute("""SELECT i.ean, i.codigo, MAX(i.descricao) descricao, MAX(i.ncm) ncm, AVG(i.v_unit) preco,
                          SUM(COALESCE(i.qtd,1)) qtd, SUM(i.v_prod) receita FROM itens i JOIN notas n ON n.id=i.nota_id
                          WHERE n.empresa_id=? AND n.tipo='saida' AND i.v_unit > 0 AND substr(n.emissao,1,10) BETWEEN ? AND ?
                          GROUP BY i.ean, i.codigo ORDER BY receita DESC""", (e["id"], ini, fim)).fetchall()
    aprovados = {r["codigo"]: (r["cst_aprovado"], r["cclasstrib_aprovado"]) for r in con.execute(
        "SELECT codigo, cst_aprovado, cclasstrib_aprovado FROM produtos WHERE empresa_id=? AND status='aprovado'", (e["id"],))}
    custos = _custos(con, e)
    tabela = cm.por_ean(con, [v["ean"] for v in vend])
    aliq_icms = aliquota_loja(e)
    ref_total = (cfg["cbs"] + cfg["ibs"]) / 100
    linhas, cat = [], defaultdict(lambda: {"receita": 0.0, "imp_hoje": 0.0, "imp_novo": 0.0, "itens": 0,
                                          "margem_hoje": [], "margem_pos": []})
    for v in vend:
        if so_perfumaria and not pf.eh_perfumaria(v["ncm"] or "", v["descricao"] or ""):
            continue
        categoria, red = tratamento(ref, v["ncm"], v["descricao"], v["ean"], aprovados.get(v["codigo"]))
        aliq = ref_total * (1 - red / 100)
        k = chave(v["ean"], v["codigo"])
        c = cat[categoria]
        c["receita"] += v["receita"] or 0
        c["itens"] += 1
        c["imp_hoje"] += (v["receita"] or 0) * imp_hoje / 100
        c["imp_novo"] += (v["receita"] or 0) / (1 + aliq) * aliq
        custo = custos.get(k)
        if not custo or len(linhas) >= limite:
            continue
        preco = v["preco"]
        margem = 1 - custo / preco - imp_hoje / 100
        credito = aliq / (1 + aliq) if regime_pos == "regular" else 0.0
        custo_liq = custo * (1 - credito)
        novo = custo_liq / max(0.01, 1 - margem) * (1 + aliq) if margem < 0.99 else None
        margem_mesmo_preco = 1 - custo_liq / (preco / (1 + aliq))
        teto = cm.pmc(tabela.get(digitos(v["ean"])), aliq_icms)
        limitado = bool(teto and novo and novo > teto)
        margem_teto = (1 - custo_liq / (teto / (1 + aliq))) if teto else None
        c["margem_hoje"].append(margem)
        c["margem_pos"].append(margem_mesmo_preco)
        linhas.append({"chave": k, "descricao": v["descricao"], "categoria": categoria, "reducao": red, "preco": preco,
                       "custo": custo, "margem": margem * 100, "aliq": aliq * 100, "novo": novo,
                       "variacao": (novo / preco - 1) * 100 if novo else None, "margem_mesmo_preco": margem_mesmo_preco * 100,
                       "teto": teto, "limitado": limitado, "margem_teto": margem_teto * 100 if margem_teto is not None else None,
                       "receita": v["receita"]})
    categorias = []
    for k, c in cat.items():
        categorias.append({"chave": k, "nome": CATEGORIAS[k], "receita": c["receita"], "itens": c["itens"],
                           "aliq": ref_total * (1 - {"lista_zero": 100, "menstrual": 100, "medicamento": 60,
                                                     "higiene60": 60}.get(k, 0) / 100) * 100,
                           "imp_hoje": c["imp_hoje"], "imp_novo": c["imp_novo"],
                           "margem_hoje": statistics.mean(c["margem_hoje"]) * 100 if c["margem_hoje"] else None,
                           "margem_pos": statistics.mean(c["margem_pos"]) * 100 if c["margem_pos"] else None})
    categorias.sort(key=lambda x: -x["receita"])
    return {"linhas": linhas, "categorias": categorias, "periodo": (ini, fim), "sem_custo": len(vend) - len(linhas),
            "ref_total": ref_total * 100}


def split_payment(con, e, cfg: dict, pct_eletronico: float = 85.0, dias_hoje: float = 40.0) -> dict:
    """Quanto do caixa fica retido pelo split payment (o imposto sai na hora do pagamento)."""
    from ..nichos import calc_split
    ini, fim = periodo_vendas(con, [e["id"]], 30)
    fat = con.execute("""SELECT COALESCE(SUM(valor_total),0) FROM notas WHERE empresa_id=? AND tipo='saida'
                         AND substr(emissao,1,10) BETWEEN ? AND ?""", (e["id"], ini, fim)).fetchone()[0]
    ref = None
    from ..db import referencia
    ref = referencia(con)
    r = preco_pos_reforma(con, ref, e, cfg, 0.0, limite=0)
    receita = sum(c["receita"] for c in r["categorias"]) or 0
    aliq = (sum(c["imp_novo"] for c in r["categorias"]) / receita * 100) if receita else (cfg["cbs"] + cfg["ibs"])
    s = calc_split(fat, pct_eletronico, aliq, dias_hoje)
    return {"faturamento": fat, "aliq": aliq, "pct": pct_eletronico, "dias": dias_hoje, **s, "periodo": (ini, fim)}


# ---------------------------------------------------------------- margem até o teto
def margem_ate_teto(con, e, alvo_pct_pmc: float = 95.0) -> dict:
    g = guardiao_precos(con, e, dias=30)
    linhas, total = [], 0.0
    for f in g["folga"]:
        novo = f["pmc"] * alvo_pct_pmc / 100
        if novo <= f["preco"]:
            continue
        ganho = (novo - f["preco"]) * (f["qtd"] or 0)
        total += ganho
        linhas.append({**f, "novo": novo, "ganho": ganho})
    linhas.sort(key=lambda x: -x["ganho"])
    return {"linhas": linhas, "total": total, "alvo": alvo_pct_pmc, "guardiao": g}


# ---------------------------------------------------------------- rede: ranking e risco
def ranking(con, escritorio_id: int) -> list[dict]:
    from ..saude import da_empresa
    lojas = con.execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (escritorio_id,)).fetchall()
    alertas = alertas_compra(con, escritorio_id)
    out = []
    for e in lojas:
        ini, fim = periodo_vendas(con, [e["id"]], 30)
        v = con.execute("""SELECT COUNT(*) n, COALESCE(SUM(valor_total),0) t FROM notas WHERE empresa_id=? AND tipo='saida'
                           AND substr(emissao,1,10) BETWEEN ? AND ?""", (e["id"], ini, fim)).fetchone()
        g = guardiao_precos(con, e, dias=30)
        saude = da_empresa(con, e["id"])
        acima_pf = sum(1 for a in alertas if a["tipo"] == "acima_pf" and a["r"]["empresa_id"] == e["id"])
        perf = con.execute("SELECT COUNT(*) FROM perfumaria_itens WHERE empresa_id=? AND aprovado=0", (e["id"],)).fetchone()[0]
        acima_pmc = len(g["acima"]) + len(g["cadastrados"])
        risco = 0
        risco += (100 - (saude["nota"] or 100)) * 0.5
        risco += min(25, acima_pmc * 8)
        risco += min(15, acima_pf * 3)
        risco += min(10, saude["explicacao"]["pendentes"] / max(1, saude["explicacao"]["produtos"]) * 10)
        risco = round(min(100, risco))
        motivos = []
        if acima_pmc:
            motivos.append(f"{acima_pmc} produto(s) acima do PMC")
        if saude["explicacao"]["criticas"]:
            motivos.append(f"{saude['explicacao']['criticas']} nota(s) com erro crítico")
        if acima_pf:
            motivos.append(f"{acima_pf} compra(s) acima do PF")
        if saude["explicacao"]["pendentes"]:
            motivos.append(f"{saude['explicacao']['pendentes']} produto(s) sem classificação aprovada")
        if perf:
            motivos.append(f"{perf} item(ns) de perfumaria para revisar")
        out.append({"e": e, "vendas": v["t"], "cupons": v["n"], "ticket": v["t"] / v["n"] if v["n"] else 0,
                    "saude": saude["nota"], "saude_rotulo": saude["rotulo"], "acima_pmc": acima_pmc, "acima_pf": acima_pf,
                    "risco": risco, "nivel": "alto" if risco >= 40 else "medio" if risco >= 15 else "baixo",
                    "motivos": motivos})
    out.sort(key=lambda x: -x["vendas"])
    for i, x in enumerate(out, start=1):
        x["posicao"] = i
    return out


def divergencias_classificacao(con, escritorio_id: int) -> list[dict]:
    """Mesmo código de barras aprovado com classificações diferentes entre lojas."""
    grupos = defaultdict(lambda: {"descricao": "", "classes": defaultdict(list)})
    for r in con.execute("""SELECT p.ean, p.descricao, p.cst_aprovado, p.cclasstrib_aprovado, e.razao_social
                            FROM produtos p JOIN empresas e ON e.id=p.empresa_id
                            WHERE p.escritorio_id=? AND p.status='aprovado' AND length(p.ean) >= 8""", (escritorio_id,)):
        g = grupos[r["ean"]]
        g["descricao"] = g["descricao"] or r["descricao"]
        g["classes"][(r["cst_aprovado"], r["cclasstrib_aprovado"])].append(r["razao_social"])
    padrao = {r["ean"]: (r["cst"], r["cclasstrib"]) for r in con.execute(
        "SELECT ean, cst, cclasstrib FROM padrao_classificacao WHERE escritorio_id=?", (escritorio_id,))}
    out = []
    for ean, g in grupos.items():
        if len(g["classes"]) > 1:
            out.append({"ean": ean, "descricao": g["descricao"], "opcoes": [
                {"cst": k[0], "cclasstrib": k[1], "lojas": v} for k, v in sorted(g["classes"].items(), key=lambda x: -len(x[1]))],
                "padrao": padrao.get(ean)})
    return out


def aplicar_padrao(con, escritorio_id: int, ean: str, cst: str, cclass: str, usuario_id=None, descricao="") -> int:
    con.execute("""INSERT INTO padrao_classificacao (escritorio_id, ean, descricao, cst, cclasstrib, usuario_id)
                   VALUES (?,?,?,?,?,?) ON CONFLICT(escritorio_id, ean) DO UPDATE SET cst=excluded.cst,
                   cclasstrib=excluded.cclasstrib, usuario_id=excluded.usuario_id, atualizado_em=datetime('now')""",
                (escritorio_id, ean, descricao[:200], cst, cclass, usuario_id))
    cur = con.execute("""UPDATE produtos SET status='aprovado', cst_aprovado=?, cclasstrib_aprovado=?, aprovado_por=?,
                         aprovado_em=datetime('now') WHERE escritorio_id=? AND ean=?""",
                      (cst, cclass, usuario_id, escritorio_id, ean))
    return cur.rowcount
