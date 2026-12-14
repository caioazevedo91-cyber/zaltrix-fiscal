"""Telas do Zaltrix Perfumaria."""
from __future__ import annotations

import io

from flask import Blueprint, Response, flash, g, redirect, render_template, request, url_for

from . import perfumaria as pf
from .auth import login_obrigatorio
from .db import get_db, referencia, registrar
from .web import _empresa

bp = Blueprint("perfumaria", __name__)

SEVERIDADES = {"critico": "Erro crítico", "atencao": "Atenção", "info": "Sugestão", "ok": "Certo"}


def _base(db, eans: list[str]) -> dict:
    eans = [e for e in eans if e]
    if not eans:
        return {}
    out = {}
    for i in range(0, len(eans), 500):
        parte = eans[i:i + 500]
        for r in db.execute(f"SELECT * FROM perfumaria_base WHERE ean IN ({','.join('?' * len(parte))})", parte):
            out[r["ean"]] = dict(r)
    return out


def _analisar_empresa(db, e, ref=None):
    ref = ref or referencia()
    meta = e["margem_perfumaria"] if e["margem_perfumaria"] is not None else 30.0
    itens = db.execute("SELECT * FROM perfumaria_itens WHERE empresa_id=? ORDER BY descricao LIMIT 20000",
                       (e["id"],)).fetchall()
    base = _base(db, [i["ean"] for i in itens])
    out = []
    for it in itens:
        a = pf.analisar(it["descricao"], it["ncm"] or "", it["cest"] or "", it["ean"] or "", ref, e["regime"],
                        it["custo"], it["preco"], meta, base.get(it["ean"]), it["cclass_atual"] or "")
        out.append((it, a))
    return out, meta


@bp.get("/empresas/<int:eid>/perfumaria")
@login_obrigatorio
def painel(eid):
    e = _empresa(eid)
    db = get_db()
    tudo, meta = _analisar_empresa(db, e)
    contagem = {k: 0 for k in SEVERIDADES}
    for _, a in tudo:
        contagem[a.pior] += 1
    grupo, sev, q = request.args.get("grupo", ""), request.args.get("sev", ""), pf.normalizar(request.args.get("q", ""))
    filtrado = [(i, a) for i, a in tudo
                if (not grupo or (a.categoria and a.categoria.grupo == grupo))
                and (not sev or a.pior == sev)
                and (not q or q in pf.normalizar(i["descricao"]) or q in (i["ean"] or "") or q in (i["codigo"] or ""))]
    ordem = {"critico": 0, "atencao": 1, "info": 2, "ok": 3}
    filtrado.sort(key=lambda x: (ordem[x[1].pior], x[0]["descricao"]))
    por_grupo = {}
    for _, a in tudo:
        gname = a.categoria.grupo if a.categoria else "Não identificado"
        por_grupo[gname] = por_grupo.get(gname, 0) + 1
    reducao = sum(1 for _, a in tudo if a.cclasstrib == "200035")
    zero = sum(1 for _, a in tudo if a.cclasstrib == "200013")
    mono = sum(1 for _, a in tudo if a.monofasico)
    return render_template("perfumaria.html", e=e, linhas=filtrado[:400], total=len(tudo), filtrados=len(filtrado),
                           contagem=contagem, grupos=pf.GRUPOS, por_grupo=sorted(por_grupo.items(), key=lambda x: -x[1]),
                           grupo=grupo, sev=sev, q=request.args.get("q", ""), meta=meta, severidades=SEVERIDADES,
                           reducao=reducao, zero=zero, mono=mono, fmt_ncm=pf.fmt_ncm)


