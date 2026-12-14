"""Central da Farmácia no Zaltrix Fiscal: Hoje, Preços (CMED), Estoque e validade, Compras, Clientes e Rede."""
from __future__ import annotations

import io
from datetime import date

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .auth import login_obrigatorio
from .db import definir_parametro, get_db, registrar
from .farma import cmed as cm
from .farma import operacao as op
from .farma import painel as pn
from .farma.clientes import ler_planilha_clientes, link, mensagem, recompras
from .farma.util import PlanilhaInvalida

bp = Blueprint("farma", __name__)


def _lojas():
    db = get_db()
    if g.empresa_restrita:
        return db.execute("SELECT * FROM empresas WHERE id=?", (g.empresa_restrita,)).fetchall()
    return db.execute("SELECT * FROM empresas WHERE escritorio_id=? ORDER BY razao_social", (g.escritorio["id"],)).fetchall()


def _loja(lojas):
    lid = request.values.get("loja", "")
    if lid.isdigit():
        for l in lojas:
            if l["id"] == int(lid):
                return l
        abort(404, "Loja não encontrada.")
    return lojas[0] if lojas else None


@bp.get("/farmacia")
@login_obrigatorio
def hoje():
    lojas = _lojas()
    if not lojas:
        return redirect(url_for("web.empresa_nova"))
    dados = pn.hoje(get_db(), g.escritorio["id"])
    return render_template("farma_hoje.html", **dados, resumo_cmed=cm.resumo(get_db()))


@bp.get("/farma/rede")
@login_obrigatorio
def rede():
    return render_template("farma_rede.html", **pn.rede(get_db(), g.escritorio["id"]))


# ---------------------------------------------------------------- preços
@bp.get("/farma/precos")
@login_obrigatorio
def precos():
    lojas = _lojas()
    loja = _loja(lojas)
    if loja is None:
        return redirect(url_for("web.empresa_nova"))
    db = get_db()
    return render_template("farma_precos.html", lojas=lojas, loja=loja, g_=op.guardiao_precos(db, loja),
                           resumo=cm.resumo(db))


@bp.post("/farma/precos/aliquota")
@login_obrigatorio
def aliquota():
    loja = _loja(_lojas())
    try:
        v = float(request.form.get("aliquota", "").replace(",", "."))
        if not 0 <= v <= 40:
            raise ValueError
    except ValueError:
        flash("Alíquota inválida.", "erro")
        return redirect(url_for("farma.precos", loja=loja["id"]))
    db = get_db()
    db.execute("UPDATE empresas SET aliquota_icms_med=? WHERE id=?", (v, loja["id"]))
    db.commit()
    flash(f"Alíquota de ICMS dos medicamentos de {loja['razao_social']}: {v:g}%.", "ok")
    return redirect(url_for("farma.precos", loja=loja["id"]))


@bp.post("/farma/cmed")
@login_obrigatorio
def cmed_importar():
    """A tabela CMED é única para todos os clientes: só a equipe da plataforma atualiza."""
    if not g.usuario["superadmin"]:
        abort(403, "A tabela CMED é atualizada pela equipe Zaltrix.")
    f = request.files.get("arquivo")
    if not f or not f.filename:
        flash("Escolha o arquivo da CMED (.xls, .xlsx ou .csv).", "erro")
        return redirect(url_for("farma.precos"))
    try:
        linhas = cm.ler_cmed(f.filename, f.read())
    except PlanilhaInvalida as ex:
        flash(str(ex), "erro")
        return redirect(url_for("farma.precos"))
    db = get_db()
    n = cm.gravar(db, linhas)
    definir_parametro("cmed_publicacao", request.form.get("publicacao") or date.today().isoformat(), db)
    definir_parametro("cmed_arquivo", f.filename[:120], db)
    registrar("cmed_importar", f"{n} itens", g.escritorio["id"], g.usuario["id"])
    db.commit()
    flash(f"Tabela CMED atualizada: {n} apresentações com código de barras.", "ok")
    return redirect(url_for("farma.precos"))


