"""Testes da versão 2: farmácia, radar, monofásico, compras, alertas, base de conhecimento e assistente."""
import io
import json
import re

import pytest

from app import create_app
from app.assistente.ferramentas import Contexto, executar
from app.assistente.motor import responder_basico
from app.db import conectar, referencia
from app.fiscal.auditor import auditar
from app.fiscal.exemplos import gerar_nota_compra, gerar_nota_farmacia, gerar_zip_farmacia
from app.fiscal.parser import ler_nota
from app.fiscal.referencia import referencia_dos_csv
from tests.test_web import cadastrar

REF = referencia_dos_csv()
FARM = ("45678901000123", "FARMACIA TESTE LTDA")


def regras(xml):
    return {a.regra for a in auditar(ler_nota(xml), REF)}


@pytest.mark.parametrize("erro,regra", [("med_sem_reducao", "R17"), ("zero_cobrado", "R16"), ("valor", "R08")])
def test_regras_medicamento(erro, regra):
    for s in range(3):
        assert regra in regras(gerar_nota_farmacia(1 + s, *FARM, erro=erro, seed=s))


def test_farmacia_correta_sem_erros():
    for s in range(5):
        assert regras(gerar_nota_farmacia(10 + s, *FARM, seed=s)) == set()


def test_lista_zero_por_descricao_e_ean():
    assert REF.na_lista_zero("30049069", None, "ABACAVIR 300MG 60 COMP") is not None
    assert REF.na_lista_zero("30049069", None, "DIPIRONA 500MG") is None
    assert REF.na_lista_zero("33030010", None, "ABACAVIR PERFUME") is None  # não é medicamento


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "USAR_IA": False,
                       "SUPERADMIN_EMAILS": ["admin@x.com"]})


def _farmacia_com_notas(app, c, t):
    r = c.post("/empresas/nova", data={"csrf": t, "cnpj": FARM[0], "razao_social": FARM[1], "regime": "simples",
                                       "segmento": "farmacia", "uf": "MG"})
    eid = int(r.headers["Location"].rsplit("/", 1)[1])
    z = gerar_zip_farmacia(40, *FARM, compras=10, seed=3)
    c.post("/enviar", data={"csrf": t, "empresa_id": str(eid), "arquivos": (io.BytesIO(z), "f.zip")},
           content_type="multipart/form-data")
    return eid


def test_telas_farmacia(app):
    c = app.test_client()
    t = cadastrar(c, "admin@x.com")
    eid = _farmacia_com_notas(app, c, t)
    mono = c.get(f"/empresas/{eid}/monofasico?aliquota=7,5").get_data(as_text=True)
    assert "Recuperação do PIS/Cofins monofásico" in mono and "R$" in mono
    comp = c.get(f"/empresas/{eid}/compras").get_data(as_text=True)
    assert "DISTRIBUIDORA FARMA MINAS LTDA" in comp
    al = c.get("/alertas").get_data(as_text=True)
    assert "erro crítico" in al and "Resumo" in al


def test_radar_lista_zero(app):
    c = app.test_client()
    t = cadastrar(c, "admin@x.com")
    eid = _farmacia_com_notas(app, c, t)
    csv_atual = c.get("/admin/tabela/lista_zero.csv").data.decode("utf-8-sig")
    novo = csv_atual + "LOSARTANA,30049069,,Doenças cardiovasculares,Teste,S\n"
    r = c.post("/admin/tabela/lista_zero", data={"csrf": t, "arquivo": (io.BytesIO(novo.encode()), "l.csv"),
                                                 "aviso": "Nova lista publicada"}, content_type="multipart/form-data")
    assert r.status_code == 302
    con = conectar(app.config["DATABASE"])
    p = con.execute("SELECT lista_zero, status FROM produtos WHERE empresa_id=? AND descricao LIKE 'LOSARTANA%'",
                    (eid,)).fetchone()
    assert p["lista_zero"] == 1 and p["status"] == "pendente"
    titulos = [a["titulo"] for a in con.execute("SELECT titulo FROM alertas")]
    assert any("alíquota zero" in x for x in titulos) and "Nova lista publicada" in titulos


