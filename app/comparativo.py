"""Comparativo anônimo entre empresas da plataforma, produto a produto (código de barras).

Para cada produto que a empresa vende, mostra:
- o preço de venda dela contra a mediana das outras empresas;
- o custo de compra dela contra a mediana e o menor quartil (quanto dá para economizar);
- como a maioria classifica o produto no IBS/CBS (cClassTrib): se a empresa está diferente
  da maioria, é um forte sinal de erro de classificação.

Privacidade: só aparecem números de produtos vendidos ou comprados por pelo menos
MIN_EMPRESAS outras empresas, nunca o nome, o CNPJ, o escritório ou o fornecedor de
ninguém. O escritório pode sair do comparativo em Equipe e API; quem sai também deixa
de ver o comparativo.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from statistics import median

MIN_EMPRESAS = 3
DIAS = 180


def participa(escritorio) -> bool:
    bruto = dict(escritorio).get("config") if escritorio is not None else None
    try:
        return json.loads(bruto or "{}").get("comparativo", 1) not in (0, "0", False)
    except (ValueError, AttributeError):
        return True


def definir_participacao(db, escritorio_id: int, valor: bool):
    r = db.execute("SELECT config FROM escritorios WHERE id=?", (escritorio_id,)).fetchone()
    try:
        cfg = json.loads(r["config"] or "{}")
    except ValueError:
        cfg = {}
    cfg["comparativo"] = 1 if valor else 0
    db.execute("UPDATE escritorios SET config=? WHERE id=?", (json.dumps(cfg), escritorio_id))


def _quartil(vals: list[float], q: float) -> float:
    v = sorted(vals)
    if not v:
        return 0.0
    pos = (len(v) - 1) * q
    i = int(pos)
    return v[i] + (v[min(i + 1, len(v) - 1)] - v[i]) * (pos - i)


def comparar(db, empresa, dias: int = DIAS) -> dict:
    e = dict(empresa)
    janela = f"-{int(dias)} days"
    minhas = db.execute("""
        SELECT i.ean, n.tipo, MAX(i.descricao) descricao, SUM(i.q_com) qtd, SUM(i.q_com*i.v_un) valor
        FROM itens i JOIN notas n ON n.id=i.nota_id
        WHERE n.empresa_id=? AND i.v_un IS NOT NULL AND i.q_com > 0 AND i.ean GLOB '[0-9]*' AND length(i.ean) >= 8
          AND date(substr(n.emissao,1,10)) >= date('now', ?)
        GROUP BY i.ean, n.tipo""", (e["id"], janela)).fetchall()
    if not minhas:
        return {"linhas": [], "comparaveis": 0, "produtos": 0, "escopo": "Brasil", "min": MIN_EMPRESAS,
                "acima": 0, "economia": 0.0, "divergentes": 0}
    meu = defaultdict(dict)
    for r in minhas:
        meu[r["ean"]][r["tipo"]] = {"preco": r["valor"] / r["qtd"], "qtd": r["qtd"]}
        meu[r["ean"]]["descricao"] = r["descricao"]
    for r in db.execute("""
        SELECT i.ean, i.cclasstrib, COUNT(*) n FROM itens i JOIN notas n ON n.id=i.nota_id
        WHERE n.empresa_id=? AND n.tipo='saida' AND i.ean GLOB '[0-9]*' AND i.cclasstrib IS NOT NULL
          AND date(substr(n.emissao,1,10)) >= date('now', ?)
        GROUP BY i.ean, i.cclasstrib ORDER BY n DESC""", (e["id"], janela)):
        meu[r["ean"]].setdefault("cclasstrib", r["cclasstrib"])

    fora = {r["id"] for r in db.execute("SELECT id, config FROM escritorios") if not participa(r)}
    eans = list(meu)
    outros = defaultdict(lambda: {"saida": {}, "entrada": {}, "cls": {}, "uf": {}})
    for i in range(0, len(eans), 400):
        lote = eans[i:i + 400]
        marcas = ",".join("?" * len(lote))
        for r in db.execute(f"""
            SELECT i.ean, n.tipo, n.empresa_id, em.escritorio_id, em.uf, SUM(i.q_com) qtd, SUM(i.q_com*i.v_un) valor
            FROM itens i JOIN notas n ON n.id=i.nota_id JOIN empresas em ON em.id=n.empresa_id
            WHERE i.ean IN ({marcas}) AND n.empresa_id<>? AND i.v_un IS NOT NULL AND i.q_com > 0
              AND date(substr(n.emissao,1,10)) >= date('now', ?)
            GROUP BY i.ean, n.tipo, n.empresa_id""", (*lote, e["id"], janela)):
            if r["escritorio_id"] in fora:
                continue
            o = outros[r["ean"]]
            o[r["tipo"]][r["empresa_id"]] = r["valor"] / r["qtd"]
            o["uf"][r["empresa_id"]] = r["uf"]
        for r in db.execute(f"""
            SELECT i.ean, n.empresa_id, em.escritorio_id, i.cclasstrib, COUNT(*) n
            FROM itens i JOIN notas n ON n.id=i.nota_id JOIN empresas em ON em.id=n.empresa_id
            WHERE i.ean IN ({marcas}) AND n.empresa_id<>? AND n.tipo='saida' AND i.cclasstrib IS NOT NULL
              AND date(substr(n.emissao,1,10)) >= date('now', ?)
            GROUP BY i.ean, n.empresa_id, i.cclasstrib""", (*lote, e["id"], janela)):
            if r["escritorio_id"] in fora:
                continue
            atual = outros[r["ean"]]["cls"].get(r["empresa_id"])
            if atual is None or r["n"] > atual[1]:
                outros[r["ean"]]["cls"][r["empresa_id"]] = (r["cclasstrib"], r["n"])

    # Mesma UF quando há empresas suficientes em todos os produtos; senão, Brasil.
    uf = (e.get("uf") or "").upper()
    def _filtra(d: dict, o: dict) -> dict:
        return {k: v for k, v in d.items() if o["uf"].get(k, "") == uf}
    no_br = sum(1 for o in outros.values() if len(o["saida"]) >= MIN_EMPRESAS)
    na_uf = sum(1 for o in outros.values() if len(_filtra(o["saida"], o)) >= MIN_EMPRESAS) if uf else 0
    usar_uf = na_uf > 0 and na_uf >= 0.7 * no_br

    linhas, economia, acima, divergentes = [], 0.0, 0, 0
    for ean, m in meu.items():
        o = outros.get(ean)
        if not o:
            continue
        vend = _filtra(o["saida"], o) if usar_uf else o["saida"]
        comp = _filtra(o["entrada"], o) if usar_uf else o["entrada"]
        lin = {"ean": ean, "descricao": m["descricao"], "venda": None, "compra": None, "classificacao": None}
        if "saida" in m and len(vend) >= MIN_EMPRESAS:
            med = median(vend.values())
            meu_p = m["saida"]["preco"]
            lin["venda"] = {"meu": round(meu_p, 2), "mediana": round(med, 2), "empresas": len(vend),
                            "dif_pct": round((meu_p / med - 1) * 100, 1) if med else 0}
            acima += lin["venda"]["dif_pct"] > 5
        if "entrada" in m and len(comp) >= MIN_EMPRESAS:
            med = median(comp.values())
            q1 = _quartil(list(comp.values()), 0.25)
            meu_c = m["entrada"]["preco"]
            eco = max(0.0, (meu_c - med) * m["entrada"]["qtd"])
            economia += eco
            lin["compra"] = {"meu": round(meu_c, 2), "mediana": round(med, 2), "melhor": round(q1, 2),
                             "empresas": len(comp), "dif_pct": round((meu_c / med - 1) * 100, 1) if med else 0,
                             "economia": round(eco, 2)}
        if len(o["cls"]) >= MIN_EMPRESAS:
            cont = Counter(c for c, _ in o["cls"].values())
            maioria, n = cont.most_common(1)[0]
            pct = n / len(o["cls"]) * 100
            minha = m.get("cclasstrib")
            diverge = bool(minha) and minha != maioria and pct >= 60
            divergentes += diverge
            lin["classificacao"] = {"minha": minha, "maioria": maioria, "pct": round(pct), "empresas": len(o["cls"]),
                                    "diverge": diverge}
        if lin["venda"] or lin["compra"] or lin["classificacao"]:
            linhas.append(lin)
    linhas.sort(key=lambda x: (not (x["classificacao"] or {}).get("diverge"), -((x["compra"] or {}).get("economia") or 0),
                               -abs((x["venda"] or {}).get("dif_pct") or 0)))
    return {"linhas": linhas, "comparaveis": len(linhas), "produtos": len(meu), "escopo": uf if usar_uf else "Brasil",
            "min": MIN_EMPRESAS, "acima": acima, "economia": round(economia, 2), "divergentes": divergentes}