# ---------------------------------------------------------------- estoque e validade
@bp.get("/farma/estoque")
@login_obrigatorio
def estoque():
    lojas = _lojas()
    if not lojas:
        return redirect(url_for("web.empresa_nova"))
    db = get_db()
    venc = op.vencimentos(db, g.escritorio["id"], horizonte=int(request.args.get("dias", 90)))
    if g.empresa_restrita:
        venc = [v for v in venc if v["loja"]["id"] == g.empresa_restrita]
    fontes = {l["id"]: (db.execute("SELECT COUNT(*), MAX(atualizado_em) FROM estoque WHERE empresa_id=?", (l["id"],)).fetchone())
              for l in lojas}
    return render_template("farma_estoque.html", lojas=lojas, venc=venc, fontes=fontes,
                           dias=int(request.args.get("dias", 90)),
                           tot={"vencido": sum(v["valor"] for v in venc if v["dias"] < 0),
                                "risco": sum(v["valor"] for v in venc if v["sev"] in ("critico", "atencao") and v["dias"] >= 0),
                                "transferir": sum(1 for v in venc if v["acao"].startswith("Transferir"))})


@bp.post("/farma/estoque/importar")
@login_obrigatorio
def estoque_importar():
    loja = _loja(_lojas())
    f = request.files.get("planilha")
    if not f or not f.filename:
        flash("Escolha a planilha de estoque.", "erro")
        return redirect(url_for("farma.estoque"))
    try:
        itens = op.ler_planilha_estoque(f.filename, f.read())
    except PlanilhaInvalida as ex:
        flash(str(ex), "erro")
        return redirect(url_for("farma.estoque"))
    db = get_db()
    n = op.gravar_estoque(db, g.escritorio["id"], loja["id"], itens)
    registrar("estoque_importar", f"{loja['cnpj']} {n}", g.escritorio["id"], g.usuario["id"])
    db.commit()
    com_val = sum(1 for i in itens if i["validade"])
    flash(f"Estoque de {loja['razao_social']} atualizado: {n} linhas ({com_val} com validade).", "ok")
    return redirect(url_for("farma.estoque"))


# ---------------------------------------------------------------- compras
@bp.get("/farma/compras")
@login_obrigatorio
def compras():
    lojas = _lojas()
    loja = _loja(lojas)
    if loja is None:
        return redirect(url_for("web.empresa_nova"))
    db = get_db()
    dias_alvo = max(3, min(90, int(request.args.get("cobertura", 15) or 15)))
    rep = op.reposicao(db, loja, dias_alvo=dias_alvo)
    alertas = op.alertas_compra(db, g.escritorio["id"])
    if g.empresa_restrita:
        alertas = [a for a in alertas if a["r"]["empresa_id"] == g.empresa_restrita]
    economia = 0.0
    precos = op.precos_distribuidores(db, g.escritorio["id"])
    for r in rep:
        forn = precos.get(r["chave"], {})
        if r["sugestao"] and len(forn) > 1:
            economia += (max(f["preco"] for f in forn.values()) - min(f["preco"] for f in forn.values())) * r["sugestao"]
    return render_template("farma_compras.html", lojas=lojas, loja=loja, rep=rep, alertas=alertas[:200],
                           dias_alvo=dias_alvo, economia=economia,
                           rupturas=sum(1 for r in rep if r["ruptura"]), itens_compra=sum(1 for r in rep if r["sugestao"]))


