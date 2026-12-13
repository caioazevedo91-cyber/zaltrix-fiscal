"""Zaltrix Fiscal 360: reforma por nicho, tarefas, radar de fornecedores,
oportunidades de consultoria e ferramentas (SPED, preço, DAS e split payment)."""
from __future__ import annotations

import json
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import nichos as nx
from .auth import equipe_obrigatoria, login_obrigatorio
from .automacoes import link_whatsapp
from .db import get_db, registrar
from .servicos import so_digitos
from .sped import SpedInvalido, exemplo, juntar, ler_sped
from .web import _empresa, _numero

bp = Blueprint("gestao", __name__)


def _cfg():
    return nx.config(g.escritorio)


def _f(nome, padrao=0.0, minimo=0.0, maximo=1e12):
    try:
        v = _numero(request.values.get(nome, "") or str(padrao))
    except ValueError:
        v = padrao
    return min(max(v, minimo), maximo)


def criar_tarefa(db, escritorio_id, empresa_id, titulo, dias=3, chave=None, usuario_id=None, unica=False):
    """unica=True: a chave só gera tarefa uma vez (rotinas mensais), mesmo que já tenha sido concluída."""
    if chave and db.execute("SELECT 1 FROM tarefas WHERE empresa_id=? AND chave=?" + ("" if unica else " AND feito=0"),
                            (empresa_id, chave)).fetchone():
        return None
    venc = (date.today() + timedelta(days=int(dias))).isoformat()
    return db.execute("INSERT INTO tarefas (escritorio_id, empresa_id, titulo, vencimento, chave, criado_por) VALUES (?,?,?,?,?,?)",
                      (escritorio_id, empresa_id, titulo[:200], venc, chave, usuario_id)).lastrowid


def tarefas_automaticas(db, escritorio_id, empresa_ids):
    """Depois de cada envio: cria (ou mantém) a tarefa de corrigir as notas com erro crítico."""
    for eid in set(empresa_ids):
        n = db.execute("SELECT COUNT(*) FROM notas WHERE empresa_id=? AND status='critico'", (eid,)).fetchone()[0]
        aberta = db.execute("SELECT id FROM tarefas WHERE empresa_id=? AND chave='erros-notas' AND feito=0", (eid,)).fetchone()
        titulo = f"Corrigir {n} nota(s) com erro crítico de IBS/CBS"
        if n and aberta:
            db.execute("UPDATE tarefas SET titulo=? WHERE id=?", (titulo, aberta["id"]))
        elif n:
            criar_tarefa(db, escritorio_id, eid, titulo, 2, "erros-notas")
        elif aberta:
            db.execute("UPDATE tarefas SET feito=1, feito_em=datetime('now') WHERE id=?", (aberta["id"],))


def agenda(db, escritorio_id, empresa_id=None, limite=8):
    return db.execute("""SELECT t.*, e.razao_social FROM tarefas t JOIN empresas e ON e.id=t.empresa_id
                         WHERE t.escritorio_id=? AND t.feito=0 AND (? IS NULL OR t.empresa_id=?)
                         ORDER BY t.vencimento, t.id LIMIT ?""", (escritorio_id, empresa_id, empresa_id, limite)).fetchall()


def total_oportunidades(db, escritorio, empresas) -> float:
    cfg = nx.config(escritorio)
    return sum(s["valor"] for e in empresas for s in nx.oportunidades(db, e, cfg))


