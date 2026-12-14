"""Telas de emissão de NF-e / NFC-e."""
from __future__ import annotations

import json
from datetime import datetime

from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for

from . import emissao as em
from .auth import equipe_obrigatoria, login_obrigatorio
from .db import get_db, referencia, registrar
from .servicos import ErroEnvio, _aprovados, processar_envio
from .web import _empresa

bp = Blueprint("emissao", __name__)


def _cclass_validos(db) -> dict:
    return {r["cclasstrib"]: r["cst"] for r in db.execute("SELECT cclasstrib, cst FROM ref_cclasstrib")}


def _emissao(emid: int):
    r = get_db().execute("SELECT * FROM emissoes WHERE id=? AND escritorio_id=?", (emid, g.escritorio["id"])).fetchone()
    if r is None or (g.get("empresa_restrita") and r["empresa_id"] != g.empresa_restrita):
        abort(404, "Nota não encontrada.")
    return r


def _focus(cfg: dict, ambiente: str):
    token = cfg.get("token_producao") if ambiente == "producao" else cfg.get("token_homologacao")
    return em.Focus(ambiente, token, transporte=current_app.config.get("FOCUS_TRANSPORTE"))


def _atualizar(db, emid: int, novo: dict):
    if not novo:
        return
    cols = ", ".join(f"{k}=?" for k in novo)
    db.execute(f"UPDATE emissoes SET {cols}, atualizado_em=datetime('now') WHERE id=?", (*novo.values(), emid))


def _evento(db, r, tipo: str, texto: str, extra: dict | None = None):
    eventos = json.loads(r["eventos"] or "[]")
    eventos.append({"tipo": tipo, "texto": texto, "em": datetime.now(em.BRASILIA).strftime("%d/%m/%Y %H:%M"),
                    **(extra or {})})
    db.execute("UPDATE emissoes SET eventos=? WHERE id=?", (json.dumps(eventos, ensure_ascii=False), r["id"]))


def _importar_xml(db, r) -> None:
    """Nota autorizada: baixa o XML oficial e coloca na auditoria (notas de saída)."""
    if r["status"] != "autorizada" or r["nota_id"] or r["ambiente"] == "simulacao":
        return
    empresa = db.execute("SELECT * FROM empresas WHERE id=?", (r["empresa_id"],)).fetchone()
    cfg = em.carregar_config(db, empresa)
    try:
        xml = r["xml"]
        if not xml:
            xml, _ = _focus(cfg, r["ambiente"]).baixar(r["caminho_xml"])
            db.execute("UPDATE emissoes SET xml=? WHERE id=?", (xml, r["id"]))
            db.commit()
        if r["ambiente"] != "producao":
            return  # notas de homologação não entram na auditoria
        processar_envio(db, referencia(), r["escritorio_id"], r["usuario_id"], f"NFe{r['chave'] or r['ref']}.xml",
                        bytes(xml), empresa_id=r["empresa_id"], origem="emissao",
                        usar_ia=current_app.config["USAR_IA"])
        from .fiscal.parser import ler_nota
        chave = ler_nota(bytes(xml)).chave or r["chave"]
        n = db.execute("SELECT id FROM notas WHERE empresa_id=? AND chave=?", (r["empresa_id"], chave)).fetchone()
        if n:
            db.execute("UPDATE emissoes SET nota_id=? WHERE id=?", (n["id"], r["id"]))
            db.commit()
    except (em.ErroEmissao, ErroEnvio) as e:
        db.rollback()
        current_app.logger.warning("XML da emissão %s não importado: %s", r["id"], e)