@bp.get("/farma/compras/pedido.xlsx")
@login_obrigatorio
def pedido():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    loja = _loja(_lojas())
    dias_alvo = max(3, min(90, int(request.args.get("cobertura", 15) or 15)))
    rep = [r for r in op.reposicao(get_db(), loja, dias_alvo=dias_alvo) if r["sugestao"] > 0]
    wb = Workbook()
    wb.remove(wb.active)
    grupos = {}
    for r in rep:
        nome = (r["melhor"]["nome"] if r["melhor"] else "Sem histórico de compra")[:28]
        grupos.setdefault(nome, []).append(r)
    for nome, itens in sorted(grupos.items()):
        ws = wb.create_sheet("".join(c for c in nome if c not in "[]:*?/\\") or "Fornecedor")
        ws.append([f"Pedido de compra — {loja['razao_social']} — cobertura de {dias_alvo} dias"])
        ws["A1"].font = Font(bold=True, size=12)
        ws.append(["EAN / código", "Produto", "Quantidade", "Último preço", "Total estimado", "Estoque", "Venda/dia"])
        for c in ws[2]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="0F5C4D")
        for r in itens:
            preco = r["melhor"]["preco"] if r["melhor"] else None
            ws.append([r["chave"].replace("C:", ""), r["descricao"], r["sugestao"], preco,
                       round(preco * r["sugestao"], 2) if preco else None, round(r["estoque"], 1), round(r["media_dia"], 2)])
        for col, w in zip("ABCDEFG", (16, 46, 11, 12, 14, 9, 9)):
            ws.column_dimensions[col].width = w
    if not grupos:
        wb.create_sheet("Pedido").append(["Nada para comprar com a cobertura escolhida."])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="pedido_{loja["cnpj"]}.xlsx"'})


# ---------------------------------------------------------------- clientes e recompra
@bp.get("/farma/clientes")
@login_obrigatorio
def clientes():
    db = get_db()
    lista = recompras(db, g.escritorio["id"])
    if g.empresa_restrita:
        lista = [r for r in lista if r["empresa_id"] == g.empresa_restrita]
    filtro = request.args.get("status", "lembrar")
    grupos = {"lembrar": ("lembrar_hoje", "atrasado"), "em_breve": ("em_breve",), "sumido": ("sumido",),
              "todos": ("lembrar_hoje", "atrasado", "em_breve", "sumido", "em_dia")}
    mostrar = [r for r in lista if r["status"] in grupos.get(filtro, grupos["lembrar"])]
    farmacia = g.escritorio["nome_exibicao"] or g.escritorio["nome"]
    for r in mostrar:
        r["link"] = link(r, farmacia)
        r["texto"] = mensagem(r, farmacia)
    cont = {k: sum(1 for r in lista if r["status"] in v) for k, v in grupos.items()}
    n_cli = db.execute("SELECT COUNT(*), COALESCE(SUM(aceita_whatsapp),0) FROM clientes WHERE escritorio_id=?",
                       (g.escritorio["id"],)).fetchone()
    return render_template("farma_clientes.html", linhas=mostrar[:400], filtro=filtro, cont=cont, n_cli=n_cli,
                           total=len(lista))


@bp.post("/farma/clientes/importar")
@login_obrigatorio
def clientes_importar():
    f = request.files.get("planilha")
    if not f or not f.filename:
        flash("Escolha a planilha de clientes.", "erro")
        return redirect(url_for("farma.clientes"))
    try:
        itens = ler_planilha_clientes(f.filename, f.read())
    except PlanilhaInvalida as ex:
        flash(str(ex), "erro")
        return redirect(url_for("farma.clientes"))
    db = get_db()
    for c in itens:
        db.execute("""INSERT INTO clientes (escritorio_id, cpf, nome, telefone, aceita_whatsapp) VALUES (?,?,?,?,?)
                      ON CONFLICT(escritorio_id, cpf) DO UPDATE SET nome=COALESCE(NULLIF(excluded.nome,''), nome),
                      telefone=COALESCE(NULLIF(excluded.telefone,''), telefone),
                      aceita_whatsapp=CASE WHEN ? THEN excluded.aceita_whatsapp ELSE aceita_whatsapp END,
                      atualizado_em=datetime('now')""",
                   (g.escritorio["id"], c["cpf"], c["nome"], c["telefone"], c["aceita"], 1 if c["tem_coluna_aceite"] else 0))
    registrar("clientes_importar", str(len(itens)), g.escritorio["id"], g.usuario["id"])
    db.commit()
    aceitam = sum(c["aceita"] for c in itens)
    flash(f"{len(itens)} cliente(s) importado(s); {aceitam} autorizaram mensagens no WhatsApp.", "ok")
    if itens and not itens[0]["tem_coluna_aceite"]:
        flash("A planilha não tem a coluna de autorização (ex.: 'Aceita WhatsApp'). Sem ela, ninguém entra na lista de envio.", "erro")
    return redirect(url_for("farma.clientes"))


