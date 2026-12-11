"""Tabelas de referência: CST, cClassTrib, alíquotas por ano e regras por NCM.

As tabelas ficam em CSV (pasta app/data) e são copiadas para o banco na
primeira execução. O especialista tributário edita pelo painel de
administração, sem mexer no código.
"""
from __future__ import annotations

import csv
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@dataclass
class RegraNCM:
    ncm_prefixo: str
    grupo: str
    cst: str
    cclasstrib: str
    reducao_pct: Decimal
    imposto_seletivo: bool
    fundamento: str
    validado: bool


@dataclass
class ClassTrib:
    codigo: str
    cst: str
    descricao: str
    reducao_pct: Decimal
    validado: bool


@dataclass
class Aliquota:
    ano: int
    cbs: Decimal | None
    ibs_uf: Decimal | None
    ibs_mun: Decimal | None
    observacao: str = ""


@dataclass
class ItemListaZero:
    principio_ativo: str
    ncm: str
    ean: str
    finalidade: str
    versao: str


def normalizar(txt: str | None) -> str:
    """Maiúsculas sem acento, para comparar descrições."""
    txt = unicodedata.normalize("NFKD", txt or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", txt.upper()).strip()


def eh_medicamento(ncm: str | None) -> bool:
    ncm = "".join(c for c in (ncm or "") if c.isdigit())
    return ncm.startswith(("3003", "3004"))


@dataclass
class Referencia:
    cst: dict[str, str] = field(default_factory=dict)
    cclasstrib: dict[str, ClassTrib] = field(default_factory=dict)
    aliquotas: dict[int, Aliquota] = field(default_factory=dict)
    regras_ncm: list[RegraNCM] = field(default_factory=list)
    lista_zero: list[ItemListaZero] = field(default_factory=list)
    monofasico: list[tuple[str, str]] = field(default_factory=list)

    def na_lista_zero(self, ncm: str | None, ean: str | None, descricao: str | None) -> ItemListaZero | None:
        """Procura o medicamento na lista de alíquota zero (art. 146 da LC 214/2025).

        Primeiro pelo código de barras (EAN); depois pelo princípio ativo na descrição.
        """
        if not eh_medicamento(ncm):
            return None
        ean = (ean or "").strip()
        if ean and ean.upper() != "SEM GTIN":
            for z in self.lista_zero:
                if z.ean and z.ean == ean:
                    return z
        desc = " " + normalizar(descricao) + " "
        for z in self.lista_zero:
            if z.principio_ativo and f" {z.principio_ativo} " in desc:
                return z
        return None

    def grupo_monofasico(self, ncm: str | None) -> str | None:
        ncm = "".join(c for c in (ncm or "") if c.isdigit())
        melhor = None
        for prefixo, grupo in self.monofasico:
            if ncm.startswith(prefixo) and (melhor is None or len(prefixo) > len(melhor[0])):
                melhor = (prefixo, grupo)
        return melhor[1] if melhor else None

    def regra_para_ncm(self, ncm: str | None) -> RegraNCM | None:
        """Regra com o prefixo mais longo que combina com o NCM."""
        if not ncm:
            return None
        ncm = "".join(ch for ch in ncm if ch.isdigit())
        melhor = None
        for r in self.regras_ncm:
            if ncm.startswith(r.ncm_prefixo) and (
                melhor is None or len(r.ncm_prefixo) > len(melhor.ncm_prefixo)
            ):
                melhor = r
        return melhor

    def aliquota_do_ano(self, ano: int | None) -> Aliquota | None:
        if ano is None:
            return None
        return self.aliquotas.get(ano)


def _d(v: str | None) -> Decimal | None:
    v = (v or "").strip()
    return Decimal(v) if v else None


def _sim(v: str | None) -> bool:
    return (v or "").strip().upper() in {"S", "SIM", "1", "TRUE", "Y"}


def ler_csv(nome: str, data_dir: Path = DATA_DIR) -> list[dict]:
    with open(data_dir / nome, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def montar_referencia(cst_rows, cclass_rows, aliq_rows, ncm_rows, zero_rows=(), mono_rows=()) -> Referencia:
    ref = Referencia()
    for r in zero_rows:
        ref.lista_zero.append(ItemListaZero(
            principio_ativo=normalizar(r.get("principio_ativo")),
            ncm="".join(c for c in str(r.get("ncm") or "") if c.isdigit()),
            ean=str(r.get("ean") or "").strip(),
            finalidade=r.get("finalidade") or "",
            versao=r.get("versao") or "",
        ))
    for r in mono_rows:
        ref.monofasico.append(("".join(c for c in str(r["ncm_prefixo"]) if c.isdigit()), r.get("grupo") or ""))
    for r in cst_rows:
        ref.cst[str(r["cst"]).zfill(3)] = r["descricao"]
    for r in cclass_rows:
        cod = str(r["cclasstrib"]).zfill(6)
        ref.cclasstrib[cod] = ClassTrib(
            codigo=cod,
            cst=str(r["cst"]).zfill(3),
            descricao=r["descricao"],
            reducao_pct=_d(str(r["reducao_pct"])) or Decimal("0"),
            validado=_sim(str(r["validado"])),
        )
    for r in aliq_rows:
        ano = int(r["ano"])
        ref.aliquotas[ano] = Aliquota(
            ano=ano,
            cbs=_d(None if r["cbs"] is None else str(r["cbs"])),
            ibs_uf=_d(None if r["ibs_uf"] is None else str(r["ibs_uf"])),
            ibs_mun=_d(None if r["ibs_mun"] is None else str(r["ibs_mun"])),
            observacao=r.get("observacao") or "",
        )
    for r in ncm_rows:
        ref.regras_ncm.append(
            RegraNCM(
                ncm_prefixo="".join(ch for ch in str(r["ncm_prefixo"]) if ch.isdigit()),
                grupo=r["grupo"],
                cst=str(r["cst"]).zfill(3),
                cclasstrib=str(r["cclasstrib"]).zfill(6),
                reducao_pct=_d(str(r["reducao_pct"])) or Decimal("0"),
                imposto_seletivo=_sim(str(r["imposto_seletivo"])),
                fundamento=r.get("fundamento") or "",
                validado=_sim(str(r["validado"])),
            )
        )
    return ref


def referencia_dos_csv(data_dir: Path = DATA_DIR) -> Referencia:
    return montar_referencia(
        ler_csv("cst.csv", data_dir),
        ler_csv("cclasstrib.csv", data_dir),
        ler_csv("aliquotas.csv", data_dir),
        ler_csv("ncm_regras.csv", data_dir),
        ler_csv("lista_zero.csv", data_dir),
        ler_csv("monofasico.csv", data_dir),
    )