def _consultar(db, r):
    """Pergunta à Focus como está a nota (quando ainda está processando)."""
    if r["status"] != "processando" or r["ambiente"] == "simulacao":
        return r
    empresa = db.execute("SELECT * FROM empresas WHERE id=?", (r["empresa_id"],)).fetchone()
    try:
        st, js = _focus(em.carregar_config(db, empresa), r["ambiente"]).consultar(r["ref"], r["modelo"])
    except em.ErroEmissao as e:
        flash(str(e), "erro")
        return r
    if st == 404:
        return r
    _atualizar(db, r["id"], em.aplicar_resposta(dict(r), st, js))
    db.commit()
    r = db.execute("SELECT * FROM emissoes WHERE id=?", (r["id"],)).fetchone()
    if r["status"] == "autorizada":
        _importar_xml(db, r)
    elif r["status"] in ("erro", "denegada"):
        from .alertas import criar_alerta
        criar_alerta(db, r["escritorio_id"], "emissao", f"Nota rejeitada pela SEFAZ ({r['dest_nome'] or 'consumidor'})",
                     r["mensagem"] or "", f"/emissoes/{r['id']}", r["empresa_id"])
        db.commit()
    return db.execute("SELECT * FROM emissoes WHERE id=?", (r["id"],)).fetchone()


# ---------------------------------------------------------------- escolher empresa
@bp.get("/emitir")
@login_obrigatorio
def escolher():
    if g.empresa_restrita:
        return redirect(url_for("emissao.nova", eid=g.empresa_restrita))
    db = get_db()
    empresas = db.execute("""SELECT e.*, c.ambiente,
                             (SELECT COUNT(*) FROM emissoes x WHERE x.empresa_id=e.id AND x.status='autorizada') emitidas
                             FROM empresas e LEFT JOIN emissao_config c ON c.empresa_id=e.id
                             WHERE e.escritorio_id=? ORDER BY e.razao_social""", (g.escritorio["id"],)).fetchall()
    if len(empresas) == 1:
        return redirect(url_for("emissao.nova", eid=empresas[0]["id"]))
    return render_template("emissao_escolher.html", empresas=empresas, ambientes=em.AMBIENTES)


# ---------------------------------------------------------------- configuração
@bp.route("/empresas/<int:eid>/emissao/configurar", methods=["GET", "POST"])
@equipe_obrigatoria
def configurar(eid):
    e = _empresa(eid)
    db = get_db()
    cfg = em.carregar_config(db, e)
    if request.method == "POST":
        f = request.form
        dados = {k: v for k, v in cfg.items() if k not in ("ambiente", "token_homologacao", "token_producao")}
        for k in ("natureza_operacao", "cfop", "icms_situacao", "icms_aliquota", "icms_origem", "pis_situacao",
                  "pis_aliquota", "cofins_situacao", "cofins_aliquota", "presenca_comprador", "forma_pagamento",
                  "informacoes_adicionais", "modelo"):
            if f.get(k) is not None:
                dados[k] = f.get(k, "").strip()
        dados["informar_ibscbs"] = f.get("informar_ibscbs") == "1" or e["regime"] != "simples"
        dados["captura_automatica"] = f.get("captura_automatica") == "1"
        dados["ciencia_automatica"] = f.get("ciencia_automatica") == "1"
        erro = None
        try:
            for k in ("icms_aliquota", "pis_aliquota", "cofins_aliquota"):
                v = em.dec(dados[k])
                if v < 0 or v > 100:
                    raise em.ErroEmissao("As alíquotas precisam estar entre 0 e 100.")
                dados[k] = str(v)
            if len(em.digitos(dados["cfop"])) != 4:
                raise em.ErroEmissao("O CFOP padrão precisa ter 4 dígitos (ex.: 5102).")
            validas = em.ICMS_SIMPLES if e["regime"] == "simples" else em.ICMS_NORMAL
            if dados["icms_situacao"] not in validas:
                raise em.ErroEmissao("Escolha a situação do ICMS na lista.")
            ambiente = f.get("ambiente", "simulacao")
            if ambiente not in em.AMBIENTES:
                raise em.ErroEmissao("Escolha o ambiente.")
            if ambiente == "producao" and not e["uf"]:
                raise em.ErroEmissao("Cadastre a UF da empresa antes de emitir em produção.")
            tok_h = f.get("token_homologacao", "").strip() or None
            tok_p = f.get("token_producao", "").strip() or None
            if f.get("apagar_tokens"):
                tok_h = tok_p = ""
                ambiente = "simulacao"
            if dados["captura_automatica"] and not (tok_p or cfg.get("token_producao")) and not f.get("apagar_tokens"):
                raise em.ErroEmissao("A busca automática na SEFAZ usa o token de produção da Focus NFe. Cole o token para ligar.")
            if f.get("apagar_tokens"):
                dados["captura_automatica"] = False
            em.salvar_config(db, e, g.escritorio["id"], ambiente, dados, tok_h, tok_p)
        except em.ErroEmissao as ex:
            erro = str(ex)
        if erro:
            flash(erro, "erro")
            cfg.update(dados)
        else:
            registrar("config_emissao", f"{e['cnpj']} {ambiente}", g.escritorio["id"], g.usuario["id"])
            db.commit()
            flash("Configuração de emissão salva.", "ok")
            return redirect(url_for("emissao.lista", eid=eid))
    return render_template("emissao_config.html", e=e, cfg=cfg, ambientes=em.AMBIENTES, mascarar=em.mascarar,
                           icms=em.ICMS_SIMPLES if e["regime"] == "simples" else em.ICMS_NORMAL,
                           formas=em.FORMAS_PAGAMENTO)