@bp.post("/farma/clientes/consentimento")
@login_obrigatorio
def consentimento():
    db = get_db()
    cpf = "".join(c for c in request.form.get("cpf", "") if c.isdigit())
    tel = "".join(c for c in request.form.get("telefone", "") if c.isdigit())
    aceita = 1 if request.form.get("aceita") == "1" else 0
    if len(cpf) != 11:
        flash("CPF inválido.", "erro")
        return redirect(request.referrer or url_for("farma.clientes"))
    db.execute("""INSERT INTO clientes (escritorio_id, cpf, nome, telefone, aceita_whatsapp) VALUES (?,?,?,?,?)
                  ON CONFLICT(escritorio_id, cpf) DO UPDATE SET telefone=COALESCE(NULLIF(excluded.telefone,''), telefone),
                  nome=COALESCE(NULLIF(excluded.nome,''), nome), aceita_whatsapp=excluded.aceita_whatsapp,
                  atualizado_em=datetime('now')""",
               (g.escritorio["id"], cpf, request.form.get("nome", "")[:80], tel, aceita))
    db.commit()
    flash("Cliente atualizado." + (" Autorizou lembretes no WhatsApp." if aceita else " Não recebe lembretes."), "ok")
    return redirect(request.referrer or url_for("farma.clientes"))


@bp.post("/farma/clientes/lembrete")
@login_obrigatorio
def lembrete():
    db = get_db()
    status = "enviado" if request.form.get("acao") == "enviado" else "ignorado"
    db.execute("""INSERT OR REPLACE INTO lembretes (escritorio_id, cpf, ean, data_prevista, status, usuario_id)
                  VALUES (?,?,?,?,?,?)""",
               (g.escritorio["id"], request.form.get("cpf", "")[:11], request.form.get("chave", "")[:40],
                request.form.get("fim", "")[:10], status, g.usuario["id"]))
    db.commit()
    return redirect(request.referrer or url_for("farma.clientes"))


# ================================================================ 5.0: soluções do folheto
from collections import defaultdict as _dd

from .farma import campanhas as cp
from .farma import mercado as mk


def _brl(v):
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def cobrancas_pf(db, escritorio_id, empresa_id=None):
    """Compras acima do PF agrupadas por distribuidor, com o texto pronto para pedir o crédito."""
    grupos = _dd(lambda: {"itens": [], "total": 0.0, "nome": "", "cnpj": ""})
    for a in op.alertas_compra(db, escritorio_id, dias=180):
        if a["tipo"] != "acima_pf" or (empresa_id and a["r"]["empresa_id"] != empresa_id):
            continue
        r = a["r"]
        gr = grupos[r["emit_cnpj"]]
        gr["nome"], gr["cnpj"] = r["emit_nome"], r["emit_cnpj"]
        gr["itens"].append(a)
        gr["total"] += a["excesso"]
    out = []
    for gr in sorted(grupos.values(), key=lambda x: -x["total"]):
        linhas = [f"- NF {a['r']['numero']} de {a['r']['d'][8:10]}/{a['r']['d'][5:7]}: {a['r']['descricao']} — "
                  f"pago {_brl(a['r']['v_unit'])}, PF da CMED {_brl(a['ref'])}, {a['r']['qtd'] or 0:g} un. "
                  f"= {_brl(a['excesso'])} a mais" for a in gr["itens"][:40]]
        gr["texto"] = (f"Olá, equipe {gr['nome']}.\n\nConferindo nossas notas de compra, encontramos itens faturados acima do "
                       f"preço fábrica (PF) publicado pela CMED/Anvisa, que é o preço máximo permitido para venda "
                       f"às farmácias:\n\n" + "\n".join(linhas) +
                       f"\n\nTotal cobrado a mais: {_brl(gr['total'])}.\nPedimos a emissão de nota de crédito/abatimento "
                       f"no próximo pedido. Ficamos à disposição para conferir juntos.\n\nObrigado!")
        out.append(gr)
    return out


