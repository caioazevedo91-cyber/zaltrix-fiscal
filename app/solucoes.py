"""Telas das soluções extras: recuperação do monofásico, créditos nas compras e alertas."""
from __future__ import annotations

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for

from .alertas import enviar_webhook, resumo_mensal
from .auth import login_obrigatorio
from .db import get_db, referencia
from .farmacia import REPARTICAO_PIS_COFINS_PADRAO, creditos_compras, estimar_monofasico
from .web import _empresa, _numero

bp = Blueprint("sol", __name__)


@bp.get("/empresas/<int:eid>/monofasico")
@login_obrigatorio
def monofasico(eid):
    e = _empresa(eid)
    try:
        aliq = _numero(request.args.get("aliquota", "") or "6")
        rep = _numero(request.args.get("reparticao", "") or str(REPARTICAO_PIS_COFINS_PADRAO))
    except ValueError:
        aliq, rep = 6.0, REPARTICAO_PIS_COFINS_PADRAO
    aliq, rep = min(max(aliq, 0), 33), min(max(rep, 0), 100)
    r = estimar_monofasico(get_db(), referencia(), eid, aliq, rep)
    return render_template("monofasico.html", e=e, r=r)


@bp.get("/empresas/<int:eid>/compras")
@login_obrigatorio
def compras(eid):
    e = _empresa(eid)
    return render_template("compras.html", e=e, r=creditos_compras(get_db(), eid))


@bp.route("/alertas", methods=["GET", "POST"])
@login_obrigatorio
def alertas():
    db = get_db()
    esc = g.escritorio["id"]
    if request.method == "POST":
        acao = request.form.get("acao")
        if acao == "ler_todos":
            db.execute("UPDATE alertas SET lido=1 WHERE escritorio_id=?", (esc,))
        elif acao == "enviar_resumo":
            if not g.escritorio["webhook_url"]:
                flash("Cadastre a URL do webhook em Equipe e API para enviar o resumo ao WhatsApp/CRM.", "erro")
            else:
                enviar_webhook(g.escritorio["webhook_url"], {"tipo": "resumo", **resumo_mensal(db, esc)})
                flash("Resumo enviado para o webhook.", "ok")
        db.commit()
        return redirect(url_for("sol.alertas"))
    lista = db.execute("SELECT * FROM alertas WHERE escritorio_id=? ORDER BY id DESC LIMIT 200", (esc,)).fetchall()
    db.execute("UPDATE alertas SET lido=1 WHERE escritorio_id=? AND lido=0", (esc,))
    db.commit()
    return render_template("alertas.html", lista=lista, resumo=resumo_mensal(db, esc))


@bp.get("/alertas/contagem")
@login_obrigatorio
def alertas_contagem():
    n = get_db().execute("SELECT COUNT(*) FROM alertas WHERE escritorio_id=? AND lido=0",
                         (g.escritorio["id"],)).fetchone()[0]
    return jsonify(nao_lidos=n)
