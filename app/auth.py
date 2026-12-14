"""Cadastro de escritórios, login e controle de acesso."""
from __future__ import annotations

import re
import secrets
import time
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db, registrar

bp = Blueprint("auth", __name__)

_TENTATIVAS: dict[str, list[float]] = {}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def carregar_usuario():
    g.usuario = g.escritorio = g.empresa_restrita = None
    uid = session.get("uid")
    if uid:
        db = get_db()
        u = db.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
        if u is None:
            session.pop("uid", None)
            return
        g.usuario = u
        g.escritorio = db.execute("SELECT * FROM escritorios WHERE id=?", (u["escritorio_id"],)).fetchone()
        g.empresa_restrita = u["empresa_id"]  # usuário cliente: vê só a própria empresa


def login_obrigatorio(f):
    @wraps(f)
    def wrap(*a, **kw):
        if g.get("usuario") is None:
            return redirect(url_for("auth.entrar", proximo=request.path))
        return f(*a, **kw)
    return wrap


def equipe_obrigatoria(f):
    """Bloqueia usuários do tipo cliente (portal do cliente)."""
    @wraps(f)
    @login_obrigatorio
    def wrap(*a, **kw):
        if g.empresa_restrita:
            abort(403, "Esta área é da equipe do escritório.")
        return f(*a, **kw)
    return wrap


def dono_obrigatorio(f):
    @wraps(f)
    @login_obrigatorio
    def wrap(*a, **kw):
        if g.usuario["papel"] != "dono" and not g.usuario["superadmin"]:
            abort(403, "Somente o dono da conta pode fazer isso.")
        return f(*a, **kw)
    return wrap


def superadmin_obrigatorio(f):
    @wraps(f)
    @login_obrigatorio
    def wrap(*a, **kw):
        if not g.usuario["superadmin"]:
            abort(403, "Área restrita à equipe da plataforma.")
        return f(*a, **kw)
    return wrap


def _bloqueado(chave: str) -> bool:
    agora = time.time()
    lista = [t for t in _TENTATIVAS.get(chave, []) if agora - t < 600]
    _TENTATIVAS[chave] = lista
    return len(lista) >= 8


def validar_senha(senha: str) -> str | None:
    if len(senha) < 8:
        return "A senha precisa ter pelo menos 8 caracteres."
    if not re.search(r"\d", senha) or not re.search(r"[A-Za-z]", senha):
        return "A senha precisa ter letras e números."
    return None


@bp.route("/entrar", methods=["GET", "POST"])
def entrar():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        senha = request.form.get("senha", "")
        chave = f"{request.remote_addr}:{email}"
        if _bloqueado(chave):
            flash("Muitas tentativas. Aguarde 10 minutos.", "erro")
            return render_template("entrar.html", email=email), 429
        u = get_db().execute("SELECT * FROM usuarios WHERE email=?", (email,)).fetchone()
        if u is None or not check_password_hash(u["senha_hash"], senha):
            _TENTATIVAS.setdefault(chave, []).append(time.time())
            flash("E-mail ou senha incorretos.", "erro")
            return render_template("entrar.html", email=email), 401
        session.clear()
        session.permanent = True
        session["uid"] = u["id"]
        session["csrf"] = secrets.token_urlsafe(32)
        proximo = request.args.get("proximo") or ""
        if not proximo.startswith("/") or proximo.startswith("//"):
            proximo = url_for("web.painel")
        return redirect(proximo)
    return render_template("entrar.html", email="")


