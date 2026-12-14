"""Zaltrix Fiscal: auditoria de IBS/CBS para contadores e empresas."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from flask import Flask, abort, g, request, session

from . import db as dbmod

VERSAO = "5.0.0"


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    raiz = Path(__file__).resolve().parent.parent
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or "troque-esta-chave-em-producao",
        DATABASE=os.environ.get("DATABASE_PATH") or str(raiz / "instance" / "zaltrix_fiscal.db"),
        MAX_CONTENT_LENGTH=int(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024,
        SUPERADMIN_EMAILS=[e.strip().lower() for e in os.environ.get("SUPERADMIN_EMAILS", "").split(",") if e.strip()],
        USAR_IA=os.environ.get("USAR_IA", "1") == "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SEGURO", "0") == "1",
        PERMANENT_SESSION_LIFETIME=60 * 60 * 12,
        NOME_PRODUTO=os.environ.get("NOME_PRODUTO", "Zaltrix Fiscal"),
        CONTATO_EMAIL=os.environ.get("CONTATO_EMAIL", "contato@zaltrix.com.br"),
        ANDROID_PACOTE=os.environ.get("ANDROID_PACOTE", "br.com.zaltrix.fiscal"),
        ANDROID_SHA256=os.environ.get("ANDROID_SHA256", ""),
    )
    if config:
        app.config.update(config)

    dbmod.inicializar(app.config["DATABASE"])
    _sincronizar_superadmins(app.config["DATABASE"], app.config["SUPERADMIN_EMAILS"])
    app.teardown_appcontext(dbmod.fechar_db)

    from .auth import bp as auth_bp, carregar_usuario
    from .web import bp as web_bp
    from .admin import bp as admin_bp
    from .api import bp as api_bp
    from .solucoes import bp as sol_bp
    from .assistente import bp as assistente_bp
    from .gestao import bp as gestao_bp
    from .web_emissao import bp as emissao_bp
    from .web_captura import bp as captura_bp
    from .farma_web import bp as farma_bp
    from .whatsapp import bp as whatsapp_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(web_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(sol_bp)
    app.register_blueprint(assistente_bp)
    app.register_blueprint(gestao_bp)
    app.register_blueprint(emissao_bp)
    app.register_blueprint(captura_bp)
    app.register_blueprint(farma_bp)
    app.register_blueprint(whatsapp_bp)

    app.config.setdefault("ROTINA_AUTOMATICA", not app.config.get("TESTING")
                          and os.environ.get("ROTINA_AUTOMATICA", "1") == "1")

    @app.before_request
    def antes():
        if app.config["ROTINA_AUTOMATICA"] and request.endpoint not in ("static", "saude"):
            try:
                from .atualizacao import disparar_se_preciso
                disparar_se_preciso(app)
            except Exception:
                app.logger.exception("Falha ao iniciar a rotina diária")
            try:
                from .captura import disparar_captura_se_preciso
                disparar_captura_se_preciso(app)
            except Exception:
                app.logger.exception("Falha ao iniciar a busca na SEFAZ")
        carregar_usuario()
        if request.method == "POST" and not request.path.startswith(("/api/", "/whatsapp/webhook")):
            enviado = request.form.get("csrf") or request.headers.get("X-CSRF")
            if not enviado or not secrets.compare_digest(enviado, session.get("csrf", "")):
                abort(400, "Formulário expirado. Volte, recarregue a página e tente de novo.")

    def _nao_lidos():
        if g.get("escritorio") is None:
            return 0
        from .alertas import nao_lidos
        return nao_lidos(dbmod.get_db(), g.escritorio["id"], g.get("empresa_restrita"))

    def _chamados_abertos():
        u = g.get("usuario")
        if not u or not u["superadmin"]:
            return 0
        return dbmod.get_db().execute("SELECT COUNT(*) FROM chamados WHERE status='aberto'").fetchone()[0]

    def _tarefas_atrasadas():
        if g.get("escritorio") is None or g.get("empresa_restrita"):
            return 0
        return dbmod.get_db().execute("SELECT COUNT(*) FROM tarefas WHERE escritorio_id=? AND feito=0 AND vencimento<=date('now','localtime')",
                                      (g.escritorio["id"],)).fetchone()[0]

    def _atualizacoes_pendentes():
        u = g.get("usuario")
        if not u or not u["superadmin"]:
            return 0
        return dbmod.get_db().execute("SELECT COUNT(*) FROM atualizacoes WHERE status='pendente'").fetchone()[0]

    @app.context_processor
    def contexto():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return {
            "csrf_token": session["csrf"],
            "usuario": g.get("usuario"),
            "escritorio": g.get("escritorio"),
            "nome_produto": app.config["NOME_PRODUTO"],
            "versao": VERSAO,
            "alertas_nao_lidos": _nao_lidos(),
            "chamados_abertos": _chamados_abertos(),
            "tarefas_atrasadas": _tarefas_atrasadas(),
            "atualizacoes_pendentes": _atualizacoes_pendentes(),
        }

    from .filtros import registrar_filtros
    registrar_filtros(app)

    @app.after_request
    def seguranca(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    @app.get("/sw.js")
    def service_worker():
        resp = app.send_static_file("sw.js")
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/.well-known/assetlinks.json")
    def assetlinks():
        # liga o app da Google Play a este site (sem isso o app abre com barra de navegador)
        from flask import jsonify
        arq = raiz / "app" / "data" / "android_sha256.txt"
        digitais = [l.strip() for l in arq.read_text().splitlines() if l.strip() and not l.startswith("#")] if arq.exists() else []
        digitais += [d.strip() for d in app.config["ANDROID_SHA256"].split(",") if d.strip()]
        return jsonify([{"relation": ["delegate_permission/common.handle_all_urls"],
                         "target": {"namespace": "android_app", "package_name": app.config["ANDROID_PACOTE"],
                                    "sha256_cert_fingerprints": digitais}}])

    @app.get("/offline")
    def offline():
        from flask import render_template
        return render_template("offline.html")

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def erro(e):
        from flask import render_template
        msgs = {413: "Arquivo grande demais. Divida o .zip em partes menores."}
        return render_template("erro.html", codigo=e.code,
                               mensagem=msgs.get(e.code) or getattr(e, "description", "")), e.code

    @app.get("/cron/diario")
    def cron_diario():
        """Chamado todo dia pelo GitHub Actions: acorda o servidor e roda a rotina (no máximo uma vez por dia)."""
        from .atualizacao import disparar_se_preciso
        return {"rotina": disparar_se_preciso(app), "versao": VERSAO}

    @app.get("/cron/captura")
    def cron_captura():
        """Chamado de hora em hora pelo GitHub Actions: busca as notas novas na SEFAZ (no máximo 1x por hora)."""
        from .captura import disparar_captura_se_preciso
        return {"captura": disparar_captura_se_preciso(app, forcar=False), "versao": VERSAO}

    @app.get("/saude")
    def saude():
        from .db import parametro
        return {"status": "ok", "versao": VERSAO,
                "sincronizacao": {"em": parametro("sincronizacao_em"), "status": parametro("sincronizacao_status"),
                                  "regras_atualizadas_em": parametro("regras_atualizadas_em"),
                                  "calculadora": parametro("calculadora_versao")}}

    return app


DEMO_EMAIL = "demo@zaltrix.com.br"


def _sincronizar_superadmins(caminho: str, emails: list[str]) -> None:
    """Quem administra a plataforma vem só de SUPERADMIN_EMAILS. A conta de demonstração nunca é admin,
    porque a senha dela é pública (loja de apps, apresentações)."""
    from . import db as dbmod
    validos = [e for e in emails if e != DEMO_EMAIL]
    con = dbmod.conectar(caminho)
    try:
        marcas = ",".join("?" * len(validos)) or "''"
        con.execute(f"UPDATE usuarios SET superadmin = CASE WHEN lower(email) IN ({marcas}) THEN 1 ELSE 0 END", validos)
        con.commit()
    finally:
        con.close()