@bp.get("/farma/cobrancas")
@login_obrigatorio
def cobrancas():
    db = get_db()
    grupos = cobrancas_pf(db, g.escritorio["id"], g.empresa_restrita)
    return render_template("farma_cobrancas.html", grupos=grupos, total=sum(x["total"] for x in grupos),
                           resumo_cmed=cm.resumo(db))


@bp.get("/farma/margem")
@login_obrigatorio
def margem():
    lojas = _lojas()
    loja = _loja(lojas)
    if loja is None:
        return redirect(url_for("web.empresa_nova"))
    alvo = max(50.0, min(100.0, float(request.args.get("alvo", 95) or 95)))
    return render_template("farma_margem.html", lojas=lojas, loja=loja, m=mk.margem_ate_teto(get_db(), loja, alvo),
                           resumo_cmed=cm.resumo(get_db()))


@bp.get("/farma/comparativo")
@login_obrigatorio
def comparativo():
    lojas = _lojas()
    loja = _loja(lojas)
    if loja is None:
        return redirect(url_for("web.empresa_nova"))
    regiao = request.args.get("regiao") == "1"
    perf = request.args.get("perfumaria") == "1"
    return render_template("farma_comparativo.html", lojas=lojas, loja=loja, regiao=regiao, perf=perf,
                           c=mk.comparativo(get_db(), loja, regiao=regiao, so_perfumaria=perf),
                           participa=bool(g.escritorio["comparativo_anonimo"]))


@bp.post("/farma/comparativo/participar")
@login_obrigatorio
def comparativo_participar():
    if g.empresa_restrita or (g.usuario["papel"] != "dono" and not g.usuario["superadmin"]):
        abort(403)
    v = 1 if request.form.get("participar") == "1" else 0
    db = get_db()
    db.execute("UPDATE escritorios SET comparativo_anonimo=? WHERE id=?", (v, g.escritorio["id"]))
    registrar("comparativo_anonimo", str(v), g.escritorio["id"], g.usuario["id"])
    db.commit()
    flash("Preferência salva." if v else "Seus preços não entram mais no comparativo (e você deixa de ver o dos outros).", "ok")
    return redirect(url_for("farma.comparativo"))


def _cfg_reforma():
    from .nichos import CONFIG_PADRAO
    cfg = dict(CONFIG_PADRAO)
    for k in ("cbs", "ibs"):
        try:
            cfg[k] = float(request.args.get(k, cfg[k]))
        except (TypeError, ValueError):
            pass
    return cfg


@bp.get("/farma/reforma")
@login_obrigatorio
def reforma():
    lojas = _lojas()
    loja = _loja(lojas)
    if loja is None:
        return redirect(url_for("web.empresa_nova"))
    db = get_db()
    from .db import referencia
    cfg = _cfg_reforma()
    padrao_imp = 4.0 if (loja["regime"] or "").lower().startswith("simples") else 9.25
    try:
        imp_hoje = float(request.args.get("imp", padrao_imp))
    except ValueError:
        imp_hoje = padrao_imp
    regime_pos = request.args.get("regime_pos", "regular" if padrao_imp > 5 else "simples")
    perf = request.args.get("perfumaria") == "1"
    r = mk.preco_pos_reforma(db, referencia(db), loja, cfg, imp_hoje, regime_pos, so_perfumaria=perf)
    try:
        pct = float(request.args.get("eletronico", 85))
        dias = float(request.args.get("dias", 40))
    except ValueError:
        pct, dias = 85.0, 40.0
    sp = mk.split_payment(db, loja, cfg, pct, dias)
    return render_template("farma_reforma.html", lojas=lojas, loja=loja, r=r, sp=sp, cfg=cfg, imp_hoje=imp_hoje,
                           regime_pos=regime_pos, perf=perf)


