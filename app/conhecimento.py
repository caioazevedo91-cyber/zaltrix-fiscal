"""Base de conhecimento: artigos de ajuda, legislação e regras do sistema.

O assistente de IA responde a partir destes artigos e dos dados do
escritório. A equipe mantém os artigos pela Administração; cada artigo
tem fonte e a marcação "validado" pelo especialista.
"""
from __future__ import annotations

import re
from pathlib import Path

from .fiscal.auditor import REGRAS

PASTA = Path(__file__).resolve().parent / "data" / "conhecimento"

EXPLICACAO_REGRAS = {
    "R01": "Desde 2026 as notas do regime regular precisam trazer o grupo IBSCBS em cada item. Sem ele, a nota poderá ser rejeitada quando a validação da Sefaz for ligada. Para o Simples Nacional o preenchimento ainda é opcional. Correção: configurar o emissor (ERP) para gerar o grupo.",
    "R02": "O CST do IBS/CBS informado não existe na tabela oficial. Correção: usar um CST válido (ex.: 000 tributação integral, 200 alíquota reduzida).",
    "R03": "O cClassTrib está vazio ou não está na tabela cadastrada. Correção: informar o código de 6 dígitos da tabela de classificação tributária.",
    "R04": "Os 3 primeiros dígitos do cClassTrib precisam ser iguais ao CST. Correção: ajustar o CST ou o cClassTrib no cadastro do produto.",
    "R05": "A alíquota da CBS da nota é diferente da vigente no ano da emissão (0,9% em 2026). Correção: atualizar a alíquota no emissor.",
    "R06": "A alíquota do IBS estadual é diferente da vigente (0,1% em 2026). Correção: atualizar a alíquota no emissor.",
    "R07": "A alíquota do IBS municipal é diferente da vigente (0% em 2026). Correção: atualizar a alíquota no emissor.",
    "R08": "O valor da CBS não é igual a base x alíquota, aplicada a redução do cClassTrib. Correção: recalcular a CBS no emissor; geralmente é erro de arredondamento ou de redução não aplicada.",
    "R09": "O valor do IBS não é igual a base x alíquotas estadual e municipal, aplicada a redução. Correção: recalcular o IBS no emissor.",
    "R10": "A base de cálculo do IBS/CBS está vazia ou maior que o valor do item com frete, seguro e outras despesas. Correção: conferir descontos e despesas do item.",
    "R11": "O grupo de totais IBSCBSTot está faltando, ou os totais não são a soma dos itens. Correção: o emissor deve somar os itens no total da nota.",
    "R12": "O NCM do produto não tem 8 dígitos. Correção: corrigir o NCM no cadastro do produto.",
    "R13": "O produto foi aprovado com uma classificação, mas a nota saiu com outra. Correção: atualizar o cadastro do produto no emissor com a classificação aprovada (use o Excel de produtos).",
    "R14": "A classificação da nota é diferente da sugerida para o NCM. O produto ainda não foi aprovado: revise na tela Produtos.",
    "R15": "Bebidas alcoólicas, bebidas açucaradas e fumo terão Imposto Seletivo a partir de 2027. Até 2026 o aviso é informativo; a partir de 2027 a nota precisa trazer o grupo do IS.",
    "R16": "O medicamento está na lista de alíquota zero, mas a nota cobrou IBS/CBS. A farmácia está destacando imposto que não é devido. Correção: classificar o produto como alíquota zero.",
    "R17": "Medicamento registrado na Anvisa tem redução de 60% no IBS/CBS. A nota saiu sem a redução (imposto a mais) ou com alíquota zero sem o produto estar na lista (imposto a menos). Correção: ajustar a classificação do produto.",
}