def test_base_conhecimento_e_admin(app):
    c = app.test_client()
    t = cadastrar(c, "admin@x.com")
    assert "Medicamentos na reforma" in c.get("/admin/conhecimento").get_data(as_text=True)
    r = c.post("/admin/conhecimento/novo", data={"csrf": t, "titulo": "Prazo especial de teste XPTO",
                                                 "categoria": "legislacao", "conteudo": "O prazo XPTO termina em março.",
                                                 "fonte": "Nota técnica X", "avisar": "1"})
    assert r.status_code == 302
    con = conectar(app.config["DATABASE"])
    ctx = Contexto(con, 1, 1, None)
    out = executar(ctx, "consultar_base_conhecimento", {"pergunta": "qual o prazo XPTO?"})
    assert out["artigos"][0]["titulo"] == "Prazo especial de teste XPTO"


def test_assistente_basico_web(app):
    c = app.test_client()
    t = cadastrar(c)
    _farmacia_com_notas(app, c, t)
    h = {"X-CSRF": t}
    r = c.post("/assistente/mensagem", json={"texto": "Como estão minhas empresas?"}, headers=h)
    assert r.status_code == 200 and "FARMACIA TESTE" in r.json["texto"] and r.json["modo"] == "basico"
    cid = r.json["conversa_id"]
    r2 = c.post("/assistente/mensagem", json={"texto": "Medicamentos têm alíquota zero?", "conversa_id": cid}, headers=h)
    assert "60%" in r2.json["texto"] and r2.json["conversa_id"] == cid
    assert c.post("/assistente/avaliar", json={"mensagem_id": r2.json["mensagem_id"], "util": True}, headers=h).json["ok"]
    s = c.post("/assistente/suporte", json={"conversa_id": cid}, headers=h).json
    assert s["chamado"] >= 1
    assert "Aguardando" in c.get("/chamados").get_data(as_text=True)
    assert c.post("/assistente/mensagem", json={"texto": "oi"}).status_code == 400  # sem CSRF
    assert "Assistente Zaltrix" in c.get("/painel").get_data(as_text=True)


def test_ferramentas_isoladas_por_escritorio(app):
    a, b = app.test_client(), app.test_client()
    ta = cadastrar(a, "a@a.com", "A")
    eid = _farmacia_com_notas(app, a, ta)
    cadastrar(b, "b@b.com", "B")
    con = conectar(app.config["DATABASE"])
    ctx_b = Contexto(con, 2, 2, None)
    assert "erro" in executar(ctx_b, "resumo_empresa", {"empresa_id": eid})
    assert "erro" in executar(ctx_b, "detalhar_nota", {"nota_id": 1})
    assert executar(ctx_b, "painel_escritorio", {})["total_empresas"] == 0
    ctx_a = Contexto(con, 1, 1, None)
    assert executar(ctx_a, "resumo_empresa", {"empresa_id": eid})["notas"]["notas"] == 50
    assert executar(ctx_a, "estimar_recuperacao_monofasico", {"empresa_id": eid})["total"] > 0