@bp.get("/farma/reforma/precos.xlsx")
@login_obrigatorio
def reforma_xlsx():
    from openpyxl import Workbook
    from .db import referencia
    loja = _loja(_lojas())
    db = get_db()
    r = mk.preco_pos_reforma(db, referencia(db), loja, _cfg_reforma(), float(request.args.get("imp", 4) or 4),
                             request.args.get("regime_pos", "simples"), limite=5000)
    wb = Workbook()
    ws = wb.active
    ws.title = "Preço pós-reforma"
    ws.append(["Produto", "Categoria", "Custo", "Preço hoje", "Margem hoje %", "IBS/CBS 2033 %", "Preço que mantém a margem",
               "Variação %", "Margem se manter o preço %", "PMC (teto)", "Margem no teto %"])
    for x in r["linhas"]:
        ws.append([x["descricao"], mk.CATEGORIAS[x["categoria"]], round(x["custo"], 2), round(x["preco"], 2),
                   round(x["margem"], 1), round(x["aliq"], 2), round(x["novo"], 2) if x["novo"] else None,
                   round(x["variacao"], 1) if x["variacao"] is not None else None, round(x["margem_mesmo_preco"], 1),
                   round(x["teto"], 2) if x["teto"] else None,
                   round(x["margem_teto"], 1) if x["margem_teto"] is not None else None])
    ws2 = wb.create_sheet("Por categoria")
    ws2.append(["Categoria", "Receita", "Produtos", "IBS/CBS 2033 %", "Imposto hoje", "IBS/CBS 2033"])
    for c in r["categorias"]:
        ws2.append([c["nome"], round(c["receita"], 2), c["itens"], round(c["aliq"], 2), round(c["imp_hoje"], 2),
                    round(c["imp_novo"], 2)])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="preco_pos_reforma_{loja["cnpj"]}.xlsx"'})


# ---------------------------------------------------------------- campanhas
TIPOS_CAMPANHA = {
    "recompra": "Recompra de uso contínuo (acabando agora)",
    "sumidos_remedio": "Pararam de comprar o remédio de uso contínuo",
    "sumidos": "Clientes sumidos (sem comprar há 60 dias)",
    "perfumaria": "Quem compra perfumaria e dermocosméticos",
    "sazonal": "Data sazonal (Dia das Mães, Natal...)",
}