@bp.post("/empresas/<int:eid>/perfumaria/importar")
@login_obrigatorio
def importar(eid):
    e = _empresa(eid)
    db = get_db()
    f = request.files.get("planilha")
    if not f or not f.filename:
        flash("Escolha a planilha de produtos (.xlsx ou .csv).", "erro")
        return redirect(url_for("perfumaria.painel", eid=eid))
    try:
        itens = pf.ler_planilha(f.filename, f.read())
    except pf.PlanilhaInvalida as ex:
        flash(str(ex), "erro")
        return redirect(url_for("perfumaria.painel", eid=eid))
    so_perf = request.form.get("so_perfumaria") == "1"
    n = ignorados = 0
    for it in itens:
        if so_perf and not pf.eh_perfumaria(it["ncm"], it["descricao"]):
            ignorados += 1
            continue
        db.execute("""INSERT INTO perfumaria_itens (escritorio_id, empresa_id, codigo, ean, descricao, ncm, cest, custo, preco,
                      estoque, origem, atualizado_em) VALUES (?,?,?,?,?,?,?,?,?,?,'planilha',datetime('now'))
                      ON CONFLICT(empresa_id, codigo) DO UPDATE SET ean=excluded.ean, descricao=excluded.descricao,
                      ncm=excluded.ncm, cest=excluded.cest, custo=COALESCE(excluded.custo, custo),
                      preco=COALESCE(excluded.preco, preco), estoque=COALESCE(excluded.estoque, estoque),
                      aprovado=0, atualizado_em=excluded.atualizado_em""",
                   (g.escritorio["id"], eid, it["codigo"][:60], it["ean"], it["descricao"], it["ncm"], it["cest"],
                    it["custo"], it["preco"], it["estoque"]))
        n += 1
    registrar("perfumaria_importar", f"{e['cnpj']} {n} itens", g.escritorio["id"], g.usuario["id"])
    db.commit()
    flash(f"{n} produto(s) de perfumaria importado(s)" + (f"; {ignorados} de outras seções ignorado(s)" if ignorados else "") + ".", "ok")
    return redirect(url_for("perfumaria.painel", eid=eid))


@bp.post("/empresas/<int:eid>/perfumaria/das-notas")
@login_obrigatorio
def das_notas(eid):
    """Traz para a análise os produtos de perfumaria que já apareceram nas notas da empresa."""
    e = _empresa(eid)
    db = get_db()
    n = 0
    for p in db.execute("SELECT codigo, ean, descricao, ncm, cclasstrib_usado FROM produtos WHERE empresa_id=?", (eid,)):
        if not pf.eh_perfumaria(p["ncm"] or "", p["descricao"] or ""):
            continue
        db.execute("""INSERT INTO perfumaria_itens (escritorio_id, empresa_id, codigo, ean, descricao, ncm, origem, cclass_atual, atualizado_em)
                      VALUES (?,?,?,?,?,?,'notas',?,datetime('now'))
                      ON CONFLICT(empresa_id, codigo) DO UPDATE SET cclass_atual=excluded.cclass_atual,
                      ean=COALESCE(perfumaria_itens.ean, excluded.ean), ncm=COALESCE(perfumaria_itens.ncm, excluded.ncm)""",
                   (g.escritorio["id"], eid, p["codigo"], pf.digitos(p["ean"]) or None, p["descricao"] or p["codigo"],
                    pf.digitos(p["ncm"]), p["cclasstrib_usado"]))
        n += 1
    db.commit()
    flash(f"{n} produto(s) de perfumaria trazido(s) das notas da empresa." if n else
          "Nenhum produto de perfumaria nas notas desta empresa ainda. Importe a planilha do sistema da loja.", "ok")
    return redirect(url_for("perfumaria.painel", eid=eid))