# ------------------------------------------------------------- reforma da empresa
@bp.route("/empresas/<int:eid>/reforma", methods=["GET", "POST"])
@login_obrigatorio
def reforma(eid):
    e = _empresa(eid)
    db = get_db()
    if request.method == "POST":
        if g.empresa_restrita:
            abort(403, "Esta área é da equipe do escritório.")
        acao = request.form.get("acao")
        if acao == "dados":
            nid = request.form.get("nicho") or "varejo"
            n = nx.nicho(nid)
            db.execute("""UPDATE empresas SET nicho=?, telefone=?, faturamento=?, compras_pct=?, pis_cofins_pct=?,
                          icms_iss_pct=?, reducao_pct=?, segmento=? WHERE id=?""",
                       (n["id"], so_digitos(request.form.get("telefone", ""))[:13], _f("faturamento"),
                        _f("compras_pct", n["compras"], 0, 500), _f("pis_cofins_pct", n["pis_cofins"], 0, 50),
                        _f("icms_iss_pct", n["icms_iss"], 0, 50), _f("reducao_pct", n["reducao"], 0, 100),
                        "farmacia" if n["id"] == "farmacia" else "geral", eid))
            flash("Dados da reforma salvos.", "ok")
        elif acao == "diag":
            diag = {k: 1 for k, _, _ in nx.PERGUNTAS if request.form.get(k)}
            db.execute("UPDATE empresas SET diagnostico=? WHERE id=?", (json.dumps(diag), eid))
            flash("Diagnóstico atualizado.", "ok")
        elif acao == "checklist":
            n = nx.nicho(nx.nicho_padrao(e))
            marc = [bool(request.form.get(f"c{i}")) for i in range(len(n["checklist"]))]
            db.execute("UPDATE empresas SET checklist=? WHERE id=?", (json.dumps(marc), eid))
            flash("Checklist salvo.", "ok")
        elif acao == "nicho_padrao":
            n = nx.nicho(request.form.get("nicho"))
            db.execute("""UPDATE empresas SET nicho=?, compras_pct=?, pis_cofins_pct=?, icms_iss_pct=?, reducao_pct=?
                          WHERE id=?""", (n["id"], n["compras"], n["pis_cofins"], n["icms_iss"], n["reducao"], eid))
            flash("Valores típicos do setor aplicados.", "ok")
        db.commit()
        return redirect(url_for("gestao.reforma", eid=eid) + "#" + (acao or ""))
    cfg = _cfg()
    e = _empresa(eid)
    d = nx.dados_empresa(e)
    n = nx.nicho(d["nicho"])
    pontos = nx.risco(db, e, cfg)
    msg = nx.mensagem_cliente(db, e, cfg, g.escritorio["nome_exibicao"] or g.escritorio["nome"])
    fone = so_digitos(d["telefone"])
    wa = (f"https://wa.me/55{fone}?text=" + link_whatsapp(msg).split("text=", 1)[1]) if fone else link_whatsapp(msg)
    serv = nx.oportunidades(db, e, cfg)
    return render_template("reforma.html", e=e, d=d, n=n, nichos=nx.lista(), modulos=nx.modulos(), cfg=cfg,
                           sim=nx.simulacao(e, cfg), pontos=pontos, nivel=nx.nivel(pontos), perguntas=nx.PERGUNTAS,
                           msg=msg, wa=wa, servicos=serv,
                           proposta=nx.proposta(e, serv, g.escritorio["nome_exibicao"] or g.escritorio["nome"]) if serv else "",
                           tarefas=db.execute("SELECT * FROM tarefas WHERE empresa_id=? ORDER BY feito, vencimento",
                                              (eid,)).fetchall(), hoje=date.today().isoformat())


