"""Filtros de formatação usados nas telas (moeda, CNPJ, datas)."""


def brl(v):
    if v is None:
        return "-"
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def num(v, casas=2):
    if v is None:
        return "-"
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def inteiro(v):
    return f"{int(v or 0):,}".replace(",", ".")


def cnpj(c):
    c = c or ""
    if len(c) == 14:
        return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    if len(c) == 11:
        return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"
    return c


def data(v):
    if not v:
        return "-"
    v = str(v)
    if len(v) >= 10 and v[4] == "-":
        return f"{v[8:10]}/{v[5:7]}/{v[:4]}"
    return v


def pct(v):
    return f"{(v or 0) * 100:.0f}%"


ROTULOS = {"ok": "Sem erro", "atencao": "Atenção", "critico": "Crítico", "info": "Informativo",
           "pendente": "Pendente", "aprovado": "Aprovado", "simples": "Simples Nacional",
           "presumido": "Lucro Presumido", "real": "Lucro Real", "saida": "Saída", "entrada": "Entrada",
           "tabela": "Tabela", "ia": "IA", "padrao": "Padrão"}


def rotulo(v):
    return ROTULOS.get(v, v or "-")


def registrar_filtros(app):
    for f in (brl, num, inteiro, cnpj, data, pct, rotulo):
        app.add_template_filter(f)
