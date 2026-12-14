"""Área da equipe da plataforma: tabelas de regras e planos dos escritórios.

As tabelas de referência são globais: uma correção feita aqui vale para
todos os escritórios na próxima auditoria.
"""
from __future__ import annotations

import csv
import io

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for

from .auth import superadmin_obrigatorio
from flask import g

from .alertas import criar_alerta
from .db import definir_parametro, get_db, referencia, registrar
from .farmacia import radar_lista_zero

bp = Blueprint("admin", __name__, url_prefix="/admin")

TABELAS = {
    "ncm": ("ref_ncm", ["ncm_prefixo", "grupo", "cst", "cclasstrib", "reducao_pct", "imposto_seletivo", "fundamento", "validado"],
            "Regras por NCM"),
    "cclasstrib": ("ref_cclasstrib", ["cclasstrib", "cst", "descricao", "reducao_pct", "validado"], "Classificação tributária (cClassTrib)"),
    "cst": ("ref_cst", ["cst", "descricao"], "CST do IBS/CBS"),
    "aliquotas": ("ref_aliquotas", ["ano", "cbs", "ibs_uf", "ibs_mun", "observacao"], "Alíquotas por ano"),
    "lista_zero": ("ref_lista_zero", ["principio_ativo", "ncm", "ean", "finalidade", "versao", "validado"],
                   "Medicamentos com alíquota zero (art. 146)"),
    "monofasico": ("ref_monofasico", ["ncm_prefixo", "grupo", "validado"], "NCM do PIS/Cofins monofásico"),
}
from .planos import PLANOS


@bp.get("/")
@superadmin_obrigatorio
def inicio():
    db = get_db()
    contagem = {k: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for k, (t, _, _) in TABELAS.items()}
    escritorios = db.execute("""SELECT s.*, (SELECT COUNT(*) FROM empresas e WHERE e.escritorio_id=s.id) empresas,
                                (SELECT COUNT(*) FROM notas n WHERE n.escritorio_id=s.id) notas,
                                (SELECT COUNT(*) FROM usuarios u WHERE u.escritorio_id=s.id) usuarios
                                FROM escritorios s ORDER BY s.id DESC""").fetchall()
    return render_template("admin.html", tabelas=TABELAS, contagem=contagem, escritorios=escritorios, planos=PLANOS,
                           ind=indicadores(db))


def indicadores(db) -> dict:
    """Números do negócio para o dono da plataforma (e para investidores)."""
    from .saude import da_empresa
    escs = db.execute("SELECT plano FROM escritorios").fetchall()
    receita = sum((PLANOS.get(e["plano"], {}).get("preco") or 0) for e in escs)
    pagantes = sum(1 for e in escs if (PLANOS.get(e["plano"], {}).get("preco") or 0) > 0)
    por_plano = {}
    for e in escs:
        por_plano[e["plano"]] = por_plano.get(e["plano"], 0) + 1
    notas_30 = db.execute("SELECT COUNT(*) FROM notas WHERE criado_em >= datetime('now','-30 days')").fetchone()[0]
    ativos_30 = db.execute("SELECT COUNT(DISTINCT escritorio_id) FROM lotes WHERE criado_em >= datetime('now','-30 days')").fetchone()[0]
    conversas_30 = db.execute("SELECT COUNT(*) FROM conversas WHERE criado_em >= datetime('now','-30 days')").fetchone()[0]
    ids = [r["id"] for r in db.execute("SELECT id FROM empresas")]
    notas_saude = [x for x in (da_empresa(db, i)["nota"] for i in ids) if x is not None]
    return {"receita_mensal": receita, "escritorios": len(escs), "pagantes": pagantes, "por_plano": por_plano,
            "empresas": len(ids), "notas_30": notas_30, "ativos_30": ativos_30, "conversas_30": conversas_30,
            "saude_media": round(sum(notas_saude) / len(notas_saude)) if notas_saude else None,
            "abertos": db.execute("SELECT COUNT(*) FROM chamados WHERE status='aberto'").fetchone()[0]}


@bp.get("/tabela/<nome>")
@superadmin_obrigatorio
def ver_tabela(nome):
    tabela, cols, titulo = TABELAS.get(nome) or (None, None, None)
    if tabela is None:
        return redirect(url_for("admin.inicio"))
    linhas = get_db().execute(f"SELECT {', '.join(cols)} FROM {tabela} ORDER BY 1").fetchall()
    return render_template("admin_tabela.html", nome=nome, titulo=titulo, cols=cols, linhas=linhas)


