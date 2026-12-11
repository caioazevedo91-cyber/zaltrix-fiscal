"""Rotas do assistente: chat nas telas, avaliação, chamados e API para WhatsApp/CRM."""
from __future__ import annotations

import json

from flask import Blueprint, abort, g, jsonify, render_template, request

from ..auth import login_obrigatorio
from ..db import get_db
from .ferramentas import Contexto, executar
from .motor import responder

bp = Blueprint("assistente", __name__)

LIMITE_POR_HORA = 120  # mensagens por escritório por hora (controle de custo)
MAX_TEXTO = 2000


def _excedeu_limite(db, escritorio_id) -> bool:
    n = db.execute("""SELECT COUNT(*) FROM mensagens m JOIN conversas c ON c.id=m.conversa_id
                      WHERE c.escritorio_id=? AND m.papel='usuario' AND m.criado_em >= datetime('now','-1 hour')""",
                   (escritorio_id,)).fetchone()[0]
    return n >= LIMITE_POR_HORA


def conversar(db, escritorio_id: int, usuario_id: int | None, texto: str, conversa_id: int | None,
              nome_escritorio: str, nome_usuario: str, empresa_restrita: int | None = None) -> dict:
    texto = (texto or "").strip()[:MAX_TEXTO]
    if not texto:
        return {"erro": "Escreva sua pergunta."}
    conv = None
    if conversa_id:
        conv = db.execute("SELECT * FROM conversas WHERE id=? AND escritorio_id=? AND usuario_id IS ?",
                          (conversa_id, escritorio_id, usuario_id)).fetchone()
    if conv is None:
        cid = db.execute("INSERT INTO conversas (escritorio_id, usuario_id, titulo) VALUES (?,?,?)",
                         (escritorio_id, usuario_id, texto[:80])).lastrowid
    else:
        cid = conv["id"]
    if _excedeu_limite(db, escritorio_id):
        return {"conversa_id": cid, "texto": "Muitas perguntas na última hora. Aguarde alguns minutos ou abra um chamado.",
                "modo": "limite"}
    historico = [dict(r) for r in db.execute("SELECT papel, conteudo FROM mensagens WHERE conversa_id=? ORDER BY id",
                                            (cid,)).fetchall()]
    db.execute("INSERT INTO mensagens (conversa_id, papel, conteudo) VALUES (?,?,?)", (cid, "usuario", texto))
    db.commit()
    ctx = Contexto(db, escritorio_id, usuario_id, cid, empresa_restrita)
    r = responder(ctx, historico, texto, nome_escritorio, nome_usuario)
    mid = db.execute("INSERT INTO mensagens (conversa_id, papel, conteudo, ferramentas, modo) VALUES (?,?,?,?,?)",
                     (cid, "assistente", r["texto"], json.dumps(ctx.usadas), r["modo"])).lastrowid
    db.commit()
    return {"conversa_id": cid, "mensagem_id": mid, "texto": r["texto"], "modo": r["modo"],
            "ferramentas": ctx.usadas}


@bp.get("/assistente")
@login_obrigatorio
def pagina():
    return render_template("assistente.html")


@bp.post("/assistente/mensagem")
@login_obrigatorio
def mensagem():
    dados = request.get_json(silent=True) or {}
    r = conversar(get_db(), g.escritorio["id"], g.usuario["id"], dados.get("texto", ""), dados.get("conversa_id"),
                  g.escritorio["nome"], g.usuario["nome"], g.empresa_restrita)
    return jsonify(r), (400 if "erro" in r else 200)


@bp.post("/assistente/avaliar")
@login_obrigatorio
def avaliar():
    dados = request.get_json(silent=True) or {}
    db = get_db()
    db.execute("""UPDATE mensagens SET util=? WHERE id=? AND papel='assistente' AND conversa_id IN
                  (SELECT id FROM conversas WHERE escritorio_id=?)""",
               (1 if dados.get("util") else 0, dados.get("mensagem_id"), g.escritorio["id"]))
    db.commit()
    return jsonify(ok=True)


@bp.post("/assistente/suporte")
@login_obrigatorio
def suporte():
    dados = request.get_json(silent=True) or {}
    db = get_db()
    cid = dados.get("conversa_id")
    conv = db.execute("SELECT * FROM conversas WHERE id=? AND escritorio_id=? AND usuario_id=?",
                      (cid, g.escritorio["id"], g.usuario["id"])).fetchone() if cid else None
    resumo = ""
    if conv:
        msgs = db.execute("SELECT papel, conteudo FROM mensagens WHERE conversa_id=? ORDER BY id DESC LIMIT 8",
                          (conv["id"],)).fetchall()
        resumo = "\n\n".join(f"{'Cliente' if m['papel'] == 'usuario' else 'Assistente'}: {m['conteudo'][:600]}"
                             for m in reversed(msgs))
    ctx = Contexto(db, g.escritorio["id"], g.usuario["id"], conv["id"] if conv else None, g.empresa_restrita)
    r = executar(ctx, "abrir_chamado", {"assunto": (dados.get("assunto") or (conv["titulo"] if conv else "Atendimento"))[:150],
                                        "descricao": (dados.get("descricao") or "") + ("\n\nConversa:\n" + resumo if resumo else "")})
    return jsonify(r)


@bp.get("/chamados")
@login_obrigatorio
def chamados():
    lista = get_db().execute("SELECT * FROM chamados WHERE escritorio_id=? AND (? IS NULL OR usuario_id=?) "
                             "ORDER BY id DESC LIMIT 100",
                             (g.escritorio["id"], g.empresa_restrita, g.usuario["id"])).fetchall()
    return render_template("chamados.html", lista=lista)


@bp.get("/assistente/conversa/<int:cid>")
@login_obrigatorio
def conversa(cid):
    db = get_db()
    c = db.execute("SELECT * FROM conversas WHERE id=? AND escritorio_id=? AND usuario_id=?",
                   (cid, g.escritorio["id"], g.usuario["id"])).fetchone()
    if c is None:
        abort(404)
    msgs = db.execute("SELECT id, papel, conteudo, util FROM mensagens WHERE conversa_id=? ORDER BY id", (cid,)).fetchall()
    return jsonify(conversa_id=cid, mensagens=[dict(m) for m in msgs])