@bp.route("/farma/campanhas", methods=["GET", "POST"])
@login_obrigatorio
def campanhas():
    db = get_db()
    lojas = _lojas()
    tipo = request.values.get("tipo", "recompra")
    if tipo not in TIPOS_CAMPANHA:
        tipo = "recompra"
    lid = request.values.get("loja", "")
    empresa_id = g.empresa_restrita or (int(lid) if lid.isdigit() else None)
    if empresa_id and not any(l["id"] == empresa_id for l in lojas):
        abort(404)
    sazonal_chave = request.values.get("sazonal") or (cp.proximas()[0]["chave"] if tipo == "sazonal" else None)
    sazonal = cp.por_chave(sazonal_chave) if sazonal_chave else None
    imposto_menor = request.values.get("imposto_menor") == "1"
    loja_nome = next((l["razao_social"] for l in lojas if l["id"] == empresa_id), None)
    farmacia = (g.escritorio["nome_exibicao"] or loja_nome or g.escritorio["nome"])
    texto = (request.form.get("mensagem") or "").strip() or cp.mensagem_padrao(tipo, farmacia, sazonal, imposto_menor)
    if "SAIR" not in texto.upper():
        texto += cp.SAIR
    pub = cp.publico(db, g.escritorio["id"], tipo, empresa_id, sazonal_chave)
    contatos = cp.links(pub["contatos"], texto)
    nome = f"{TIPOS_CAMPANHA[tipo].split(' (')[0]}{' — ' + sazonal['nome'] if sazonal and tipo == 'sazonal' else ''}" \
           f"{' — ' + loja_nome if loja_nome else ''}"
    if request.method == "POST":
        destino = request.form.get("destino")
        if not contatos:
            flash("Ninguém com autorização para receber essa campanha.", "erro")
        elif destino == "crm":
            url, chave = g.escritorio["crm_url"], g.escritorio["crm_chave"]
            if not (url and chave):
                flash("Ligue o CRM primeiro (endereço e chave da API), logo abaixo.", "erro")
            else:
                try:
                    res = cp.enviar_crm(url, chave, nome, texto, contatos, ocasiao=sazonal_chave or tipo)
                    _salvar_campanha(db, tipo, nome, texto, len(contatos), empresa_id, "crm", json.dumps(res)[:500])
                    if tipo in ("recompra", "sumidos_remedio"):
                        _marcar_lembretes(db, pub["contatos"])
                    db.commit()
                    flash(f"Campanha enviada ao CRM com {len(contatos)} contato(s). O disparo acontece por lá.", "ok")
                except cp.ErroCRM as e:
                    flash(str(e), "erro")
        elif destino == "planilha":
            _salvar_campanha(db, tipo, nome, texto, len(contatos), empresa_id, "planilha", "")
            db.commit()
            return _planilha_campanha(nome, contatos)
    historico = db.execute("SELECT * FROM campanhas WHERE escritorio_id=? ORDER BY id DESC LIMIT 15",
                           (g.escritorio["id"],)).fetchall()
    return render_template("farma_campanhas.html", lojas=lojas, empresa_id=empresa_id, tipo=tipo, tipos=TIPOS_CAMPANHA,
                           sazonais=cp.proximas(quantas=8), sazonal=sazonal, texto=texto, contatos=contatos[:300],
                           total=len(contatos), sem_autorizacao=pub["sem_autorizacao"], imposto_menor=imposto_menor,
                           historico=historico, nome=nome, crm_ligado=bool(g.escritorio["crm_url"] and g.escritorio["crm_chave"]))


import json  # noqa: E402


def _salvar_campanha(db, tipo, nome, texto, publico, empresa_id, destino, resultado):
    db.execute("""INSERT INTO campanhas (escritorio_id, empresa_id, tipo, nome, mensagem, publico, destino, resultado, usuario_id)
                  VALUES (?,?,?,?,?,?,?,?,?)""", (g.escritorio["id"], empresa_id, tipo, nome, texto, publico, destino,
                                                   resultado, g.usuario["id"]))


def _marcar_lembretes(db, contatos):
    for c in contatos:
        r = c.get("_r")
        if r:
            db.execute("""INSERT OR IGNORE INTO lembretes (escritorio_id, cpf, ean, data_prevista, status, usuario_id)
                          VALUES (?,?,?,?, 'enviado', ?)""", (g.escritorio["id"], r["cpf"], r["chave"], r["fim"], g.usuario["id"]))


def _planilha_campanha(nome, contatos):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Contatos"
    ws.append(["Nome", "Telefone", "Loja", "Produto", "Detalhe", "Mensagem", "Link WhatsApp"])
    for c in contatos:
        ws.append([c.get("nome"), c.get("telefone"), c.get("loja"), c.get("produto"), c.get("detalhe"), c["mensagem"], c["link"]])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="campanha.xlsx"'})