@bp.route("/cadastrar", methods=["GET", "POST"])
def cadastrar():
    dados = {k: request.form.get(k, "").strip() for k in ("escritorio", "cnpj", "nome", "email")}
    if request.method == "POST":
        dados["email"] = dados["email"].lower()
        senha = request.form.get("senha", "")
        erro = None
        if not dados["escritorio"] or not dados["nome"]:
            erro = "Preencha o nome do escritório e o seu nome."
        elif not EMAIL_RE.match(dados["email"]):
            erro = "E-mail inválido."
        else:
            erro = validar_senha(senha)
        db = get_db()
        if not erro and db.execute("SELECT 1 FROM usuarios WHERE email=?", (dados["email"],)).fetchone():
            erro = "Este e-mail já tem conta. Use a tela Entrar."
        if erro:
            flash(erro, "erro")
            return render_template("cadastrar.html", d=dados), 400
        cnpj = "".join(c for c in dados["cnpj"] if c.isdigit())
        eid = db.execute("INSERT INTO escritorios (nome, cnpj, api_token) VALUES (?,?,?)",
                         (dados["escritorio"], cnpj, "zf_" + secrets.token_urlsafe(32))).lastrowid
        superadmin = int(dados["email"] in current_app.config["SUPERADMIN_EMAILS"] and dados["email"] != "demo@zaltrix.com.br")
        uid = db.execute(
            "INSERT INTO usuarios (escritorio_id, nome, email, senha_hash, papel, superadmin) VALUES (?,?,?,?,?,?)",
            (eid, dados["nome"], dados["email"], generate_password_hash(senha), "dono", superadmin)).lastrowid
        registrar("cadastro", dados["escritorio"], eid, uid)
        db.commit()
        session.clear()
        session["uid"] = uid
        session["csrf"] = secrets.token_urlsafe(32)
        flash("Conta criada. Comece cadastrando uma empresa ou enviando as notas.", "ok")
        return redirect(url_for("web.painel"))
    return render_template("cadastrar.html", d=dados)


@bp.post("/sair")
def sair():
    session.clear()
    return redirect(url_for("auth.entrar"))


@bp.route("/excluir-conta", methods=["GET", "POST"])
def excluir_conta():
    """Exclusão de conta pedida pelo próprio usuário (exigência do Google Play)."""
    u = g.get("usuario")
    if request.method == "POST":
        if u is None:
            return redirect(url_for("auth.entrar", proximo="/excluir-conta"))
        if not check_password_hash(u["senha_hash"], request.form.get("senha", "")):
            flash("Senha incorreta. Nada foi excluído.", "erro")
            return redirect(url_for("auth.excluir_conta"))
        db = get_db()
        if u["papel"] == "dono":
            db.execute("DELETE FROM escritorios WHERE id=?", (u["escritorio_id"],))
            msg = "A conta do escritório e todos os dados (empresas, notas, tarefas e usuários) foram excluídos."
        else:
            db.execute("DELETE FROM usuarios WHERE id=?", (u["id"],))
            msg = "Seu usuário foi excluído. Os dados do escritório continuam com o responsável pela conta."
        db.commit()
        session.clear()
        flash(msg, "ok")
        return redirect(url_for("auth.entrar"))
    return render_template("excluir_conta.html")


@bp.get("/privacidade")
def privacidade():
    return render_template("privacidade.html")


def senha_provisoria() -> str:
    """Senha provisória fácil de ditar: 3 grupos de letras e números."""
    alfabeto = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alfabeto) for _ in range(4)) for _ in range(3))


@bp.route("/minha-senha", methods=["GET", "POST"])
@login_obrigatorio
def minha_senha():
    if request.method == "POST":
        u = g.usuario
        nova = request.form.get("nova", "")
        if not check_password_hash(u["senha_hash"], request.form.get("atual", "")):
            flash("A senha atual não confere.", "erro")
        elif nova != request.form.get("confirmar", ""):
            flash("A confirmação é diferente da nova senha.", "erro")
        elif (erro := validar_senha(nova)):
            flash(erro, "erro")
        else:
            db = get_db()
            db.execute("UPDATE usuarios SET senha_hash=? WHERE id=?", (generate_password_hash(nova), u["id"]))
            db.commit()
            flash("Senha alterada.", "ok")
            return redirect(url_for("web.painel"))
        return redirect(url_for("auth.minha_senha"))
    return render_template("minha_senha.html")