@bp.get("/tabela/<nome>.csv")
@superadmin_obrigatorio
def baixar_tabela(nome):
    tabela, cols, _ = TABELAS[nome]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in get_db().execute(f"SELECT {', '.join(cols)} FROM {tabela} ORDER BY 1"):
        w.writerow(["" if v is None else v for v in r])
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{nome}.csv"'})


@bp.post("/tabela/<nome>")
@superadmin_obrigatorio
def importar_tabela(nome):
    tabela, cols, _ = TABELAS[nome]
    f = request.files.get("arquivo")
    if not f:
        flash("Escolha um arquivo .csv.", "erro")
        return redirect(url_for("admin.ver_tabela", nome=nome))
    texto = f.read().decode("utf-8-sig", errors="replace")
    sep = ";" if texto.count(";") > texto.count(",") else ","
    leitor = csv.DictReader(io.StringIO(texto), delimiter=sep)
    faltando = [c for c in cols if c not in (leitor.fieldnames or [])]
    if faltando:
        flash("Colunas faltando no CSV: " + ", ".join(faltando), "erro")
        return redirect(url_for("admin.ver_tabela", nome=nome))
    linhas = []
    for r in leitor:
        valores = [(r.get(c) or "").strip() or None for c in cols]
        if valores[0] is None:
            continue
        linhas.append(valores)
    db = get_db()
    db.execute(f"DELETE FROM {tabela}")
    db.executemany(f"INSERT INTO {tabela} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", linhas)
    registrar("importar_tabela", f"{nome}: {len(linhas)} linhas", None, g.usuario["id"])
    from datetime import date
    definir_parametro("regras_atualizadas_em", date.today().isoformat(), db)
    extra = ""
    if nome == "lista_zero":
        r = radar_lista_zero(db, referencia(db))
        extra = f" Radar: {r['produtos']} produto(s) mudaram em {r['empresas_afetadas']} empresa(s); os clientes foram avisados."
    if nome in ("ncm", "cclasstrib", "aliquotas", "lista_zero"):
        titulo = request.form.get("aviso") or f"Atualização da tabela: {TABELAS[nome][2]}"
        for esc in db.execute("SELECT id FROM escritorios").fetchall():
            criar_alerta(db, esc["id"], "regra", titulo,
                         "As regras do sistema foram atualizadas pela equipe. As próximas auditorias já usam a versão nova.")
    db.commit()
    flash(f"Tabela substituída: {len(linhas)} linhas. Vale para as próximas auditorias.{extra}", "ok")
    return redirect(url_for("admin.ver_tabela", nome=nome))


@bp.post("/escritorio/<int:eid>")
@superadmin_obrigatorio
def escritorio_plano(eid):
    plano = request.form.get("plano")
    if plano in PLANOS:
        limite = int(request.form.get("limite") or PLANOS[plano]["limite"])
        db = get_db()
        db.execute("UPDATE escritorios SET plano=?, limite_cnpjs=? WHERE id=?", (plano, limite, eid))
        registrar("plano", f"{eid}:{plano}:{limite}", eid, g.usuario["id"])
        db.commit()
        flash("Plano atualizado.", "ok")
    return redirect(url_for("admin.inicio"))


@bp.post("/senha-provisoria")
@superadmin_obrigatorio
def admin_senha_provisoria():
    from werkzeug.security import generate_password_hash
    from .auth import senha_provisoria
    email = request.form.get("email", "").strip().lower()
    db = get_db()
    u = db.execute("SELECT id, nome FROM usuarios WHERE lower(email)=?", (email,)).fetchone()
    if u is None:
        flash("Nenhum usuário com esse e-mail.", "erro")
    else:
        prov = senha_provisoria()
        db.execute("UPDATE usuarios SET senha_hash=? WHERE id=?", (generate_password_hash(prov), u["id"]))
        registrar("senha_provisoria", email, None, g.usuario["id"])
        db.commit()
        flash(f"Senha provisória de {u['nome']} ({email}): {prov} — confirme a identidade antes de enviar.", "ok")
    return redirect(url_for("admin.inicio"))


# ---------------------------------------------------------------- base de conhecimento
CATEGORIAS = {"ajuda": "Como usar o sistema", "legislacao": "Legislação", "regra": "Regras de auditoria",
              "farmacia": "Farmácias"}


@bp.get("/conhecimento")
@superadmin_obrigatorio
def conhecimento():
    artigos = get_db().execute("SELECT * FROM artigos ORDER BY categoria, titulo").fetchall()
    return render_template("admin_conhecimento.html", artigos=artigos, categorias=CATEGORIAS)


