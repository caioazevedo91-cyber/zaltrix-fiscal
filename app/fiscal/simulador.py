"""Simulador de impacto da transição (2026 a 2033).

Modelo simplificado para conversa com o cliente, não substitui o cálculo
oficial. Todas as premissas aparecem na tela e podem ser alteradas.
"""
from __future__ import annotations

from dataclasses import dataclass

# Fração que ainda vale de ICMS/ISS e fração do IBS "cheio" em cada ano.
TRANSICAO = {
    2026: {"pis_cofins": 1.0, "icms_iss": 1.0, "cbs": 0.0, "ibs": 0.0},
    2027: {"pis_cofins": 0.0, "icms_iss": 1.0, "cbs": 1.0, "ibs": 0.0},
    2028: {"pis_cofins": 0.0, "icms_iss": 1.0, "cbs": 1.0, "ibs": 0.0},
    2029: {"pis_cofins": 0.0, "icms_iss": 0.9, "cbs": 1.0, "ibs": 0.1},
    2030: {"pis_cofins": 0.0, "icms_iss": 0.8, "cbs": 1.0, "ibs": 0.2},
    2031: {"pis_cofins": 0.0, "icms_iss": 0.7, "cbs": 1.0, "ibs": 0.3},
    2032: {"pis_cofins": 0.0, "icms_iss": 0.6, "cbs": 1.0, "ibs": 0.4},
    2033: {"pis_cofins": 0.0, "icms_iss": 0.0, "cbs": 1.0, "ibs": 1.0},
}


@dataclass
class Premissas:
    faturamento_mensal: float
    compras_creditaveis_mensal: float
    pis_cofins_pct: float = 3.65  # carga efetiva atual sobre o faturamento
    icms_iss_pct: float = 12.0
    cbs_ref_pct: float = 8.8  # estimativa, a confirmar
    ibs_ref_pct: float = 17.7  # estimativa, a confirmar
    reducao_media_pct: float = 0.0  # redução média dos produtos vendidos


@dataclass
class LinhaAno:
    ano: int
    imposto_atual: float
    imposto_novo: float
    diferenca: float
    ajuste_preco_pct: float


def simular(p: Premissas) -> list[LinhaAno]:
    fat = max(p.faturamento_mensal, 0)
    comp = max(min(p.compras_creditaveis_mensal, fat * 10), 0)
    atual = fat * (p.pis_cofins_pct + p.icms_iss_pct) / 100
    fator = 1 - p.reducao_media_pct / 100
    linhas = []
    for ano, t in TRANSICAO.items():
        velho = fat * (p.pis_cofins_pct * t["pis_cofins"] + p.icms_iss_pct * t["icms_iss"]) / 100
        aliq_nova = (p.cbs_ref_pct * t["cbs"] + p.ibs_ref_pct * t["ibs"]) / 100 * fator
        novo_iva = max(fat - comp, 0) * aliq_nova
        total = velho + novo_iva
        dif = total - atual
        ajuste = (dif / fat * 100) if fat else 0.0
        linhas.append(LinhaAno(ano, round(atual, 2), round(total, 2), round(dif, 2), round(ajuste, 2)))
    return linhas
