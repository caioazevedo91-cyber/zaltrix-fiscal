"""API para integração com ERPs e emissores.

Autenticação: cabeçalho  Authorization: Bearer <chave do escritório>
(a chave aparece na tela Equipe).

POST /api/v1/auditar      envia XML ou ZIP (campo "arquivo"); opcional "cnpj" da empresa
GET  /api/v1/empresas     lista as empresas e o resumo de erros
GET  /api/v1/notas/<chave> resultado da auditoria de uma nota
POST /api/v1/validar      audita um XML sem guardar nada (uso no emissor antes de transmitir)
"""
from __future__ import annotations

import secrets
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request

from .db import get_db, referencia
from .fiscal.auditor import Contexto, auditar, status_da_nota
from .fiscal.parser import XMLInvalido, ler_nota
from .servicos import ErroEnvio, processar_envio, so_digitos

bp = Blueprint("api", __name__, url_prefix="/api/v1")


def token_obrigatorio(f):
    @wraps(f)
    def wrap(*a, **kw):
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        esc = None
        if token:
            esc = get_db().execute("SELECT * FROM escritorios WHERE api_token=?", (token,)).fetchone()
        if esc is None or not secrets.compare_digest(esc["api_token"], token):
            return jsonify(erro="Chave de API inválida."), 401
        g.api_escritorio = esc
        return f(*a, **kw)
    return wrap


def _achados_json(achados):
    return [{"regra": a.regra if hasattr(a, "regra") else a["regra"],
             "gravidade": a.severidade if hasattr(a, "severidade") else a["severidade"],
             "item": a.n_item if hasattr(a, "n_item") else a["n_item"],
             "mensagem": a.mensagem if hasattr(a, "mensagem") else a["mensagem"],
             "correcao": a.sugestao if hasattr(a, "sugestao") else a["sugestao"]} for a in achados]


@bp.post("/auditar")
@token_obrigatorio
def auditar_envio():
    f = request.files.get("arquivo")
    if not f:
        return jsonify(erro="Envie o arquivo no campo 'arquivo'."), 400
    db = get_db()
    empresa_id = None
    cnpj = so_digitos(request.form.get("cnpj"))
    if cnpj:
        e = db.execute("SELECT id FROM empresas WHERE escritorio_id=? AND cnpj=?",
                       (g.api_escritorio["id"], cnpj)).fetchone()
        if e is None:
            return jsonify(erro="Empresa não cadastrada para este CNPJ."), 404
        empresa_id = e["id"]
    try:
        r = processar_envio(db, referencia(), g.api_escritorio["id"], None, f.filename or "api.xml", f.read(),
                            empresa_id=empresa_id, origem="api", usar_ia=current_app.config["USAR_IA"])
    except ErroEnvio as ex:
        db.rollback()
        return jsonify(erro=str(ex)), 400
    return jsonify(lote=r.lote_id, notas=r.total_notas, criticas=r.notas_criticas, atencao=r.notas_atencao,
                   invalidos=r.invalidos)


@bp.post("/validar")
@token_obrigatorio
def validar():
    dados = request.files["arquivo"].read() if "arquivo" in request.files else request.get_data()
    try:
        nota = ler_nota(dados)
    except XMLInvalido as ex:
        return jsonify(erro=str(ex)), 400
    regime = request.args.get("regime")
    achados = auditar(nota, referencia(), Contexto(regime=regime if regime in ("simples", "presumido", "real") else None))
    return jsonify(chave=nota.chave, status=status_da_nota(achados), achados=_achados_json(achados))


@bp.get("/empresas")
@token_obrigatorio
def empresas():
    rows = get_db().execute("""SELECT e.cnpj, e.razao_social, e.regime, COUNT(n.id) notas,
                               COALESCE(SUM(n.status='critico'),0) criticas, COALESCE(SUM(n.status='atencao'),0) atencao
                               FROM empresas e LEFT JOIN notas n ON n.empresa_id=e.id
                               WHERE e.escritorio_id=? GROUP BY e.id""", (g.api_escritorio["id"],)).fetchall()
    return jsonify(empresas=[dict(r) for r in rows])


@bp.get("/notas/<chave>")
@token_obrigatorio
def nota(chave):
    db = get_db()
    n = db.execute("SELECT * FROM notas WHERE escritorio_id=? AND chave=?", (g.api_escritorio["id"], chave)).fetchone()
    if n is None:
        return jsonify(erro="Nota não encontrada."), 404
    ach = db.execute("SELECT * FROM achados WHERE nota_id=?", (n["id"],)).fetchall()
    return jsonify(chave=n["chave"], numero=n["numero"], status=n["status"], achados=_achados_json(ach))


@bp.get("/alertas")
@token_obrigatorio
def alertas():
    rows = get_db().execute("SELECT id, tipo, titulo, mensagem, link, criado_em FROM alertas WHERE escritorio_id=? "
                            "ORDER BY id DESC LIMIT 50", (g.api_escritorio["id"],)).fetchall()
    return jsonify(alertas=[dict(r) for r in rows])


@bp.get("/resumo")
@token_obrigatorio
def resumo():
    from .alertas import resumo_mensal
    return jsonify(resumo_mensal(get_db(), g.api_escritorio["id"], request.args.get("mes")))


@bp.post("/assistente")
@token_obrigatorio
def assistente():
    """Para ligar o assistente a um robô de WhatsApp ou ao CRM.

    Corpo JSON: {"texto": "...", "conversa_id": opcional}
    """
    from .assistente import conversar
    dados = request.get_json(silent=True) or {}
    r = conversar(get_db(), g.api_escritorio["id"], None, dados.get("texto", ""), dados.get("conversa_id"),
                  g.api_escritorio["nome"], "cliente via integração")
    return jsonify(r), (400 if "erro" in r else 200)
