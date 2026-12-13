"""Leitura do SPED (EFD ICMS/IPI e EFD Contribuições) para preencher a simulação.

Lê só o que a simulação precisa: período, empresa, vendas e compras (C190/D190
por CFOP), ICMS a recolher (E110) e PIS/Cofins a recolher (M200/M600).
"""
from __future__ import annotations

from dataclasses import dataclass, field


class SpedInvalido(ValueError):
    pass


def _num(s: str) -> float:
    try:
        return float((s or "0").replace(".", "").replace(",", "."))
    except ValueError:
        return 0.0


@dataclass
class ResumoSped:
    cnpj: str = ""
    nome: str = ""
    uf: str = ""
    inicio: str = ""
    fim: str = ""
    vendas: float = 0.0
    compras: float = 0.0
    icms: float | None = None
    pis: float | None = None
    cofins: float | None = None
    tipos: list = field(default_factory=list)

    @property
    def meses(self) -> int:
        a, b = self.inicio, self.fim
        if len(a) != 8 or len(b) != 8 or not (a.isdigit() and b.isdigit()):
            return 1
        return max(1, (int(b[4:]) - int(a[4:])) * 12 + int(b[2:4]) - int(a[2:4]) + 1)

    def valores(self) -> dict:
        v = self.vendas
        r = {"faturamento": round(v / self.meses, 2)}
        if v:
            r["compras_pct"] = round(self.compras / v * 100, 1)
            if self.icms is not None:
                r["icms_iss_pct"] = round(self.icms / v * 100, 2)
            if self.pis is not None or self.cofins is not None:
                r["pis_cofins_pct"] = round(((self.pis or 0) + (self.cofins or 0)) / v * 100, 2)
        return r


def ler_sped(texto: str) -> ResumoSped:
    r = ResumoSped()
    tipo = ""
    for linha in texto.splitlines():
        if not linha.startswith("|"):
            continue
        p = linha.split("|")
        if len(p) < 3:
            continue
        reg = p[1]
        if reg == "0000":
            if len(p) > 9 and len(p[7]) == 14 and p[7].isdigit():
                tipo = "icms"
                r.inicio, r.fim, r.nome, r.cnpj, r.uf = p[4], p[5], p[6], p[7], p[9]
            elif len(p) > 10:
                tipo = "contribuicoes"
                r.inicio, r.fim, r.nome, r.cnpj, r.uf = p[6], p[7], p[8], p[9], p[10]
        elif reg in ("C190", "D190") and len(p) > 5:
            cfop, valor = (p[3] or " ")[0], _num(p[5])
            if cfop in "123":
                r.compras += valor
            elif cfop in "567":
                r.vendas += valor
        elif reg == "E110" and len(p) > 13:
            r.icms = _num(p[13])
        elif reg == "M200" and len(p) > 13:
            r.pis = _num(p[13])
        elif reg == "M600" and len(p) > 13:
            r.cofins = _num(p[13])
    if not tipo:
        raise SpedInvalido("O arquivo não parece um SPED (falta o registro 0000).")
    r.tipos.append(tipo)
    return r


def juntar(resumos: list[ResumoSped]) -> list[ResumoSped]:
    """Une EFD ICMS/IPI e EFD Contribuições do mesmo CNPJ."""
    por: dict[str, ResumoSped] = {}
    for s in resumos:
        t = por.get(s.cnpj)
        if t is None:
            por[s.cnpj] = s
            continue
        t.vendas += s.vendas
        t.compras += s.compras
        for campo in ("icms", "pis", "cofins"):
            v = getattr(s, campo)
            if v is not None:
                setattr(t, campo, (getattr(t, campo) or 0) + v)
        if "icms" in s.tipos:
            t.inicio, t.fim = s.inicio, s.fim
        t.tipos += [x for x in s.tipos if x not in t.tipos]
    return list(por.values())


def exemplo(cnpj: str = "12312312000110") -> tuple[str, str]:
    """Par de arquivos SPED de exemplo (um mês) para demonstração."""
    ini, fim = "01112026", "30112026"
    icms = "\n".join([
        f"|0000|019|0|{ini}|{fim}|COMERCIAL EXEMPLO LTDA|{cnpj}||MG|3147907|",
        f"|C100|1|0|C001|55|00|1|1501||{ini}|{ini}|182400,00|",
        "|C190|000|5102|18,00|182400,00|182400,00|32832,00|",
        "|C190|000|1102|18,00|109440,00|109440,00|19699,20|",
        "|C190|060|1403|0,00|21000,00|0,00|0,00|",
        "|E110|32832,00|0|0|0|19699,20|0|0|0|0|13132,80|0|13132,80|0|0|"])
    contrib = "\n".join([
        f"|0000|006|0|||{ini}|{fim}|COMERCIAL EXEMPLO LTDA|{cnpj}|MG|3147907||00|1|",
        "|M200|1094,40|0|0|0|0|0|0|1094,40|0|0|0|1094,40|",
        "|M600|5040,80|0|0|0|0|0|0|5040,80|0|0|0|5040,80|"])
    return icms, contrib
