"""Ferramentas do assistente: o que a IA pode consultar no sistema.

Todas as consultas são filtradas pelo escritório de quem está conectado:
a IA nunca vê dados de outro cliente e não executa SQL livre. As ações que
mudam algo são abrir chamado e criar ou concluir tarefas da rotina do
escritório; aprovar, excluir e alterar cadastros continuam sendo feitos nas
telas, e a IA indica o link certo.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..alertas import resumo_mensal
from ..conhecimento import EXPLICACAO_REGRAS, buscar
from ..farmacia import REPARTICAO_PIS_COFINS_PADRAO, creditos_compras, estimar_monofasico
from ..fiscal.auditor import REGRAS
from ..fiscal.classificador import classificar
from ..fiscal.simulador import Premissas, simular


@dataclass
class Contexto:
    db: object
    escritorio_id: int
    usuario_id: int | None
    conversa_id: int | None
    empresa_restrita: int | None = None   # usuário cliente: só a própria empresa
    _ref: object = None
    usadas: list = field(default_factory=list)

    @property
    def ref(self):
        if self._ref is None:
            from ..db import referencia
            self._ref = referencia(self.db)
        return self._ref


class ErroFerramenta(Exception):
    pass


def _empresa(ctx: Contexto, empresa_id) -> dict:
    try:
        eid = int(empresa_id)
    except (TypeError, ValueError):
        raise ErroFerramenta("Informe empresa_id (use buscar_empresa ou painel_escritorio para achar o número).")
    e = ctx.db.execute("SELECT * FROM empresas WHERE id=? AND escritorio_id=?", (eid, ctx.escritorio_id)).fetchone()
    if e is None or (ctx.empresa_restrita and e["id"] != ctx.empresa_restrita):
        raise ErroFerramenta("Empresa não encontrada neste escritório.")
    return dict(e)


def _lim(v, padrao, maximo):
    try:
        return max(1, min(int(v), maximo))
    except (TypeError, ValueError):
        return padrao


# ------------------------------------------------------------------ implementações
def painel_escritorio(ctx, a):
    db = ctx.db
    esc = db.execute("SELECT nome, plano, limite_cnpjs FROM escritorios WHERE id=?", (ctx.escritorio_id,)).fetchone()
    rows = db.execute("""SELECT e.id, e.razao_social, e.cnpj, e.regime, e.segmento, COUNT(n.id) notas,
                         COALESCE(SUM(n.status='critico'),0) criticas, COALESCE(SUM(n.status='atencao'),0) atencao,
                         (SELECT COUNT(*) FROM produtos p WHERE p.empresa_id=e.id AND p.status='pendente') produtos_pendentes
                         FROM empresas e LEFT JOIN notas n ON n.empresa_id=e.id WHERE e.escritorio_id=?
                         AND (? IS NULL OR e.id=?)
                         GROUP BY e.id ORDER BY criticas DESC LIMIT 40""",
                      (ctx.escritorio_id, ctx.empresa_restrita, ctx.empresa_restrita)).fetchall()
    from ..saude import da_empresa
    return {"escritorio": esc["nome"], "plano": esc["plano"], "limite_empresas": esc["limite_cnpjs"],
            "total_empresas": len(rows),
            "empresas": [dict(r, link=f"/empresas/{r['id']}", saude_fiscal=da_empresa(db, r["id"])["nota"]) for r in rows]}


def buscar_empresa(ctx, a):
    t = str(a.get("texto", "")).strip()
    dig = "".join(c for c in t if c.isdigit())
    rows = ctx.db.execute("""SELECT id, razao_social, cnpj, regime, segmento FROM empresas
                             WHERE escritorio_id=? AND (? IS NULL OR id=?)
                             AND (razao_social LIKE ? OR (?<>'' AND cnpj LIKE ?)) LIMIT 10""",
                          (ctx.escritorio_id, ctx.empresa_restrita, ctx.empresa_restrita, f"%{t}%", dig, f"%{dig}%")).fetchall()
    return {"empresas": [dict(r, link=f"/empresas/{r['id']}") for r in rows]}


def resumo_empresa(ctx, a):
    e = _empresa(ctx, a.get("empresa_id"))
    db = ctx.db
    r = db.execute("""SELECT COUNT(*) notas, COALESCE(SUM(status='ok'),0) sem_erro, COALESCE(SUM(status='atencao'),0) atencao,
                      COALESCE(SUM(status='critico'),0) criticas, MIN(emissao) primeira, MAX(emissao) ultima,
                      COALESCE(SUM(valor_total),0) valor FROM notas WHERE empresa_id=?""", (e["id"],)).fetchone()
    top = db.execute("""SELECT a.regra, COUNT(DISTINCT a.nota_id) notas FROM achados a JOIN notas n ON n.id=a.nota_id
                        WHERE n.empresa_id=? AND a.severidade!='info' GROUP BY a.regra ORDER BY notas DESC LIMIT 8""",
                     (e["id"],)).fetchall()
    p = db.execute("""SELECT COUNT(*) total, COALESCE(SUM(status='aprovado'),0) aprovados,
                      COALESCE(SUM(lista_zero),0) lista_zero, COALESCE(SUM(imposto_seletivo),0) imposto_seletivo,
                      COALESCE(SUM(monofasico),0) monofasicos FROM produtos WHERE empresa_id=?""", (e["id"],)).fetchone()
    from ..saude import da_empresa, media_segmento
    sd = da_empresa(db, e["id"])
    return {"empresa": {k: e[k] for k in ("id", "razao_social", "cnpj", "regime", "segmento")},
            "saude_fiscal": {"nota_0_a_100": sd["nota"], "faixa": sd["rotulo"],
                             "media_do_segmento": (media_segmento(db, e["segmento"]) or {}).get("media")},
            "notas": dict(r), "erros_mais_frequentes": [dict(t, descricao=REGRAS.get(t["regra"])) for t in top],
            "produtos": dict(p),
            "links": {"empresa": f"/empresas/{e['id']}", "produtos": f"/empresas/{e['id']}/produtos",
                      "relatorio_pdf": f"/empresas/{e['id']}/relatorio.pdf", "erros_excel": f"/empresas/{e['id']}/erros.xlsx",
                      "compras": f"/empresas/{e['id']}/compras", "monofasico": f"/empresas/{e['id']}/monofasico"}}


def listar_notas(ctx, a):
    e = _empresa(ctx, a.get("empresa_id"))
    filtros, params = ["empresa_id=?"], [e["id"]]
    if a.get("situacao") in ("ok", "atencao", "critico"):
        filtros.append("status=?"); params.append(a["situacao"])
    if a.get("tipo") in ("saida", "entrada"):
        filtros.append("tipo=?"); params.append(a["tipo"])
    lim = _lim(a.get("limite"), 10, 25)
    rows = ctx.db.execute(f"""SELECT id, numero, serie, modelo, emissao, tipo, valor_total, status, qtd_criticos, dest_nome, emit_nome
                              FROM notas WHERE {' AND '.join(filtros)} ORDER BY qtd_criticos DESC, emissao DESC LIMIT ?""",
                          params + [lim]).fetchall()
    return {"notas": [dict(r, link=f"/notas/{r['id']}") for r in rows]}


def detalhar_nota(ctx, a):
    db = ctx.db
    n = None
    if a.get("nota_id"):
        n = db.execute("SELECT * FROM notas WHERE id=? AND escritorio_id=?", (a["nota_id"], ctx.escritorio_id)).fetchone()
    elif a.get("chave"):
        ch = "".join(c for c in str(a["chave"]) if c.isdigit())
        n = db.execute("SELECT * FROM notas WHERE chave=? AND escritorio_id=?", (ch, ctx.escritorio_id)).fetchone()
    elif a.get("numero"):
        q = "SELECT * FROM notas WHERE numero=? AND escritorio_id=? AND (? IS NULL OR empresa_id=?)"
        p = [str(a["numero"]), ctx.escritorio_id, ctx.empresa_restrita, ctx.empresa_restrita]
        if a.get("empresa_id"):
            q += " AND empresa_id=?"; p.append(int(a["empresa_id"]))
        rows = db.execute(q + " ORDER BY emissao DESC LIMIT 5", p).fetchall()
        if len(rows) > 1:
            return {"varias_notas": [dict(id=r["id"], numero=r["numero"], emitente=r["emit_nome"], emissao=r["emissao"])
                                     for r in rows], "dica": "Há mais de uma nota com esse número; peça a empresa."}
        n = rows[0] if rows else None
    if n is None or (ctx.empresa_restrita and n["empresa_id"] != ctx.empresa_restrita):
        raise ErroFerramenta("Nota não encontrada neste escritório.")
    itens = db.execute("""SELECT n_item, codigo, descricao, ncm, v_prod, cst, cclasstrib, v_bc, p_cbs, v_cbs, p_ibs_uf, v_ibs_uf
                          FROM itens WHERE nota_id=? ORDER BY n_item LIMIT 40""", (n["id"],)).fetchall()
    ach = db.execute("SELECT n_item, regra, severidade, mensagem, sugestao FROM achados WHERE nota_id=? LIMIT 40",
                     (n["id"],)).fetchall()
    return {"nota": {k: n[k] for k in ("id", "chave", "numero", "serie", "modelo", "emissao", "tipo", "emit_nome",
                                       "dest_nome", "valor_total", "v_cbs", "v_ibs", "status")},
            "itens": [dict(i) for i in itens], "erros": [dict(x) for x in ach], "link": f"/notas/{n['id']}"}


def explicar_regra(ctx, a):
    cod = str(a.get("codigo", "")).upper().replace(" ", "")
    if cod not in REGRAS:
        raise ErroFerramenta(f"Regra inexistente. Regras: {', '.join(REGRAS)}")
    return {"codigo": cod, "titulo": REGRAS[cod], "explicacao": EXPLICACAO_REGRAS.get(cod, "")}


def buscar_produtos(ctx, a):
    e = _empresa(ctx, a.get("empresa_id"))
    filtros, params = ["empresa_id=?"], [e["id"]]
    s = a.get("situacao")
    if s in ("pendente", "aprovado"):
        filtros.append("status=?"); params.append(s)
    elif s == "divergente":
        filtros.append("status='aprovado' AND cclasstrib_usado IS NOT cclasstrib_aprovado")
    elif s == "lista_zero":
        filtros.append("lista_zero=1")
    elif s == "imposto_seletivo":
        filtros.append("imposto_seletivo=1")
    elif s == "monofasico":
        filtros.append("monofasico=1")
    if a.get("texto"):
        filtros.append("(descricao LIKE ? OR codigo LIKE ? OR ncm LIKE ?)"); params += [f"%{a['texto']}%"] * 3
    rows = ctx.db.execute(f"""SELECT codigo, descricao, ncm, cst_usado, cclasstrib_usado, cst_sugerido, cclasstrib_sugerido,
                              confianca, status, cclasstrib_aprovado, lista_zero, imposto_seletivo, justificativa
                              FROM produtos WHERE {' AND '.join(filtros)} ORDER BY ocorrencias DESC LIMIT 25""",
                          params).fetchall()
    return {"produtos": [dict(r) for r in rows], "link": f"/empresas/{e['id']}/produtos"}


def sugerir_classificacao(ctx, a):
    s = classificar(None, a.get("descricao"), a.get("ncm"), ctx.ref, usar_ia=False, ean=a.get("ean"))
    return {"cst": s.cst, "cclasstrib": s.cclasstrib, "reducao_pct": float(s.reducao_pct),
            "imposto_seletivo": s.imposto_seletivo, "confianca": s.confianca, "fonte": s.fonte,
            "justificativa": s.justificativa,
            "aviso": "Sugestão; a classificação final é aprovada pelo contador na tela Produtos."}


def consultar_base_conhecimento(ctx, a):
    arts = buscar(ctx.db, str(a.get("pergunta", "")), limite=4)
    return {"artigos": [{"titulo": x["titulo"], "categoria": x["categoria"], "conteudo": x["conteudo"][:1800],
                         "fonte": x["fonte"], "fonte_url": x["fonte_url"],
                         "validado_pelo_especialista": x["validado"] == "S", "atualizado_em": x["atualizado_em"]}
                        for x in arts]}


def estimar_recuperacao_monofasico(ctx, a):
    e = _empresa(ctx, a.get("empresa_id"))
    aliq = float(a.get("aliquota_efetiva") or 6)
    rep = float(a.get("reparticao") or REPARTICAO_PIS_COFINS_PADRAO)
    r = estimar_monofasico(ctx.db, ctx.ref, e["id"], aliq, rep)
    r["linhas"] = r["linhas"][-24:]
    r.update(regime=e["regime"], link=f"/empresas/{e['id']}/monofasico",
             aviso="Estimativa. O valor final sai do PGDAS de cada mês e deve ser apurado pelo contador.")
    return r


def creditos_nas_compras(ctx, a):
    e = _empresa(ctx, a.get("empresa_id"))
    r = creditos_compras(ctx.db, e["id"])
    r["fornecedores"] = r["fornecedores"][:15]
    r["link"] = f"/empresas/{e['id']}/compras"
    return r


def alertas_recentes(ctx, a):
    rows = ctx.db.execute("SELECT tipo, titulo, mensagem, link, criado_em FROM alertas WHERE escritorio_id=? "
                          "AND (? IS NULL OR empresa_id=? OR (empresa_id IS NULL AND tipo='regra')) ORDER BY id DESC LIMIT ?",
                          (ctx.escritorio_id, ctx.empresa_restrita, ctx.empresa_restrita,
                           _lim(a.get("limite"), 8, 20))).fetchall()
    return {"alertas": [dict(r) for r in rows], "link": "/alertas"}


def resumo_do_mes(ctx, a):
    if ctx.empresa_restrita:
        return resumo_empresa(ctx, {"empresa_id": ctx.empresa_restrita})
    r = resumo_mensal(ctx.db, ctx.escritorio_id, a.get("mes"))
    r["empresas"] = r["empresas"][:20]
    return r


def simular_transicao(ctx, a):
    campos = ["faturamento_mensal", "compras_creditaveis_mensal", "pis_cofins_pct", "icms_iss_pct", "cbs_ref_pct",
              "ibs_ref_pct", "reducao_media_pct"]
    p = Premissas(**{c: float(a[c]) for c in campos if a.get(c) is not None})
    return {"premissas": p.__dict__, "anos": [l.__dict__ for l in simular(p)], "link": "/simulador",
            "aviso": "Estimativa simplificada; as alíquotas de referência são premissas."}


def ultimos_envios(ctx, a):
    rows = ctx.db.execute("""SELECT id, arquivo_nome, total_arquivos, total_notas, notas_criticas, notas_atencao,
                             arquivos_invalidos, criado_em FROM lotes WHERE escritorio_id=? AND (? IS NULL OR empresa_id=?)
                             ORDER BY id DESC LIMIT 5""",
                          (ctx.escritorio_id, ctx.empresa_restrita, ctx.empresa_restrita)).fetchall()
    out = []
    for r in rows:
        d = dict(r, link=f"/lotes/{r['id']}")
        inval = json.loads(r["arquivos_invalidos"] or "[]")
        d["arquivos_invalidos"] = inval[:5]
        d["qtd_invalidos"] = len(inval)
        out.append(d)
    return {"envios": out}


def abrir_chamado(ctx, a):
    assunto = str(a.get("assunto", "")).strip()[:150] or "Atendimento"
    descricao = str(a.get("descricao", "")).strip()[:3000]
    cid = ctx.db.execute("INSERT INTO chamados (escritorio_id, usuario_id, conversa_id, assunto, descricao) VALUES (?,?,?,?,?)",
                         (ctx.escritorio_id, ctx.usuario_id, ctx.conversa_id, assunto, descricao)).lastrowid
    ctx.db.commit()
    import os
    from ..alertas import enviar_webhook
    destino = os.environ.get("PLATAFORMA_WEBHOOK_URL")
    if destino:
        esc = ctx.db.execute("SELECT nome FROM escritorios WHERE id=?", (ctx.escritorio_id,)).fetchone()
        enviar_webhook(destino, {"tipo": "chamado_novo", "chamado": cid, "escritorio": esc["nome"] if esc else "",
                                 "assunto": assunto, "descricao": descricao[:1000]})
    return {"chamado": cid, "status": "aberto", "link": "/chamados",
            "mensagem": "Chamado aberto. A equipe responde pela tela Chamados e o cliente recebe um alerta."}


# ------------------------------------------------------------------ 3.0: copiloto com ações
def _equipe(ctx):
    if ctx.empresa_restrita:
        raise ErroFerramenta("Esta função é da equipe do escritório.")


def reforma_empresa(ctx, a):
    from .. import nichos as nx
    e = _empresa(ctx, a.get("empresa_id"))
    esc = ctx.db.execute("SELECT * FROM escritorios WHERE id=?", (ctx.escritorio_id,)).fetchone()
    cfg = nx.config(esc)
    d = nx.dados_empresa(e)
    n = nx.nicho(d["nicho"])
    s = nx.simulacao(e, cfg)
    pontos = nx.risco(ctx.db, e, cfg)
    return {"empresa": e["razao_social"], "nicho": n["nome"], "tratamento_na_reforma": n["tratamento"], "resumo_nicho": n["nota"],
            "risco_0_100": pontos, "nivel": nx.nivel(pontos)[0],
            "simulacao": {"faturamento_mensal": d["faturamento"], "imposto_hoje_mes": round(s["hoje"], 2),
                          "imposto_2033_mes": round(s["final"], 2), "diferenca_mes": round(s["diferenca"], 2)} if s["tem_dados"] else "sem faturamento cadastrado",
            "diagnostico": [t for k, t, _ in nx.PERGUNTAS if d["diag"].get(k)],
            "checklist_pendente": [x for i, x in enumerate(n["checklist"]) if not (d["checklist"][i] if i < len(d["checklist"]) else False)],
            "servicos_indicados": nx.oportunidades(ctx.db, e, cfg), "link": f"/empresas/{e['id']}/reforma"}


def listar_tarefas(ctx, a):
    _equipe(ctx)
    eid = _empresa(ctx, a["empresa_id"])["id"] if a.get("empresa_id") else None
    rows = ctx.db.execute("""SELECT t.id, t.titulo, t.vencimento, t.feito, e.razao_social empresa, e.id empresa_id
                             FROM tarefas t JOIN empresas e ON e.id=t.empresa_id
                             WHERE t.escritorio_id=? AND (? IS NULL OR t.empresa_id=?) AND t.feito=?
                             ORDER BY t.vencimento LIMIT ?""",
                          (ctx.escritorio_id, eid, eid, 1 if a.get("concluidas") else 0, _lim(a.get("limite"), 30, 100))).fetchall()
    return {"tarefas": [dict(r) for r in rows], "link": "/tarefas"}


def criar_tarefa(ctx, a):
    _equipe(ctx)
    from ..gestao import criar_tarefa as criar
    e = _empresa(ctx, a.get("empresa_id"))
    titulo = str(a.get("titulo", "")).strip()[:200]
    if not titulo:
        raise ErroFerramenta("Informe o título da tarefa.")
    dias = max(0, min(_lim(a.get("dias"), 3, 365) if a.get("dias") not in (None, 0, "0") else 0, 365))
    tid = criar(ctx.db, ctx.escritorio_id, e["id"], titulo, dias, usuario_id=ctx.usuario_id)
    ctx.db.commit()
    return {"tarefa": tid, "empresa": e["razao_social"], "titulo": titulo, "prazo_dias": dias, "link": "/tarefas"}


def concluir_tarefa(ctx, a):
    _equipe(ctx)
    try:
        tid = int(a.get("tarefa_id"))
    except (TypeError, ValueError):
        raise ErroFerramenta("Informe tarefa_id (use listar_tarefas).")
    r = ctx.db.execute("UPDATE tarefas SET feito=1, feito_em=datetime('now') WHERE id=? AND escritorio_id=?",
                       (tid, ctx.escritorio_id))
    ctx.db.commit()
    if not r.rowcount:
        raise ErroFerramenta("Tarefa não encontrada.")
    return {"tarefa": tid, "status": "concluída"}


def fornecedores_com_erro(ctx, a):
    _equipe(ctx)
    rows = ctx.db.execute("""SELECT n.emit_cnpj, MAX(n.emit_nome) nome, SUM(n.status='critico') notas_com_erro,
                             SUM(CASE WHEN n.status='critico' THEN COALESCE(n.v_cbs,0)+COALESCE(n.v_ibs,0) ELSE 0 END) credito_em_risco,
                             GROUP_CONCAT(DISTINCT e.razao_social) empresas
                             FROM notas n JOIN empresas e ON e.id=n.empresa_id
                             WHERE n.escritorio_id=? AND n.tipo='entrada' GROUP BY n.emit_cnpj
                             HAVING notas_com_erro > 0 ORDER BY credito_em_risco DESC LIMIT 20""", (ctx.escritorio_id,)).fetchall()
    return {"fornecedores": [dict(r) for r in rows], "link": "/fornecedores"}


def oportunidades_consultoria(ctx, a):
    _equipe(ctx)
    from .. import nichos as nx
    esc = ctx.db.execute("SELECT * FROM escritorios WHERE id=?", (ctx.escritorio_id,)).fetchone()
    cfg = nx.config(esc)
    out = []
    for e in ctx.db.execute("SELECT * FROM empresas WHERE escritorio_id=?", (ctx.escritorio_id,)).fetchall():
        s = nx.oportunidades(ctx.db, e, cfg)
        if s:
            out.append({"empresa_id": e["id"], "empresa": e["razao_social"], "servicos": s, "total": sum(x["valor"] for x in s)})
    out.sort(key=lambda x: -x["total"])
    return {"oportunidades": out[:30], "total_geral": sum(x["total"] for x in out), "link": "/oportunidades"}


def ultimas_atualizacoes(ctx, a):
    rows = ctx.db.execute("""SELECT tipo, titulo, detalhe, fonte, link, criado_em FROM atualizacoes
                             WHERE status IN ('aplicada','aprovada') ORDER BY id DESC LIMIT 15""").fetchall()
    sinc = ctx.db.execute("SELECT valor FROM parametros WHERE chave='sincronizacao_em'").fetchone()
    return {"ultima_sincronizacao_com_a_receita": sinc["valor"] if sinc else None,
            "atualizacoes": [dict(r) for r in rows], "link": "/atualizacoes"}


def imposto_do_produto(ctx, a):
    """Imposto de um produto de farmácia/perfumaria: classificação, IBS/CBS hoje (teste) e em 2033, monofásico e CEST."""
    from .. import perfumaria as pf
    from ..farma import cmed as cm
    from ..farma.mercado import tratamento, CATEGORIAS
    from ..nichos import CONFIG_PADRAO
    desc, ncm, ean = str(a.get("descricao") or ""), str(a.get("ncm") or ""), str(a.get("ean") or "")
    if not (desc or ncm or ean):
        raise ErroFerramenta("Informe a descrição, o NCM ou o código de barras do produto.")
    base = None
    if ean:
        r = ctx.db.execute("SELECT * FROM perfumaria_base WHERE ean=?", ("".join(c for c in ean if c.isdigit()),)).fetchone()
        base = dict(r) if r else None
        if not desc and base:
            desc = base.get("descricao") or ""
        if not ncm and base:
            ncm = base.get("ncm") or ""
    an = pf.analisar(desc, ncm, "", ean, ref=ctx.ref, base=base, preco=a.get("preco"))
    ncm_final = an.ncm_atual or an.ncm_sugerido
    categoria, red = tratamento(ctx.ref, ncm_final, desc, ean)
    total = CONFIG_PADRAO["cbs"] + CONFIG_PADRAO["ibs"]
    aliq = total * (1 - red / 100)
    out = {"produto": an.descricao_padrao or desc, "categoria_reforma": CATEGORIAS[categoria],
           "ncm": ncm_final, "cest": an.cest_atual or an.cest_sugerido, "cst": an.cst, "cclasstrib": an.cclasstrib,
           "reducao_pct": red, "monofasico_pis_cofins": an.monofasico,
           "ibs_cbs_2026": "Ano de teste: CBS 0,9% e IBS 0,1% destacados na nota, compensáveis com PIS/Cofins (sem custo a mais).",
           "ibs_cbs_2033_estimado_pct": round(aliq, 2),
           "observacao": an.categoria.observacao if an.categoria else "",
           "alertas": [p.texto for p in an.problemas][:5],
           "aviso": "Alíquotas de 2033 são estimativas de referência; a classificação final é aprovada pelo contador."}
    preco = a.get("preco")
    if preco:
        try:
            v = float(preco)
            out["imposto_no_preco_2033"] = round(v / (1 + aliq / 100) * aliq / 100, 2)
        except (TypeError, ValueError):
            pass
    if ean:
        reg = cm.por_ean(ctx.db, [ean]).get("".join(c for c in ean if c.isdigit()))
        if reg:
            out["cmed"] = {"lista_pis_cofins": reg.get("lista"), "pmc_18": (reg.get("pmc") or {}).get("18"),
                           "pf_18": (reg.get("pf") or {}).get("18")}
    return out



IMPLEMENTACOES = {f.__name__: f for f in (
    imposto_do_produto,
    ultimas_atualizacoes, reforma_empresa, listar_tarefas, criar_tarefa, concluir_tarefa, fornecedores_com_erro, oportunidades_consultoria,
    painel_escritorio, buscar_empresa, resumo_empresa, listar_notas, detalhar_nota, explicar_regra, buscar_produtos,
    sugerir_classificacao, consultar_base_conhecimento, estimar_recuperacao_monofasico, creditos_nas_compras,
    alertas_recentes, resumo_do_mes, simular_transicao, ultimos_envios, abrir_chamado)}


def _obj(props: dict, obrig: list | None = None) -> dict:
    return {"type": "object", "properties": props, "required": obrig or []}


_ID = {"type": "integer", "description": "Número da empresa no sistema (empresa_id)"}

DEFINICOES = [
    {"name": "painel_escritorio", "description": "Lista as empresas do escritório com notas, erros críticos e produtos pendentes. Use primeiro quando a pergunta for geral ou para achar empresa_id.", "input_schema": _obj({})},
    {"name": "buscar_empresa", "description": "Procura empresa do escritório por nome ou CNPJ.", "input_schema": _obj({"texto": {"type": "string"}}, ["texto"])},
    {"name": "resumo_empresa", "description": "Situação de uma empresa: notas, erros mais frequentes, produtos e links.", "input_schema": _obj({"empresa_id": _ID}, ["empresa_id"])},
    {"name": "listar_notas", "description": "Lista notas de uma empresa, as com mais erros primeiro.", "input_schema": _obj({"empresa_id": _ID, "situacao": {"type": "string", "enum": ["ok", "atencao", "critico"]}, "tipo": {"type": "string", "enum": ["saida", "entrada"]}, "limite": {"type": "integer"}}, ["empresa_id"])},
    {"name": "detalhar_nota", "description": "Itens e erros de uma nota, por nota_id, chave de acesso ou número.", "input_schema": _obj({"nota_id": {"type": "integer"}, "chave": {"type": "string"}, "numero": {"type": "string"}, "empresa_id": _ID})},
    {"name": "explicar_regra", "description": "Explica uma regra de auditoria (R01 a R17) e como corrigir.", "input_schema": _obj({"codigo": {"type": "string"}}, ["codigo"])},
    {"name": "buscar_produtos", "description": "Produtos de uma empresa com classificação usada, sugerida e aprovada.", "input_schema": _obj({"empresa_id": _ID, "texto": {"type": "string"}, "situacao": {"type": "string", "enum": ["pendente", "aprovado", "divergente", "lista_zero", "imposto_seletivo", "monofasico"]}}, ["empresa_id"])},
    {"name": "sugerir_classificacao", "description": "Sugere CST e cClassTrib para um produto pelo NCM e descrição.", "input_schema": _obj({"ncm": {"type": "string"}, "descricao": {"type": "string"}, "ean": {"type": "string"}}, ["ncm"])},
    {"name": "consultar_base_conhecimento", "description": "Busca artigos de ajuda do sistema e de legislação (reforma, medicamentos, monofásico, split payment, Simples). Use para qualquer dúvida de lei ou de uso do sistema.", "input_schema": _obj({"pergunta": {"type": "string"}}, ["pergunta"])},
    {"name": "estimar_recuperacao_monofasico", "description": "Estima PIS/Cofins monofásico pago a mais no Simples a partir das notas de venda.", "input_schema": _obj({"empresa_id": _ID, "aliquota_efetiva": {"type": "number"}, "reparticao": {"type": "number"}}, ["empresa_id"])},
    {"name": "creditos_nas_compras", "description": "IBS/CBS destacado nas notas de compra e fornecedores com nota errada.", "input_schema": _obj({"empresa_id": _ID}, ["empresa_id"])},
    {"name": "alertas_recentes", "description": "Últimos alertas e novidades do escritório (erros em envios, lista de alíquota zero, regras).", "input_schema": _obj({"limite": {"type": "integer"}})},
    {"name": "resumo_do_mes", "description": "Resumo do mês do escritório, pronto para enviar ao cliente.", "input_schema": _obj({"mes": {"type": "string", "description": "AAAA-MM"}})},
    {"name": "simular_transicao", "description": "Simula o imposto sobre consumo de 2026 a 2033.", "input_schema": _obj({"faturamento_mensal": {"type": "number"}, "compras_creditaveis_mensal": {"type": "number"}, "pis_cofins_pct": {"type": "number"}, "icms_iss_pct": {"type": "number"}, "cbs_ref_pct": {"type": "number"}, "ibs_ref_pct": {"type": "number"}, "reducao_media_pct": {"type": "number"}}, ["faturamento_mensal", "compras_creditaveis_mensal"])},
    {"name": "ultimos_envios", "description": "Últimos envios de notas, com arquivos que não puderam ser lidos.", "input_schema": _obj({})},
    {"name": "ultimas_atualizacoes", "description": "Últimas mudanças de regras e de legislação aplicadas automaticamente (tabelas oficiais da Receita, alíquotas, novidades aprovadas) e a data da última sincronização.", "input_schema": _obj({})},
    {"name": "reforma_empresa", "description": "Reforma de uma empresa pelo nicho: tratamento do setor, risco, simulação 2033, diagnóstico, checklist pendente e serviços de consultoria indicados.", "input_schema": _obj({"empresa_id": _ID}, ["empresa_id"])},
    {"name": "listar_tarefas", "description": "Tarefas abertas (ou concluídas) do escritório, de todas as empresas ou de uma.", "input_schema": _obj({"empresa_id": _ID, "concluidas": {"type": "boolean"}, "limite": {"type": "integer"}})},
    {"name": "criar_tarefa", "description": "Cria uma tarefa para uma empresa. Use quando o contador pedir para criar, agendar ou lembrar algo. Para várias empresas, chame uma vez por empresa.", "input_schema": _obj({"empresa_id": _ID, "titulo": {"type": "string"}, "dias": {"type": "integer", "description": "Prazo em dias a partir de hoje"}}, ["empresa_id", "titulo"])},
    {"name": "concluir_tarefa", "description": "Marca uma tarefa como concluída.", "input_schema": _obj({"tarefa_id": {"type": "integer"}}, ["tarefa_id"])},
    {"name": "fornecedores_com_erro", "description": "Fornecedores que mandaram notas de compra com erro de IBS/CBS para as empresas do escritório e o crédito em risco.", "input_schema": _obj({})},
    {"name": "oportunidades_consultoria", "description": "Serviços de consultoria de reforma indicados para cada empresa, com o honorário sugerido.", "input_schema": _obj({})},
    {"name": "imposto_do_produto", "description": "Imposto de um produto de farmácia, perfumaria ou dermocosmético (ex.: 'qual o imposto do perfume X?'): classificação IBS/CBS, redução, alíquota estimada em 2033, monofásico de PIS/Cofins, NCM/CEST e, com código de barras, lista e preço da CMED.", "input_schema": _obj({"descricao": {"type": "string"}, "ncm": {"type": "string"}, "ean": {"type": "string"}, "preco": {"type": "number"}})},
    {"name": "abrir_chamado", "description": "Abre chamado para o suporte humano. Use quando o cliente pedir uma pessoa, para cobrança/plano/exclusão de dados, ou quando não houver resposta segura nas ferramentas.", "input_schema": _obj({"assunto": {"type": "string"}, "descricao": {"type": "string", "description": "Resumo do problema e do que já foi tentado"}}, ["assunto", "descricao"])},
]


def executar(ctx: Contexto, nome: str, argumentos: dict) -> dict:
    f = IMPLEMENTACOES.get(nome)
    ctx.usadas.append(nome)
    if f is None:
        return {"erro": f"Ferramenta desconhecida: {nome}"}
    try:
        return f(ctx, argumentos or {})
    except ErroFerramenta as e:
        return {"erro": str(e)}
    except Exception as e:  # uma ferramenta com problema não derruba a conversa
        return {"erro": f"Falha ao consultar ({type(e).__name__})."}