@bp.post("/empresas/<int:eid>/perfumaria/aprovar")
@login_obrigatorio
def aprovar(eid):
    """Aceita as sugestões (NCM, CEST, descrição) dos itens marcados e alimenta a base compartilhada."""
    e = _empresa(eid)
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()][:2000]
    if not ids:
        flash("Marque os produtos que quer aprovar.", "erro")
        return redirect(request.referrer or url_for("perfumaria.painel", eid=eid))
    ref = referencia()
    meta = e["margem_perfumaria"] if e["margem_perfumaria"] is not None else 30.0
    itens = db.execute(f"SELECT * FROM perfumaria_itens WHERE empresa_id=? AND id IN ({','.join('?' * len(ids))})",
                       (eid, *ids)).fetchall()
    base = _base(db, [i["ean"] for i in itens])
    n = 0
    for it in itens:
        a = pf.analisar(it["descricao"], it["ncm"] or "", it["cest"] or "", it["ean"] or "", ref, e["regime"],
                        it["custo"], it["preco"], meta, base.get(it["ean"]))
        if a.categoria is None:
            continue
        ncm = a.ncm_sugerido or it["ncm"]
        cest = pf.digitos(a.cest_sugerido) or it["cest"]
        db.execute("""UPDATE perfumaria_itens SET ncm=?, cest=?, descricao=?, cclass_atual=?, aprovado=1,
                      atualizado_em=datetime('now') WHERE id=?""",
                   (ncm, cest, a.descricao_padrao[:200], a.cclasstrib, it["id"]))
        if it["ean"] and pf.ean_valido(it["ean"]):
            db.execute("""INSERT INTO perfumaria_base (ean, descricao, marca, categoria, ncm, cest, aprovacoes, atualizado_em)
                          VALUES (?,?,?,?,?,?,1,datetime('now'))
                          ON CONFLICT(ean) DO UPDATE SET descricao=excluded.descricao, marca=excluded.marca,
                          categoria=excluded.categoria, ncm=excluded.ncm, cest=excluded.cest,
                          aprovacoes=perfumaria_base.aprovacoes+1, atualizado_em=excluded.atualizado_em""",
                       (it["ean"], a.descricao_padrao[:200], a.marca, a.categoria.chave, ncm, a.cest_sugerido))
        # a classificação aprovada passa a valer na auditoria das notas
        db.execute("""UPDATE produtos SET status='aprovado', cst_aprovado=?, cclasstrib_aprovado=?, aprovado_por=?,
                      aprovado_em=datetime('now') WHERE empresa_id=? AND codigo=?""",
                   (a.cst, a.cclasstrib, g.usuario["id"], eid, it["codigo"]))
        n += 1
    registrar("perfumaria_aprovar", f"{e['cnpj']} {n} itens", g.escritorio["id"], g.usuario["id"])
    db.commit()
    flash(f"{n} produto(s) aprovado(s). NCM, CEST e descrição foram corrigidos e a classificação do IBS/CBS "
          "passa a valer na conferência das notas.", "ok")
    return redirect(request.referrer or url_for("perfumaria.painel", eid=eid))


@bp.post("/empresas/<int:eid>/perfumaria/margem")
@login_obrigatorio
def margem(eid):
    _empresa(eid)
    try:
        v = float(request.form.get("margem", "30").replace(",", "."))
        if not 0 <= v < 95:
            raise ValueError
    except ValueError:
        flash("Margem inválida (use um número entre 0 e 95).", "erro")
        return redirect(url_for("perfumaria.painel", eid=eid))
    db = get_db()
    db.execute("UPDATE empresas SET margem_perfumaria=? WHERE id=?", (v, eid))
    db.commit()
    flash(f"Meta de margem da perfumaria: {v:.0f}%.", "ok")
    return redirect(url_for("perfumaria.painel", eid=eid))


@bp.post("/empresas/<int:eid>/perfumaria/limpar")
@login_obrigatorio
def limpar(eid):
    _empresa(eid)
    db = get_db()
    db.execute("DELETE FROM perfumaria_itens WHERE empresa_id=?", (eid,))
    db.commit()
    flash("Lista de perfumaria apagada. A base compartilhada continua.", "ok")
    return redirect(url_for("perfumaria.painel", eid=eid))