# ------------------------------------------------------------- tarefas
@bp.route("/tarefas", methods=["GET", "POST"])
@equipe_obrigatoria
def tarefas():
    db = get_db()
    esc = g.escritorio["id"]
    if request.method == "POST":
        acao = request.form.get("acao")
        volta = request.form.get("voltar") or url_for("gestao.tarefas")
        if not volta.startswith("/") or volta.startswith("//"):
            volta = url_for("gestao.tarefas")
        if acao == "criar":
            eid = request.form.get("empresa_id", type=int)
            titulo = request.form.get("titulo", "").strip()
            if eid and titulo and db.execute("SELECT 1 FROM empresas WHERE id=? AND escritorio_id=?", (eid, esc)).fetchone():
                try:
                    venc = date.fromisoformat(request.form.get("vencimento", ""))
                    dias = (venc - date.today()).days
                except ValueError:
                    dias = 3
                criar_tarefa(db, esc, eid, titulo, dias, usuario_id=g.usuario["id"])
                flash("Tarefa criada.", "ok")
            else:
                flash("Escolha a empresa e escreva a tarefa.", "erro")
        elif acao in ("feito", "reabrir", "excluir"):
            tid = request.form.get("id", type=int)
            t = db.execute("SELECT id FROM tarefas WHERE id=? AND escritorio_id=?", (tid, esc)).fetchone()
            if t:
                if acao == "excluir":
                    db.execute("DELETE FROM tarefas WHERE id=?", (tid,))
                else:
                    db.execute("UPDATE tarefas SET feito=?, feito_em=CASE WHEN ?=1 THEN datetime('now') END WHERE id=?",
                               (1 if acao == "feito" else 0, 1 if acao == "feito" else 0, tid))
        db.commit()
        return redirect(volta)
    ver = request.args.get("ver", "abertas")
    lista = db.execute("""SELECT t.*, e.razao_social FROM tarefas t JOIN empresas e ON e.id=t.empresa_id
                          WHERE t.escritorio_id=? AND t.feito=? ORDER BY t.vencimento, t.id LIMIT 500""",
                       (esc, 1 if ver == "feitas" else 0)).fetchall()
    hoje = date.today().isoformat()
    semana = (date.today() + timedelta(days=7)).isoformat()
    if ver == "feitas":
        grupos = [("Concluídas", lista)]
    else:
        grupos = [("Atrasadas", [t for t in lista if t["vencimento"] < hoje]),
                  ("Hoje", [t for t in lista if t["vencimento"] == hoje]),
                  ("Próximos 7 dias", [t for t in lista if hoje < t["vencimento"] <= semana]),
                  ("Depois", [t for t in lista if t["vencimento"] > semana])]
    empresas = db.execute("SELECT id, razao_social FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (esc,)).fetchall()
    return render_template("tarefas.html", grupos=grupos, ver=ver, empresas=empresas, hoje=hoje,
                           amanha=(date.today() + timedelta(days=1)).isoformat())


# ------------------------------------------------------------- radar de fornecedores
@bp.get("/fornecedores")
@equipe_obrigatoria
def fornecedores():
    db = get_db()
    rows = db.execute("""SELECT n.emit_cnpj, MAX(n.emit_nome) nome, COUNT(*) notas,
                         SUM(n.status='critico') erradas,
                         SUM(COALESCE(n.v_cbs,0)+COALESCE(n.v_ibs,0)) credito,
                         SUM(CASE WHEN n.status='critico' THEN COALESCE(n.v_cbs,0)+COALESCE(n.v_ibs,0) ELSE 0 END) em_risco,
                         GROUP_CONCAT(DISTINCT e.razao_social) clientes
                         FROM notas n JOIN empresas e ON e.id=n.empresa_id
                         WHERE n.escritorio_id=? AND n.tipo='entrada'
                         GROUP BY n.emit_cnpj ORDER BY erradas DESC, em_risco DESC LIMIT 300""",
                      (g.escritorio["id"],)).fetchall()
    msgs = {}
    for f in rows:
        if not f["erradas"]:
            continue
        probs = db.execute("""SELECT DISTINCT a.mensagem FROM achados a JOIN notas n ON n.id=a.nota_id
                              WHERE n.escritorio_id=? AND n.emit_cnpj=? AND n.tipo='entrada' AND a.severidade='critico'
                              LIMIT 5""", (g.escritorio["id"], f["emit_cnpj"])).fetchall()
        texto = "\n".join([f"Olá, {f['nome']}! Aqui é {g.escritorio['nome_exibicao'] or g.escritorio['nome']}, "
                           f"escritório de contabilidade de {f['clientes']}.", "",
                           f"Encontramos {f['erradas']} nota(s) emitida(s) por vocês com problema nos campos de IBS/CBS:"]
                          + [f"• {p['mensagem']}" for p in probs]
                          + ["", f"Isso impede nossos clientes de aproveitar {nx._brl(f['em_risco'])} em créditos. "
                             "Podem corrigir as próximas notas e emitir as cartas de correção necessárias? Obrigado!"])
        msgs[f["emit_cnpj"]] = {"texto": texto, "whatsapp": link_whatsapp(texto)}
    tot = {"fornecedores": len(rows), "com_erro": sum(1 for r in rows if r["erradas"]),
           "em_risco": sum(r["em_risco"] or 0 for r in rows)}
    return render_template("fornecedores.html", rows=rows, msgs=msgs, tot=tot)


# ------------------------------------------------------------- oportunidades
@bp.route("/oportunidades", methods=["GET", "POST"])
@equipe_obrigatoria
def oportunidades():
    db = get_db()
    if request.method == "POST":
        cfg = _cfg()
        try:
            salvo = json.loads(g.escritorio["config"] or "{}")
        except ValueError:
            salvo = {}
        padrao = nx.config(None)  # já com a alíquota oficial sincronizada
        for k in ("h1", "h2", "h3", "h4", "h5", "valor_hora", "min_nota", "cbs", "ibs"):
            if k in request.form:
                v = _f(k, cfg[k], 0, 1e7)
                if k in ("cbs", "ibs") and abs(v - padrao[k]) < 1e-9:
                    salvo.pop(k, None)  # igual ao oficial: continua acompanhando as atualizações
                else:
                    salvo[k] = v
        cfg.update(salvo)
        db.execute("UPDATE escritorios SET config=? WHERE id=?", (json.dumps(salvo), g.escritorio["id"]))
        registrar("config_reforma", json.dumps(cfg), g.escritorio["id"], g.usuario["id"])
        db.commit()
        flash("Valores salvos.", "ok")
        volta = request.form.get("voltar") or ""
        return redirect(volta if volta.startswith("/") and not volta.startswith("//") else url_for("gestao.oportunidades"))
    cfg = _cfg()
    nome = g.escritorio["nome_exibicao"] or g.escritorio["nome"]
    lista = []
    for e in db.execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (g.escritorio["id"],)):
        s = nx.oportunidades(db, e, cfg)
        if s:
            lista.append({"e": e, "s": s, "total": sum(x["valor"] for x in s), "proposta": nx.proposta(e, s, nome),
                          "whatsapp": link_whatsapp(nx.proposta(e, s, nome))})
    lista.sort(key=lambda x: -x["total"])
    notas_mes = db.execute("""SELECT COUNT(*) FROM notas WHERE escritorio_id=? AND criado_em >= date('now','-30 days')""",
                           (g.escritorio["id"],)).fetchone()[0]
    qtd = int(_f("notas", max(notas_mes, 500), 0, 1e8))
    horas = qtd * cfg["min_nota"] / 60
    return render_template("oportunidades.html", lista=lista, cfg=cfg, servicos=nx.SERVICOS,
                           total=sum(x["total"] for x in lista), qtd=qtd, horas=horas,
                           economia=horas * 0.85 * cfg["valor_hora"])


