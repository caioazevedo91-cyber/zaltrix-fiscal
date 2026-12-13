"""Reforma por nicho: regras de cada setor, simulação da empresa, diagnóstico,
risco e serviços de consultoria indicados para o escritório.

Os textos de cada nicho ficam em data/nichos.json e são resumos para orientar
o contador; a validação final das regras é sempre do especialista.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .fiscal.simulador import Premissas, simular

_ARQ = Path(__file__).resolve().parent / "data" / "nichos.json"

PERGUNTAS = [
    ("b2b", "Vende para outras empresas", 15),
    ("contr", "Tem contratos com mais de 12 meses", 15),
    ("benef", "Tem incentivo fiscal de ICMS", 15),
    ("vol", "Emite mais de 500 notas por mês", 10),
    ("margem", "Margem apertada ou cliente sensível a preço", 10),
    ("cartao", "Recebe a maior parte por cartão ou PIX", 10),
    ("sel", "Vende bebidas, cigarros, veículos ou açucarados", 10),
    ("folha", "Mais de metade do custo é folha de pagamento", 15),
]

CONFIG_PADRAO = {
    "cbs": 8.8, "ibs": 17.7,            # alíquotas de referência (estimativas, editáveis)
    "h1": 900, "h2": 1500, "h3": 700, "h4": 1200, "h5": 800,   # honorários sugeridos
    "valor_hora": 150, "min_nota": 4,
}
SERVICOS = {
    "h1": "Revisão da classificação tributária",
    "h2": "Planejamento tributário da transição",
    "h3": "Revisão de contratos",
    "h4": "Gestão de créditos (mensal)",
    "h5": "Precificação da reforma",
}


@lru_cache(maxsize=1)
def _dados() -> dict:
    return json.loads(_ARQ.read_text(encoding="utf-8"))


def modulos() -> dict:
    return _dados()["modulos"]


def lista() -> list[dict]:
    return _dados()["nichos"]


def nicho(nid: str | None) -> dict:
    por_id = {n["id"]: n for n in lista()}
    return por_id.get(nid or "", por_id["varejo"])


def nicho_padrao(empresa) -> str:
    e = dict(empresa)
    if e.get("nicho"):
        return e["nicho"]
    return "farmacia" if e.get("segmento") == "farmacia" else "varejo"


def config(escritorio) -> dict:
    cfg = dict(CONFIG_PADRAO)
    try:  # alíquota oficial da CBS sincronizada com a Receita, quando já publicada
        from flask import has_app_context
        if has_app_context():
            from .db import parametro
            v = parametro("cbs_referencia")
            if v:
                cfg["cbs"] = float(v)
    except Exception:
        pass
    bruto = dict(escritorio).get("config") if escritorio is not None else None
    if bruto:
        try:
            for k, v in json.loads(bruto).items():
                if k in cfg:
                    cfg[k] = float(v)
        except (ValueError, TypeError):
            pass
    return cfg


def _json(v, padrao):
    try:
        return json.loads(v) if v else padrao
    except ValueError:
        return padrao


def dados_empresa(empresa) -> dict:
    """Dados de simulação da empresa, com os valores típicos do nicho onde faltar."""
    e = dict(empresa)
    n = nicho(nicho_padrao(e))
    def val(campo, padrao):
        v = e.get(campo)
        return float(v) if v is not None else float(padrao)
    return {
        "nicho": n["id"],
        "faturamento": val("faturamento", 0),
        "compras_pct": val("compras_pct", n["compras"]),
        "pis_cofins_pct": val("pis_cofins_pct", n["pis_cofins"]),
        "icms_iss_pct": val("icms_iss_pct", n["icms_iss"]),
        "reducao_pct": val("reducao_pct", n["reducao"]),
        "diag": _json(e.get("diagnostico"), {}),
        "checklist": _json(e.get("checklist"), []),
        "telefone": e.get("telefone") or "",
    }


def simulacao(empresa, cfg: dict) -> dict:
    d = dados_empresa(empresa)
    fat = d["faturamento"]
    linhas = simular(Premissas(faturamento_mensal=fat, compras_creditaveis_mensal=fat * d["compras_pct"] / 100,
                               pis_cofins_pct=d["pis_cofins_pct"], icms_iss_pct=d["icms_iss_pct"],
                               cbs_ref_pct=cfg["cbs"], ibs_ref_pct=cfg["ibs"], reducao_media_pct=d["reducao_pct"]))
    hoje = fat * (d["pis_cofins_pct"] + d["icms_iss_pct"]) / 100
    final = linhas[-1].imposto_novo if linhas else hoje
    maior = max([hoje] + [l.imposto_novo for l in linhas]) or 1
    return {"linhas": linhas, "hoje": hoje, "final": final, "diferenca": final - hoje,
            "hoje_pct": (hoje / fat * 100) if fat else 0, "final_pct": (final / fat * 100) if fat else 0,
            "maior": maior, "tem_dados": fat > 0}


def risco(db, empresa, cfg: dict) -> int:
    d = dados_empresa(empresa)
    pontos = sum(p for k, _, p in PERGUNTAS if d["diag"].get(k))
    s = simulacao(empresa, cfg)
    if s["tem_dados"] and s["diferenca"] > 0:
        pontos += min(25, round((s["final_pct"] - s["hoje_pct"]) * 2))
    crit = db.execute("SELECT COUNT(*) FROM notas WHERE empresa_id=? AND status='critico'", (empresa["id"],)).fetchone()[0]
    pontos += min(15, crit * 3)
    return max(0, min(100, pontos))


def nivel(pontos: int) -> tuple[str, str]:
    if pontos >= 60:
        return "Alto", "critico"
    if pontos >= 30:
        return "Médio", "atencao"
    return "Baixo", "ok"


def oportunidades(db, empresa, cfg: dict) -> list[dict]:
    d = dados_empresa(empresa)
    n = nicho(d["nicho"])
    crit = db.execute("SELECT COUNT(*) FROM notas WHERE empresa_id=? AND status='critico'", (empresa["id"],)).fetchone()[0]
    cred = db.execute("SELECT COALESCE(SUM(COALESCE(v_cbs,0)+COALESCE(v_ibs,0)),0) FROM notas WHERE empresa_id=? AND tipo='entrada'",
                      (empresa["id"],)).fetchone()[0]
    s = simulacao(empresa, cfg)
    out = []
    def add(chave, motivo, nome=None):
        out.append({"chave": chave, "servico": nome or SERVICOS[chave], "valor": cfg[chave], "motivo": motivo})
    if crit or "ncm" in n["solucoes"]:
        add("h1", f"{crit} nota(s) com erro crítico" if crit else "nicho com muitos itens para classificar")
    if empresa["regime"] == "simples" and d["diag"].get("b2b"):
        add("h2", "vende para empresas", "Planejamento: IBS/CBS dentro ou fora do DAS")
    elif s["tem_dados"] and s["diferenca"] > 0:
        add("h2", "imposto estimado sobe " + _brl(s["diferenca"]) + " por mês em 2033")
    if d["diag"].get("contr"):
        add("h3", "contratos longos")
    if cred > 0 or "cred" in n["solucoes"]:
        add("h4", "compras com crédito de IBS/CBS")
    if d["diag"].get("margem") or "preco" in n["solucoes"]:
        add("h5", "margem sensível ao imposto novo")
    return out


def mensagem_cliente(db, empresa, cfg: dict, escritorio_nome: str) -> str:
    s = simulacao(empresa, cfg)
    crit = db.execute("SELECT COUNT(*) FROM notas WHERE empresa_id=? AND status='critico'", (empresa["id"],)).fetchone()[0]
    total = db.execute("SELECT COUNT(*) FROM notas WHERE empresa_id=?", (empresa["id"],)).fetchone()[0]
    cred = db.execute("SELECT COALESCE(SUM(COALESCE(v_cbs,0)+COALESCE(v_ibs,0)),0) FROM notas WHERE empresa_id=? AND tipo='entrada'",
                      (empresa["id"],)).fetchone()[0]
    tarefas = db.execute("SELECT titulo FROM tarefas WHERE empresa_id=? AND feito=0 ORDER BY vencimento LIMIT 4",
                         (empresa["id"],)).fetchall()
    linhas = [f"Olá, {empresa['razao_social']}! Aqui é {escritorio_nome}.", "", "Resumo da reforma tributária:",
              f"• Notas conferidas: {total}",
              f"• Notas com erro de IBS/CBS: {crit}" + (" (vamos corrigir com o emissor)" if crit else ""),
              f"• Créditos identificados nas compras: {_brl(cred)}"]
    if s["tem_dados"]:
        linhas.append(f"• Estimativa para 2033: {s['final_pct']:.1f}% do faturamento (hoje {s['hoje_pct']:.1f}%)".replace(".", ","))
    if tarefas:
        linhas += ["", "Próximos passos:"] + [f"• {t['titulo']}" for t in tarefas]
    linhas += ["", "Qualquer dúvida, estamos à disposição."]
    return "\n".join(linhas)


def proposta(empresa, servicos: list[dict], escritorio_nome: str) -> str:
    linhas = [f"Olá, {empresa['razao_social']}! Aqui é {escritorio_nome}.", "",
              "Analisamos sua empresa para a reforma tributária e recomendamos:"]
    linhas += [f"• {s['servico']} – {_brl(s['valor'])} ({s['motivo']})" for s in servicos]
    linhas += ["", f"Investimento total: {_brl(sum(s['valor'] for s in servicos))}.", "Podemos conversar esta semana?"]
    return "\n".join(linhas)


def _brl(v) -> str:
    return "R$ " + f"{(v or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ------------------------------------------------------------- calculadoras
def calc_preco(custo, imp_hoje, margem, reducao, credito_pct, cfg) -> dict:
    aliq = (cfg["cbs"] + cfg["ibs"]) / 100 * (1 - reducao / 100)
    hoje = custo / max(0.01, 1 - (imp_hoje + margem) / 100)
    liquido = custo * (1 - credito_pct / 100) / max(0.01, 1 - margem / 100)
    novo = liquido * (1 + aliq)
    return {"hoje": hoje, "liquido": liquido, "imposto": liquido * aliq, "novo": novo, "aliq": aliq * 100,
            "variacao": (novo / hoje - 1) * 100 if hoje else 0}


def calc_simples(fat, pct_pj, aliq_simples, parte_consumo, compras_pct, reducao, cfg) -> dict:
    ref = (cfg["cbs"] + cfg["ibs"]) / 100 * (1 - reducao / 100)
    pj = fat * pct_pj / 100
    dentro = fat * aliq_simples / 100
    cred_dentro = pj * aliq_simples / 100 * parte_consumo / 100
    fora = fat * aliq_simples / 100 * (1 - parte_consumo / 100) + max(0.0, fat * ref - fat * compras_pct / 100 * ref)
    cred_fora = pj * ref
    custo, ganho = fora - dentro, cred_fora - cred_dentro
    return {"dentro": dentro, "fora": fora, "cred_dentro": cred_dentro, "cred_fora": cred_fora,
            "custo": custo, "ganho": ganho, "vale_fora": ganho > custo}


def calc_split(fat, pct_eletronico, aliq, dias) -> dict:
    retido = fat * pct_eletronico / 100 * aliq / 100
    return {"retido": retido, "capital": retido * dias / 30}