@bp.route("/conhecimento/<int:aid>", methods=["GET", "POST"])
@bp.route("/conhecimento/novo", methods=["GET", "POST"], defaults={"aid": None})
@superadmin_obrigatorio
def artigo(aid):
    db = get_db()
    a = db.execute("SELECT * FROM artigos WHERE id=?", (aid,)).fetchone() if aid else None
    if request.method == "POST":
        if request.form.get("acao") == "excluir" and a:
            db.execute("DELETE FROM artigos WHERE id=?", (aid,))
            db.commit()
            flash("Artigo excluído.", "ok")
            return redirect(url_for("admin.conhecimento"))
        campos = {k: request.form.get(k, "").strip() for k in ("titulo", "categoria", "conteudo", "fonte", "fonte_url")}
        campos["validado"] = "S" if request.form.get("validado") else "N"
        if not campos["titulo"] or not campos["conteudo"] or campos["categoria"] not in CATEGORIAS:
            flash("Preencha título, categoria e conteúdo.", "erro")
            return render_template("admin_artigo.html", a=campos, categorias=CATEGORIAS), 400
        if a:
            db.execute("""UPDATE artigos SET titulo=?, categoria=?, conteudo=?, fonte=?, fonte_url=?, validado=?,
                          atualizado_em=datetime('now') WHERE id=?""",
                       (campos["titulo"], campos["categoria"], campos["conteudo"], campos["fonte"] or None,
                        campos["fonte_url"] or None, campos["validado"], aid))
        else:
            db.execute("""INSERT INTO artigos (titulo, categoria, conteudo, fonte, fonte_url, validado)
                          VALUES (?,?,?,?,?,?)""",
                       (campos["titulo"], campos["categoria"], campos["conteudo"], campos["fonte"] or None,
                        campos["fonte_url"] or None, campos["validado"]))
        from datetime import date
        definir_parametro("regras_atualizadas_em", date.today().isoformat(), db)
        if request.form.get("avisar"):
            for esc in db.execute("SELECT id FROM escritorios").fetchall():
                criar_alerta(db, esc["id"], "regra", f"Novidade: {campos['titulo']}", campos["conteudo"][:400])
        db.commit()
        flash("Artigo salvo. O assistente já usa a versão nova.", "ok")
        return redirect(url_for("admin.conhecimento"))
    return render_template("admin_artigo.html", a=a or {"categoria": "legislacao"}, categorias=CATEGORIAS)


# ---------------------------------------------------------------- chamados e métricas do assistente
@bp.route("/chamados", methods=["GET", "POST"])
@superadmin_obrigatorio
def chamados():
    db = get_db()
    if request.method == "POST":
        cid = int(request.form.get("chamado_id", 0))
        resposta = request.form.get("resposta", "").strip()
        status = "fechado" if request.form.get("acao") == "fechar" else "respondido"
        c = db.execute("SELECT * FROM chamados WHERE id=?", (cid,)).fetchone()
        if c:
            db.execute("UPDATE chamados SET resposta=COALESCE(NULLIF(?,''), resposta), status=?, atualizado_em=datetime('now') WHERE id=?",
                       (resposta, status, cid))
            if resposta:
                criar_alerta(db, c["escritorio_id"], "suporte", f"Resposta do suporte: {c['assunto']}", resposta, "/chamados")
            db.commit()
            flash("Chamado atualizado.", "ok")
        return redirect(url_for("admin.chamados"))
    lista = db.execute("""SELECT c.*, s.nome escritorio, u.nome usuario FROM chamados c
                          JOIN escritorios s ON s.id=c.escritorio_id LEFT JOIN usuarios u ON u.id=c.usuario_id
                          ORDER BY CASE c.status WHEN 'aberto' THEN 0 ELSE 1 END, c.id DESC LIMIT 200""").fetchall()
    m = db.execute("""SELECT COUNT(DISTINCT c.id) conversas,
                      COALESCE(SUM(m.papel='assistente'),0) respostas,
                      COALESCE(SUM(m.util=1),0) uteis, COALESCE(SUM(m.util=0),0) nao_uteis,
                      COALESCE(SUM(m.modo='ia'),0) com_ia
                      FROM conversas c LEFT JOIN mensagens m ON m.conversa_id=c.id""").fetchone()
    com_chamado = db.execute("SELECT COUNT(DISTINCT conversa_id) FROM chamados WHERE conversa_id IS NOT NULL").fetchone()[0]
    resolvidas = (1 - com_chamado / m["conversas"]) * 100 if m["conversas"] else 0
    duvidas = db.execute("""SELECT conteudo FROM mensagens WHERE papel='usuario' ORDER BY id DESC LIMIT 15""").fetchall()
    return render_template("admin_chamados.html", lista=lista, m=m, resolvidas=resolvidas, duvidas=duvidas)
