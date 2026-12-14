"""Telas da captura de notas (busca na SEFAZ e DANFE)."""
from __future__ import annotations

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

from . import captura as cap
from . import emissao as em
from .auth import login_obrigatorio
from .db import get_db, referencia, registrar
from .web import _empresa

bp = Blueprint("captura", __name__)


@bp.get("/captura")
@login_obrigatorio
def visao_geral():
    if g.empresa_restrita:
        return redirect(url_for("captura.empresa", eid=g.empresa_restrita))
    db = get_db()
    linhas = []
    for e in db.execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (g.escritorio["id"],)):
        cfg = cap._config_captura(db, e)
        n = db.execute("""SELECT COUNT(*) total, COALESCE(SUM(status='importada'),0) imp,
                          COALESCE(SUM(status='aguardando_xml'),0) pend FROM captura_notas WHERE empresa_id=?""",
                       (e["id"],)).fetchone()
        linhas.append({"e": e, "cfg": cfg, "n": n})
    return render_template("captura_geral.html", linhas=linhas)


@bp.get("/empresas/<int:eid>/captura")
@login_obrigatorio
def empresa(eid):
    e = _empresa(eid)
    db = get_db()
    cfg = cap._config_captura(db, e)
    status = request.args.get("status", "")
    filtros, params = ["c.empresa_id=?"], [eid]
    if status in cap.STATUS_CAPTURA:
        filtros.append("c.status=?")
        params.append(status)
    itens = db.execute(f"""SELECT c.*, n.status nota_status FROM captura_notas c LEFT JOIN notas n ON n.id=c.nota_id
                           WHERE {' AND '.join(filtros)} ORDER BY COALESCE(c.data_emissao, c.criado_em) DESC LIMIT 500""",
                       params).fetchall()
    tot = db.execute("""SELECT COUNT(*) total, COALESCE(SUM(status='importada'),0) imp,
                        COALESCE(SUM(status='aguardando_xml'),0) pend, COALESCE(SUM(status='cancelada'),0) canc,
                        COALESCE(SUM(CASE WHEN status='importada' THEN valor END),0) valor
                        FROM captura_notas WHERE empresa_id=?""", (eid,)).fetchone()
    return render_template("captura_empresa.html", e=e, cfg=cfg, itens=itens, tot=tot, status=status,
                           rotulos=cap.STATUS_CAPTURA)


@bp.post("/empresas/<int:eid>/captura/buscar")
@login_obrigatorio
def buscar_agora(eid):
    e = _empresa(eid)
    db = get_db()
    try:
        ref = referencia()
        r = cap.sincronizar_empresa(db, e, ref, transporte=current_app.config.get("FOCUS_TRANSPORTE"),
                                    usar_ia=current_app.config["USAR_IA"])
        r["importadas"] += cap.tentar_pendentes_danfe(db, e, ref, transporte=current_app.config.get("FOCUS_TRANSPORTE"))
        registrar("captura_manual", f"{e['cnpj']} {r['importadas']} importadas", g.escritorio["id"], g.usuario["id"])
        db.commit()
        partes = [f"{r['importadas']} nota(s) importada(s)"]
        if r["aguardando"]:
            partes.append(f"{r['aguardando']} aguardando o XML completo")
        if r["canceladas"]:
            partes.append(f"{r['canceladas']} cancelada(s)")
        flash("Busca na SEFAZ concluída: " + ", ".join(partes) + ".", "ok")
        for erro in r["erros"][:2]:
            flash("Aviso da Focus NFe: " + erro, "erro")
    except em.ErroEmissao as ex:
        db.rollback()
        flash(str(ex), "erro")
    return redirect(url_for("captura.empresa", eid=eid))
