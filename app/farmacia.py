"""Soluções fiscais para farmácias e para o varejo em geral.

- Radar da lista de alíquota zero: quando a equipe importa uma nova lista,
  cada farmácia recebe o aviso dos produtos que mudaram.
- Estimativa de recuperação do PIS/Cofins monofásico pago no Simples Nacional.
- Créditos nas compras: o que as notas de entrada trazem de IBS/CBS e quais
  fornecedores mandam nota com erro (crédito em risco).
"""
from __future__ import annotations

from collections import defaultdict

from .alertas import criar_alerta
from .fiscal.referencia import Referencia, eh_medicamento

# Participação de PIS + Cofins dentro do DAS do comércio (Anexo I do Simples).
# Varia por faixa: o especialista confere o valor de cada cliente.
REPARTICAO_PIS_COFINS_PADRAO = 15.5


def radar_lista_zero(db, ref_nova: Referencia) -> dict:
    """Atualiza a marcação dos produtos e avisa cada escritório do que mudou."""
    mudancas: dict = defaultdict(lambda: {"entraram": [], "sairam": []})
    produtos = db.execute("SELECT id, escritorio_id, empresa_id, descricao, ncm, ean, lista_zero, status "
                          "FROM produtos").fetchall()
    for p in produtos:
        if not eh_medicamento(p["ncm"]):
            continue
        agora = ref_nova.na_lista_zero(p["ncm"], p["ean"], p["descricao"]) is not None
        if bool(p["lista_zero"]) == agora:
            continue
        chave = (p["escritorio_id"], p["empresa_id"])
        mudancas[chave]["entraram" if agora else "sairam"].append(p["descricao"])
        db.execute("""UPDATE produtos SET lista_zero=?, status='pendente', cst_aprovado=NULL,
                      cclasstrib_aprovado=NULL, justificativa=? WHERE id=?""",
                   (int(agora), ("Entrou" if agora else "Saiu") + " da lista de alíquota zero na última atualização. "
                    "Revise a classificação.", p["id"]))
    for (esc, emp), m in mudancas.items():
        nome = db.execute("SELECT razao_social FROM empresas WHERE id=?", (emp,)).fetchone()["razao_social"]
        partes = []
        if m["entraram"]:
            partes.append(f"{len(m['entraram'])} passaram a ter alíquota zero: " + ", ".join(m["entraram"][:8]))
        if m["sairam"]:
            partes.append(f"{len(m['sairam'])} deixaram a alíquota zero: " + ", ".join(m["sairam"][:8]))
        criar_alerta(db, esc, "lista_zero",
                     f"Nova lista de alíquota zero: {len(m['entraram']) + len(m['sairam'])} produto(s) mudam em {nome}",
                     ". ".join(partes) + ". Os produtos voltaram para revisão.",
                     f"/empresas/{emp}/produtos?status=pendente", emp)
    return {"empresas_afetadas": len(mudancas),
            "produtos": sum(len(m["entraram"]) + len(m["sairam"]) for m in mudancas.values())}


def estimar_monofasico(db, ref: Referencia, empresa_id: int, aliquota_efetiva: float,
                       reparticao: float = REPARTICAO_PIS_COFINS_PADRAO) -> dict:
    """Estimativa do PIS/Cofins pago a mais no Simples sobre produtos monofásicos.

    Base: vendas (notas de saída) de produtos monofásicos, mês a mês.
    Valor estimado = receita monofásica x alíquota efetiva do DAS x parcela de PIS+Cofins.
    É uma estimativa para abrir a conversa: o valor final sai do PGDAS de cada mês.
    """
    rows = db.execute("""SELECT substr(n.emissao,1,7) mes, i.ncm, i.descricao, i.v_prod
                         FROM itens i JOIN notas n ON n.id=i.nota_id
                         WHERE n.empresa_id=? AND n.tipo='saida'""", (empresa_id,)).fetchall()
    meses: dict = defaultdict(lambda: {"receita": 0.0, "monofasica": 0.0})
    grupos: dict = defaultdict(float)
    for r in rows:
        v = r["v_prod"] or 0
        meses[r["mes"]]["receita"] += v
        g = ref.grupo_monofasico(r["ncm"])
        if g:
            meses[r["mes"]]["monofasica"] += v
            grupos[g] += v
    fator = aliquota_efetiva / 100 * reparticao / 100
    linhas = [{"mes": m, "receita": round(d["receita"], 2), "monofasica": round(d["monofasica"], 2),
               "pct": round(d["monofasica"] / d["receita"] * 100, 1) if d["receita"] else 0,
               "estimativa": round(d["monofasica"] * fator, 2)} for m, d in sorted(meses.items())]
    total = round(sum(l["estimativa"] for l in linhas), 2)
    return {"linhas": linhas, "total": total, "aliquota_efetiva": aliquota_efetiva, "reparticao": reparticao,
            "grupos": sorted(grupos.items(), key=lambda x: -x[1])[:10],
            "receita_monofasica": round(sum(l["monofasica"] for l in linhas), 2)}


def creditos_compras(db, empresa_id: int) -> dict:
    """Resumo das notas de entrada: crédito destacado e fornecedores com erro."""
    tot = db.execute("""SELECT COUNT(*) notas, COALESCE(SUM(valor_total),0) valor, COALESCE(SUM(v_cbs),0) cbs,
                        COALESCE(SUM(v_ibs),0) ibs, COALESCE(SUM(status='critico'),0) criticas
                        FROM notas WHERE empresa_id=? AND tipo='entrada'""", (empresa_id,)).fetchone()
    em_risco = db.execute("""SELECT COALESCE(SUM(v_cbs),0)+COALESCE(SUM(v_ibs),0) FROM notas
                             WHERE empresa_id=? AND tipo='entrada' AND status='critico'""", (empresa_id,)).fetchone()[0]
    fornecedores = db.execute("""
        SELECT emit_cnpj, emit_nome, COUNT(*) notas, SUM(valor_total) valor,
               COALESCE(SUM(v_cbs),0)+COALESCE(SUM(v_ibs),0) credito, COALESCE(SUM(status='critico'),0) criticas
        FROM notas WHERE empresa_id=? AND tipo='entrada'
        GROUP BY emit_cnpj ORDER BY criticas DESC, valor DESC LIMIT 100""", (empresa_id,)).fetchall()
    return {"tot": dict(tot), "em_risco": round(em_risco or 0, 2), "fornecedores": [dict(f) for f in fornecedores]}