@bp.post("/empresas/<int:eid>/emissao/testar")
@equipe_obrigatoria
def testar_conexao(eid):
    """Confere se o token responde, consultando uma referência que não existe (a Focus responde 404)."""
    e = _empresa(eid)
    db = get_db()
    cfg = em.carregar_config(db, e)
    amb = request.form.get("ambiente", "homologacao")
    try:
        st, js = _focus(cfg, amb).consultar("zaltrix-teste-conexao", "55")
        if st in (200, 404, 422):
            flash(f"Conexão com a Focus NFe ({em.AMBIENTES[amb]}) funcionando.", "ok")
        else:
            flash(f"A Focus NFe respondeu com o código {st}: {em.mensagem_erro(js)}", "erro")
    except em.ErroEmissao as ex:
        flash(str(ex), "erro")
    return redirect(url_for("emissao.configurar", eid=eid))


# ---------------------------------------------------------------- lista
@bp.get("/empresas/<int:eid>/notas-emitidas")
@login_obrigatorio
def lista(eid):
    e = _empresa(eid)
    db = get_db()
    for r in db.execute("SELECT * FROM emissoes WHERE empresa_id=? AND status='processando' ORDER BY id DESC LIMIT 5",
                        (eid,)).fetchall():
        _consultar(db, r)
    status = request.args.get("status", "")
    filtros, params = ["empresa_id=?"], [eid]
    if status in em.STATUS:
        filtros.append("status=?")
        params.append(status)
    notas = db.execute(f"SELECT * FROM emissoes WHERE {' AND '.join(filtros)} ORDER BY id DESC LIMIT 300", params).fetchall()
    tot = db.execute("""SELECT COUNT(*) n, COALESCE(SUM(status='autorizada'),0) aut, COALESCE(SUM(status='erro'),0) err,
                        COALESCE(SUM(CASE WHEN status='autorizada' THEN valor_total END),0) valor,
                        COALESCE(SUM(CASE WHEN status='autorizada' THEN v_cbs END),0) cbs,
                        COALESCE(SUM(CASE WHEN status='autorizada' THEN v_ibs END),0) ibs
                        FROM emissoes WHERE empresa_id=?""", (eid,)).fetchone()
    cfg = em.carregar_config(db, e)
    return render_template("emissao_lista.html", e=e, notas=notas, tot=tot, cfg=cfg, status=status,
                           rotulos=em.STATUS, ambientes=em.AMBIENTES)


