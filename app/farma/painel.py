"""Painel "Hoje na farmácia" e visão da rede."""
from __future__ import annotations

from datetime import date

from . import operacao as op
from .clientes import recompras
from .util import periodo_vendas


def hoje(con, escritorio_id: int) -> dict:
    lojas = con.execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (escritorio_id,)).fetchall()
    venc = op.vencimentos(con, escritorio_id, horizonte=60)
    venc30 = [v for v in venc if 0 <= v["dias"] <= 30 and v["sev"] != "ok"]
    vencidos = [v for v in venc if v["dias"] < 0]
    precos = op.precos_distribuidores(con, escritorio_id)
    rupturas, comprar = 0, 0
    acima_pmc, excesso_pmc = 0, 0.0
    for e in lojas:
        rep = op.reposicao(con, e, precos=precos)
        rupturas += sum(1 for r in rep if r["ruptura"])
        comprar += sum(1 for r in rep if r["sugestao"] > 0)
        g = op.guardiao_precos(con, e)
        acima_pmc += len(g["acima"]) + len(g["cadastrados"])
        excesso_pmc += sum(a["excesso"] for a in g["acima"])
    alertas_c = op.alertas_compra(con, escritorio_id)
    rec = recompras(con, escritorio_id)
    lembrar = [r for r in rec if r["status"] in ("lembrar_hoje", "atrasado") and not r["enviado"]]
    criticas = con.execute("""SELECT COUNT(*) FROM notas WHERE escritorio_id=? AND status='critico'
                              AND substr(emissao,1,10) >= date('now','-30 days')""", (escritorio_id,)).fetchone()[0]
    perf = con.execute("SELECT COUNT(*) FROM perfumaria_itens WHERE escritorio_id=? AND aprovado=0", (escritorio_id,)).fetchone()[0]
    tarefas = []
    def t(n, titulo, texto, link, sev, valor=None):
        if n:
            tarefas.append({"n": n, "titulo": titulo, "texto": texto, "link": link, "sev": sev, "valor": valor})
    t(len(vencidos), "Produtos vencidos no estoque", "Tire da área de venda hoje.", "/farma/estoque", "critico",
      sum(v["valor"] for v in vencidos))
    t(acima_pmc, "Preço acima do teto da CMED", "Vender acima do PMC é infração. Corrija o preço no sistema.", "/farma/precos", "critico",
      excesso_pmc)
    t(len(venc30), "Vencem em até 30 dias sem giro", "Promoção, transferência ou devolução: veja a ação de cada lote.",
      "/farma/estoque", "atencao", sum(v["valor"] for v in venc30))
    t(rupturas, "Produtos em falta que vendem", "Cada ruptura é venda perdida (e cliente que vai para o concorrente).",
      "/farma/compras", "atencao")
    t(len(lembrar), "Clientes para lembrar da recompra", "Remédio de uso contínuo acabando: mensagem pronta no WhatsApp.",
      "/farma/clientes", "ok")
    t(len([a for a in alertas_c if a["tipo"] == "acima_pf"]), "Distribuidor cobrou acima do PF",
      "Peça o abatimento: o preço de fábrica é teto.", "/farma/compras", "critico",
      sum(a["excesso"] for a in alertas_c if a["tipo"] == "acima_pf"))
    t(comprar, "Itens para repor", "Sugestão de compra pela média de vendas e pelo melhor distribuidor.", "/farma/compras", "info")
    t(criticas, "Notas com erro fiscal (30 dias)", "IBS/CBS ou classificação errada: corrija antes da multa.", "/painel", "atencao")
    t(perf, "Itens de perfumaria para revisar", "NCM, CEST e imposto da reforma da perfumaria.", f"/empresas/{lojas[0]['id']}/perfumaria" if lojas else "/painel", "info")
    ordem = {"critico": 0, "atencao": 1, "ok": 2, "info": 3}
    tarefas.sort(key=lambda x: ordem[x["sev"]])
    return {"lojas": lojas, "tarefas": tarefas, "data": date.today()}


def rede(con, escritorio_id: int) -> dict:
    lojas = con.execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (escritorio_id,)).fetchall()
    linhas, precos_loja = [], {}
    venc = op.vencimentos(con, escritorio_id, horizonte=60)
    precos = op.precos_distribuidores(con, escritorio_id)
    for e in lojas:
        ini, fim = periodo_vendas(con, [e["id"]], 30)
        r = con.execute("""SELECT COUNT(*) n, COALESCE(SUM(valor_total),0) v FROM notas WHERE empresa_id=? AND tipo='saida'
                           AND substr(emissao,1,10) BETWEEN ? AND ?""", (e["id"], ini, fim)).fetchone()
        g = op.guardiao_precos(con, e)
        rep = op.reposicao(con, e, precos=precos)
        crit = con.execute("SELECT COUNT(*) FROM notas WHERE empresa_id=? AND status='critico'", (e["id"],)).fetchone()[0]
        linhas.append({"e": e, "vendas": r["v"], "cupons": r["n"], "ticket": (r["v"] / r["n"]) if r["n"] else 0,
                       "acima_pmc": len(g["acima"]) + len(g["cadastrados"]),
                       "vencendo": sum(v["valor"] for v in venc if v["loja"]["id"] == e["id"] and v["sev"] != "ok"),
                       "rupturas": sum(1 for x in rep if x["ruptura"]), "criticas": crit, "periodo": (ini, fim)})
        for p in con.execute("""SELECT i.ean, i.descricao, AVG(i.v_unit) p FROM itens i JOIN notas n ON n.id=i.nota_id
                                WHERE n.empresa_id=? AND n.tipo='saida' AND i.v_unit > 0 AND length(i.ean) >= 8
                                AND substr(n.emissao,1,10) BETWEEN ? AND ? GROUP BY i.ean""", (e["id"], ini, fim)):
            precos_loja.setdefault(p["ean"], {"descricao": p["descricao"], "lojas": {}})["lojas"][e["razao_social"]] = p["p"]
    divergentes = []
    for ean, d in precos_loja.items():
        if len(d["lojas"]) < 2:
            continue
        mn, mx = min(d["lojas"].values()), max(d["lojas"].values())
        if mn > 0 and mx / mn > 1.05:
            divergentes.append({"ean": ean, "descricao": d["descricao"], "lojas": d["lojas"], "dif": (mx / mn - 1) * 100})
    divergentes.sort(key=lambda x: -x["dif"])
    tot = {"vendas": sum(x["vendas"] for x in linhas), "cupons": sum(x["cupons"] for x in linhas)}
    return {"linhas": linhas, "divergentes": divergentes[:100], "tot": tot}
