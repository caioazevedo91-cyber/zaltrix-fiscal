"""Atualização automática das regras e rotina diária do escritório.

Todo dia, sem ninguém mexer:
1. Sincroniza com a API de dados abertos da Calculadora de Tributos da Receita Federal:
   tabela de CST e de cClassTrib do IBS/CBS, alíquota de referência da CBS do ano e versão
   da calculadora. Só acrescenta e corrige: nada é apagado sem revisão.
2. Se alguma regra mudou, reconfere as notas e avisa os escritórios do que mudou de situação.
3. Cria as tarefas da rotina do contador (pedir XML, cobrar quem está sem notas, fechar a
   conferência e enviar o relatório do mês).
4. Uma vez por semana, com a chave de IA configurada, o radar da legislação pesquisa as fontes
   oficiais e deixa as novidades para a equipe aprovar antes de avisar os clientes.

A rotina roda no primeiro acesso de cada dia e também pelo endereço /cron/diario
(chamado todo dia pelo GitHub Actions).
"""
from __future__ import annotations

import json
import os
import threading
import urllib.request
from datetime import date, datetime, timedelta

from .db import conectar, definir_parametro, parametro, referencia

FONTE_PADRAO = "https://piloto-cbs.tributos.gov.br/servico/calculadora-consumo/api"
ENDPOINTS = {
    "versao": "/calculadora/dados-abertos/versao",
    "cst": "/calculadora/dados-abertos/situacoes-tributarias/cbs-ibs?data={data}",
    "cclasstrib": "/calculadora/dados-abertos/classificacoes-tributarias/cbs-ibs?data={data}",
    "aliquota_cbs": "/calculadora/dados-abertos/aliquota-uniao?data={data}",
}
FONTE_NOME = "Calculadora de Tributos da Receita Federal (dados abertos)"
_trava = threading.Lock()
_dia_verificado = {"dia": None}


