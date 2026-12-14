"""Telas da versão 5.0: Guardião do preço máximo (CMED), campanhas das notas e comparativo anônimo."""
from __future__ import annotations

import json
from datetime import date

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from . import campanhas as cp
from .auth import equipe_obrigatoria, login_obrigatorio, superadmin_obrigatorio
from .cmed import ErroCMED, ICMS_PADRAO_UF, aliquota_empresa, analisar, importar, ler_tabela, mensagem_distribuidor
from .comparativo import comparar, definir_participacao, participa
from .db import get_db, parametro, registrar
from .web import _empresa, _numero

bp = Blueprint("farma", __name__)


@bp.app_template_global()
def comparativo_ativo(escritorio) -> bool:
    return participa(escritorio)


# ------------------------------------------------------------------ Guardião do preço máximo
@bp.route("/empresas/<int:eid>/cmed", methods=["GET", "POST"])
@login_obrigatorio
def cmed(eid):
    e = _empresa(eid)
    db = get_db()
    if request.method == "POST":
        try:
            v = min(max(_numero(request.form.get("icms", "")), 0), 30)
        except ValueError:
            flash("Informe a alíquota de ICMS em número (ex.: 18).", "erro")
            return redirect(url_for("farma.cmed", eid=eid))
        db.execute("UPDATE empresas SET icms_medicamentos=? WHERE id=?", (v, eid))
        db.commit()
        flash(f"Alíquota de ICMS dos medicamentos salva: {v:g}%.", "ok")
        return redirect(url_for("farma.cmed", eid=eid))
    r = analisar(db, e)
    mensagens = {f["cnpj"]: mensagem_distribuidor(f, e["razao_social"]) for f in r["compras_acima"]}
    return render_template("cmed.html", e=e, r=r, mensagens=mensagens, cmed_versao=parametro("cmed_versao"),
                           padrao_uf=ICMS_PADRAO_UF.get((e["uf"] or "").upper()), salvo=e["icms_medicamentos"] is not None)


@bp.route("/admin/cmed", methods=["GET", "POST"])
@superadmin_obrigatorio
def admin_cmed():
    db = get_db()
    if request.method == "POST":
        arq = request.files.get("arquivo")
        if not arq or not arq.filename:
            flash("Escolha o arquivo da CMED.", "erro")
            return redirect(url_for("farma.admin_cmed"))
        try:
            regs = ler_tabela(arq.filename, arq.read())
        except ErroCMED as ex:
            flash(str(ex), "erro")
            return redirect(url_for("farma.admin_cmed"))
        versao = (request.form.get("versao") or "").strip()[:60] or f"CMED importada em {date.today():%d/%m/%Y}"
        n = importar(db, regs, versao)
        registrar("cmed_importada", f"{n} códigos de barras · {versao}", g.escritorio["id"], g.usuario["id"])
        db.commit()
        flash(f"Tabela CMED importada: {n} códigos de barras ({versao}).", "ok")
        return redirect(url_for("farma.admin_cmed"))
    amostra = db.execute("SELECT * FROM ref_cmed ORDER BY produto LIMIT 15").fetchall()
    return render_template("admin_cmed.html", cmed_versao=parametro("cmed_versao"), total=parametro("cmed_total"),
                           amostra=[dict(a, precos=json.loads(a["precos"])) for a in amostra])


# ------------------------------------------------------------------ campanhas
@bp.route("/empresas/<int:eid>/campanhas", methods=["GET", "POST"])
@login_obrigatorio
def campanhas(eid):
    e = _empresa(eid)
    db = get_db()
    pub = cp.publicos(db, eid)
    if request.method == "POST":
        tipo = request.form.get("tipo")
        if tipo not in cp.TIPOS:
            abort(400)
        msg = (request.form.get("mensagem") or cp.TIPOS[tipo]["mensagem"]).strip()[:1000]
        lista = pub["reforma" if tipo == "reforma" else tipo]
        escolhidos = set(request.form.getlist("cpf"))
        if escolhidos:
            lista = [c for c in lista if c["cpf"] in escolhidos]
        if not lista:
            flash("Nenhum cliente nesse público.", "erro")
            return redirect(url_for("farma.campanhas", eid=eid))
        cid = cp.criar(db, g.escritorio["id"], e, tipo, msg, lista, g.usuario["id"])
        db.commit()
        flash(f"Campanha criada com {len(lista)} cliente(s). Confira e envie ao CRM.", "ok")
        return redirect(url_for("farma.campanha", cid=cid))
    feitas = db.execute("SELECT id, tipo, titulo, status, enviada_em, criado_em, json_array_length(publico) n "
                        "FROM campanhas WHERE empresa_id=? ORDER BY id DESC LIMIT 30", (eid,)).fetchall()
    return render_template("campanhas.html", e=e, pub=pub, tipos=cp.TIPOS, feitas=feitas)


def _campanha(cid):
    c = get_db().execute("SELECT * FROM campanhas WHERE id=? AND escritorio_id=?", (cid, g.escritorio["id"])).fetchone()
    if c is None:
        abort(404)
    return c, _empresa(c["empresa_id"])


@bp.route("/campanhas/<int:cid>", methods=["GET", "POST"])
@login_obrigatorio
def campanha(cid):
    c, e = _campanha(cid)
    db = get_db()
    if request.method == "POST":
        if not g.escritorio["webhook_url"]:
            flash("Para enviar ao CRM, cadastre a URL do webhook em Equipe e API. Enquanto isso, baixe a planilha.", "erro")
            return redirect(url_for("farma.campanha", cid=cid))
        from .alertas import enviar_webhook
        enviar_webhook(g.escritorio["webhook_url"], cp.payload(c, e))
        db.execute("UPDATE campanhas SET status='enviada', enviada_em=datetime('now') WHERE id=?", (cid,))
        registrar("campanha_enviada", f"campanha {cid}", g.escritorio["id"], g.usuario["id"])
        db.commit()
        flash("Campanha enviada ao CRM. O CRM dispara no WhatsApp para quem aceitou receber mensagens.", "ok")
        return redirect(url_for("farma.campanha", cid=cid))
    return render_template("campanha.html", c=c, e=e, publico=json.loads(c["publico"]), tipo=cp.TIPOS[c["tipo"]],
                           mascarar=cp.mascarar)


@bp.get("/campanhas/<int:cid>.csv")
@login_obrigatorio
def campanha_csv(cid):
    c, e = _campanha(cid)
    return Response(cp.csv_campanha(c), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=campanha_{cid}.csv"})


# ------------------------------------------------------------------ comparativo anônimo
@bp.get("/empresas/<int:eid>/comparativo")
@login_obrigatorio
def comparativo(eid):
    e = _empresa(eid)
    if not participa(g.escritorio):
        return render_template("comparativo.html", e=e, r=None, fora=True)
    return render_template("comparativo.html", e=e, r=comparar(get_db(), e), fora=False)


@bp.post("/comparativo/participar")
@equipe_obrigatoria
def comparativo_participar():
    if g.usuario["papel"] != "dono" and not g.usuario["superadmin"]:
        abort(403, "Somente o dono da conta pode mudar isso.")
    db = get_db()
    valor = request.form.get("participar") == "1"
    definir_participacao(db, g.escritorio["id"], valor)
    registrar("comparativo", "entrou" if valor else "saiu", g.escritorio["id"], g.usuario["id"])
    db.commit()
    flash("O escritório participa do comparativo anônimo." if valor else
          "O escritório saiu do comparativo: os dados dele não entram nas médias e ele deixa de ver o comparativo.", "ok")
    return redirect(url_for("web.equipe"))