def test_modo_basico_intencoes(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _farmacia_com_notas(app, c, t)
    con = conectar(app.config["DATABASE"])
    casos = {
        "o que significa a regra R16?": "lista de alíquota zero",
        "explique a regra 8": "R08",
        "quanto posso recuperar do monofásico?": "Estimativa",
        "créditos nas compras": "notas de compra",
        "nota 5001": "nota 5001",
        "o que é split payment": "Split payment",
        "qual a cor do céu": "Não encontrei",
    }
    for pergunta, esperado in casos.items():
        r = responder_basico(Contexto(con, 1, 1, None), pergunta)
        assert esperado in r["texto"], (pergunta, r["texto"][:200])


def test_assistente_com_ia_simulada(app, monkeypatch):
    """Simula a API da IA: primeiro pede uma ferramenta, depois responde com o resultado."""
    c = app.test_client()
    t = cadastrar(c)
    _farmacia_com_notas(app, c, t)
    chamadas = []

    def falso(corpo, chave):
        chamadas.append(corpo)
        if len(chamadas) == 1:
            assert any(f["name"] == "painel_escritorio" for f in corpo["tools"])
            return {"content": [{"type": "tool_use", "id": "t1", "name": "painel_escritorio", "input": {}}]}
        resultado = json.loads(corpo["messages"][-1]["content"][0]["content"])
        nome = resultado["empresas"][0]["razao_social"]
        return {"content": [{"type": "text", "text": f"Sua empresa com mais erros é **{nome}**."}]}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "teste")
    monkeypatch.setattr("app.assistente.motor._chamar_api", falso)
    r = c.post("/assistente/mensagem", json={"texto": "qual empresa tem mais erros?"}, headers={"X-CSRF": t})
    assert r.json["modo"] == "ia" and "FARMACIA TESTE LTDA" in r.json["texto"]
    assert r.json["ferramentas"] == ["painel_escritorio"]

    def quebrado(corpo, chave):
        raise TimeoutError()
    monkeypatch.setattr("app.assistente.motor._chamar_api", quebrado)
    r = c.post("/assistente/mensagem", json={"texto": "Como estão minhas empresas?"}, headers={"X-CSRF": t})
    assert r.json["modo"] == "basico" and "indisponível" in r.json["texto"]


def test_api_assistente_e_resumo(app):
    c = app.test_client()
    t = cadastrar(c)
    _farmacia_com_notas(app, c, t)
    token = re.search(r'class="token">([^<]+)<', c.get("/equipe").get_data(as_text=True)).group(1)
    h = {"Authorization": f"Bearer {token}"}
    r = c.post("/api/v1/assistente", json={"texto": "Como estão minhas empresas?"}, headers=h)
    assert r.status_code == 200 and "FARMACIA" in r.json["texto"]
    assert "Resumo fiscal" in c.get("/api/v1/resumo", headers=h).json["texto"]
    assert len(c.get("/api/v1/alertas", headers=h).json["alertas"]) >= 1


def test_webhook_configuracao(app):
    c = app.test_client()
    t = cadastrar(c)
    r = c.post("/equipe", data={"csrf": t, "acao": "webhook", "webhook_url": "http://inseguro.com"})
    assert r.status_code == 302
    assert "precisa começar com https" in c.get("/equipe").get_data(as_text=True)
    c.post("/equipe", data={"csrf": t, "acao": "webhook", "webhook_url": "https://exemplo.com/hook"})
    assert "https://exemplo.com/hook" in c.get("/equipe").get_data(as_text=True)


def test_migracao_banco_antigo(tmp_path):
    """Um banco da versão 1 ganha as colunas novas ao iniciar a versão 2."""
    caminho = tmp_path / "v1.db"
    con = conectar(str(caminho))
    con.executescript("""CREATE TABLE escritorios (id INTEGER PRIMARY KEY, nome TEXT NOT NULL, cnpj TEXT,
        plano TEXT NOT NULL DEFAULT 'teste', limite_cnpjs INTEGER NOT NULL DEFAULT 5, api_token TEXT UNIQUE,
        criado_em TEXT NOT NULL DEFAULT (datetime('now')));
        CREATE TABLE empresas (id INTEGER PRIMARY KEY, escritorio_id INTEGER NOT NULL, cnpj TEXT NOT NULL,
        razao_social TEXT NOT NULL, regime TEXT NOT NULL DEFAULT 'presumido', uf TEXT,
        criado_em TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (escritorio_id, cnpj));""")
    con.commit()
    con.close()
    create_app({"DATABASE": str(caminho), "TESTING": True})
    cols = {r[1] for r in conectar(str(caminho)).execute("PRAGMA table_info(empresas)")}
    assert "segmento" in cols
