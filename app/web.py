"""Telas principais: painel, empresas, envio de notas, produtos e relatórios."""
from __future__ import annotations

import io
import json
import re
import secrets
from datetime import datetime

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request,
                   url_for)
from werkzeug.security import generate_password_hash

from .auth import senha_provisoria, EMAIL_RE, dono_obrigatorio, equipe_obrigatoria, login_obrigatorio, validar_senha
from . import saude
from .db import get_db, parametro, referencia, registrar
from .fiscal.auditor import FUNDAMENTO, REGRAS
from .fiscal.simulador import Premissas, simular
from .relatorios import csv_correcao, excel_achados, excel_produtos, pdf_empresa
from .servicos import ErroEnvio, processar_envio, reauditar_empresa, so_digitos

bp = Blueprint("web", __name__)
POR_PAGINA = 50


def _empresa(eid: int):
    e = get_db().execute("SELECT * FROM empresas WHERE id=? AND escritorio_id=?",
                         (eid, g.escritorio["id"])).fetchone()
    if e is None or (g.get("empresa_restrita") and e["id"] != g.empresa_restrita):
        abort(404, "Empresa não encontrada.")
    return e


def _arquivo(nome, dados, tipo):
    return Response(dados, mimetype=tipo,
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@bp.get("/")
def inicio():
    if g.get("usuario"):
        return redirect(url_for("web.painel"))
    from .planos import PLANOS, PRECO_CNPJ_EXTRA
    return render_template("inicio.html", planos=PLANOS, preco_extra=PRECO_CNPJ_EXTRA)


@bp.get("/painel")
@login_obrigatorio
def painel():
    if g.empresa_restrita:
        return redirect(url_for("web.empresa", eid=g.empresa_restrita))
    db = get_db()
    esc = g.escritorio["id"]
    empresas = db.execute("""
        SELECT e.*, COUNT(n.id) notas, COALESCE(SUM(n.status='critico'),0) criticas,
               COALESCE(SUM(n.status='atencao'),0) atencao, MAX(n.emissao) ultima,
               (SELECT COUNT(*) FROM produtos p WHERE p.empresa_id=e.id AND p.status='pendente') pendentes
        FROM empresas e LEFT JOIN notas n ON n.empresa_id=e.id
        WHERE e.escritorio_id=? GROUP BY e.id ORDER BY criticas DESC, e.razao_social""", (esc,)).fetchall()
    tot = {
        "empresas": len(empresas),
        "notas": sum(e["notas"] for e in empresas),
        "criticas": sum(e["criticas"] for e in empresas),
        "atencao": sum(e["atencao"] for e in empresas),
        "pendentes": sum(e["pendentes"] for e in empresas),
    }
    lotes = db.execute("""SELECT l.*, e.razao_social FROM lotes l LEFT JOIN empresas e ON e.id=l.empresa_id
                          WHERE l.escritorio_id=? ORDER BY l.id DESC LIMIT 5""", (esc,)).fetchall()
    notas_saude = saude.lista_por_empresa(db, [e["id"] for e in empresas])
    validas = [v["nota"] for v in notas_saude.values() if v["nota"] is not None]
    tot["saude"] = round(sum(validas) / len(validas)) if validas else None
    from .automacoes import dias_sem_envio
    dias = {e["id"]: dias_sem_envio(e["ultima"]) for e in empresas}
    from .gestao import agenda, total_oportunidades
    return render_template("painel.html", empresas=empresas, tot=tot, lotes=lotes, saude=notas_saude,
                           dias=dias, faixa=saude.faixa, agenda=agenda(db, esc),
                           oport=total_oportunidades(db, g.escritorio, empresas), hoje=datetime.now().date().isoformat(),
                           regras_em=parametro("regras_atualizadas_em"))


# ---------------------------------------------------------------- empresas
@bp.route("/empresas/nova", methods=["GET", "POST"])
@equipe_obrigatoria
def empresa_nova():
    d = {k: request.form.get(k, "").strip() for k in ("cnpj", "razao_social", "regime", "uf", "segmento", "nicho")}
    if request.method == "POST":
        cnpj = so_digitos(d["cnpj"])
        db = get_db()
        qtd = db.execute("SELECT COUNT(*) FROM empresas WHERE escritorio_id=?", (g.escritorio["id"],)).fetchone()[0]
        erro = None
        if len(cnpj) not in (11, 14):
            erro = "Informe um CNPJ com 14 dígitos (ou CPF com 11)."
        elif not d["razao_social"]:
            erro = "Informe a razão social."
        elif d["regime"] not in ("simples", "presumido", "real"):
            erro = "Escolha o regime tributário."
        elif qtd >= g.escritorio["limite_cnpjs"]:
            erro = f"Seu plano permite {g.escritorio['limite_cnpjs']} empresas. Fale com o suporte para ampliar."
        elif db.execute("SELECT 1 FROM empresas WHERE escritorio_id=? AND cnpj=?", (g.escritorio["id"], cnpj)).fetchone():
            erro = "Esta empresa já está cadastrada."
        if erro:
            flash(erro, "erro")
            return render_template("empresa_form.html", d=d, nova=True, nichos=_nichos()), 400
        from . import nichos as nx
        n = nx.nicho(d["nicho"] or ("farmacia" if d["segmento"] == "farmacia" else "varejo"))
        eid = db.execute("INSERT INTO empresas (escritorio_id, cnpj, razao_social, regime, uf, segmento, nicho) VALUES (?,?,?,?,?,?,?)",
                         (g.escritorio["id"], cnpj, d["razao_social"], d["regime"], d["uf"].upper()[:2],
                          "farmacia" if n["id"] == "farmacia" else "geral", n["id"])).lastrowid
        db.commit()
        flash("Empresa cadastrada. Agora envie as notas dela.", "ok")
        return redirect(url_for("web.empresa", eid=eid))
    return render_template("empresa_form.html", d=d, nova=True, nichos=_nichos())


@bp.route("/empresas/importar", methods=["GET", "POST"])
@equipe_obrigatoria
def empresas_importar():
    """Cadastra a carteira inteira de uma vez a partir de uma planilha (Excel ou CSV)."""
    import json as _json
    from . import importar as imp
    db = get_db()
    esc = g.escritorio
    usados = db.execute("SELECT COUNT(*) FROM empresas WHERE escritorio_id=?", (esc["id"],)).fetchone()[0]
    if request.method == "POST" and request.form.get("acao") == "confirmar":
        reg = db.execute("SELECT * FROM importacoes WHERE id=? AND escritorio_id=? AND concluida=0",
                         (int(request.form.get("importacao", 0) or 0), esc["id"])).fetchone()
        if reg is None:
            flash("Esta importação já foi concluída ou expirou. Envie a planilha de novo.", "erro")
            return redirect(url_for("web.empresas_importar"))
        res = _json.loads(reg["dados"])
        vaga = max(0, esc["limite_cnpjs"] - usados)
        feitas = 0
        for e in res["novas"][:vaga]:
            cur = db.execute("""INSERT OR IGNORE INTO empresas (escritorio_id, cnpj, razao_social, regime, uf, segmento, nicho)
                                VALUES (?,?,?,?,?,?,?)""",
                             (esc["id"], e["cnpj"], e["razao_social"], e["regime"], e["uf"],
                              "farmacia" if e["nicho"] == "farmacia" else "geral", e["nicho"]))
            feitas += cur.rowcount
        db.execute("UPDATE importacoes SET concluida=1 WHERE id=?", (reg["id"],))
        registrar("importar_empresas", f"{feitas} empresas de {reg['arquivo']}", esc["id"], g.usuario["id"])
        db.commit()
        sobra = len(res["novas"]) - min(len(res["novas"]), vaga)
        msg = f"{feitas} empresas cadastradas."
        if sobra:
            msg += f" {sobra} ficaram de fora porque o plano permite {esc['limite_cnpjs']} empresas. Fale com o suporte para ampliar."
        flash(msg, "ok" if not sobra else "erro")
        return redirect(url_for("web.painel"))
    if request.method == "POST":
        arq = request.files.get("planilha")
        if not arq or not arq.filename:
            flash("Escolha a planilha (.xlsx ou .csv).", "erro")
            return redirect(url_for("web.empresas_importar"))
        try:
            linhas = imp.ler_planilha(arq.filename, arq.read())
            existentes = {r[0] for r in db.execute("SELECT cnpj FROM empresas WHERE escritorio_id=?", (esc["id"],))}
            res = imp.analisar(linhas, {n["id"] for n in _nichos()}, existentes,
                               request.form.get("regime_padrao", "simples"), request.form.get("uf_padrao", "").upper())
        except ValueError as ex:
            flash(str(ex), "erro")
            return redirect(url_for("web.empresas_importar"))
        except Exception:
            current_app.logger.exception("importar planilha")
            flash("Não consegui ler essa planilha. Salve como .xlsx ou .csv e tente de novo.", "erro")
            return redirect(url_for("web.empresas_importar"))
        db.execute("DELETE FROM importacoes WHERE escritorio_id=? AND (concluida=1 OR criado_em < datetime('now','-1 day'))", (esc["id"],))
        iid = db.execute("INSERT INTO importacoes (escritorio_id, usuario_id, arquivo, dados) VALUES (?,?,?,?)",
                         (esc["id"], g.usuario["id"], arq.filename[:200], _json.dumps(res))).lastrowid
        db.commit()
        nomes = {n["id"]: n["nome"] for n in _nichos()}
        resumo_setor = {}
        for e in res["novas"]:
            resumo_setor[nomes.get(e["nicho"], e["nicho"])] = resumo_setor.get(nomes.get(e["nicho"], e["nicho"]), 0) + 1
        return render_template("importar.html", res=res, importacao=iid, arquivo=arq.filename, nomes=nomes,
                               vaga=max(0, esc["limite_cnpjs"] - usados),
                               resumo_setor=sorted(resumo_setor.items(), key=lambda x: -x[1]))
    return render_template("importar.html", res=None, usados=usados)


@bp.get("/empresas/importar/modelo.xlsx")
@equipe_obrigatoria
def empresas_importar_modelo():
    from . import importar as imp
    return Response(imp.modelo_xlsx(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=modelo-carteira-zaltrix.xlsx"})


@bp.route("/empresas/<int:eid>/editar", methods=["GET", "POST"])
@equipe_obrigatoria
def empresa_editar(eid):
    e = _empresa(eid)
    if request.method == "POST":
        if request.form.get("acao") == "excluir":
            if g.usuario["papel"] != "dono":
                abort(403, "Somente o dono da conta pode excluir empresas.")
            db = get_db()
            db.execute("DELETE FROM empresas WHERE id=?", (eid,))
            registrar("excluir_empresa", e["cnpj"], g.escritorio["id"], g.usuario["id"])
            db.commit()
            flash("Empresa e todos os dados dela foram excluídos.", "ok")
            return redirect(url_for("web.painel"))
        regime = request.form.get("regime")
        nome = request.form.get("razao_social", "").strip()
        if regime not in ("simples", "presumido", "real") or not nome:
            flash("Preencha a razão social e o regime.", "erro")
        else:
            db = get_db()
            from . import nichos as nx
            n = nx.nicho(request.form.get("nicho") or ("farmacia" if request.form.get("segmento") == "farmacia" else nx.nicho_padrao(e)))
            db.execute("UPDATE empresas SET razao_social=?, regime=?, uf=?, segmento=?, nicho=? WHERE id=?",
                       (nome, regime, request.form.get("uf", "").upper()[:2],
                        "farmacia" if n["id"] == "farmacia" else "geral", n["id"], eid))
            db.commit()
            if regime != e["regime"]:
                reauditar_empresa(db, referencia(), eid)
            flash("Dados atualizados.", "ok")
            return redirect(url_for("web.empresa", eid=eid))
    from . import nichos as nx
    return render_template("empresa_form.html", d=dict(e, nicho=nx.nicho_padrao(e)), nova=False, empresa=e, nichos=_nichos())


def _nichos():
    from . import nichos as nx
    return nx.lista()


@bp.get("/empresas/<int:eid>")
@login_obrigatorio
def empresa(eid):
    e = _empresa(eid)
    db = get_db()
    status = request.args.get("status", "")
    tipo = request.args.get("tipo", "")
    busca = request.args.get("q", "").strip()
    pagina = max(int(request.args.get("p", 1) or 1), 1)
    filtros, params = ["empresa_id=?"], [eid]
    if status in ("ok", "atencao", "critico"):
        filtros.append("status=?")
        params.append(status)
    if tipo in ("saida", "entrada"):
        filtros.append("tipo=?")
        params.append(tipo)
    if busca:
        filtros.append("(numero LIKE ? OR chave LIKE ? OR dest_nome LIKE ? OR emit_nome LIKE ?)")
        params += [f"%{busca}%"] * 4
    where = " AND ".join(filtros)
    total = db.execute(f"SELECT COUNT(*) FROM notas WHERE {where}", params).fetchone()[0]
    notas = db.execute(f"SELECT * FROM notas WHERE {where} ORDER BY emissao DESC, id DESC LIMIT ? OFFSET ?",
                       params + [POR_PAGINA, (pagina - 1) * POR_PAGINA]).fetchall()
    resumo = db.execute("""SELECT COUNT(*) n, COALESCE(SUM(status='ok'),0) ok, COALESCE(SUM(status='atencao'),0) at,
                           COALESCE(SUM(status='critico'),0) cr, SUM(valor_total) valor, SUM(v_cbs) cbs, SUM(v_ibs) ibs
                           FROM notas WHERE empresa_id=?""", (eid,)).fetchone()
    top = db.execute("""SELECT a.regra, COUNT(DISTINCT a.nota_id) notas, MAX(a.severidade='critico') crit FROM achados a
                        JOIN notas n ON n.id=a.nota_id WHERE n.empresa_id=? AND a.severidade!='info'
                        GROUP BY a.regra ORDER BY notas DESC LIMIT 6""", (eid,)).fetchall()
    prod = db.execute("""SELECT COUNT(*) t, COALESCE(SUM(status='aprovado'),0) ap FROM produtos WHERE empresa_id=?""",
                      (eid,)).fetchone()
    s_atual = saude.da_empresa(db, eid)
    hist = saude.historico(db, eid)
    media = saude.media_segmento(db, e["segmento"])
    from .automacoes import mensagem_pedir_xml
    return render_template("empresa.html", e=e, notas=notas, resumo=resumo, top=top, regras=REGRAS, prod=prod,
                           saude=s_atual, historico=hist, media=media, msg_xml=mensagem_pedir_xml(e, resumo),
                           total=total, pagina=pagina, paginas=max((total + POR_PAGINA - 1) // POR_PAGINA, 1),
                           status=status, tipo=tipo, busca=busca)


# ---------------------------------------------------------------- envio
@bp.route("/enviar", methods=["GET", "POST"])
@login_obrigatorio
def enviar():
    db = get_db()
    empresas = db.execute("SELECT id, razao_social, cnpj FROM empresas WHERE escritorio_id=? AND (? IS NULL OR id=?) "
                          "ORDER BY razao_social", (g.escritorio["id"], g.empresa_restrita, g.empresa_restrita)).fetchall()
    if request.method == "POST":
        arquivos = [f for f in request.files.getlist("arquivos") if f and f.filename]
        if not arquivos:
            flash("Escolha pelo menos um arquivo: XML, ZIP, PDF do DANFE ou foto.", "erro")
            return render_template("enviar.html", empresas=empresas), 400
        eid = request.form.get("empresa_id") or None
        eid = int(eid) if eid and eid.isdigit() else None
        if g.empresa_restrita:
            eid = g.empresa_restrita
        ref = referencia()
        ultimo = None
        from .captura import eh_danfe, processar_danfe
        danfes = [f for f in arquivos if eh_danfe(f.filename)]
        xmls = [f for f in arquivos if not eh_danfe(f.filename)]
        try:
            for f in xmls:
                ultimo = processar_envio(db, ref, g.escritorio["id"], g.usuario["id"], f.filename, f.read(),
                                         empresa_id=eid, usar_ia=current_app.config["USAR_IA"])
        except ErroEnvio as ex:
            db.rollback()
            flash(str(ex), "erro")
            return render_template("enviar.html", empresas=empresas), 400
        resultados = [processar_danfe(db, ref, g.escritorio["id"], g.usuario["id"], f.filename, f.read(), eid,
                                      transporte=current_app.config.get("FOCUS_TRANSPORTE"),
                                      usar_ia=current_app.config["USAR_IA"]) for f in danfes[:50]]
        if resultados:
            imp = sum(r.status == "importada" for r in resultados)
            pend = sum(r.status in ("aguardando_xml", "sem_acesso") for r in resultados)
            erros = [r for r in resultados if r.status == "erro"]
            flash(f"DANFEs: {imp} importado(s) com o XML da SEFAZ, {pend} com a chave lida aguardando o XML"
                  + (f", {len(erros)} não lido(s)" if erros else "") + ".", "ok" if not erros else "erro")
            for r in erros[:5]:
                flash(f"{r.arquivo}: {r.mensagem}", "erro")
            for r in [r for r in resultados if r.status != "erro"][:3]:
                if r.status != "importada":
                    flash(f"{r.arquivo}: {r.mensagem}", "ok")
        if len(arquivos) > 1 and ultimo:
            flash(f"{len(xmls)} arquivo(s) XML processado(s). Abaixo, o resultado do último.", "ok")
        if ultimo:
            return redirect(url_for("web.lote", lid=ultimo.lote_id))
        alvo = next((r.empresa_id for r in resultados if r.empresa_id), None)
        if alvo:
            return redirect(url_for("captura.empresa", eid=alvo))
        return render_template("enviar.html", empresas=empresas, selecionada=str(eid or "")), 400
    selecionada = str(g.empresa_restrita) if g.empresa_restrita else request.args.get("empresa", "")
    return render_template("enviar.html", empresas=empresas, selecionada=selecionada)


@bp.get("/lotes/<int:lid>")
@login_obrigatorio
def lote(lid):
    db = get_db()
    l = db.execute("""SELECT l.*, e.razao_social FROM lotes l LEFT JOIN empresas e ON e.id=l.empresa_id
                      WHERE l.id=? AND l.escritorio_id=?""", (lid, g.escritorio["id"])).fetchone()
    if l is None or (g.empresa_restrita and l["empresa_id"] != g.empresa_restrita):
        abort(404)
    empresas = db.execute("""SELECT e.id, e.razao_social, e.cnpj, COUNT(n.id) notas,
                             COALESCE(SUM(n.status='critico'),0) cr, COALESCE(SUM(n.status='atencao'),0) at
                             FROM notas n JOIN empresas e ON e.id=n.empresa_id WHERE n.lote_id=?
                             GROUP BY e.id ORDER BY cr DESC""", (lid,)).fetchall()
    top = db.execute("""SELECT a.regra, COUNT(DISTINCT a.nota_id) notas FROM achados a JOIN notas n ON n.id=a.nota_id
                        WHERE n.lote_id=? AND a.severidade!='info' GROUP BY a.regra ORDER BY notas DESC""",
                     (lid,)).fetchall()
    return render_template("lote.html", l=l, empresas=empresas, top=top, regras=REGRAS,
                           invalidos=json.loads(l["arquivos_invalidos"] or "[]"))


@bp.get("/notas/<int:nid>")
@login_obrigatorio
def nota(nid):
    db = get_db()
    n = db.execute("SELECT * FROM notas WHERE id=? AND escritorio_id=?", (nid, g.escritorio["id"])).fetchone()
    if n is None:
        abort(404)
    itens = db.execute("SELECT * FROM itens WHERE nota_id=? ORDER BY n_item", (nid,)).fetchall()
    achados = db.execute("""SELECT * FROM achados WHERE nota_id=? ORDER BY
                            CASE severidade WHEN 'critico' THEN 0 WHEN 'atencao' THEN 1 ELSE 2 END, n_item""",
                         (nid,)).fetchall()
    por_item = {}
    for a in achados:
        por_item.setdefault(a["n_item"], []).append(a)
    e = _empresa(n["empresa_id"])
    return render_template("nota.html", n=n, itens=itens, achados=achados, por_item=por_item, e=e, regras=REGRAS,
                           fundamentos=FUNDAMENTO, atualizado=parametro("regras_atualizadas_em"))


# ---------------------------------------------------------------- produtos
@bp.get("/empresas/<int:eid>/produtos")
@login_obrigatorio
def produtos(eid):
    e = _empresa(eid)
    db = get_db()
    status = request.args.get("status", "pendente")
    busca = request.args.get("q", "").strip()
    filtros, params = ["empresa_id=?"], [eid]
    if status in ("pendente", "aprovado"):
        filtros.append("status=?")
        params.append(status)
    if status == "divergente":
        filtros.append("status='aprovado' AND (cclasstrib_usado IS NOT cclasstrib_aprovado)")
    if busca:
        filtros.append("(codigo LIKE ? OR descricao LIKE ? OR ncm LIKE ?)")
        params += [f"%{busca}%"] * 3
    lista = db.execute(f"SELECT * FROM produtos WHERE {' AND '.join(filtros)} ORDER BY ocorrencias DESC, descricao LIMIT 500",
                       params).fetchall()
    cont = db.execute("""SELECT COALESCE(SUM(status='pendente'),0) pend, COALESCE(SUM(status='aprovado'),0) ap,
                         COALESCE(SUM(status='aprovado' AND cclasstrib_usado IS NOT cclasstrib_aprovado),0) div,
                         COALESCE(SUM(status='pendente' AND confianca>=0.75),0) confiaveis
                         FROM produtos WHERE empresa_id=?""", (eid,)).fetchone()
    opcoes = db.execute("SELECT * FROM ref_cclasstrib ORDER BY cclasstrib").fetchall()
    return render_template("produtos.html", e=e, lista=lista, cont=cont, status=status, busca=busca, opcoes=opcoes)


@bp.post("/empresas/<int:eid>/produtos/aprovar")
@equipe_obrigatoria
def produtos_aprovar(eid):
    _empresa(eid)
    db = get_db()
    agora = datetime.now().isoformat(timespec="seconds")
    validos = {r["cclasstrib"]: r["cst"] for r in db.execute("SELECT cclasstrib, cst FROM ref_cclasstrib")}
    if request.form.get("lote") == "confiaveis":
        n = db.execute("""UPDATE produtos SET status='aprovado', cst_aprovado=cst_sugerido,
                          cclasstrib_aprovado=cclasstrib_sugerido, aprovado_por=?, aprovado_em=?
                          WHERE empresa_id=? AND status='pendente' AND confianca>=0.75""",
                       (g.usuario["id"], agora, eid)).rowcount
        flash(f"{n} produtos aprovados com a classificação sugerida.", "ok")
    else:
        pid = int(request.form.get("produto_id", 0))
        cclass = request.form.get("cclasstrib", "")
        if cclass not in validos:
            flash("Escolha um cClassTrib da lista.", "erro")
            return redirect(request.referrer or url_for("web.produtos", eid=eid))
        if request.form.get("acao") == "reabrir":
            db.execute("UPDATE produtos SET status='pendente', cst_aprovado=NULL, cclasstrib_aprovado=NULL WHERE id=? AND empresa_id=?",
                       (pid, eid))
        else:
            db.execute("""UPDATE produtos SET status='aprovado', cst_aprovado=?, cclasstrib_aprovado=?, aprovado_por=?,
                          aprovado_em=? WHERE id=? AND empresa_id=?""",
                       (validos[cclass], cclass, g.usuario["id"], agora, pid, eid))
            flash("Produto aprovado.", "ok")
    registrar("aprovar_produtos", str(eid), g.escritorio["id"], g.usuario["id"])
    db.commit()
    reauditar_empresa(db, referencia(), eid)
    return redirect(request.referrer or url_for("web.produtos", eid=eid))


# ---------------------------------------------------------------- arquivos
@bp.get("/empresas/<int:eid>/relatorio.pdf")
@login_obrigatorio
def relatorio_pdf(eid):
    e = _empresa(eid)
    return _arquivo(f"diagnostico_{e['cnpj']}.pdf", pdf_empresa(get_db(), g.escritorio, e), "application/pdf")


@bp.get("/empresas/<int:eid>/produtos.xlsx")
@login_obrigatorio
def produtos_xlsx(eid):
    e = _empresa(eid)
    return _arquivo(f"produtos_{e['cnpj']}.xlsx", excel_produtos(get_db(), eid),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.get("/empresas/<int:eid>/correcao.csv")
@login_obrigatorio
def correcao_csv(eid):
    e = _empresa(eid)
    todos = request.args.get("todos") == "1"
    return _arquivo(f"correcao_cadastro_{e['cnpj']}.csv", csv_correcao(get_db(), eid, not todos), "text/csv")


@bp.get("/empresas/<int:eid>/erros.xlsx")
@login_obrigatorio
def erros_xlsx(eid):
    e = _empresa(eid)
    return _arquivo(f"erros_{e['cnpj']}.xlsx", excel_achados(get_db(), eid),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- simulador
def _numero(v: str) -> float:
    v = (v or "0").strip()
    if "," in v:  # formato brasileiro 1.234,56
        v = v.replace(".", "").replace(",", ".")
    return float(v or 0)


@bp.route("/simulador", methods=["GET", "POST"])
@login_obrigatorio
def simulador():
    campos = ["faturamento_mensal", "compras_creditaveis_mensal", "pis_cofins_pct", "icms_iss_pct",
              "cbs_ref_pct", "ibs_ref_pct", "reducao_media_pct"]
    p = Premissas(faturamento_mensal=100000, compras_creditaveis_mensal=55000)
    if request.method == "POST":
        try:
            p = Premissas(**{c: _numero(request.form.get(c, "0")) for c in campos})
        except ValueError:
            flash("Use apenas números nos campos.", "erro")
    return render_template("simulador.html", p=p, linhas=simular(p))


# ---------------------------------------------------------------- equipe
@bp.route("/equipe", methods=["GET", "POST"])
@equipe_obrigatoria
def equipe():
    db = get_db()
    if request.method == "POST":
        if g.usuario["papel"] != "dono":
            abort(403, "Somente o dono da conta gerencia a equipe.")
        acao = request.form.get("acao")
        if acao == "token":
            db.execute("UPDATE escritorios SET api_token=? WHERE id=?",
                       ("zf_" + secrets.token_urlsafe(32), g.escritorio["id"]))
            flash("Nova chave de API gerada. A anterior parou de funcionar.", "ok")
        elif acao == "webhook":
            url = request.form.get("webhook_url", "").strip()
            if url and not url.startswith("https://"):
                flash("O webhook precisa começar com https://", "erro")
            else:
                db.execute("UPDATE escritorios SET webhook_url=? WHERE id=?", (url or None, g.escritorio["id"]))
                flash("Webhook salvo." if url else "Webhook removido.", "ok")
        elif acao == "marca":
            erro = _salvar_marca(db)
            flash(erro or "Marca atualizada. Ela aparece nas telas e nos relatórios em PDF.", "erro" if erro else "ok")
        elif acao == "nova_senha":
            uid = int(request.form.get("usuario_id", 0))
            alvo = db.execute("SELECT nome FROM usuarios WHERE id=? AND escritorio_id=?", (uid, g.escritorio["id"])).fetchone()
            if alvo is None:
                abort(404)
            provisoria = senha_provisoria()
            db.execute("UPDATE usuarios SET senha_hash=? WHERE id=?", (generate_password_hash(provisoria), uid))
            flash(f"Senha provisória de {alvo['nome']}: {provisoria} — envie por um canal seguro. Ela vale até ser trocada em Minha senha.", "ok")
        elif acao == "remover":
            uid = int(request.form.get("usuario_id", 0))
            if uid == g.usuario["id"]:
                flash("Você não pode remover a si mesmo.", "erro")
            else:
                db.execute("DELETE FROM usuarios WHERE id=? AND escritorio_id=?", (uid, g.escritorio["id"]))
                flash("Usuário removido.", "ok")
        else:
            nome = request.form.get("nome", "").strip()
            email = request.form.get("email", "").strip().lower()
            senha = request.form.get("senha", "")
            erro = None if nome and EMAIL_RE.match(email) else "Preencha nome e e-mail válidos."
            erro = erro or validar_senha(senha)
            if not erro and db.execute("SELECT 1 FROM usuarios WHERE email=?", (email,)).fetchone():
                erro = "Este e-mail já está em uso."
            papel = request.form.get("papel")
            empresa_cliente = None
            if papel == "cliente":
                eid_c = request.form.get("empresa_id", "")
                emp = db.execute("SELECT id FROM empresas WHERE id=? AND escritorio_id=?",
                                 (eid_c if eid_c.isdigit() else 0, g.escritorio["id"])).fetchone()
                if emp is None:
                    erro = erro or "Escolha a empresa que o cliente vai acessar."
                else:
                    empresa_cliente = emp["id"]
            if erro:
                flash(erro, "erro")
            else:
                db.execute("INSERT INTO usuarios (escritorio_id, nome, email, senha_hash, papel, empresa_id) VALUES (?,?,?,?,?,?)",
                           (g.escritorio["id"], nome, email, generate_password_hash(senha),
                            "dono" if papel == "dono" else "cliente" if papel == "cliente" else "membro", empresa_cliente))
                flash(f"{nome} foi adicionado. Envie o endereço do sistema, o e-mail e a senha por um canal seguro.", "ok")
        db.commit()
        return redirect(url_for("web.equipe"))
    membros = db.execute("""SELECT u.*, e.razao_social empresa_nome FROM usuarios u LEFT JOIN empresas e ON e.id=u.empresa_id
                            WHERE u.escritorio_id=? ORDER BY u.empresa_id IS NOT NULL, u.nome""",
                         (g.escritorio["id"],)).fetchall()
    uso = db.execute("SELECT COUNT(*) FROM empresas WHERE escritorio_id=?", (g.escritorio["id"],)).fetchone()[0]
    empresas = db.execute("SELECT id, razao_social FROM empresas WHERE escritorio_id=? ORDER BY razao_social",
                          (g.escritorio["id"],)).fetchall()
    return render_template("equipe.html", membros=membros, uso=uso, empresas=empresas)


# ---------------------------------------------------------------- marca branca
COR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _salvar_marca(db) -> str | None:
    nome = request.form.get("nome_exibicao", "").strip()[:60] or None
    cor = request.form.get("cor", "").strip() or None
    if cor and not COR_RE.match(cor):
        return "Cor inválida. Use o formato #1F4E79."
    logo, tipo = g.escritorio["logo"], g.escritorio["logo_tipo"]
    if request.form.get("remover_logo"):
        logo, tipo = None, None
    f = request.files.get("logo")
    if f and f.filename:
        dados = f.read()
        if len(dados) > 1024 * 1024:
            return "O logo precisa ter menos de 1 MB."
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(dados))
            img.load()
            img = img.convert("RGBA")
            img.thumbnail((480, 160))
            saida = io.BytesIO()
            img.save(saida, "PNG")
            logo, tipo = saida.getvalue(), "image/png"
        except Exception:
            return "Não consegui ler a imagem. Envie um arquivo PNG ou JPG."
    db.execute("UPDATE escritorios SET nome_exibicao=?, cor=?, logo=?, logo_tipo=? WHERE id=?",
               (nome, cor, logo, tipo, g.escritorio["id"]))
    return None


@bp.get("/marca/logo")
@login_obrigatorio
def marca_logo():
    if not g.escritorio["logo"]:
        abort(404)
    return Response(g.escritorio["logo"], mimetype=g.escritorio["logo_tipo"] or "image/png",
                    headers={"Cache-Control": "private, max-age=300"})
