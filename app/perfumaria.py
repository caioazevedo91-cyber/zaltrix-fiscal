"""Zaltrix Perfumaria: resolve o cadastro e o fiscal da perfumaria (higiene pessoal, cosméticos e perfumes).

As bases de farmácia cobrem bem o medicamento; a perfumaria fica sem informação. Para cada produto:
- categoria pelo nome (com regras para os casos que mais confundem: sabonete barra x líquido,
  desodorante aerossol x bastão, fralda x absorvente);
- NCM e CEST esperados (Convênio ICMS 142/2018, segmento 20) e se o NCM cadastrado diverge;
- PIS/Cofins monofásico (tabela do sistema);
- IBS/CBS: alíquota cheia, redução de 60% do Anexo VIII (cClassTrib 200035) ou alíquota zero da
  saúde menstrual (cClassTrib 200013);
- descrição padronizada (sem abreviações, com marca e conteúdo);
- margem e preço sugerido;
- base compartilhada por código de barras: o que um contador aprova vale para todos os clientes.
Também confere as notas dos fornecedores contra essas regras.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "perfumaria.csv"

TRATAMENTO = {
    "cheia": ("000", "000001", "Alíquota cheia", 0),
    "reducao60": ("200", "200035", "Redução de 60% (Anexo VIII)", 60),
    "zero_menstrual": ("200", "200013", "Alíquota zero (saúde menstrual)", 100),
}
ANEXO_VIII = {"34011190", "34011900", "33061000", "96032100", "48181000", "38089419", "96190000"}

# capítulos/posições típicos da perfumaria (para separar da farmácia e dos alimentos)
PREFIXOS_PERFUMARIA = ("3301", "3303", "3304", "3305", "3306", "3307", "3401", "4818", "5601", "8212", "8214",
                       "9603", "9605", "9615", "9616", "9619", "2712", "2847", "300670")

MARCAS = sorted({
    "ADCOS", "ALWAYS", "AMEND", "ANTHELIOS", "AVENE", "AXE", "BARBASOL", "BEPANTOL", "BIC", "BIODERMA", "BIORE",
    "BOZZANO", "CAREFREE", "CERAVE", "CLEAR", "CLOSE UP", "COLGATE", "COLORAMA", "CREME DO DIA", "DAILUS",
    "DARROW", "DOVE", "ELSEVE", "EPISOL", "EUCERIN", "FRUCTIS", "GARNIER", "GILLETTE", "GRANADO", "HEAD SHOULDERS",
    "HUGGIES", "IMPALA", "INTIMUS", "ISDIN", "JOHNSONS", "JOHNSON", "KOLESTON", "LA ROCHE POSAY", "LISTERINE",
    "LOREAL", "LOREAL PARIS", "LUX", "MAMYPOKO", "MAYBELLINE", "MONANGE", "NATURA", "NEUTROGENA", "NEVE", "NIVEA",
    "OB", "OLD SPICE", "ORAL B", "PALMOLIVE", "PAMPERS", "PANTENE", "PERSONAL", "PHEBO", "PLENITUD", "PROTEX",
    "REXONA", "RISQUE", "RUBY ROSE", "SALON LINE", "SEDA", "SEMPRE LIVRE", "SENSODYNE", "SKALA", "SORRISO",
    "SPEED STICK", "SUNDOWN", "TENA", "TRESEMME", "TURMA DA MONICA", "VEET", "VICHY", "VULT", "YENZAH", "BIGFRAL",
    "TIXAN", "CETAPHIL", "PRINCIPIA", "SIMPLE ORGANIC", "MEDLEY", "CREAMY", "NUPILL", "DERMAGE", "BIOMARINE",
    "LA ROCHE", "HYDRA", "BOTICARIO", "EUDORA", "AVON", "JEQUITI", "FIORUCCI", "PAIXAO", "ROYAL BRIARD",
}, key=len, reverse=True)

ABREVIACOES = [
    (r"\bSH\b", "SHAMPOO"), (r"\bSHAMP\b", "SHAMPOO"), (r"\bCOND\b", "CONDICIONADOR"),
    (r"\bSAB\b", "SABONETE"), (r"\bSAB LIQ\b", "SABONETE LIQUIDO"), (r"\bLIQ\b", "LIQUIDO"),
    (r"\bDESOD\b", "DESODORANTE"), (r"\bDES\b", "DESODORANTE"), (r"\bDS\b", "DESODORANTE"),
    (r"\bANTITRANSP\b", "ANTITRANSPIRANTE"), (r"\bAERO\b", "AEROSOL"), (r"\bHID\b", "HIDRATANTE"),
    (r"\bPROT\b", "PROTETOR"), (r"\bCR\b", "CREME"), (r"\bDENT\b", "DENTAL"), (r"\bESC\b", "ESCOVA"),
    (r"\bAP\b", "APARELHO"), (r"\bBARB\b", "BARBEAR"), (r"\bABS\b", "ABSORVENTE"), (r"\bFRALD\b", "FRALDA"),
    (r"\bLOC\b", "LOCAO"), (r"\bCOL\b", "COLONIA"), (r"\bMASC\b", "MASCARA"), (r"\bCAP\b", "CAPILAR"),
    (r"\bINF\b", "INFANTIL"), (r"\bPAP HIG\b", "PAPEL HIGIENICO"), (r"\bHIG\b", "HIGIENICO"),
    (r"\bC/\s*", "COM "), (r"\bP/\s*", "PARA "), (r"\bS/\s*", "SEM "), (r"\bTRAD\b", "TRADICIONAL"),
    (r"\bFEM\b", "FEMININO"), (r"\bMASC\.", "MASCULINO"), (r"\bUNID\b", "UN"), (r"\bUNIDADES\b", "UN"),
]

UNIDADES = {"ML": "ML", "L": "L", "LT": "L", "LTS": "L", "G": "G", "GR": "G", "GRS": "G", "KG": "KG", "UN": "UN",
            "UNID": "UN", "UND": "UN", "M": "M", "MTS": "M", "MT": "M"}


def sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t or "") if not unicodedata.combining(c))


def normalizar(t: str) -> str:
    t = sem_acento(t).upper().replace("'", "").replace("’", "")
    t = re.sub(r"[^A-Z0-9/%,.\- ]", " ", t)
    t = t.replace("-", " ")
    t = re.sub(r"(?<!\d)[.,]|[.,](?!\d)", " ", t)   # pontos e vírgulas só ficam dentro de números (1.5L)
    return re.sub(r"\s+", " ", t).strip()


@dataclass
class Categoria:
    chave: str
    grupo: str
    nome: str
    padroes: list
    ncm: str
    cest: str
    ibscbs: str
    observacao: str


def carregar_categorias(caminho: Path = DATA) -> list[Categoria]:
    cats = []
    with open(caminho, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            padroes = []
            for kw in r["palavras"].split("|"):
                kw = kw.strip()
                if not kw:
                    continue
                corpo = kw if "\\b" in kw else re.escape(kw.strip())
                padroes.append((len(kw.replace("\\b", "").strip()),
                                re.compile(corpo if "\\b" in kw else rf"(?<![A-Z0-9]){corpo}(?![A-Z0-9])")))
            cats.append(Categoria(r["chave"], r["grupo"], r["nome"], padroes, r["ncm"], r["cest"], r["ibscbs"],
                                  r["observacao"]))
    return cats


CATEGORIAS = carregar_categorias()
POR_CHAVE = {c.chave: c for c in CATEGORIAS}
NCM_PARA_CATEGORIA: dict[str, Categoria] = {}
for _c in CATEGORIAS:
    NCM_PARA_CATEGORIA.setdefault(_c.ncm, _c)
NCM_PARA_CATEGORIA["96190000"] = POR_CHAVE["fralda"]          # sem nome, 9619 sem definição: trata como fralda e pede conferência
NCM_PARA_CATEGORIA["82122010"] = POR_CHAVE["aparelho_barbear"]
GRUPOS = sorted({c.grupo for c in CATEGORIAS})


def conteudo(desc_norm: str) -> str:
    m = None
    for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s?(ML|LTS|LT|L|GRS|GR|G|KG|UNID|UND|UN|MTS|MT|M)\b", desc_norm):
        pass
    if not m:
        return ""
    num = m.group(1).replace(",", ".")
    num = num.rstrip("0").rstrip(".") if "." in num else num
    return f"{num}{UNIDADES[m.group(2)]}"


def marca(desc_norm: str) -> str:
    for mrc in MARCAS:
        if re.search(rf"(?<![A-Z0-9]){re.escape(mrc)}(?![A-Z0-9])", desc_norm):
            return mrc
    return ""


def categorizar(desc_norm: str) -> Categoria | None:
    melhor, tam = None, 0
    for c in CATEGORIAS:
        for t, rx in c.padroes:
            if t > tam and rx.search(desc_norm):
                melhor, tam = c, t
    if melhor is None:
        return None
    k = melhor.chave
    tem = lambda *ps: any(re.search(rf"(?<![A-Z0-9]){p}(?![A-Z0-9])", desc_norm) for p in ps)
    if k == "sab_barra" and (tem("LIQUIDO", "LIQ", "ESPUMA", "INTIMO", "REFIL", "GEL") or re.search(r"\d\s?ML\b", desc_norm)):
        return POR_CHAVE["sab_liquido"]
    if k == "desodorante" and tem("AEROSOL", "AERO", "ROLL ON", "ROLLON", "SPRAY", "JATO SECO", "LIQUIDO"):
        return POR_CHAVE["desod_liquido"]
    if k in ("escova_cabelo",) and tem("DENTAL", "DENTE", "DENTES", "DENT"):
        return POR_CHAVE["escova_dental"]
    if k == "creme_beleza" and tem("PENTEAR", "CAPILAR", "CABELO", "CABELOS"):
        return POR_CHAVE["capilar_outros"]
    if k == "aparelho_barbear" and tem("LAMINA", "LAMINAS", "CARGA", "CARGAS") and not tem("APARELHO"):
        return Categoria("lamina", "Barbear", "Lâmina / carga de barbear", [], "82122010", "20.064.00", "cheia", "")
    return melhor


def descricao_padrao(desc: str, cat: Categoria | None = None) -> str:
    t = normalizar(desc)
    for rx, novo in ABREVIACOES:
        t = re.sub(rx, novo + " ", t)
    t = re.sub(r"(\d)\s+(ML|L|G|KG|UN|M)\b", r"\1\2", t)
    t = re.sub(r"\b(\d+)(GR|GRS)\b", r"\1G", t)
    t = re.sub(r"\b(\d+)(LT|LTS)\b", r"\1L", t)
    t = re.sub(r"\s+", " ", t).strip(" .,-")
    return t


@dataclass
class Problema:
    severidade: str   # critico, atencao, info
    texto: str


@dataclass
class Analise:
    descricao: str
    descricao_padrao: str
    marca: str
    conteudo: str
    categoria: Categoria | None
    ncm_atual: str
    ncm_sugerido: str
    cest_atual: str
    cest_sugerido: str
    monofasico: bool
    cst: str
    cclasstrib: str
    tratamento: str
    reducao: int
    fonte: str
    problemas: list[Problema] = field(default_factory=list)
    margem: float | None = None
    preco_sugerido: float | None = None

    @property
    def pior(self) -> str:
        for s in ("critico", "atencao", "info"):
            if any(p.severidade == s for p in self.problemas):
                return s
        return "ok"


def digitos(v) -> str:
    return "".join(c for c in str(v or "") if c.isdigit())


def ean_valido(e: str) -> bool:
    if len(e) not in (8, 12, 13, 14):
        return False
    soma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(e[:-1])))
    return (10 - soma % 10) % 10 == int(e[-1])


def eh_monofasico(ncm: str, ref) -> bool:
    if not ncm or ref is None:
        return False
    return bool(ref.grupo_monofasico(ncm))


def analisar(descricao: str, ncm: str = "", cest: str = "", ean: str = "", ref=None, regime: str | None = None,
             custo=None, preco=None, margem_alvo: float = 30.0, base: dict | None = None,
             cclass_atual: str = "") -> Analise:
    """Analisa um produto de perfumaria. `base` é o registro da base compartilhada para o EAN (se houver)."""
    ncm, cest_d, ean = digitos(ncm), digitos(cest), digitos(ean)
    norm = normalizar(descricao)
    padrao = descricao_padrao(descricao)
    cat = categorizar(normalizar(padrao)) or categorizar(norm)
    fonte = "nome do produto"
    if base:
        cat = POR_CHAVE.get(base.get("categoria")) or cat
        fonte = f"base Zaltrix (aprovado {base.get('aprovacoes', 1)}x)"
    if cat is None and ncm:
        cat = NCM_PARA_CATEGORIA.get(ncm)
        if cat:
            fonte = "NCM cadastrado"

    ncm_sug = (base or {}).get("ncm") or (cat.ncm if cat else "")
    cest_sug = (base or {}).get("cest") or (cat.cest if cat else "")
    # absorvente x fralda dentro do 9619
    tratamento_chave = cat.ibscbs if cat else "cheia"
    ncm_final = ncm_sug if (ncm_sug and ncm and ncm != ncm_sug) else (ncm or ncm_sug)   # como deve ficar
    if ncm_final and ncm_final not in ANEXO_VIII and tratamento_chave == "reducao60":
        tratamento_chave = "cheia"   # a redução só vale com o NCM do Anexo VIII
    cst, cclass, trat_nome, red = TRATAMENTO[tratamento_chave]
    a = Analise(descricao=descricao, descricao_padrao=(base or {}).get("descricao") or padrao,
                marca=(base or {}).get("marca") or marca(norm), conteudo=conteudo(normalizar(padrao)),
                categoria=cat, ncm_atual=ncm, ncm_sugerido=ncm_sug, cest_atual=cest_d, cest_sugerido=cest_sug,
                monofasico=eh_monofasico(ncm_final, ref), cst=cst, cclasstrib=cclass, tratamento=trat_nome,
                reducao=red, fonte=fonte)
    P = a.problemas

    if cat is None:
        P.append(Problema("atencao", "Não identifiquei o tipo de produto pelo nome. Confira e aprove a categoria."))
    if not ncm:
        P.append(Problema("critico", f"Sem NCM no cadastro.{' Sugerido: ' + fmt_ncm(ncm_sug) if ncm_sug else ''}"))
    elif len(ncm) != 8:
        P.append(Problema("critico", "NCM com quantidade de dígitos errada (precisa ter 8)."))
    elif ncm_sug and ncm != ncm_sug and not (cat and cat.chave in ("lenco_umed", "oleo_essencial")):
        mesmo_grupo = ncm[:4] == ncm_sug[:4]
        P.append(Problema("atencao" if mesmo_grupo else "critico",
                          f"NCM {fmt_ncm(ncm)} diferente do esperado para {cat.nome.lower() if cat else 'o produto'}: "
                          f"{fmt_ncm(ncm_sug)}."))
    if ncm and ncm in ANEXO_VIII and cat and cat.chave not in ("fralda", "absorvente") and tratamento_chave == "cheia":
        P.append(Problema("atencao", "O NCM está no Anexo VIII (redução de 60%), mas o nome indica outro produto: "
                                     "confira, porque a redução exige NCM e descrição compatíveis."))
    if ncm == "96190000" and (cat is None or cat.chave not in ("fralda", "absorvente")):
        P.append(Problema("atencao", "NCM 9619.00.00: informe se é absorvente (alíquota zero) ou fralda (redução de 60%)."))
    if cest_sug and not cest_d:
        P.append(Problema("atencao", f"Sem CEST. Para a substituição tributária do ICMS use {cest_sug} "
                                     "(nos estados que adotam ST na perfumaria)."))
    elif cest_d and cest_sug and cest_d != digitos(cest_sug):
        P.append(Problema("atencao", f"CEST {fmt_cest(cest_d)} diferente do esperado: {cest_sug}."))
    if cclass_atual and cclass_atual != cclass:
        sev = "critico" if cclass_atual in ("200035", "200013") and cclass not in ("200035", "200013") else "atencao"
        P.append(Problema(sev, f"A classificação usada nas notas ({cclass_atual}) não bate com a esperada ({cclass} – {trat_nome})."))
    if a.monofasico and regime == "simples":
        P.append(Problema("info", "Monofásico: no Simples, separe essa receita no PGDAS para não pagar PIS/Cofins de novo."))
    if ean:
        if not ean_valido(ean):
            P.append(Problema("atencao", "Código de barras (EAN) inválido."))
    else:
        P.append(Problema("info", "Sem código de barras (EAN) no cadastro."))
    if normalizar(descricao) != padrao or not a.conteudo:
        if not a.conteudo:
            P.append(Problema("info", "Descrição sem o conteúdo (ml, g ou unidades)."))
        elif normalizar(descricao) != padrao:
            P.append(Problema("info", "Descrição com abreviações: veja a sugestão padronizada."))
    if cat and cat.observacao:
        P.append(Problema("info", cat.observacao))

    try:
        c = float(str(custo).replace(",", ".")) if custo not in (None, "") else None
        v = float(str(preco).replace(",", ".")) if preco not in (None, "") else None
    except ValueError:
        c = v = None
    if c and c > 0:
        a.preco_sugerido = round(c / (1 - margem_alvo / 100), 2) if margem_alvo < 100 else None
        if v and v > 0:
            a.margem = round((v - c) / v * 100, 1)
            if v < c:
                P.append(Problema("critico", "Preço de venda menor que o custo."))
            elif a.margem < margem_alvo:
                P.append(Problema("atencao", f"Margem de {a.margem:.1f}% abaixo da meta de {margem_alvo:.0f}%."))
    return a


def fmt_ncm(n: str) -> str:
    n = digitos(n)
    return f"{n[:4]}.{n[4:6]}.{n[6:8]}" if len(n) == 8 else n


def fmt_cest(c: str) -> str:
    c = digitos(c)
    return f"{c[:2]}.{c[2:5]}.{c[5:7]}" if len(c) == 7 else c


def eh_perfumaria(ncm: str, descricao: str = "") -> bool:
    n = digitos(ncm)
    if n and n.startswith(PREFIXOS_PERFUMARIA):
        return True
    if n and n.startswith(("30", "29", "90")):   # medicamentos e correlatos ficam fora
        return False
    return categorizar(normalizar(descricao)) is not None if descricao else False


# ---------------------------------------------------------------- leitura de planilha
COLUNAS = {
    "ean": ("EAN", "CODIGO DE BARRAS", "COD BARRAS", "CODBARRAS", "GTIN", "COD BARRA", "CODIGO BARRAS"),
    "codigo": ("CODIGO", "COD", "CODIGO INTERNO", "SKU", "REFERENCIA", "COD INTERNO", "ID"),
    "descricao": ("DESCRICAO", "PRODUTO", "NOME", "DESCRICAO DO PRODUTO", "NOME DO PRODUTO", "DESC"),
    "ncm": ("NCM", "NCM SH", "CLASSIFICACAO FISCAL", "COD NCM"),
    "cest": ("CEST",),
    "custo": ("CUSTO", "PRECO CUSTO", "PRECO DE CUSTO", "VALOR CUSTO", "CUSTO UNITARIO", "CUSTO MEDIO"),
    "preco": ("PRECO", "PRECO VENDA", "PRECO DE VENDA", "VENDA", "VALOR VENDA", "PVENDA", "PRECO VAREJO"),
    "estoque": ("ESTOQUE", "QTD", "QUANTIDADE", "SALDO"),
}


class PlanilhaInvalida(ValueError):
    pass


def ler_planilha(nome: str, dados: bytes) -> list[dict]:
    nome = (nome or "").lower()
    linhas: list[list] = []
    if nome.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(dados), read_only=True, data_only=True)
        except Exception as e:
            raise PlanilhaInvalida("Não consegui abrir a planilha do Excel.") from e
        ws = wb.worksheets[0]
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i > 60000:
                break
            linhas.append(["" if v is None else v for v in row])
    elif nome.endswith((".csv", ".txt")):
        texto = None
        for enc in ("utf-8-sig", "latin-1"):
            try:
                texto = dados.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        sep = ";" if texto.count(";") > texto.count(",") else ","
        linhas = [r for r in csv.reader(io.StringIO(texto), delimiter=sep)]
    else:
        raise PlanilhaInvalida("Envie a planilha em .xlsx ou .csv.")
    if not linhas:
        raise PlanilhaInvalida("A planilha está vazia.")
    # acha a linha de cabeçalho (primeira com 'descrição' ou 'produto')
    cab_idx, mapa = None, {}
    for i, row in enumerate(linhas[:15]):
        nomes = [normalizar(str(c)).replace(".", "").replace("_", " ") for c in row]
        m = {}
        for campo, opcoes in COLUNAS.items():
            for j, n in enumerate(nomes):
                if n in opcoes and j not in m.values():
                    m[campo] = j
                    break
        if "descricao" in m:
            cab_idx, mapa = i, m
            break
    if cab_idx is None:
        raise PlanilhaInvalida("Não encontrei a coluna de descrição do produto. Use um cabeçalho como "
                               "'EAN; Descrição; NCM; CEST; Custo; Preço'.")
    itens = []
    for row in linhas[cab_idx + 1:]:
        def pega(c):
            j = mapa.get(c)
            return row[j] if j is not None and j < len(row) else ""
        desc = str(pega("descricao") or "").strip()
        if not desc:
            continue
        ean = pega("ean")
        if isinstance(ean, float):
            ean = f"{ean:.0f}"
        cod = str(pega("codigo") or "").strip()
        if cod.endswith(".0"):
            cod = cod[:-2]
        itens.append({"ean": digitos(ean), "codigo": cod or digitos(ean) or desc[:40], "descricao": desc[:200],
                      "ncm": digitos(pega("ncm"))[:8], "cest": digitos(pega("cest"))[:7],
                      "custo": _num(pega("custo")), "preco": _num(pega("preco")), "estoque": _num(pega("estoque"))})
    if not itens:
        raise PlanilhaInvalida("Nenhum produto encontrado abaixo do cabeçalho.")
    return itens


def _num(v):
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).replace("R$", "").strip()
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None