# ------------------------------------------------------------- ferramentas
ABAS = [("sped", "Simulação pelo SPED"), ("preco", "Precificação"), ("simples", "Simples: dentro ou fora do DAS"),
        ("split", "Split payment e caixa")]


# ------------------------------------------------------------- nichos (página de apresentação)
@bp.get("/setores")
@bp.get("/nichos")
def nichos():
    """O que o Zaltrix faz em cada tipo de empresa. Aberta também sem login, para apresentar a contadores."""
    lista = nx.lista()
    n = nx.nicho(request.args.get("n") or lista[0]["id"])
    cfg = nx.config(g.escritorio) if g.get("escritorio") is not None else dict(nx.CONFIG_PADRAO)
    tipicos = {}
    for x in lista:
        s = nx.simulacao({"nicho": x["id"], "faturamento": 100000}, cfg)
        tipicos[x["id"]] = s
    carteira, contagem = [], {}
    if g.get("escritorio") is not None and not g.get("empresa_restrita"):
        for e in get_db().execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (g.escritorio["id"],)):
            nid = nx.nicho_padrao(e)
            contagem[nid] = contagem.get(nid, 0) + 1
            if nid == n["id"]:
                carteira.append(e)
    mods = nx.modulos()
    pitch = (f"Olá! A reforma tributária muda o imposto de {n['nome'].lower()}: {n['tratamento'].lower()}. "
             f"{n['dores'][0]} e {n['dores'][1].lower()} são os pontos que mais preocupam. "
             f"O Zaltrix resolve com {', '.join(mods[k]['nome'] for k in n['solucoes'][:3])}, "
             "e mostra quanto o imposto muda até 2033. Posso te mostrar em 10 minutos?")
    return render_template("nichos.html", lista=lista, n=n, modulos=mods, tipico=tipicos[n["id"]], tipicos=tipicos,
                           carteira=carteira, contagem=contagem, pitch=pitch, pitch_wa=link_whatsapp(pitch))