@bp.post("/farma/campanhas/crm")
@login_obrigatorio
def campanhas_crm():
    if g.empresa_restrita or (g.usuario["papel"] != "dono" and not g.usuario["superadmin"]):
        abort(403)
    url = (request.form.get("crm_url") or "").strip()
    chave = (request.form.get("crm_chave") or "").strip()
    db = get_db()
    if request.form.get("desligar"):
        db.execute("UPDATE escritorios SET crm_url=NULL, crm_chave=NULL WHERE id=?", (g.escritorio["id"],))
        flash("CRM desligado.", "ok")
    elif not url.startswith("https://"):
        flash("O endereço do CRM precisa começar com https://", "erro")
    else:
        if not chave or set(chave) == {"•"}:
            chave = g.escritorio["crm_chave"]
        db.execute("UPDATE escritorios SET crm_url=?, crm_chave=? WHERE id=?", (url, chave, g.escritorio["id"]))
        flash("CRM ligado. As campanhas podem ser enviadas direto para lá.", "ok")
    registrar("crm_config", url[:80], g.escritorio["id"], g.usuario["id"])
    db.commit()
    return redirect(url_for("farma.campanhas"))


# ---------------------------------------------------------------- rede: ranking, risco e padrão da central
@bp.get("/farma/lojas")
@login_obrigatorio
def lojas_ranking():
    if g.empresa_restrita:
        abort(403)
    db = get_db()
    return render_template("farma_lojas.html", ranking=mk.ranking(db, g.escritorio["id"]),
                           divergencias=mk.divergencias_classificacao(db, g.escritorio["id"]),
                           padroes=db.execute("SELECT COUNT(*) FROM padrao_classificacao WHERE escritorio_id=?",
                                              (g.escritorio["id"],)).fetchone()[0])


@bp.post("/farma/lojas/padrao")
@login_obrigatorio
def padrao():
    if g.empresa_restrita:
        abort(403)
    from .fiscal.referencia import Referencia  # noqa: F401
    from .db import referencia
    db = get_db()
    ean = "".join(c for c in request.form.get("ean", "") if c.isdigit())
    cst = (request.form.get("cst") or "").strip()
    cclass = (request.form.get("cclasstrib") or "").strip().zfill(6)
    ref = referencia(db)
    if len(ean) < 8 or cclass not in ref.cclasstrib or not cst:
        flash("Escolha uma classificação válida.", "erro")
        return redirect(url_for("farma.lojas_ranking"))
    n = mk.aplicar_padrao(db, g.escritorio["id"], ean, cst, cclass, g.usuario["id"], request.form.get("descricao", ""))
    registrar("padrao_classificacao", f"{ean} {cst}/{cclass}", g.escritorio["id"], g.usuario["id"])
    db.commit()
    from .servicos import reauditar_empresa
    for (eid,) in db.execute("SELECT DISTINCT empresa_id FROM produtos WHERE escritorio_id=? AND ean=?",
                             (g.escritorio["id"], ean)).fetchall():
        reauditar_empresa(db, ref, eid)
    db.commit()
    flash(f"Padrão da central aplicado em {n} cadastro(s). Novas notas com esse código já entram aprovadas.", "ok")
    return redirect(url_for("farma.lojas_ranking"))


@bp.get("/farma/lojas/risco.xlsx")
@login_obrigatorio
def risco_xlsx():
    if g.empresa_restrita:
        abort(403)
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    rk = mk.ranking(get_db(), g.escritorio["id"])
    wb = Workbook()
    ws = wb.active
    ws.title = "Risco por loja"
    ws.append(["Posição", "Loja", "CNPJ", "Vendas 30 dias", "Ticket médio", "Saúde fiscal", "Risco (0-100)", "Nível",
               "Acima do PMC", "Compras acima do PF", "Motivos"])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="12355B")
    for x in rk:
        ws.append([x["posicao"], x["e"]["razao_social"], x["e"]["cnpj"], round(x["vendas"], 2), round(x["ticket"], 2),
                   x["saude"], x["risco"], x["nivel"], x["acima_pmc"], x["acima_pf"], "; ".join(x["motivos"])])
    for col, w in zip("ABCDEFGHIJK", (8, 34, 18, 14, 12, 11, 12, 8, 12, 14, 70)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="risco_por_loja.xlsx"'})
