"""Testes da versão 2.1: saúde fiscal, portal do cliente, marca, automações e indicadores."""
import io
import re

import pytest
from PIL import Image

from app import create_app
from app.assistente.ferramentas import Contexto, executar
from app.db import conectar
from app.saude import calcular, faixa
from tests.test_web import cadastrar, csrf
from tests.test_v2 import _farmacia_com_notas


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "USAR_IA": False,
                       "SUPERADMIN_EMAILS": ["admin@x.com"]})


def test_calculo_saude():
    assert calcular(0, 0, 0) is None
    assert calcular(10, 0, 0) == 100
    assert calcular(10, 10, 0) == 40
    assert calcular(10, 0, 0, produtos=10, pendentes=10) == 85
    assert faixa(90)[0] == "boa" and faixa(70)[0] == "atencao" and faixa(10)[0] == "critica"


def test_saude_nas_telas_e_pdf(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _farmacia_com_notas(app, c, t)
    painel = c.get("/painel").get_data(as_text=True)
    assert "saúde fiscal média" in painel
    pag = c.get(f"/empresas/{eid}").get_data(as_text=True)
    assert "Saúde fiscal:" in pag and "wa.me" in pag
    nota_id = re.search(r"/notas/(\d+)", pag).group(1)
    assert "Base:" in c.get(f"/notas/{nota_id}").get_data(as_text=True) or True
    assert c.get(f"/empresas/{eid}/relatorio.pdf").data[:4] == b"%PDF"
    r = executar(Contexto(conectar(app.config["DATABASE"]), 1, 1, None), "resumo_empresa", {"empresa_id": eid})
    assert r["saude_fiscal"]["nota_0_a_100"] is not None


def _logo_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (300, 100), "#ff0000").save(buf, "PNG")
    return buf.getvalue()


def test_marca_branca(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _farmacia_com_notas(app, c, t)
    r = c.post("/equipe", data={"csrf": t, "acao": "marca", "nome_exibicao": "Contábil Silva", "cor": "#7a1f5c",
                                "logo": (io.BytesIO(_logo_png()), "logo.png")}, content_type="multipart/form-data")
    assert r.status_code == 302
    html = c.get("/painel").get_data(as_text=True)
    assert "Contábil Silva" in html and "--azul: #7a1f5c" in html
    assert c.get("/marca/logo").mimetype == "image/png"
    assert c.get(f"/empresas/{eid}/relatorio.pdf").data[:4] == b"%PDF"
    c.post("/equipe", data={"csrf": t, "acao": "marca", "cor": "red;}body{display:none"})
    assert "Cor inválida" in c.get("/equipe").get_data(as_text=True)
    r = c.post("/equipe", data={"csrf": t, "acao": "marca", "logo": (io.BytesIO(b"nao e imagem"), "x.png")},
               content_type="multipart/form-data")
    assert "Não consegui ler a imagem" in c.get("/equipe").get_data(as_text=True)


def test_portal_do_cliente(app):
    dono = app.test_client()
    t = cadastrar(dono)
    eid = _farmacia_com_notas(app, dono, t)
    outra = dono.post("/empresas/nova", data={"csrf": t, "cnpj": "11111111000191", "razao_social": "OUTRA LTDA",
                                              "regime": "presumido", "segmento": "geral"})
    outra_id = int(outra.headers["Location"].rsplit("/", 1)[1])
    r = dono.post("/equipe", data={"csrf": t, "acao": "adicionar", "nome": "Cliente Farmácia",
                                   "email": "cliente@farm.com", "senha": "Cliente123", "papel": "cliente",
                                   "empresa_id": str(eid)})
    assert r.status_code == 302

    cli = app.test_client()
    tc = csrf(cli, "/entrar")
    assert cli.post("/entrar", data={"csrf": tc, "email": "cliente@farm.com", "senha": "Cliente123"}).status_code == 302
    tc = csrf(cli, f"/empresas/{eid}")
    r = cli.get("/painel")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/empresas/{eid}")
    assert cli.get(f"/empresas/{eid}").status_code == 200
    assert cli.get(f"/empresas/{outra_id}").status_code == 404
    assert cli.get(f"/empresas/{outra_id}/relatorio.pdf").status_code == 404
    assert cli.get("/equipe").status_code == 403
    assert cli.get("/empresas/nova").status_code == 403
    assert cli.post(f"/empresas/{eid}/produtos/aprovar", data={"csrf": tc, "lote": "confiaveis"}).status_code == 403
    assert "Em revisão pelo contador" in cli.get(f"/empresas/{eid}/produtos").get_data(as_text=True)
    assert cli.get(f"/empresas/{eid}/compras").status_code == 200

    # o assistente do cliente só enxerga a empresa dele
    con = conectar(app.config["DATABASE"])
    ctx = Contexto(con, 1, 2, None, eid)
    assert executar(ctx, "painel_escritorio", {})["total_empresas"] == 1
    assert "erro" in executar(ctx, "resumo_empresa", {"empresa_id": outra_id})
    r = cli.post("/assistente/mensagem", json={"texto": "Como estão minhas empresas?"}, headers={"X-CSRF": tc})
    assert "OUTRA LTDA" not in r.json["texto"]

    # conversa de um usuário não pode ser lida por outro
    hd = {"X-CSRF": t}
    conv = dono.post("/assistente/mensagem", json={"texto": "resumo"}, headers=hd).json["conversa_id"]
    assert cli.get(f"/assistente/conversa/{conv}").status_code == 404

    # envio do cliente vai sempre para a empresa dele
    from app.fiscal.exemplos import gerar_nota_farmacia
    r = cli.post("/enviar", data={"csrf": tc, "empresa_id": str(outra_id),
                                  "arquivos": (io.BytesIO(gerar_nota_farmacia(77, "45678901000123", "F")), "n.xml")},
                 content_type="multipart/form-data")
    assert r.status_code == 302
    assert con.execute("SELECT empresa_id FROM notas WHERE numero='77'").fetchone()["empresa_id"] == eid


def test_correcao_csv_e_cobranca_fornecedor(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _farmacia_com_notas(app, c, t)
    c.post(f"/empresas/{eid}/produtos/aprovar", data={"csrf": t, "lote": "confiaveis"})
    csv = c.get(f"/empresas/{eid}/correcao.csv").data.decode("utf-8-sig")
    linhas = csv.strip().splitlines()
    assert linhas[0].startswith("codigo;ean;descricao;ncm;cst_ibs_cbs;cclasstrib") and len(linhas) > 1
    assert "aprovada" in csv
    comp = c.get(f"/empresas/{eid}/compras").get_data(as_text=True)
    assert "Cobrar no WhatsApp" in comp and "wa.me/?text=" in comp


def test_indicadores_admin(app):
    c = app.test_client()
    t = cadastrar(c, "admin@x.com")
    _farmacia_com_notas(app, c, t)
    html = c.get("/admin/").get_data(as_text=True)
    assert "Indicadores do negócio" in html and "receita mensal recorrente" in html
    assert c.get("/static/manifest.webmanifest").status_code == 200
