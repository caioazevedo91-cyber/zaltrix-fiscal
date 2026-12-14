"""Funções comuns do Zaltrix Farma: planilhas, números, datas e períodos."""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date, datetime, timedelta


class PlanilhaInvalida(ValueError):
    pass


def norm(t) -> str:
    t = "".join(c for c in unicodedata.normalize("NFKD", str(t or "")) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t.upper().replace("_", " ")).strip()


def digitos(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = f"{v:.0f}"
    return "".join(c for c in str(v or "") if c.isdigit())


def num(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).replace("R$", "").replace("%", "").strip()
    if not t or t in ("-", "*"):
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def data_iso(v) -> str | None:
    """Aceita datetime, 2027-03-31, 31/03/2027, 03/2027 (fim do mês) e número de série do Excel."""
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)) and 20000 < v < 80000:
        return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat()
    t = str(v).strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", t)
    if m:
        a = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        try:
            return date(a, int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return None
    m = re.match(r"^(\d{1,2})/(\d{4})$", t)
    if m:
        mes, ano = int(m.group(1)), int(m.group(2))
        if 1 <= mes <= 12:
            prox = date(ano + (mes == 12), 1 if mes == 12 else mes + 1, 1)
            return (prox - timedelta(days=1)).isoformat()
    return None


def ler_linhas(nome: str, dados: bytes) -> list[list]:
    nome = (nome or "").lower()
    if nome.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(dados), read_only=True, data_only=True)
        except Exception as e:
            raise PlanilhaInvalida("Não consegui abrir a planilha do Excel.") from e
        return [["" if v is None else v for v in row] for i, row in enumerate(wb.worksheets[0].iter_rows(values_only=True))
                if i < 200000]
    if nome.endswith(".xls"):
        try:
            import xlrd
            wb = xlrd.open_workbook(file_contents=dados)
        except Exception as e:
            raise PlanilhaInvalida("Não consegui abrir a planilha .xls.") from e
        sh = wb.sheet_by_index(0)
        return [sh.row_values(i) for i in range(sh.nrows)]
    if nome.endswith((".csv", ".txt")):
        texto = None
        for enc in ("utf-8-sig", "latin-1"):
            try:
                texto = dados.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        sep = ";" if texto.count(";") > texto.count(",") else ","
        return list(csv.reader(io.StringIO(texto), delimiter=sep))
    raise PlanilhaInvalida("Envie a planilha em .xlsx, .xls ou .csv.")


def mapear_cabecalho(linhas: list[list], colunas: dict, obrigatoria: str, max_busca: int = 80):
    """Acha a linha de cabeçalho e devolve (índice, {campo: coluna})."""
    for i, row in enumerate(linhas[:max_busca]):
        nomes = [norm(c).replace(".", "") for c in row]
        m = {}
        for campo, opcoes in colunas.items():
            for j, n in enumerate(nomes):
                if n in opcoes and j not in m.values():
                    m[campo] = j
                    break
        if obrigatoria in m:
            return i, m
    return None, {}


def periodo_vendas(con, empresa_ids: list[int], dias: int = 30) -> tuple[str, str]:
    """Últimos `dias` até a nota de venda mais recente (funciona mesmo se a loja parou de enviar há um tempo)."""
    if not empresa_ids:
        hoje = date.today()
        return (hoje - timedelta(days=dias)).isoformat(), hoje.isoformat()
    r = con.execute(f"""SELECT MAX(substr(emissao,1,10)) FROM notas WHERE tipo='saida'
                        AND empresa_id IN ({','.join('?' * len(empresa_ids))})""", empresa_ids).fetchone()[0]
    fim = r or date.today().isoformat()
    try:
        fim_d = min(date.fromisoformat(fim), date.today())
    except ValueError:
        fim_d = date.today()
    return (fim_d - timedelta(days=dias - 1)).isoformat(), fim_d.isoformat()


def wa_link(telefone: str, texto: str) -> str:
    from urllib.parse import quote
    t = digitos(telefone)
    if len(t) in (10, 11):
        t = "55" + t
    return f"https://wa.me/{t}?text={quote(texto)}"
