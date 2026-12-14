"""Campanhas para farmácias: recompra, clientes sumidos, datas sazonais e envio ao CRM.

Regras que o sistema segue:
- Só recebe mensagem quem autorizou (clientes.aceita_whatsapp = 1) e tem telefone (LGPD).
- Campanhas sazonais não anunciam medicamentos (a propaganda de remédio ao consumidor tem regras da Anvisa):
  ficam com perfumaria, dermocosméticos, higiene e conveniência.
- Toda mensagem termina com a opção de sair (SAIR).
"""
from __future__ import annotations

import json
import urllib.request
from collections import defaultdict
from datetime import date, timedelta

from .. import perfumaria as pf
from ..fiscal.referencia import eh_medicamento
from . import clientes as cl
from .util import wa_link

SAIR = " Para não receber mais mensagens, responda SAIR."


def _domingo(ano, mes, n):
    d = date(ano, mes, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _black_friday(ano):
    d = date(ano, 11, 1)
    d += timedelta(days=(3 - d.weekday()) % 7)   # 1ª quinta
    return d + timedelta(weeks=3, days=1)


def calendario(ano: int) -> list[dict]:
    """Datas do varejo de farmácia com o que costuma vender e quando começar a campanha."""
    datas = [
        ("mulher", "Dia da Mulher", date(ano, 3, 8), 10, ["PERFUME", "MAQUIAGEM", "HIDRATANTE", "ESMALTE", "DERMO"],
         "Dia da Mulher chegando! Separamos perfumes, maquiagem e cuidados com a pele com condições especiais"),
        ("pascoa_bebe", "Semana do Bebê (abril)", date(ano, 4, 15), 10, ["FRALDA", "LENCO UMEDECIDO", "POMADA", "SHAMPOO INFANTIL"],
         "Semana do bebê na farmácia: fraldas, lenços e cuidados para os pequenos com preço especial"),
        ("maes", "Dia das Mães", _domingo(ano, 5, 2), 15, ["PERFUME", "KIT", "HIDRATANTE", "MAQUIAGEM", "DERMO"],
         "Presente para o Dia das Mães sem sair do bairro: perfumes, kits e dermocosméticos, com embrulho para presente"),
        ("namorados", "Dia dos Namorados", date(ano, 6, 12), 10, ["PERFUME", "KIT", "BARBA", "MAQUIAGEM"],
         "Dia dos Namorados: perfumes e kits para presentear, com embrulho na hora"),
        ("inverno", "Inverno (pele e lábios)", date(ano, 6, 21), 10, ["HIDRATANTE", "PROTETOR LABIAL", "MANTEIGA", "LENCO"],
         "O frio chegou: hidratantes e protetor labial para a pele não ressecar"),
        ("pais", "Dia dos Pais", _domingo(ano, 8, 2), 15, ["PERFUME", "BARBA", "DESODORANTE", "KIT"],
         "Dia dos Pais: perfumes, kits de barba e presentes prontos para levar"),
        ("cliente", "Dia do Cliente", date(ano, 9, 15), 7, [],
         "Hoje é o Dia do Cliente e queremos agradecer: passe na loja, tem condição especial em perfumaria e higiene"),
        ("criancas", "Dia das Crianças", date(ano, 10, 12), 10, ["INFANTIL", "PROTETOR", "SHAMPOO INFANTIL"],
         "Dia das Crianças: cuidados para os pequenos com preço especial"),
        ("black", "Black Friday", _black_friday(ano), 7, ["PERFUME", "DERMO", "MAQUIAGEM", "PROTETOR SOLAR"],
         "Black Friday na farmácia: perfumes, dermocosméticos e protetor solar com os melhores preços do ano"),
        ("verao", "Verão (protetor solar)", date(ano, 12, 1), 10, ["PROTETOR SOLAR", "BRONZEADOR", "REPELENTE", "POS SOL"],
         "O verão chegou: protetor solar, repelente e pós-sol para curtir sem se preocupar"),
        ("natal", "Natal", date(ano, 12, 25), 20, ["PERFUME", "KIT", "HIDRATANTE", "MAQUIAGEM"],
         "Presentes de Natal: perfumes e kits a partir de preços acessíveis, com embrulho na hora"),
    ]
    return [{"chave": c, "nome": n, "data": d, "inicio": d - timedelta(days=ant), "palavras": p, "texto": t}
            for c, n, d, ant, p, t in datas]


def proximas(hoje: date | None = None, quantas: int = 4) -> list[dict]:
    hoje = hoje or date.today()
    todas = calendario(hoje.year) + calendario(hoje.year + 1)
    futuras = [c for c in todas if c["data"] >= hoje]
    for c in futuras:
        c["faltam"] = (c["data"] - hoje).days
        c["hora"] = c["inicio"] <= hoje
    return futuras[:quantas]


def por_chave(chave: str, hoje: date | None = None) -> dict | None:
    for c in proximas(hoje, 30):
        if c["chave"] == chave:
            return c
    return None


# ---------------------------------------------------------------- públicos
def _consentidos(con, escritorio_id):
    return {c["cpf"]: c for c in con.execute(
        """SELECT * FROM clientes WHERE escritorio_id=? AND aceita_whatsapp=1 AND telefone IS NOT NULL AND telefone != ''""",
        (escritorio_id,))}


def _compras_por_cpf(con, escritorio_id, empresa_id=None, dias=365):
    ini = (date.today() - timedelta(days=dias)).isoformat()
    filtro = " AND n.empresa_id=?" if empresa_id else ""
    params = [escritorio_id, ini] + ([empresa_id] if empresa_id else [])
    out = defaultdict(lambda: {"ultima": "", "lojas": set(), "perf": [], "valor": 0.0, "empresa_id": None})
    for r in con.execute(f"""SELECT n.dest_doc cpf, n.empresa_id, e.razao_social loja, substr(n.emissao,1,10) d,
                             i.descricao, i.ncm, i.v_prod FROM itens i JOIN notas n ON n.id=i.nota_id
                             JOIN empresas e ON e.id=n.empresa_id
                             WHERE n.escritorio_id=? AND n.tipo='saida' AND length(n.dest_doc)=11
                             AND substr(n.emissao,1,10) >= ? {filtro}""", params):
        c = out[r["cpf"]]
        if r["d"] >= c["ultima"]:
            c["ultima"], c["empresa_id"], c["loja"] = r["d"], r["empresa_id"], r["loja"]
        c["lojas"].add(r["loja"])
        c["valor"] += r["v_prod"] or 0
        if not eh_medicamento(r["ncm"]) and pf.eh_perfumaria(r["ncm"] or "", r["descricao"] or ""):
            c["perf"].append(pf.normalizar(r["descricao"] or ""))
    return out


def publico(con, escritorio_id: int, tipo: str, empresa_id: int | None = None, sazonal: str | None = None,
            hoje: date | None = None, dias_sumido: int = 60) -> dict:
    """Lista de contatos de uma campanha. Devolve também quantos ficaram de fora por falta de autorização."""
    hoje = hoje or date.today()
    ok = _consentidos(con, escritorio_id)
    contatos, sem_autorizacao = [], 0
    if tipo in ("recompra", "sumidos_remedio"):
        alvo = ("lembrar_hoje", "atrasado") if tipo == "recompra" else ("sumido",)
        vistos = set()
        for r in cl.recompras(con, escritorio_id, hoje):
            if r["status"] not in alvo or (empresa_id and r["empresa_id"] != empresa_id) or r["enviado"]:
                continue
            if r["cpf"] not in ok:
                sem_autorizacao += 1
                continue
            if (r["cpf"], r["chave"]) in vistos:
                continue
            vistos.add((r["cpf"], r["chave"]))
            c = ok[r["cpf"]]
            contatos.append({"cpf": r["cpf"], "nome": c["nome"] or r["nome"], "telefone": c["telefone"], "loja": r["loja"],
                             "produto": r["descricao"], "detalhe": f"acaba em {r['fim']}", "_r": r})
    else:
        compras = _compras_por_cpf(con, escritorio_id, empresa_id)
        limite = (hoje - timedelta(days=dias_sumido)).isoformat()
        cal = por_chave(sazonal, hoje) if sazonal else None
        for cpf, c in compras.items():
            if tipo == "sumidos" and c["ultima"] >= limite:
                continue
            if tipo == "sazonal" and cal and cal["palavras"]:
                if not any(any(p in d for p in cal["palavras"]) for d in c["perf"]) and not c["perf"]:
                    continue
            if tipo == "perfumaria" and not c["perf"]:
                continue
            if cpf not in ok:
                sem_autorizacao += 1
                continue
            k = ok[cpf]
            contatos.append({"cpf": cpf, "nome": k["nome"] or "", "telefone": k["telefone"], "loja": c.get("loja", ""),
                             "produto": "", "detalhe": f"última compra {c['ultima']}", "valor": c["valor"]})
        contatos.sort(key=lambda x: -x.get("valor", 0))
    return {"contatos": contatos, "sem_autorizacao": sem_autorizacao}


def mensagem_padrao(tipo: str, farmacia: str, sazonal: dict | None = None, imposto_menor: bool = False) -> str:
    if tipo == "sazonal" and sazonal:
        corpo = f"Olá, {{nome}}! Aqui é da {farmacia}. {sazonal['texto']}."
    elif tipo == "sumidos":
        corpo = f"Olá, {{nome}}! Aqui é da {farmacia}. Faz um tempinho que você não aparece e sentimos sua falta."
        if imposto_menor:
            corpo += (" Com as novas regras de imposto, vários itens de higiene e medicamentos ficaram mais em conta"
                      " aqui na loja.")
        corpo += " Passe para conferir ou peça pelo WhatsApp que a gente separa."
    elif tipo == "perfumaria":
        corpo = f"Olá, {{nome}}! Aqui é da {farmacia}. Chegaram novidades em perfumaria e dermocosméticos. Quer ver as opções?"
    elif tipo == "sumidos_remedio":
        corpo = f"Olá, {{nome}}! Aqui é da {farmacia}. Pelo nosso controle, o seu {{produto}} já deve ter acabado há algum tempo. Quer que a gente separe?"
    else:
        corpo = f"Olá, {{nome}}! Aqui é da {farmacia}. O seu {{produto}} deve estar acabando. Quer que a gente separe para você? Responda SIM."
    return corpo + SAIR


def personalizar(texto: str, c: dict) -> str:
    primeiro = ((c.get("nome") or "").split(" ")[0] or "").title() or "tudo bem"
    produto = " ".join((c.get("produto") or "").split()).title() or "produto"
    return texto.replace("{nome}", primeiro).replace("{produto}", produto).replace("{loja}", c.get("loja") or "")


def links(contatos: list[dict], texto: str) -> list[dict]:
    return [{**c, "mensagem": personalizar(texto, c), "link": wa_link(c["telefone"], personalizar(texto, c))}
            for c in contatos]


# ---------------------------------------------------------------- CRM
class ErroCRM(Exception):
    pass


def enviar_crm(url: str, chave: str, nome: str, texto: str, contatos: list[dict], ocasiao: str = "",
               timeout: int = 20) -> dict:
    """Cria a campanha no Zaltrix CRM (ação 'campanha' da API externa) ou em outro sistema compatível."""
    if not url.startswith("https://"):
        raise ErroCRM("O endereço do CRM precisa começar com https://")
    corpo = {"acao": "campanha", "nome": nome[:120], "ocasiao": ocasiao, "mensagem": texto,
             "contatos": [{"telefone": c["telefone"], "nome": c.get("nome") or "", "cpf": c.get("cpf"),
                           "mensagem": personalizar(texto, c), "opt_in": True} for c in contatos]}
    req = urllib.request.Request(url, data=json.dumps(corpo).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-api-key": chave,
                                          "User-Agent": "ZaltrixFiscal"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read(200_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise ErroCRM(f"O CRM respondeu {e.code}: {e.read(500).decode('utf-8', 'replace')}") from None
    except Exception as e:
        raise ErroCRM(f"Não foi possível falar com o CRM ({type(e).__name__}).") from None
    try:
        return json.loads(txt)
    except ValueError:
        return {"resposta": txt[:300]}