# ---------------------------------------------------------------- nova nota
def _contexto_form(db, e, cfg):
    produtos = [dict(codigo=r["codigo"], descricao=r["descricao"] or "", ncm=r["ncm"] or "", ean=r["ean"] or "",
                     cclass=r["cclasstrib_aprovado"] or "", aprovado=r["status"] == "aprovado")
                for r in db.execute("""SELECT codigo, descricao, ncm, ean, status, cclasstrib_aprovado FROM produtos
                                       WHERE empresa_id=? ORDER BY ocorrencias DESC LIMIT 3000""", (e["id"],))]
    precos, clientes = {}, {}
    for r in db.execute("SELECT formulario FROM emissoes WHERE empresa_id=? AND status IN ('autorizada','simulada') "
                        "ORDER BY id DESC LIMIT 200", (e["id"],)):
        try:
            f = json.loads(r["formulario"] or "{}")
        except ValueError:
            continue
        for it in f.get("itens", []):
            precos.setdefault(it.get("codigo"), it.get("valor_unitario"))
        doc = em.digitos(f.get("dest_doc"))
        if doc and doc not in clientes:
            clientes[doc] = {k: f.get(k, "") for k in f if k.startswith("dest_")}
    for p in produtos:
        p["preco"] = precos.get(p["codigo"], "")
    opcoes = db.execute("SELECT cclasstrib, cst, descricao FROM ref_cclasstrib ORDER BY cclasstrib").fetchall()
    return dict(produtos=produtos, clientes=list(clientes.values()), opcoes=opcoes, formas=em.FORMAS_PAGAMENTO,
                fretes=em.MODALIDADES_FRETE, ufs=em.UFS, ambientes=em.AMBIENTES)


