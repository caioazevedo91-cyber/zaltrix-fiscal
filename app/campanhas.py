"""Campanhas que nascem das notas fiscais (fiscal + CRM no WhatsApp).

O sistema já lê as NFC-e da farmácia: quem comprou, o quê e quando. Com isso monta
três públicos prontos para o CRM disparar no WhatsApp:

- Recompra: clientes de remédio de uso contínuo cuja próxima compra está para vencer.
- Imposto menor: clientes que compram remédios com alíquota zero ou redução de 60%
  na reforma (a farmácia decide o preço e edita a mensagem).
- Clientes sumidos: quem comprava com frequência e parou.

A lista sai com CPF, nome e produto. O CRM cruza o CPF com o telefone e só envia a
quem aceitou receber mensagens (LGPD). Nada é enviado direto pelo sistema fiscal.
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean

TIPOS = {
    "recompra": {
        "titulo": "Lembrete de recompra",
        "descricao": "Clientes de remédio de uso contínuo cuja próxima compra vence nos próximos 7 dias (ou venceu há pouco).",
        "mensagem": "Olá, {nome}! Aqui é da {farmacia}. Pelo seu último pedido, o seu {produto} deve estar acabando. "
                    "Quer que a gente separe para você? Responda SIM que preparamos agora.",
    },
    "reforma": {
        "titulo": "Remédio com imposto menor",
        "descricao": "Clientes que compram medicamentos com alíquota zero ou redução de 60% de IBS/CBS na reforma.",
        "mensagem": "Olá, {nome}! Aqui é da {farmacia}. Com a reforma tributária, o {produto} passa a ter imposto "
                    "reduzido. Confira o nosso preço e garanta o seu. Responda esta mensagem para reservar.",
    },
    "inativos": {
        "titulo": "Clientes sumidos",
        "descricao": "Clientes que compravam com frequência e não voltam há mais de 60 dias.",
        "mensagem": "Olá, {nome}! Sentimos sua falta na {farmacia}. Precisa de algum medicamento? "
                    "Responda esta mensagem que a gente te ajuda.",
    },
}

CPF_GENERICO = {"00000000000", "11111111111", "99999999999"}


def _cpf_ok(doc: str | None) -> bool:
    d = re.sub(r"\D", "", doc or "")
    return len(d) == 11 and d not in CPF_GENERICO


def mascarar(cpf: str) -> str:
    d = re.sub(r"\D", "", cpf or "")
    return f"***.{d[3:6]}.{d[6:9]}-**" if len(d) == 11 else "—"


def _primeiro_nome(nome: str | None) -> str:
    n = (nome or "").strip()
    if not n or "CONSUMIDOR" in n.upper():
        return "cliente"
    return n.split()[0].title()


def _compras(db, empresa_id: int, desde: date):
    """Compras de medicamentos por cliente (CPF) e produto."""
    rows = db.execute("""
        SELECT n.dest_doc, n.dest_nome, substr(n.emissao,1,10) dia, i.codigo, i.ean, i.descricao, i.cclasstrib, i.ncm
        FROM itens i JOIN notas n ON n.id=i.nota_id
        WHERE n.empresa_id=? AND n.tipo='saida' AND (i.ncm LIKE '3003%' OR i.ncm LIKE '3004%')
          AND date(substr(n.emissao,1,10)) >= ?""", (empresa_id, desde.isoformat())).fetchall()
    por = defaultdict(lambda: {"dias": set(), "nome": "", "descricao": "", "cclasstrib": None})
    for r in rows:
        if not _cpf_ok(r["dest_doc"]) or not r["dia"]:
            continue
        k = (re.sub(r"\D", "", r["dest_doc"]), r["ean"] if (r["ean"] or "").isdigit() else r["codigo"])
        p = por[k]
        p["dias"].add(r["dia"])
        p["nome"] = r["dest_nome"] or p["nome"]
        p["descricao"] = r["descricao"]
        p["cclasstrib"] = r["cclasstrib"] or p["cclasstrib"]
    return por


def publicos(db, empresa_id: int, hoje: date | None = None) -> dict:
    hoje = hoje or date.today()
    por = _compras(db, empresa_id, hoje - timedelta(days=400))
    zero_ou_reduzido = {r["ean"] or r["codigo"]: r["lista_zero"] for r in db.execute(
        "SELECT codigo, ean, lista_zero FROM produtos WHERE empresa_id=?", (empresa_id,))}
    recompra, reforma = [], []
    ultima_cliente: dict = defaultdict(lambda: {"ultima": None, "compras": 0, "nome": "", "produto": ""})
    for (cpf, prod), p in por.items():
        dias = sorted(date.fromisoformat(d) for d in p["dias"])
        uc = ultima_cliente[cpf]
        uc["compras"] += len(dias)
        if uc["ultima"] is None or dias[-1] > uc["ultima"]:
            uc.update(ultima=dias[-1], nome=p["nome"], produto=p["descricao"])
        base = {"cpf": cpf, "cpf_mascarado": mascarar(cpf), "nome": p["nome"] or "", "primeiro_nome": _primeiro_nome(p["nome"]),
                "produto": p["descricao"], "ultima": dias[-1].isoformat()}
        if len(dias) >= 2:
            intervalo = mean((b - a).days for a, b in zip(dias, dias[1:]))
            intervalo = min(max(round(intervalo), 10), 120)
            prox = dias[-1] + timedelta(days=intervalo)
            if hoje - timedelta(days=30) <= prox <= hoje + timedelta(days=7):
                recompra.append({**base, "intervalo": intervalo, "proxima": prox.isoformat(), "compras": len(dias)})
        cls = p["cclasstrib"] or ""
        if dias[-1] >= hoje - timedelta(days=365) and (cls in ("200009", "200032") or zero_ou_reduzido.get(prod)):
            reforma.append({**base, "beneficio": "alíquota zero" if (cls == "200009" or zero_ou_reduzido.get(prod))
                            else "redução de 60%"})
    inativos = [{"cpf": cpf, "cpf_mascarado": mascarar(cpf), "nome": u["nome"], "primeiro_nome": _primeiro_nome(u["nome"]),
                 "produto": u["produto"], "ultima": u["ultima"].isoformat(), "compras": u["compras"]}
                for cpf, u in ultima_cliente.items()
                if u["compras"] >= 2 and hoje - timedelta(days=365) <= u["ultima"] <= hoje - timedelta(days=60)]
    recompra.sort(key=lambda x: x["proxima"])
    # um cliente aparece uma vez por campanha de imposto menor (o produto mais recente)
    vistos, reforma_unico = set(), []
    for r in sorted(reforma, key=lambda x: x["ultima"], reverse=True):
        if r["cpf"] not in vistos:
            vistos.add(r["cpf"])
            reforma_unico.append(r)
    inativos.sort(key=lambda x: x["ultima"])
    return {"recompra": recompra, "reforma": reforma_unico, "inativos": inativos,
            "clientes_com_cpf": len(ultima_cliente)}


def _bonito(t: str) -> str:
    """'LOSARTANA POTASSICA 50MG 30 COMP' -> 'Losartana Potassica 50mg 30 comp'."""
    t = (t or "").title()
    return re.sub(r"\b(\d*)(Mg|Ml|G|Un|Comp|Caps|Cx|Fr)\b", lambda m: m.group(1) + m.group(2).lower(), t)


def nome_fantasia(razao: str) -> str:
    t = re.sub(r"\b(LTDA|ME|EPP|EIRELI|S\.?A\.?|S/A)\.?$", "", (razao or "").strip(), flags=re.I).strip(" -.,")
    return t.title() or razao


def personalizar(modelo: str, cliente: dict, farmacia: str) -> str:
    produto = _bonito(cliente.get("produto") or "") or "seu medicamento"
    return (modelo.replace("{nome}", cliente.get("primeiro_nome") or "cliente")
            .replace("{produto}", produto).replace("{farmacia}", nome_fantasia(farmacia)))


def criar(db, escritorio_id: int, empresa, tipo: str, mensagem: str, clientes: list[dict], usuario_id=None) -> int:
    nome = dict(empresa)["razao_social"]
    publico = [{**c, "mensagem": personalizar(mensagem, c, nome)} for c in clientes]
    return db.execute("""INSERT INTO campanhas (escritorio_id, empresa_id, tipo, titulo, mensagem, publico, usuario_id)
                         VALUES (?,?,?,?,?,?,?)""",
                      (escritorio_id, empresa["id"], tipo, f"{TIPOS[tipo]['titulo']} · {date.today():%d/%m/%Y}",
                       mensagem, json.dumps(publico, ensure_ascii=False), usuario_id)).lastrowid


def payload(campanha, empresa) -> dict:
    c, e = dict(campanha), dict(empresa)
    return {"tipo": "campanha", "campanha_id": c["id"], "campanha_tipo": c["tipo"], "titulo": c["titulo"],
            "empresa": {"cnpj": e["cnpj"], "nome": e["razao_social"]},
            "mensagem_modelo": c["mensagem"],
            "aviso": "Envie só para clientes que aceitaram receber mensagens (LGPD) e respeite pedidos de descadastro.",
            "clientes": [{"cpf": x["cpf"], "nome": x.get("nome"), "produto": x.get("produto"), "mensagem": x["mensagem"]}
                         for x in json.loads(c["publico"])]}


def csv_campanha(campanha) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["cpf", "nome", "produto", "ultima_compra", "mensagem"])
    for x in json.loads(dict(campanha)["publico"]):
        w.writerow([x["cpf"], x.get("nome", ""), x.get("produto", ""), x.get("ultima", ""), x["mensagem"]])
    return buf.getvalue().encode("utf-8-sig")