def _ler_md(caminho: Path) -> dict:
    texto = caminho.read_text(encoding="utf-8")
    cabecalho, _, corpo = texto.partition("\n\n")
    dados = {"slug": caminho.stem, "conteudo": corpo.strip(), "fonte": None, "fonte_url": None,
             "categoria": "ajuda", "validado": "N"}
    for linha in cabecalho.splitlines():
        if ":" in linha:
            k, v = linha.split(":", 1)
            dados[k.strip()] = v.strip()
    return dados


def artigos_padrao() -> list[dict]:
    artigos = [_ler_md(p) for p in sorted(PASTA.glob("*.md"))]
    for cod, titulo in REGRAS.items():
        artigos.append({"slug": f"regra-{cod.lower()}", "titulo": f"Regra {cod}: {titulo}", "categoria": "regra",
                        "conteudo": EXPLICACAO_REGRAS.get(cod, titulo), "fonte": "Regras do Zaltrix Fiscal",
                        "fonte_url": None, "validado": "N"})
    return artigos


def carregar_artigos_padrao(con):
    """Insere os artigos que ainda não existem (não sobrescreve edições da equipe)."""
    for a in artigos_padrao():
        con.execute("""INSERT OR IGNORE INTO artigos (slug, titulo, categoria, conteudo, fonte, fonte_url, validado)
                       VALUES (?,?,?,?,?,?,?)""",
                    (a["slug"], a["titulo"], a["categoria"], a["conteudo"], a["fonte"], a["fonte_url"], a["validado"]))


_PALAVRAS_VAZIAS = set("""a o as os de da do das dos e é em um uma para por com que qual quais como no na nos nas
se ao aos meu minha minhas meus isso esse essa este esta tem ter ser foi sobre mais me eu voce você pode posso
quero preciso qual quais quando onde porque por que fazer faço sistema quanto tempo""".split())


def buscar(con, pergunta: str, limite: int = 4) -> list[dict]:
    termos = [t for t in re.findall(r"[\wÀ-ú]+", pergunta.lower()) if len(t) > 2 and t not in _PALAVRAS_VAZIAS]
    if not termos:
        return []
    termos = termos[:12]
    consulta = " OR ".join(f'"{t[:5]}"*' if len(t) >= 4 else f'"{t}"' for t in termos)
    limite_busca = limite * 3
    try:
        rows = con.execute("""SELECT a.id, a.slug, a.titulo, a.categoria, a.conteudo, a.fonte, a.fonte_url, a.validado,
                                     a.atualizado_em, bm25(artigos_fts, 3.0, 1.0) score
                              FROM artigos_fts JOIN artigos a ON a.id = artigos_fts.rowid
                              WHERE artigos_fts MATCH ? ORDER BY score LIMIT ?""", (consulta, limite_busca)).fetchall()
    except Exception:
        like = f"%{termos[0]}%"
        rows = con.execute("""SELECT id, slug, titulo, categoria, conteudo, fonte, fonte_url, validado, atualizado_em
                              FROM artigos WHERE titulo LIKE ? OR conteudo LIKE ? LIMIT ?""", (like, like, limite)).fetchall()
    # Só devolve artigos que cobrem pelo menos um terço dos termos da pergunta (evita resposta fora do assunto).
    from .fiscal.referencia import normalizar
    radicais = [normalizar(t)[:4] if len(t) >= 4 else normalizar(t) for t in termos]
    minimo = len(radicais) if len(radicais) <= 2 else max(1, -(-len(radicais) // 3))
    bons = []
    for r in rows:
        texto = normalizar(r["titulo"] + " " + r["conteudo"])
        palavras = set(re.findall(r"[A-Z0-9]+", texto))
        achou = sum(1 for rad in radicais if any(w.startswith(rad) if len(rad) >= 4 else w == rad for w in palavras))
        if achou >= minimo:
            bons.append(dict(r, _cobertura=achou))
    quer_regra = bool(re.search(r"\bregra\b|\br\s?\d{2}\b", pergunta.lower()))
    bons.sort(key=lambda a: (a["categoria"] == "regra" and not quer_regra, -a["_cobertura"]))
    return bons[:limite]
