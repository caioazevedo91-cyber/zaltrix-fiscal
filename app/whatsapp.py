"""Consultor fiscal no WhatsApp.

O dono da farmácia (ou de qualquer empresa cliente) manda a pergunta no WhatsApp
("quanto pago de imposto na dipirona?", "tem nota com erro?", "algum remédio acima do
preço máximo?") e o copiloto responde com os dados da própria empresa.

Como funciona:
- O número oficial da plataforma usa a API oficial do WhatsApp (Meta Cloud API).
  A Meta chama /whatsapp/webhook a cada mensagem recebida.
- O celular de quem pergunta é procurado no cadastro das empresas (campo Celular, na tela
  Reforma e diagnóstico). A resposta só usa dados daquela empresa.
- Sem as chaves da Meta configuradas, tudo funciona em modo de teste: a tela WhatsApp
  simula a conversa e mostra a resposta exatamente como o cliente receberia.

Variáveis de ambiente (configuradas uma vez pela equipe da plataforma):
  WHATSAPP_TOKEN, WHATSAPP_PHONE_ID, WHATSAPP_VERIFY_TOKEN e WHATSAPP_APP_SECRET.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import urllib.request

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

from .auth import equipe_obrigatoria
from .db import conectar, get_db

bp = Blueprint("whatsapp", __name__)

GRAPH = "https://graph.facebook.com/v21.0"
JANELA_CONVERSA_HORAS = 12
MAX_RESPOSTA = 3800  # limite de texto do WhatsApp é 4096


def chave_telefone(numero: str | None) -> str | None:
    """DDD + 8 últimos dígitos: casa 5535999998888, 35999998888 e 3599998888 (sem o nono dígito)."""
    d = re.sub(r"\D", "", numero or "")
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    if len(d) not in (10, 11):
        return None
    return d[:2] + d[-8:]


def configurado() -> bool:
    return bool(os.environ.get("WHATSAPP_TOKEN") and os.environ.get("WHATSAPP_PHONE_ID"))


def achar_empresa(db, telefone: str):
    k = chave_telefone(telefone)
    if not k:
        return None
    for e in db.execute("SELECT e.*, s.nome escritorio_nome FROM empresas e JOIN escritorios s ON s.id=e.escritorio_id "
                        "WHERE e.telefone IS NOT NULL AND e.telefone<>'' ORDER BY e.id"):
        for parte in re.split(r"[,;/]+", e["telefone"]):
            if chave_telefone(parte) == k:
                return e
    return None


def para_whatsapp(texto: str, site: str = "") -> str:
    """Markdown do copiloto -> formatação do WhatsApp (negrito com *, links por extenso)."""
    site = site.rstrip("/")
    t = re.sub(r"\[([^\]]+)\]\((/[^)]*)\)", lambda m: f"{m.group(1)}: {site}{m.group(2)}" if site else m.group(1), texto)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1: \2", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"*\1*", t)
    t = re.sub(r"(?m)^#+\s*", "", t)
    t = re.sub(r"(?<![\w*])_(.+?)_(?!\w)", r"_\1_", t)
    if len(t) > MAX_RESPOSTA:
        t = t[:MAX_RESPOSTA].rsplit("\n", 1)[0] + "\n…"
    return t.strip()


def enviar(telefone: str, texto: str) -> tuple[bool, str]:
    if not configurado():
        return False, "modo de teste (chaves da Meta não configuradas)"
    corpo = {"messaging_product": "whatsapp", "to": re.sub(r"\D", "", telefone), "type": "text",
             "text": {"preview_url": False, "body": texto}}
    req = urllib.request.Request(f"{GRAPH}/{os.environ['WHATSAPP_PHONE_ID']}/messages",
                                 data=json.dumps(corpo).encode(),
                                 headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}",
                                          "content-type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15).close()
        return True, "enviada"
    except Exception as e:
        return False, f"erro ao enviar ({type(e).__name__})"


def _registrar(db, telefone, direcao, texto, status, escritorio_id=None, empresa_id=None, conversa_id=None, wamid=None):
    db.execute("""INSERT INTO whatsapp_mensagens (escritorio_id, empresa_id, telefone, direcao, texto, status, conversa_id, wamid)
                  VALUES (?,?,?,?,?,?,?,?)""",
               (escritorio_id, empresa_id, re.sub(r"\D", "", telefone), direcao, texto[:4000], status, conversa_id, wamid))


def atender(db, telefone: str, texto: str, site: str = "", simulacao: bool = False, wamid: str | None = None,
            empresa_forcada=None) -> dict:
    """Recebe uma mensagem e devolve a resposta (e envia pelo WhatsApp, fora da simulação)."""
    from .assistente import conversar
    if wamid and db.execute("SELECT 1 FROM whatsapp_mensagens WHERE wamid=?", (wamid,)).fetchone():
        return {"duplicada": True}
    emp = empresa_forcada or achar_empresa(db, telefone)
    if emp is None:
        resposta = ("Olá! Este é o consultor fiscal da Zaltrix. Não encontrei este número no cadastro. "
                    "Peça ao seu contador para cadastrar o seu celular na sua empresa e mande a pergunta de novo.")
        _registrar(db, telefone, "entrada", texto, "sem_cadastro", wamid=wamid)
        status = "simulada" if simulacao else enviar(telefone, resposta)[1]
        _registrar(db, telefone, "saida", resposta, status)
        db.commit()
        return {"resposta": resposta, "empresa": None}
    ultima = db.execute(f"""SELECT conversa_id FROM whatsapp_mensagens WHERE telefone=? AND empresa_id=? AND conversa_id IS NOT NULL
                            AND criado_em >= datetime('now','-{JANELA_CONVERSA_HORAS} hours') ORDER BY id DESC LIMIT 1""",
                        (re.sub(r"\D", "", telefone), emp["id"])).fetchone()
    _registrar(db, telefone, "entrada", texto, "simulada" if simulacao else "recebida", emp["escritorio_id"], emp["id"],
               wamid=wamid)
    db.commit()
    nome_esc = emp["escritorio_nome"] if "escritorio_nome" in emp.keys() else ""
    r = conversar(db, emp["escritorio_id"], None, texto, ultima["conversa_id"] if ultima else None,
                  nome_esc, f"{emp['razao_social']} (WhatsApp)", empresa_restrita=emp["id"])
    resposta = para_whatsapp(r.get("texto") or r.get("erro") or "Não entendi. Pode escrever de outro jeito?", site)
    status = "simulada" if simulacao else enviar(telefone, resposta)[1]
    _registrar(db, telefone, "saida", resposta, status, emp["escritorio_id"], emp["id"], r.get("conversa_id"))
    db.commit()
    return {"resposta": resposta, "empresa": emp["razao_social"], "modo": r.get("modo"), "conversa_id": r.get("conversa_id")}


def _site() -> str:
    return os.environ.get("SITE_URL") or request.host_url


# ------------------------------------------------------------------ webhook da Meta
@bp.get("/whatsapp/webhook")
def verificar():
    token = os.environ.get("WHATSAPP_VERIFY_TOKEN")
    if token and request.args.get("hub.mode") == "subscribe" and \
            hmac.compare_digest(request.args.get("hub.verify_token", ""), token):
        return request.args.get("hub.challenge", ""), 200
    return "token inválido", 403


@bp.post("/whatsapp/webhook")
def receber():
    segredo = os.environ.get("WHATSAPP_APP_SECRET")
    bruto = request.get_data()
    if segredo:
        esperado = "sha256=" + hmac.new(segredo.encode(), bruto, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(request.headers.get("X-Hub-Signature-256", ""), esperado):
            return "assinatura inválida", 403
    elif not current_app.config.get("TESTING") and not os.environ.get("WHATSAPP_VERIFY_TOKEN"):
        return "WhatsApp não configurado", 403
    try:
        dados = json.loads(bruto or b"{}")
    except ValueError:
        return "ok", 200
    msgs = []
    for entrada in dados.get("entry", []):
        for mud in entrada.get("changes", []):
            for m in (mud.get("value") or {}).get("messages", []) or []:
                if m.get("type") == "text" and m.get("from"):
                    msgs.append((m["from"], (m.get("text") or {}).get("body", ""), m.get("id")))
                elif m.get("from"):
                    msgs.append((m["from"], "", m.get("id")))
    if not msgs:
        return "ok", 200
    app = current_app._get_current_object()
    caminho, site = app.config["DATABASE"], _site()

    def processar():
        with app.app_context():
            con = conectar(caminho)
            try:
                for de, texto, wid in msgs:
                    texto = texto.strip() or "Olá"
                    atender(con, de, texto, site, wamid=wid)
            except Exception:
                app.logger.exception("Falha ao responder no WhatsApp")
            finally:
                con.close()
    if app.config.get("WHATSAPP_SINCRONO") or app.config.get("TESTING"):
        processar()
    else:  # a Meta espera resposta rápida; a IA responde em segundo plano
        threading.Thread(target=processar, daemon=True).start()
    return "ok", 200


# ------------------------------------------------------------------ tela do escritório
@bp.route("/whatsapp", methods=["GET", "POST"])
@equipe_obrigatoria
def painel():
    db = get_db()
    esc = g.escritorio["id"]
    empresas = db.execute("SELECT id, razao_social, telefone FROM empresas WHERE escritorio_id=? ORDER BY razao_social",
                          (esc,)).fetchall()
    resultado = None
    if request.method == "POST":
        try:
            eid = int(request.form.get("empresa_id") or 0)
        except ValueError:
            eid = 0
        emp = db.execute("SELECT e.*, s.nome escritorio_nome FROM empresas e JOIN escritorios s ON s.id=e.escritorio_id "
                         "WHERE e.id=? AND e.escritorio_id=?", (eid, esc)).fetchone()
        texto = (request.form.get("texto") or "").strip()[:1000]
        if emp is None or not texto:
            flash("Escolha a empresa e escreva a pergunta.", "erro")
            return redirect(url_for("whatsapp.painel"))
        tel = emp["telefone"] or "00000000000"
        resultado = atender(db, tel, texto, _site(), simulacao=True, empresa_forcada=emp)
        resultado["pergunta"] = texto
        resultado["empresa_id"] = emp["id"]
    log = db.execute("""SELECT w.*, e.razao_social FROM whatsapp_mensagens w LEFT JOIN empresas e ON e.id=w.empresa_id
                        WHERE w.escritorio_id=? ORDER BY w.id DESC LIMIT 40""", (esc,)).fetchall()
    com_celular = sum(1 for e in empresas if e["telefone"])
    return render_template("whatsapp.html", empresas=empresas, resultado=resultado, log=log,
                           configurado=configurado(), com_celular=com_celular,
                           exemplos=["Quanto pago de imposto na dipirona?", "Tem nota com erro este mês?",
                                     "Algum remédio vendido acima do preço máximo?",
                                     "Estou comprando mais caro que as outras farmácias?",
                                     "Quais clientes estão para recomprar?"])