@bp.route("/ferramentas", methods=["GET", "POST"])
@equipe_obrigatoria
def ferramentas():
    aba = request.values.get("aba", "sped")
    if aba == "nichos":
        return redirect(url_for("gestao.nichos"))
    if aba not in dict(ABAS):
        aba = "sped"
    cfg = _cfg()
    db = get_db()
    ctx = {"aba": aba, "abas": ABAS, "cfg": cfg}
    if aba == "sped":
        resumos = []
        if request.method == "POST" and request.form.get("acao") == "aplicar":
            return _aplicar_sped(db)
        if request.method == "POST":
            textos = []
            if request.form.get("acao") == "exemplo":
                textos = list(exemplo())
            for f in request.files.getlist("arquivos"):
                if f and f.filename:
                    dados = f.read(60 * 1024 * 1024)
                    textos.append(dados.decode("latin-1", errors="replace"))
            lidos, erros = [], []
            for t in textos:
                try:
                    lidos.append(ler_sped(t))
                except SpedInvalido as ex:
                    erros.append(str(ex))
            for m in erros[:3]:
                flash(m, "erro")
            resumos = juntar(lidos)
        empresas = {r["cnpj"]: r for r in db.execute("SELECT id, cnpj, razao_social FROM empresas WHERE escritorio_id=?",
                                                     (g.escritorio["id"],))}
        ctx.update(resumos=[{"r": r, "v": r.valores(), "empresa": empresas.get(r.cnpj)} for r in resumos])
    elif aba == "preco":
        p = {"custo": _f("custo", 100), "imp": _f("imp", 18, 0, 95), "margem": _f("margem", 20, 0, 95),
             "reducao": _f("reducao", 0, 0, 100), "credito": _f("credito", 0, 0, 100)}
        ctx.update(p=p, r=nx.calc_preco(p["custo"], p["imp"], p["margem"], p["reducao"], p["credito"], cfg))
    elif aba == "simples":
        p = {"fat": _f("fat", 80000), "pj": _f("pj", 60, 0, 100), "aliq": _f("aliq", 10, 0, 40),
             "parte": _f("parte", 40, 0, 100), "compras": _f("compras", 40, 0, 100), "reducao": _f("reducao", 0, 0, 100)}
        ctx.update(p=p, r=nx.calc_simples(p["fat"], p["pj"], p["aliq"], p["parte"], p["compras"], p["reducao"], cfg))
    elif aba == "split":
        p = {"fat": _f("fat", 200000), "el": _f("el", 80, 0, 100), "aliq": _f("aliq", round(cfg["cbs"] + cfg["ibs"], 1), 0, 60),
             "dias": _f("dias", 35, 0, 120)}
        ctx.update(p=p, r=nx.calc_split(p["fat"], p["el"], p["aliq"], p["dias"]))
    else:
        nid = request.args.get("n", "varejo")
        ctx.update(nichos=nx.lista(), n=nx.nicho(nid), modulos=nx.modulos())
    return render_template("ferramentas.html", **ctx)


