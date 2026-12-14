"""Tabela CMED (Anvisa): preço fábrica (PF), preço máximo ao consumidor (PMC) e lista do PIS/Cofins.

A CMED publica a lista de preços de medicamentos com o PF e o PMC para cada alíquota de ICMS.
Vender acima do PMC é infração; o distribuidor não pode cobrar acima do PF.
A coluna da lista de crédito do PIS/Cofins diz se o medicamento é Positivo/Negativo (monofásico) ou Neutro.
"""
from __future__ import annotations

import json
import re

from .util import PlanilhaInvalida, digitos, ler_linhas, norm, num

COLUNAS = {
    "substancia": ("SUBSTANCIA",),
    "laboratorio": ("LABORATORIO",),
    "ggrem": ("CODIGO GGREM",),
    "registro": ("REGISTRO",),
    "ean1": ("EAN 1", "EAN"),
    "ean2": ("EAN 2",),
    "ean3": ("EAN 3",),
    "produto": ("PRODUTO",),
    "apresentacao": ("APRESENTACAO",),
    "classe": ("CLASSE TERAPEUTICA",),
    "tipo": ("TIPO DE PRODUTO (STATUS DO PRODUTO)", "TIPO DE PRODUTO"),
    "regime": ("REGIME DE PRECO",),
    "restricao": ("RESTRICAO HOSPITALAR",),
    "lista": ("LISTA DE CONCESSAO DE CREDITO TRIBUTARIO (PIS/COFINS)", "LISTA DE CONCESSAO DE CREDITO TRIBUTARIO"),
    "tarja": ("TARJA",),
}
RX_PRECO = re.compile(r"^(PF|PMC)\s*(SEM IMPOSTOS?|\d+(?:[.,]\d+)?)\s*%?\s*(ALC)?$")


def ler_cmed(nome: str, dados: bytes) -> list[dict]:
    linhas = ler_linhas(nome, dados)
    cab = None
    for i, row in enumerate(linhas[:120]):
        nomes = [norm(c) for c in row]
        if any(n in ("EAN 1", "EAN") for n in nomes) and any(n.startswith("PMC") for n in nomes):
            cab = i
            break
    if cab is None:
        raise PlanilhaInvalida("Não reconheci a planilha da CMED (procurei as colunas 'EAN 1' e 'PMC').")
    nomes = [norm(c) for c in linhas[cab]]
    mapa = {}
    for campo, ops in COLUNAS.items():
        for j, n in enumerate(nomes):
            if n in ops and j not in mapa.values():
                mapa[campo] = j
                break
    precos = []   # (j, 'pf'|'pmc', chave)
    for j, n in enumerate(nomes):
        m = RX_PRECO.match(n.replace("  ", " "))
        if not m or m.group(3):        # ignora as colunas ALC (Área de Livre Comércio)
            continue
        chave = "sem" if m.group(2).startswith("SEM") else f"{float(m.group(2).replace(',', '.')):g}"
        precos.append((j, m.group(1).lower(), chave))
    if not any(t == "pmc" for _, t, _ in precos):
        raise PlanilhaInvalida("A planilha não tem as colunas de PMC.")
    out = []
    for row in linhas[cab + 1:]:
        def v(c):
            j = mapa.get(c)
            return row[j] if j is not None and j < len(row) else ""
        pf, pmc = {}, {}
        for j, tipo, chave in precos:
            if j < len(row):
                x = num(row[j])
                if x is not None:
                    (pf if tipo == "pf" else pmc)[chave] = round(x, 2)
        base = {"ggrem": str(v("ggrem")).strip(), "registro": digitos(v("registro")), "produto": str(v("produto")).strip(),
                "apresentacao": str(v("apresentacao")).strip(), "laboratorio": str(v("laboratorio")).strip(),
                "substancia": str(v("substancia")).strip(), "classe": str(v("classe")).strip(),
                "tipo": str(v("tipo")).strip(), "regime": str(v("regime")).strip(), "tarja": str(v("tarja")).strip(),
                "lista": str(v("lista")).strip().title(), "restricao_hospitalar": str(v("restricao")).strip(),
                "pf_sem": pf.pop("sem", None), "pf": pf, "pmc": {k: x for k, x in pmc.items() if k != "sem"}}
        for c in ("ean1", "ean2", "ean3"):
            e = digitos(v(c))
            if len(e) in (8, 12, 13, 14):
                out.append(dict(base, ean=e))
    if not out:
        raise PlanilhaInvalida("Nenhum medicamento com código de barras encontrado na planilha.")
    return out


def gravar(con, linhas: list[dict]) -> int:
    con.execute("DELETE FROM cmed")
    con.executemany("""INSERT OR REPLACE INTO cmed (ean, ggrem, registro, produto, apresentacao, laboratorio, substancia,
                       classe, tipo, regime, tarja, lista, restricao_hospitalar, pf_sem, pf, pmc)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    [(r["ean"], r["ggrem"], r["registro"], r["produto"], r["apresentacao"], r["laboratorio"],
                      r["substancia"], r["classe"], r["tipo"], r["regime"], r["tarja"], r["lista"],
                      r["restricao_hospitalar"], r["pf_sem"], json.dumps(r["pf"]), json.dumps(r["pmc"]))
                     for r in linhas])
    return len(linhas)


def por_ean(con, eans) -> dict:
    eans = [e for e in {digitos(x) for x in eans} if e]
    out = {}
    for i in range(0, len(eans), 500):
        parte = eans[i:i + 500]
        for r in con.execute(f"SELECT * FROM cmed WHERE ean IN ({','.join('?' * len(parte))})", parte):
            d = dict(r)
            d["pf"] = json.loads(d["pf"] or "{}")
            d["pmc"] = json.loads(d["pmc"] or "{}")
            out[d["ean"]] = d
    return out


def _na_aliquota(tabela: dict, aliquota: float) -> float | None:
    if not tabela:
        return None
    chave = f"{aliquota:g}"
    if chave in tabela:
        return tabela[chave]
    # sem a coluna exata: a mais próxima (e avisa na tela que a alíquota da loja não tem coluna própria)
    k = min(tabela, key=lambda x: abs(float(x) - aliquota))
    return tabela[k]


def pmc(reg: dict | None, aliquota: float) -> float | None:
    return _na_aliquota(reg["pmc"], aliquota) if reg else None


def pf(reg: dict | None, aliquota: float) -> float | None:
    return _na_aliquota(reg["pf"], aliquota) if reg else None


def resumo(con) -> dict:
    r = con.execute("SELECT COUNT(*) n, COALESCE(SUM(lista='Negativa'),0) neg, COALESCE(SUM(lista='Positiva'),0) pos FROM cmed").fetchone()
    from ..db import parametro
    return {"itens": r["n"], "negativa": r["neg"], "positiva": r["pos"],
            "publicacao": parametro("cmed_publicacao", None, con), "arquivo": parametro("cmed_arquivo", None, con)}