@bp.route("/empresas/<int:eid>/emitir", methods=["GET", "POST"])
@login_obrigatorio
def nova(eid):
    e = _empresa(eid)
    db = get_db()
    cfg = em.carregar_config(db, e)
    ctx = _contexto_form(db, e, cfg)

    if request.method == "GET":
        dados = {"modelo": cfg.get("modelo", "55"), "natureza_operacao": cfg["natureza_operacao"],
                 "forma_pagamento": cfg["forma_pagamento"], "modalidade_frete": "9", "dest_uf": e["uf"] or "",
                 "informacoes": cfg.get("informacoes_adicionais", ""), "itens": []}
        de = request.args.get("de", "")
        if de.isdigit():
            base = _emissao(int(de))
            if base["empresa_id"] == eid and base["formulario"]:
                dados = json.loads(base["formulario"])
        return render_template("emissao_nova.html", e=e, cfg=cfg, d=dados, doc=None, achados=[], bloqueia=False, **ctx)

    dados = em.ler_formulario(request.form)
    ref = referencia()
    aprovados = _aprovados(db, eid)
    try:
        doc = em.montar_documento(dados, e, cfg, ref, aprovados, _cclass_validos(db),
                                  usar_ia=current_app.config["USAR_IA"])
    except em.ErroEmissao as ex:
        flash(str(ex), "erro")
        return render_template("emissao_nova.html", e=e, cfg=cfg, d=dados, doc=None, achados=[], bloqueia=True, **ctx), 400
    achados, bloqueia = em.conferir(doc, ref, aprovados)

    if request.form.get("acao") != "emitir" or bloqueia:
        if request.form.get("acao") == "emitir" and bloqueia:
            flash("A nota não foi enviada: corrija os pontos marcados em vermelho.", "erro")
        return render_template("emissao_nova.html", e=e, cfg=cfg, d=dados, doc=doc, achados=achados,
                               bloqueia=bloqueia, **ctx), (400 if bloqueia and request.form.get("acao") == "emitir" else 200)

    ambiente = cfg["ambiente"]
    payload = em.payload_focus(doc)
    referencia_nota = em.nova_ref(g.escritorio["id"], eid)
    emid = db.execute(
        """INSERT INTO emissoes (escritorio_id, empresa_id, ref, modelo, ambiente, status, dest_doc, dest_nome,
           valor_total, v_cbs, v_ibs, formulario, payload, usuario_id, mensagem)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (g.escritorio["id"], eid, referencia_nota, doc.modelo, ambiente,
         "simulada" if ambiente == "simulacao" else "processando", doc.dest["doc"], doc.dest["nome"],
         float(doc.total), float(doc.v_cbs), float(doc.v_ibs), json.dumps(dados, ensure_ascii=False),
         json.dumps(payload, ensure_ascii=False), g.usuario["id"], None)).lastrowid

    if ambiente == "simulacao":
        num = db.execute("SELECT COUNT(*) FROM emissoes WHERE empresa_id=? AND ambiente='simulacao'", (eid,)).fetchone()[0]
        _atualizar(db, emid, {"numero": str(num), "serie": "0", "xml": em.xml_previa(doc, num),
                              "mensagem": "Simulação: a nota foi calculada e conferida, mas não foi enviada à SEFAZ."})
        registrar("emitir_simulacao", referencia_nota, g.escritorio["id"], g.usuario["id"])
        db.commit()
        flash("Nota simulada com sucesso. Para emitir de verdade, configure a Focus NFe em Configurar emissão.", "ok")
        return redirect(url_for("emissao.ver", emid=emid))

    db.commit()
    try:
        st, js = _focus(cfg, ambiente).emitir(referencia_nota, doc.modelo, payload)
        novo = em.aplicar_resposta({"status": "processando"}, st, js)
    except em.ErroEmissao as ex:
        novo = {"status": "erro", "mensagem": str(ex)}
    _atualizar(db, emid, novo)
    registrar("emitir_nota", f"{referencia_nota} {novo.get('status')}", g.escritorio["id"], g.usuario["id"])
    db.commit()
    r = db.execute("SELECT * FROM emissoes WHERE id=?", (emid,)).fetchone()
    if r["status"] == "autorizada":
        _importar_xml(db, r)
        flash("Nota autorizada pela SEFAZ.", "ok")
    elif r["status"] == "processando":
        flash("Nota enviada. A SEFAZ está processando; esta tela atualiza sozinha.", "ok")
    else:
        flash("A nota foi rejeitada. Veja o motivo abaixo, corrija e emita de novo.", "erro")
    return redirect(url_for("emissao.ver", emid=emid))


# ---------------------------------------------------------------- detalhe e ações
@bp.get("/emissoes/<int:emid>")
@login_obrigatorio
def ver(emid):
    db = get_db()
    r = _consultar(db, _emissao(emid))
    if r["status"] == "autorizada" and not r["nota_id"] and r["ambiente"] == "producao":
        _importar_xml(db, r)
        r = db.execute("SELECT * FROM emissoes WHERE id=?", (emid,)).fetchone()
    e = _empresa(r["empresa_id"])
    form = json.loads(r["formulario"] or "{}")
    payload = json.loads(r["payload"] or "{}")
    return render_template("emissao_ver.html", r=r, e=e, form=form, itens=payload.get("items", []),
                           eventos=json.loads(r["eventos"] or "[]"), rotulos=em.STATUS, ambientes=em.AMBIENTES,
                           formas=em.FORMAS_PAGAMENTO)


@bp.post("/emissoes/<int:emid>/atualizar")
@login_obrigatorio
def atualizar(emid):
    _consultar(get_db(), _emissao(emid))
    return redirect(url_for("emissao.ver", emid=emid))


@bp.post("/emissoes/<int:emid>/cancelar")
@login_obrigatorio
def cancelar(emid):
    db = get_db()
    r = _emissao(emid)
    just = " ".join(request.form.get("justificativa", "").split())
    if r["status"] not in ("autorizada", "simulada"):
        flash("Só dá para cancelar nota autorizada.", "erro")
    elif not 15 <= len(just) <= 255:
        flash("Escreva o motivo do cancelamento com 15 a 255 letras.", "erro")
    elif r["ambiente"] == "simulacao":
        db.execute("UPDATE emissoes SET status='cancelada', atualizado_em=datetime('now') WHERE id=?", (emid,))
        _evento(db, r, "cancelamento", f"Cancelada (simulação): {just}")
        db.commit()
        flash("Nota simulada cancelada.", "ok")
    else:
        e = _empresa(r["empresa_id"])
        try:
            st, js = _focus(em.carregar_config(db, e), r["ambiente"]).cancelar(r["ref"], r["modelo"], just)
        except em.ErroEmissao as ex:
            flash(str(ex), "erro")
            return redirect(url_for("emissao.ver", emid=emid))
        if js.get("status") == "cancelado":
            db.execute("UPDATE emissoes SET status='cancelada', atualizado_em=datetime('now') WHERE id=?", (emid,))
            _evento(db, r, "cancelamento", f"Cancelada na SEFAZ: {just}",
                    {"xml": js.get("caminho_xml_cancelamento")})
            if r["nota_id"]:
                db.execute("DELETE FROM notas WHERE id=? AND empresa_id=?", (r["nota_id"], r["empresa_id"]))
            registrar("cancelar_nota", r["ref"], g.escritorio["id"], g.usuario["id"])
            db.commit()
            flash("Nota cancelada na SEFAZ. Ela saiu da auditoria.", "ok")
        else:
            flash("A SEFAZ não aceitou o cancelamento: " + em.mensagem_erro(js), "erro")
    return redirect(url_for("emissao.ver", emid=emid))


@bp.post("/emissoes/<int:emid>/carta-correcao")
@login_obrigatorio
def carta_correcao(emid):
    db = get_db()
    r = _emissao(emid)
    texto = " ".join(request.form.get("correcao", "").split())
    if r["modelo"] != "55" or r["status"] != "autorizada" or r["ambiente"] == "simulacao":
        flash("Carta de correção só vale para NF-e autorizada na SEFAZ.", "erro")
    elif not 15 <= len(texto) <= 1000:
        flash("Escreva a correção com 15 a 1000 letras.", "erro")
    else:
        e = _empresa(r["empresa_id"])
        try:
            st, js = _focus(em.carregar_config(db, e), r["ambiente"]).carta_correcao(r["ref"], texto)
        except em.ErroEmissao as ex:
            flash(str(ex), "erro")
            return redirect(url_for("emissao.ver", emid=emid))
        if js.get("status") == "autorizado":
            _evento(db, r, "carta_correcao", texto, {"pdf": js.get("caminho_pdf_carta_correcao"),
                                                     "xml": js.get("caminho_xml_carta_correcao")})
            db.commit()
            flash("Carta de correção registrada na SEFAZ.", "ok")
        else:
            flash("A SEFAZ não aceitou a carta de correção: " + em.mensagem_erro(js), "erro")
    return redirect(url_for("emissao.ver", emid=emid))


def _baixar(r, caminho, nome, tipo_padrao):
    db = get_db()
    e = _empresa(r["empresa_id"])
    try:
        dados, tipo = _focus(em.carregar_config(db, e), r["ambiente"]).baixar(caminho)
    except em.ErroEmissao as ex:
        flash(str(ex), "erro")
        return redirect(url_for("emissao.ver", emid=r["id"]))
    tipo = (tipo or tipo_padrao).split(";")[0]
    disp = "inline" if tipo in ("application/pdf", "text/html") else "attachment"
    return Response(dados, mimetype=tipo, headers={"Content-Disposition": f'{disp}; filename="{nome}"'})


@bp.get("/emissoes/<int:emid>/xml")
@login_obrigatorio
def baixar_xml(emid):
    r = _emissao(emid)
    nome = f"{'PREVIA-' if r['ambiente'] == 'simulacao' else ''}NFe{r['chave'] or r['ref']}.xml"
    if r["xml"]:
        return Response(bytes(r["xml"]), mimetype="application/xml",
                        headers={"Content-Disposition": f'attachment; filename="{nome}"'})
    if r["caminho_xml"]:
        return _baixar(r, r["caminho_xml"], nome, "application/xml")
    abort(404, "XML ainda não disponível.")


@bp.get("/emissoes/<int:emid>/danfe")
@login_obrigatorio
def danfe(emid):
    r = _emissao(emid)
    if not r["caminho_danfe"]:
        abort(404, "DANFE ainda não disponível.")
    return _baixar(r, r["caminho_danfe"], f"DANFE-{r['chave'] or r['ref']}.pdf", "application/pdf")


@bp.get("/emissoes/<int:emid>/evento/<int:k>")
@login_obrigatorio
def evento_pdf(emid, k):
    r = _emissao(emid)
    eventos = json.loads(r["eventos"] or "[]")
    if not 0 <= k < len(eventos) or not eventos[k].get("pdf"):
        abort(404)
    return _baixar(r, eventos[k]["pdf"], f"carta-correcao-{r['chave']}.pdf", "application/pdf")