def _aplicar_sped(db):
    cnpj = so_digitos(request.form.get("cnpj", ""))
    valores = {k: _f(k) for k in ("faturamento", "compras_pct", "icms_iss_pct", "pis_cofins_pct") if request.form.get(k)}
    e = db.execute("SELECT * FROM empresas WHERE escritorio_id=? AND cnpj=?", (g.escritorio["id"], cnpj)).fetchone()
    if e is None:
        qtd = db.execute("SELECT COUNT(*) FROM empresas WHERE escritorio_id=?", (g.escritorio["id"],)).fetchone()[0]
        if len(cnpj) != 14:
            flash("CNPJ inválido no SPED.", "erro")
            return redirect(url_for("gestao.ferramentas", aba="sped"))
        if qtd >= g.escritorio["limite_cnpjs"]:
            flash(f"Seu plano permite {g.escritorio['limite_cnpjs']} empresas. Fale com o suporte para ampliar.", "erro")
            return redirect(url_for("gestao.ferramentas", aba="sped"))
        regime = "real" if request.form.get("tem_contrib") else "presumido"
        eid = db.execute("INSERT INTO empresas (escritorio_id, cnpj, razao_social, regime, uf) VALUES (?,?,?,?,?)",
                         (g.escritorio["id"], cnpj, (request.form.get("nome") or "Empresa")[:200], regime,
                          (request.form.get("uf") or "")[:2].upper())).lastrowid
        flash("Empresa cadastrada pelo SPED. Confira o setor e o regime.", "ok")
    else:
        eid = e["id"]
        flash("Simulação atualizada com o SPED.", "ok")
    if valores:
        cols = ", ".join(f"{k}=?" for k in valores)
        db.execute(f"UPDATE empresas SET {cols} WHERE id=?", (*valores.values(), eid))
    registrar("sped_aplicado", cnpj, g.escritorio["id"], g.usuario["id"])
    db.commit()
    return redirect(url_for("gestao.reforma", eid=eid))


# ------------------------------------------------------------- atualizações automáticas
@bp.route("/atualizacoes", methods=["GET", "POST"])
@login_obrigatorio
def atualizacoes():
    from flask import current_app
    from .alertas import criar_alerta
    from .atualizacao import disparar_se_preciso
    from .db import parametro
    db = get_db()
    admin = bool(g.usuario["superadmin"])
    if request.method == "POST":
        if not admin:
            abort(403, "Somente a equipe da plataforma aprova atualizações.")
        acao = request.form.get("acao")
        if acao == "rodar":
            r = disparar_se_preciso(current_app._get_current_object(), forcar=True)
            flash("Rotina iniciada: sincronização com a Receita, reconferência, tarefas e radar da legislação. "
                  "Atualize a página em alguns segundos." if r == "iniciada" else "A rotina já está rodando.", "ok")
        else:
            aid = request.form.get("id", type=int)
            item = db.execute("SELECT * FROM atualizacoes WHERE id=?", (aid,)).fetchone()
            if item and acao == "aprovar":
                db.execute("UPDATE atualizacoes SET status='aprovada', aprovado_por=?, aprovado_em=datetime('now') WHERE id=?",
                           (g.usuario["id"], aid))
                if item["tipo"] == "lei":
                    for e in db.execute("SELECT id FROM escritorios").fetchall():
                        criar_alerta(db, e["id"], "regra", "Novidade da reforma: " + item["titulo"][:150],
                                     (item["detalhe"] or "") + (f" Fonte: {item['fonte']}." if item["fonte"] else ""),
                                     "/atualizacoes")
                registrar("aprovar_atualizacao", item["titulo"], None, g.usuario["id"])
                flash("Aprovada" + (" e enviada a todos os escritórios." if item["tipo"] == "lei" else "."), "ok")
            elif item and acao == "descartar":
                db.execute("UPDATE atualizacoes SET status='descartada', aprovado_por=?, aprovado_em=datetime('now') WHERE id=?",
                           (g.usuario["id"], aid))
                flash("Descartada.", "ok")
        db.commit()
        return redirect(url_for("gestao.atualizacoes"))
    novidades = db.execute("SELECT * FROM atualizacoes WHERE tipo='lei' AND status='aprovada' ORDER BY id DESC LIMIT 30").fetchall()
    historico = db.execute("""SELECT * FROM atualizacoes WHERE tipo!='lei' AND status IN ('aplicada','aprovada')
                              ORDER BY id DESC LIMIT 60""").fetchall()
    pendentes = db.execute("SELECT * FROM atualizacoes WHERE status='pendente' ORDER BY id DESC").fetchall() if admin else []
    info = {k: parametro(k) for k in ("sincronizacao_em", "sincronizacao_status", "sincronizacao_erros", "regras_atualizadas_em",
                                      "calculadora_versao", "rotina_em", "radar_em", "cbs_referencia")}
    import os
    return render_template("atualizacoes.html", novidades=novidades, historico=historico, pendentes=pendentes, info=info,
                           admin=admin, tem_ia=bool(os.environ.get("ANTHROPIC_API_KEY")))