@bp.get("/empresas/<int:eid>/perfumaria.xlsx")
@login_obrigatorio
def exportar(eid):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    e = _empresa(eid)
    tudo, meta = _analisar_empresa(get_db(), e)
    wb = Workbook()
    ws = wb.active
    ws.title = "Perfumaria corrigida"
    cab = ["Código", "EAN", "Descrição atual", "Descrição padronizada", "Marca", "Conteúdo", "Grupo", "Categoria",
           "NCM atual", "NCM correto", "CEST atual", "CEST correto", "PIS/Cofins monofásico", "CST IBS/CBS",
           "cClassTrib", "Tratamento na reforma", "Custo", "Preço", "Margem %", f"Preço p/ margem de {meta:.0f}%",
           "Situação", "O que corrigir"]
    ws.append(cab)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3A5F")
    for it, a in tudo:
        ws.append([it["codigo"], it["ean"] or "", it["descricao"], a.descricao_padrao, a.marca, a.conteudo,
                   a.categoria.grupo if a.categoria else "", a.categoria.nome if a.categoria else "",
                   pf.fmt_ncm(it["ncm"] or ""), pf.fmt_ncm(a.ncm_sugerido), pf.fmt_cest(it["cest"] or ""), a.cest_sugerido,
                   "Sim" if a.monofasico else "Não", a.cst, a.cclasstrib, a.tratamento, it["custo"], it["preco"],
                   a.margem, a.preco_sugerido, SEVERIDADES[a.pior],
                   " | ".join(p.texto for p in a.problemas if p.severidade != "info")])
    for col, larg in zip("ABCDEFGHIJKLMNOPQRSTUV", (14, 15, 38, 38, 14, 10, 16, 30, 12, 12, 11, 11, 12, 10, 11, 26, 9, 9, 9, 12, 12, 70)):
        ws.column_dimensions[col].width = larg
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="perfumaria_{e["cnpj"]}.xlsx"'})


@bp.get("/empresas/<int:eid>/perfumaria/fornecedores")
@login_obrigatorio
def fornecedores(eid):
    """Confere a classificação de IBS/CBS que os fornecedores mandam nas notas de perfumaria."""
    e = _empresa(eid)
    db = get_db()
    ref = referencia()
    linhas = db.execute("""SELECT n.id nota_id, n.numero, n.emissao, n.emit_nome, n.emit_cnpj, i.codigo, i.ean, i.descricao,
                           i.ncm, i.cclasstrib, i.v_prod FROM itens i JOIN notas n ON n.id=i.nota_id
                           WHERE n.empresa_id=? AND n.tipo='entrada' ORDER BY n.emissao DESC LIMIT 20000""", (eid,)).fetchall()
    achados, por_forn = [], {}
    for r in linhas:
        if not pf.eh_perfumaria(r["ncm"] or "", r["descricao"] or ""):
            continue
        a = pf.analisar(r["descricao"] or "", r["ncm"] or "", "", r["ean"] or "", ref, e["regime"])
        veio = r["cclasstrib"] or ""
        if not veio or veio == a.cclasstrib or a.categoria is None:
            continue
        if veio in ("200035", "200013") and a.cclasstrib == "000001":
            sev, txt = "critico", "Fornecedor aplicou redução que o produto não tem: o crédito de IBS/CBS pode ser glosado."
        elif a.cclasstrib in ("200035", "200013") and veio == "000001":
            sev, txt = "atencao", f"Produto com {a.tratamento.lower()}, mas a nota veio com alíquota cheia: preço de compra mais alto."
        else:
            sev, txt = "atencao", f"Classificação {veio} diferente da esperada ({a.cclasstrib})."
        achados.append({"r": r, "a": a, "sev": sev, "txt": txt})
        f = por_forn.setdefault(r["emit_cnpj"] or "?", {"nome": r["emit_nome"] or "Fornecedor", "n": 0, "critico": 0})
        f["n"] += 1
        f["critico"] += sev == "critico"
    return render_template("perfumaria_fornecedores.html", e=e, achados=achados[:500], total=len(achados),
                           por_forn=sorted(por_forn.items(), key=lambda x: -x[1]["n"]), fmt_ncm=pf.fmt_ncm)


@bp.route("/perfumaria/consulta", methods=["GET", "POST"])
@login_obrigatorio
def consulta():
    """Consulta rápida de um produto: digite o nome (e o NCM/EAN, se tiver)."""
    a = None
    d = {k: (request.values.get(k) or "").strip() for k in ("descricao", "ncm", "cest", "ean")}
    if d["descricao"]:
        base = _base(get_db(), [pf.digitos(d["ean"])]).get(pf.digitos(d["ean"]))
        a = pf.analisar(d["descricao"], d["ncm"], d["cest"], d["ean"], referencia(), None, base=base)
    return render_template("perfumaria_consulta.html", a=a, d=d, fmt_ncm=pf.fmt_ncm, severidades=SEVERIDADES)