# ---------------------------------------------------------------- acesso à fonte oficial
def _get(caminho: str):
    base = os.environ.get("CALCULADORA_URL", FONTE_PADRAO).rstrip("/")
    req = urllib.request.Request(base + caminho, headers={"Accept": "application/json",
                                                          "User-Agent": "ZaltrixFiscal/3 (+sincronizacao)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def _lista(obj):
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for v in obj.values():
            if isinstance(v, list):
                return v
        for v in obj.values():
            if isinstance(v, dict):
                achado = _lista(v)
                if achado:
                    return achado
    return []


def _campo(d: dict, *nomes):
    baixo = {str(k).lower(): v for k, v in d.items()}
    for n in nomes:
        if n.lower() in baixo and baixo[n.lower()] not in (None, ""):
            return baixo[n.lower()]
    for n in nomes:
        for k, v in baixo.items():
            if n.lower() in k and v not in (None, "") and not isinstance(v, (dict, list)):
                return v
    return None


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def ler_cst(dados) -> list[tuple[str, str]]:
    out = []
    for d in _lista(dados):
        if not isinstance(d, dict):
            continue
        cod = str(_campo(d, "cst", "codigoSituacaoTributaria", "codigo") or "").strip()
        desc = str(_campo(d, "descricao", "descricaoSituacaoTributaria", "nome") or "").strip()
        if cod.isdigit() and len(cod) <= 3 and desc:
            out.append((cod.zfill(3), desc[:300]))
    return out


def ler_cclasstrib(dados) -> list[tuple[str, str, str, float]]:
    out = []
    for d in _lista(dados):
        if not isinstance(d, dict):
            continue
        cod = str(_campo(d, "cClassTrib", "codigoClassificacaoTributaria", "classificacaoTributaria", "codigo") or "").strip()
        cst = str(_campo(d, "cst", "codigoSituacaoTributaria") or cod[:3]).strip()
        desc = str(_campo(d, "descricao", "nome", "texto") or "").strip()
        red = _num(_campo(d, "percentualReducaoCbs", "pRedCBS", "percentualReducao", "reducao"))
        if red is not None and 0 < red <= 1:
            red *= 100
        if str(d.get("tipoAliquota", "")).lower().startswith("sem al"):
            red = 100.0  # imunidade, não incidência e afins: sem IBS/CBS no item
        if cod.isdigit() and len(cod) == 6 and desc:
            out.append((cod, cst.zfill(3)[:3], desc[:400], round(red or 0.0, 4)))
    return out


def ler_aliquota(dados):
    """Devolve (alíquota de referência, alíquota própria aplicada no ano)."""
    if isinstance(dados, (int, float)):
        return float(dados), float(dados)
    itens = ([dados] if isinstance(dados, dict) else []) + _lista(dados)
    for d in itens:
        if isinstance(d, dict):
            ref = _num(_campo(d, "aliquotaReferencia", "aliquota"))
            propria = _num(_campo(d, "aliquotaPropria"))
            if ref is not None or propria is not None:
                return (ref if ref is not None else propria), (propria if propria is not None else ref)
    return None


# ---------------------------------------------------------------- registro
def registrar_atualizacao(con, tipo, titulo, detalhe="", fonte=FONTE_NOME, link=None, status="aplicada", dados=None):
    return con.execute("""INSERT INTO atualizacoes (tipo, titulo, detalhe, fonte, link, status, dados)
                          VALUES (?,?,?,?,?,?,?)""",
                       (tipo, titulo[:200], detalhe[:4000], fonte, link, status,
                        json.dumps(dados, ensure_ascii=False)[:20000] if dados is not None else None)).lastrowid


def avisar_todos(con, titulo, mensagem, link="/atualizacoes"):
    from .alertas import criar_alerta
    for e in con.execute("SELECT id FROM escritorios").fetchall():
        criar_alerta(con, e["id"], "regra", titulo, mensagem, link)


# ---------------------------------------------------------------- 1. sincronização
def sincronizar_tabelas(con, hoje: date | None = None, buscar=_get) -> dict:
    hoje = hoje or date.today()
    data = hoje.isoformat()
    res = {"ok": True, "mudou": False, "erros": [], "resumo": []}

    # CST
    try:
        novos = ler_cst(buscar(ENDPOINTS["cst"].format(data=data)))
        if len(novos) >= 3:
            atuais = {r["cst"]: r["descricao"] for r in con.execute("SELECT * FROM ref_cst")}
            add = [c for c, _ in novos if c not in atuais]
            alt = [c for c, d in novos if c in atuais and atuais[c] != d]
            con.executemany("INSERT INTO ref_cst (cst, descricao) VALUES (?,?) ON CONFLICT(cst) DO UPDATE SET descricao=excluded.descricao",
                            novos)
            if add or alt:
                res["mudou"] = True
                res["resumo"].append(f"CST: {len(add)} novo(s), {len(alt)} alterado(s)")
                registrar_atualizacao(con, "tabela", "Tabela de CST do IBS/CBS atualizada",
                                      f"Novos: {', '.join(add) or '-'}. Alterados: {', '.join(alt) or '-'}.")
        else:
            res["erros"].append("CST: a fonte não devolveu dados")
    except Exception as e:
        res["erros"].append(f"CST: {type(e).__name__}")

    # cClassTrib
    try:
        novos = ler_cclasstrib(buscar(ENDPOINTS["cclasstrib"].format(data=data)))
        if len(novos) >= 5:
            atuais = {r["cclasstrib"]: dict(r) for r in con.execute("SELECT * FROM ref_cclasstrib")}
            add = [n for n in novos if n[0] not in atuais]
            alt = [n for n in novos if n[0] in atuais and (atuais[n[0]]["descricao"] != n[2]
                                                           or abs((atuais[n[0]]["reducao_pct"] or 0) - n[3]) > 1e-6
                                                           or atuais[n[0]]["cst"] != n[1])]
            oficiais = {n[0] for n in novos}
            fora = sorted(c for c in atuais if c not in oficiais)
            con.executemany("""INSERT INTO ref_cclasstrib (cclasstrib, cst, descricao, reducao_pct, validado) VALUES (?,?,?,?,'S')
                               ON CONFLICT(cclasstrib) DO UPDATE SET cst=excluded.cst, descricao=excluded.descricao,
                               reducao_pct=excluded.reducao_pct, validado='S'""", novos)
            if add or alt:
                res["mudou"] = True
                res["resumo"].append(f"cClassTrib: {len(add)} novo(s), {len(alt)} alterado(s)")
                registrar_atualizacao(con, "tabela", "Tabela de classificação tributária (cClassTrib) atualizada",
                                      f"{len(add)} código(s) novo(s) e {len(alt)} alterado(s). "
                                      f"Exemplos: {', '.join(n[0] for n in (add + alt)[:12])}.",
                                      dados={"novos": [n[0] for n in add], "alterados": [n[0] for n in alt]})
            if fora:
                registrar_atualizacao(con, "tabela", "Códigos que não aparecem mais na tabela oficial",
                                      "Mantidos no sistema até revisão da equipe: " + ", ".join(fora[:40]),
                                      status="pendente", dados={"codigos": fora})
        else:
            res["erros"].append("cClassTrib: a fonte não devolveu dados")
    except Exception as e:
        res["erros"].append(f"cClassTrib: {type(e).__name__}")

    # Alíquota da CBS: a do ano corrente e, ainda em 2026, a de 2027 (primeiro ano de cobrança)
    try:
        ano = hoje.year if hoje.year >= 2027 else 2027
        data_aliq = data if hoje.year >= 2027 else f"{ano}-01-15"
        lida = ler_aliquota(buscar(ENDPOINTS["aliquota_cbs"].format(data=data_aliq)))
        if lida and lida[0] and 0 < lida[0] < 40:
            referencia_cbs, propria = lida
            atual = con.execute("SELECT cbs FROM ref_aliquotas WHERE ano=?", (ano,)).fetchone()
            anterior_ref = parametro("cbs_referencia", None, con)
            if (atual is None or atual["cbs"] is None or abs(atual["cbs"] - propria) > 1e-6
                    or anterior_ref != str(referencia_cbs)):
                con.execute("""INSERT INTO ref_aliquotas (ano, cbs, observacao) VALUES (?,?,?)
                               ON CONFLICT(ano) DO UPDATE SET cbs=excluded.cbs""",
                            (ano, propria, f"CBS de {ano} (fonte oficial): referência {referencia_cbs}%, aplicada {propria}%"))
                definir_parametro("cbs_referencia", str(referencia_cbs), con)
                res["mudou"] = True
                txt = str(referencia_cbs).replace(".", ",")
                res["resumo"].append(f"CBS de {ano}: {txt}%")
                registrar_atualizacao(con, "tabela", f"Alíquota de referência da CBS de {ano}: {txt}%",
                                      f"Alíquota aplicada nas notas: {str(propria).replace('.', ',')}%. A simulação dos "
                                      "escritórios que não definiram outra alíquota passa a usar o valor oficial.")
    except Exception as e:
        res["erros"].append(f"Alíquota CBS: {type(e).__name__}")

    # Versão da calculadora oficial
    try:
        v = buscar(ENDPOINTS["versao"])
        if isinstance(v, dict):
            versao = " · ".join(str(v[k]) for k in ("versaoApp", "versaoDb") if v.get(k)) or str(_campo(v, "versao", "version"))
        else:
            versao = str(v)
        versao = versao[:60]
        anterior = parametro("calculadora_versao", None, con)
        if versao and versao != "None" and versao != anterior:
            definir_parametro("calculadora_versao", versao, con)
            if anterior:
                registrar_atualizacao(con, "calculadora", f"Nova versão da calculadora oficial: {versao}",
                                      f"Versão anterior: {anterior}. As tabelas foram conferidas na mesma rotina.")
    except Exception as e:
        res["erros"].append(f"Versão: {type(e).__name__}")

    res["ok"] = len(res["erros"]) < 4
    definir_parametro("sincronizacao_em", datetime.now().strftime("%Y-%m-%d %H:%M"), con)
    definir_parametro("sincronizacao_status", "ok" if not res["erros"] else ("parcial" if res["ok"] else "erro"), con)
    definir_parametro("sincronizacao_erros", "; ".join(res["erros"])[:500], con)
    if res["mudou"]:
        definir_parametro("regras_atualizadas_em", hoje.isoformat(), con)
    return res


# ---------------------------------------------------------------- 2. reconferência
def reconferir(con, dias: int = 120) -> dict:
    """Reconfere as notas recentes com as regras novas e avisa cada escritório."""
    from .servicos import reauditar_empresa
    ref = referencia(con)
    desde = (date.today() - timedelta(days=dias)).isoformat()
    por_esc: dict[int, int] = {}
    empresas = con.execute("""SELECT DISTINCT e.id, e.escritorio_id FROM empresas e JOIN notas n ON n.empresa_id=e.id
                              WHERE n.emissao >= ? OR n.criado_em >= ?""", (desde, desde)).fetchall()
    for e in empresas:
        antes = {r["id"]: r["status"] for r in con.execute("SELECT id, status FROM notas WHERE empresa_id=?", (e["id"],))}
        reauditar_empresa(con, ref, e["id"])
        depois = {r["id"]: r["status"] for r in con.execute("SELECT id, status FROM notas WHERE empresa_id=?", (e["id"],))}
        mud = sum(1 for k, v in depois.items() if antes.get(k) != v)
        if mud:
            por_esc[e["escritorio_id"]] = por_esc.get(e["escritorio_id"], 0) + mud
        from .gestao import tarefas_automaticas
        tarefas_automaticas(con, e["escritorio_id"], [e["id"]])
    from .alertas import criar_alerta
    for esc, n in por_esc.items():
        criar_alerta(con, esc, "regra", f"Regras atualizadas: {n} nota(s) mudaram de situação",
                     "O sistema reconferiu as notas recentes com as regras oficiais novas. Confira as empresas com erro.",
                     "/atualizacoes")
    return {"empresas": len(empresas), "notas_mudaram": sum(por_esc.values())}


# ---------------------------------------------------------------- 3. rotina do contador
def rotina_escritorios(con, hoje: date | None = None) -> int:
    from .automacoes import dias_sem_envio
    from .gestao import criar_tarefa
    hoje = hoje or date.today()
    mes_ant = (hoje.replace(day=1) - timedelta(days=1))
    ref_mes = f"{mes_ant.month:02d}/{mes_ant.year}"
    chave_mes = hoje.strftime("%Y-%m")
    criadas = 0
    empresas = con.execute("""SELECT e.*, MAX(n.emissao) ultima FROM empresas e LEFT JOIN notas n ON n.empresa_id=e.id
                              GROUP BY e.id""").fetchall()

    def nova(e, chave, titulo, venc_dia):
        nonlocal criadas
        venc = hoje.replace(day=min(venc_dia, 28))
        dias = max(0, (venc - hoje).days)
        if criar_tarefa(con, e["escritorio_id"], e["id"], titulo, dias, chave, unica=True):
            criadas += 1

    for e in empresas:
        if hoje.day <= 5:
            nova(e, f"xml-{chave_mes}", f"Pedir os XML de {ref_mes} ao cliente", 5)
        d = dias_sem_envio(e["ultima"])
        if d is not None and d > 35:
            nova(e, f"sem-envio-{chave_mes}", f"Cobrar os XML: sem notas há {d} dias", hoje.day + 2)
        if hoje.day >= 15:
            nova(e, f"fechamento-{chave_mes}", f"Fechar a conferência de IBS/CBS de {hoje.month:02d}/{hoje.year}", 25)
        if hoje.day >= 22:
            nova(e, f"relatorio-{chave_mes}", "Enviar o relatório mensal ao cliente", 28)
    return criadas


# ---------------------------------------------------------------- 4. radar da legislação (IA)
PROMPT_RADAR = """Você monitora a reforma tributária do consumo no Brasil (IBS, CBS, Imposto Seletivo; EC 132/2023,
LC 214/2025 e alterações) para um sistema usado por escritórios de contabilidade. Hoje é {hoje}.
Pesquise novidades publicadas nos últimos {dias} dias em fontes oficiais: Diário Oficial da União, Receita Federal,
Comitê Gestor do IBS, Senado (resoluções de alíquota), Portal da NF-e (notas técnicas e informes técnicos), Portal da
NFS-e, CONFAZ e ANVISA/CMED (lista de medicamentos). Ignore opiniões e notícias sem ato oficial.
Responda SOMENTE com JSON: {{"itens": [{{"titulo": "...", "resumo": "até 3 frases, o que muda na prática para o contador",
"data": "AAAA-MM-DD", "fonte": "órgão e ato", "link": "https://...", "tipo": "tabela|aliquota|prazo|interpretacao|informativo",
"setores": ["..."]}}]}}. Se não houver nada novo, responda {{"itens": []}}."""


def radar_legislacao(con, dias: int = 8, chamar=None) -> int:
    chave = os.environ.get("ANTHROPIC_API_KEY")
    if not chave and chamar is None:
        return 0
    corpo = {"model": os.environ.get("RADAR_MODELO", os.environ.get("ASSISTENTE_MODELO", "claude-sonnet-5-5")),
             "max_tokens": 3000,
             "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 8}],
             "messages": [{"role": "user", "content": PROMPT_RADAR.format(hoje=date.today().strftime("%d/%m/%Y"), dias=dias)}]}
    if chamar is None:
        from .assistente.motor import _chamar_api
        resp = _chamar_api(corpo, chave)
    else:
        resp = chamar(corpo)
    texto = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    ini, fim = texto.find("{"), texto.rfind("}")
    if ini < 0 or fim < 0:
        return 0
    try:
        itens = json.loads(texto[ini:fim + 1]).get("itens", [])
    except ValueError:
        return 0
    novos = 0
    for it in itens[:15]:
        titulo = str(it.get("titulo", "")).strip()
        if not titulo or con.execute("SELECT 1 FROM atualizacoes WHERE titulo=? AND tipo='lei'", (titulo[:200],)).fetchone():
            continue
        link = str(it.get("link") or "")
        registrar_atualizacao(con, "lei", titulo, str(it.get("resumo", "")), fonte=str(it.get("fonte") or "Radar da legislação"),
                              link=link if link.startswith("https://") else None, status="pendente", dados=it)
        novos += 1
    return novos


# ---------------------------------------------------------------- orquestração
def rotina_diaria(caminho_db: str, forcar: bool = False, buscar=_get) -> dict | None:
    if not _trava.acquire(blocking=False):
        return None
    con = conectar(caminho_db)
    try:
        hoje = date.today()
        if not forcar and parametro("rotina_em", None, con) == hoje.isoformat():
            return None
        definir_parametro("rotina_em", hoje.isoformat(), con)
        con.commit()
        r = {"sincronizacao": sincronizar_tabelas(con, hoje, buscar)}
        con.commit()
        if r["sincronizacao"]["mudou"]:
            r["reconferencia"] = reconferir(con)
            avisar_todos(con, "Regras da reforma atualizadas automaticamente",
                         "Sincronizamos com a fonte oficial da Receita: " + "; ".join(r["sincronizacao"]["resumo"]) + ".")
        r["tarefas_criadas"] = rotina_escritorios(con, hoje)
        ultimo_radar = parametro("radar_em", None, con)
        if forcar or not ultimo_radar or (hoje - date.fromisoformat(ultimo_radar)).days >= 7:
            try:
                r["radar_novidades"] = radar_legislacao(con)
                definir_parametro("radar_em", hoje.isoformat(), con)
            except Exception as e:
                r["radar_erro"] = type(e).__name__
        con.commit()
        return r
    finally:
        con.close()
        _trava.release()


def disparar_se_preciso(app, forcar: bool = False) -> str:
    """Chamado a cada acesso: roda a rotina em segundo plano uma vez por dia."""
    hoje = date.today().isoformat()
    if not forcar and _dia_verificado["dia"] == hoje:
        return "ja_rodou_hoje"
    caminho = app.config["DATABASE"]
    con = conectar(caminho)
    try:
        ja = parametro("rotina_em", None, con) == hoje
    finally:
        con.close()
    if ja and not forcar:
        _dia_verificado["dia"] = hoje
        return "ja_rodou_hoje"
    _dia_verificado["dia"] = hoje
    threading.Thread(target=rotina_diaria, args=(caminho, forcar), daemon=True).start()
    return "iniciada"
