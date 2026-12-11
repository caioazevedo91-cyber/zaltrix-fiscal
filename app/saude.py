"""Nota de saúde fiscal (0 a 100) de cada empresa e comparação com o segmento.

Fórmula, simples de explicar ao cliente:
    100
    - 60 x (parte das notas com erro crítico)
    - 20 x (parte das notas com atenção)
    - 15 x (parte dos produtos sem classificação aprovada)
    -  5 x (parte dos produtos aprovados que saem diferente na nota)
Sem notas, não há nota de saúde.
"""
from __future__ import annotations

FAIXAS = [(85, "boa", "Boa"), (60, "atencao", "Atenção"), (0, "critica", "Crítica")]
MINIMO_COMPARACAO = 5  # empresas do segmento para mostrar a média


def calcular(notas: int, criticas: int, atencao: int, produtos: int = 0, pendentes: int = 0,
             divergentes: int = 0) -> int | None:
    if not notas:
        return None
    nota = 100 - 60 * criticas / notas - 20 * atencao / notas
    if produtos:
        nota -= 15 * pendentes / produtos + 5 * divergentes / produtos
    return max(0, min(100, round(nota)))


def faixa(nota: int | None) -> tuple[str, str]:
    if nota is None:
        return "neutro", "Sem notas"
    for minimo, classe, rotulo in FAIXAS:
        if nota >= minimo:
            return classe, rotulo
    return "critica", "Crítica"


def _produtos(db, empresa_id):
    return db.execute("""SELECT COUNT(*) t, COALESCE(SUM(status='pendente'),0) pend,
                         COALESCE(SUM(status='aprovado' AND cclasstrib_usado IS NOT cclasstrib_aprovado),0) div
                         FROM produtos WHERE empresa_id=?""", (empresa_id,)).fetchone()


def da_empresa(db, empresa_id: int) -> dict:
    n = db.execute("""SELECT COUNT(*) n, COALESCE(SUM(status='critico'),0) cr, COALESCE(SUM(status='atencao'),0) at
                      FROM notas WHERE empresa_id=?""", (empresa_id,)).fetchone()
    p = _produtos(db, empresa_id)
    valor = calcular(n["n"], n["cr"], n["at"], p["t"], p["pend"], p["div"])
    classe, rotulo = faixa(valor)
    return {"nota": valor, "classe": classe, "rotulo": rotulo,
            "explicacao": {"notas": n["n"], "criticas": n["cr"], "atencao": n["at"], "produtos": p["t"],
                           "pendentes": p["pend"], "divergentes": p["div"]}}


def historico(db, empresa_id: int, meses: int = 12) -> list[dict]:
    """Nota de cada mês de emissão (considera só as notas; os produtos são o estado atual)."""
    rows = db.execute("""SELECT substr(emissao,1,7) mes, COUNT(*) n, COALESCE(SUM(status='critico'),0) cr,
                         COALESCE(SUM(status='atencao'),0) at FROM notas WHERE empresa_id=? AND emissao IS NOT NULL
                         GROUP BY mes ORDER BY mes DESC LIMIT ?""", (empresa_id, meses)).fetchall()
    out = []
    for r in reversed(rows):
        v = calcular(r["n"], r["cr"], r["at"])
        out.append({"mes": r["mes"], "nota": v, "classe": faixa(v)[0], "notas": r["n"]})
    return out


def media_segmento(db, segmento: str) -> dict | None:
    """Média anônima da plataforma para o segmento (só com empresas suficientes)."""
    rows = db.execute("""SELECT e.id, COUNT(n.id) n, COALESCE(SUM(n.status='critico'),0) cr,
                         COALESCE(SUM(n.status='atencao'),0) at FROM empresas e JOIN notas n ON n.empresa_id=e.id
                         WHERE e.segmento=? GROUP BY e.id""", (segmento,)).fetchall()
    notas = [calcular(r["n"], r["cr"], r["at"]) for r in rows]
    notas = [x for x in notas if x is not None]
    if len(notas) < MINIMO_COMPARACAO:
        return None
    return {"media": round(sum(notas) / len(notas)), "empresas": len(notas)}


def lista_por_empresa(db, ids: list[int]) -> dict:
    return {i: da_empresa(db, i) for i in ids}
