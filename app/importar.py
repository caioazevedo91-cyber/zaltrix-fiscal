"""Importação da carteira de empresas por planilha (Excel ou CSV).

Aceita a planilha do jeito que o escritório já tem (exportada do sistema contábil):
reconhece as colunas pelo nome, entende "Simples Nacional", "Lucro Presumido" etc.,
e escolhe o setor pelo CNAE ou pelo texto da atividade.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata

from .servicos import so_digitos

UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI",
       "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"}

# nome da coluna (sem acento, minúsculo) -> campo
COLUNAS = {
    "cnpj": ("cnpj", "cnpj/cpf", "cpf/cnpj", "cpf_cnpj", "cnpj_cpf", "documento", "inscricao", "cpf"),
    "razao_social": ("razao social", "razao_social", "razao", "nome", "empresa", "nome empresarial", "cliente",
                     "nome da empresa", "nome fantasia", "fantasia"),
    "regime": ("regime", "regime tributario", "regime_tributario", "tributacao", "enquadramento", "forma de tributacao"),
    "uf": ("uf", "estado"),
    "cnae": ("cnae", "cnae principal", "cnae_principal", "atividade principal (cnae)", "codigo cnae"),
    "atividade": ("atividade", "atividade principal", "ramo", "segmento", "setor", "nicho", "descricao cnae"),
}


def _norm(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"\s+", " ", t)


def ler_planilha(nome: str, dados: bytes) -> list[list[str]]:
    """Linhas da planilha como texto. Primeira linha = cabeçalho."""
    if nome.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(dados), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        linhas = []
        for row in ws.iter_rows(values_only=True):
            vals = []
            for v in row:
                if v is None:
                    vals.append("")
                elif isinstance(v, float) and v.is_integer():
                    vals.append(str(int(v)))
                else:
                    vals.append(str(v).strip())
            if any(vals):
                linhas.append(vals)
        return linhas
    if nome.lower().endswith(".xls"):
        raise ValueError("Salve a planilha como .xlsx (Excel moderno) ou .csv e envie de novo.")
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = dados.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    amostra = texto[:4000]
    sep = max([";", ",", "\t", "|"], key=amostra.count)
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(texto), delimiter=sep) if any(c.strip() for c in r)]


def _achar_cabecalho(linhas: list[list[str]]) -> tuple[int, dict]:
    """Procura nas 10 primeiras linhas a que parece cabeçalho (tem coluna de CNPJ e de nome)."""
    for i, linha in enumerate(linhas[:10]):
        mapa = {}
        for j, c in enumerate(linha):
            n = _norm(c)
            for campo, nomes in COLUNAS.items():
                if campo not in mapa and (n in nomes or (campo == "cnpj" and "cnpj" in n)):
                    mapa[campo] = j
                    break
        if "cnpj" in mapa and "razao_social" in mapa:
            return i, mapa
    raise ValueError("Não achei as colunas de CNPJ e de razão social. A primeira linha da planilha precisa ter "
                     "os títulos, por exemplo: CNPJ, Razão social, Regime, UF, CNAE.")


def regime_de(texto: str) -> str | None:
    n = _norm(texto)
    if not n:
        return None
    if "simples" in n or n in ("sn", "mei", "me") or "microempreendedor" in n:
        return "simples"
    if "presumido" in n or n in ("lp", "presumida"):
        return "presumido"
    if "real" in n or n == "lr":
        return "real"
    if "arbitrado" in n:
        return "presumido"
    return None


# CNAE (só dígitos) -> setor. Os mais específicos primeiro.
CNAE_SETOR = [
    ("4771", "farmacia"), ("4772", "farmacia"), ("4773", "saude"),
    ("4711", "mercado"), ("4712", "mercado"), ("4721", "mercado"), ("4722", "mercado"), ("4724", "mercado"),
    ("4729", "mercado"), ("4723", "bebidas"), ("4731", "posto"), ("4732", "posto"), ("4681", "posto"),
    ("4791", "ecommerce"), ("4713", "varejo"),
    ("5611", "restaurante"), ("5612", "restaurante"), ("5620", "restaurante"),
    ("9313", "academia"), ("9602", "beleza"), ("8650", "saude"), ("8630", "saude"), ("8640", "saude"),
    ("4520", "oficina"), ("4530", "oficina"), ("4541", "oficina"), ("4543", "oficina"),
    ("1111", "bebidas"), ("1112", "bebidas"), ("1113", "bebidas"), ("1121", "bebidas"), ("1122", "bebidas"),
    ("45", "oficina"), ("46", "distribuidora"), ("47", "varejo"),
    ("01", "agro"), ("02", "agro"), ("03", "agro"),
    ("41", "construcao"), ("42", "construcao"), ("43", "construcao"),
    ("49", "transporte"), ("50", "transporte"), ("51", "transporte"), ("52", "transporte"), ("53", "transporte"),
    ("55", "hotel"), ("79", "hotel"), ("932", "hotel"),
    ("62", "tech"), ("63", "tech"), ("68", "imobiliaria"), ("85", "educacao"),
    ("69", "liberais"), ("70", "liberais"), ("71", "liberais"), ("72", "liberais"), ("73", "liberais"),
    ("74", "liberais"), ("75", "saude"), ("86", "saude"), ("87", "saude"), ("88", "saude"),
]

PALAVRAS_SETOR = [
    ("farmac", "farmacia"), ("drogaria", "farmacia"), ("supermerc", "mercado"), ("mercad", "mercado"),
    ("mercearia", "mercado"), ("padaria", "mercado"), ("posto", "posto"), ("combust", "posto"),
    ("restaurante", "restaurante"), ("lanchonete", "restaurante"), ("bar ", "restaurante"), ("pizzaria", "restaurante"),
    ("hotel", "hotel"), ("pousada", "hotel"), ("turismo", "hotel"), ("industria", "industria"),
    ("fabrica", "industria"), ("distribuidora", "distribuidora"), ("atacad", "distribuidora"),
    ("clinica", "saude"), ("odonto", "saude"), ("medic", "saude"), ("laborat", "saude"), ("hospital", "saude"),
    ("escola", "educacao"), ("ensino", "educacao"), ("construc", "construcao"), ("construtora", "construcao"),
    ("imobili", "imobiliaria"), ("transport", "transporte"), ("logistic", "transporte"), ("agro", "agro"),
    ("fazenda", "agro"), ("rural", "agro"), ("e-commerce", "ecommerce"), ("ecommerce", "ecommerce"),
    ("loja virtual", "ecommerce"), ("academia", "academia"), ("salao", "beleza"), ("estetica", "beleza"),
    ("barbearia", "beleza"), ("oficina", "oficina"), ("autopeca", "oficina"), ("mecanica", "oficina"),
    ("software", "tech"), ("tecnologia", "tech"), ("informatica", "tech"), ("adega", "bebidas"),
    ("bebida", "bebidas"), ("tabacaria", "bebidas"), ("advoca", "liberais"), ("contab", "liberais"),
    ("engenharia", "liberais"), ("arquitet", "liberais"), ("consultoria", "servicos"), ("servico", "servicos"),
    ("comercio", "varejo"), ("loja", "varejo"),
]


def setor_de(cnae: str, atividade: str, ids_validos: set[str]) -> str | None:
    n = _norm(atividade)
    if n:
        for nid in ids_validos:  # o próprio código ou nome do setor
            if n == nid:
                return nid
        for chave, nid in PALAVRAS_SETOR:
            if chave in f"{n} ":
                return nid
    d = so_digitos(cnae)
    if d:
        for pref, nid in CNAE_SETOR:
            if d.startswith(pref):
                return nid
        if d[:2].isdigit() and 10 <= int(d[:2]) <= 33:
            return "industria"
        return "servicos"
    return None


def cnpj_valido(d: str) -> bool:
    if len(d) == 11:
        if d == d[0] * 11:
            return False
        for n in (9, 10):
            s = sum(int(d[i]) * (n + 1 - i) for i in range(n))
            if (s * 10 % 11) % 10 != int(d[n]):
                return False
        return True
    if len(d) != 14 or d == d[0] * 14:
        return False
    pesos = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    for k in (12, 13):
        p = pesos if k == 12 else [6] + pesos
        s = sum(int(d[i]) * p[i] for i in range(k))
        r = s % 11
        if (0 if r < 2 else 11 - r) != int(d[k]):
            return False
    return True


def analisar(linhas: list[list[str]], ids_setor: set[str], cnpjs_existentes: set[str],
             regime_padrao: str = "simples", uf_padrao: str = "") -> dict:
    """Confere cada linha e diz o que vai ser cadastrado, o que já existe e o que tem erro."""
    ini, mapa = _achar_cabecalho(linhas)
    novas, repetidas, erros, vistos = [], [], [], set()

    def col(linha, campo):
        j = mapa.get(campo)
        return linha[j].strip() if j is not None and j < len(linha) else ""

    for num, linha in enumerate(linhas[ini + 1:], start=ini + 2):
        bruto = col(linha, "cnpj")
        nome = col(linha, "razao_social")
        if not bruto and not nome:
            continue
        cnpj = so_digitos(bruto)
        if len(cnpj) in (12, 13):  # Excel come os zeros da frente
            cnpj = cnpj.zfill(14)
        elif len(cnpj) in (9, 10):
            cnpj = cnpj.zfill(11)
        if not cnpj_valido(cnpj):
            erros.append({"linha": num, "texto": f"{bruto or '(vazio)'} — CNPJ/CPF inválido", "nome": nome})
            continue
        if not nome:
            erros.append({"linha": num, "texto": f"{bruto} — falta a razão social", "nome": ""})
            continue
        if cnpj in vistos:
            erros.append({"linha": num, "texto": f"{bruto} — aparece mais de uma vez na planilha", "nome": nome})
            continue
        vistos.add(cnpj)
        if cnpj in cnpjs_existentes:
            repetidas.append({"linha": num, "cnpj": cnpj, "nome": nome})
            continue
        reg_txt = col(linha, "regime")
        regime = regime_de(reg_txt) or regime_padrao
        uf = col(linha, "uf").upper()[:2]
        uf = uf if uf in UFS else (uf_padrao if uf_padrao in UFS else "")
        setor = setor_de(col(linha, "cnae"), col(linha, "atividade"), ids_setor) or "varejo"
        novas.append({"linha": num, "cnpj": cnpj, "razao_social": nome[:200], "regime": regime, "uf": uf,
                      "nicho": setor, "regime_adivinhado": regime_de(reg_txt) is None})
    return {"novas": novas, "repetidas": repetidas, "erros": erros, "colunas": sorted(mapa)}


def modelo_xlsx() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Empresas"
    ws.append(["CNPJ", "Razão social", "Regime", "UF", "CNAE"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="12355B")
    ws.append(["12.345.678/0001-95", "FARMÁCIA EXEMPLO LTDA", "Simples Nacional", "MG", "4771-7/01"])
    ws.append(["98.765.432/0001-98", "MERCADO EXEMPLO LTDA", "Lucro Presumido", "MG", "4711-3/02"])
    for col, w in zip("ABCDE", (22, 40, 20, 6, 14)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
