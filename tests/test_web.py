import io
import re

import pytest

from app import create_app
from app.fiscal.exemplos import gerar_nota, gerar_zip


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "USAR_IA": False,
                       "SUPERADMIN_EMAILS": ["admin@x.com"]})


def csrf(client, url="/entrar"):
    html = client.get(url).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def cadastrar(client, email="ana@escritorio.com", escritorio="Escritório Ana"):
    t = csrf(client, "/cadastrar")
    r = client.post("/cadastrar", data={"csrf": t, "escritorio": escritorio, "nome": "Ana", "email": email,
                                        "senha": "Senha1234"})
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    return csrf(client, "/painel")


def test_fluxo_completo(app):
    c = app.test_client()
    assert c.get("/").status_code == 200
    assert c.get("/painel").status_code == 302  # exige login
    t = cadastrar(c)

    # Envio com detecção automática de empresa
    z = gerar_zip(25, "12345678000190", "LOJA TESTE LTDA", taxa_erro=0.5)
    r = c.post("/enviar", data={"csrf": t, "empresa_id": "", "arquivos": (io.BytesIO(z), "notas.zip")},
               content_type="multipart/form-data")
    assert r.status_code == 302
    lote = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "LOJA TESTE LTDA" in lote and "notas lidas" in lote

    db_painel = c.get("/painel").get_data(as_text=True)
    eid = re.search(r"/empresas/(\d+)", db_painel).group(1)
    pag = c.get(f"/empresas/{eid}").get_data(as_text=True)
    assert "Erros mais frequentes" in pag
    assert c.get(f"/empresas/{eid}?status=critico&q=10").status_code == 200

    nid = re.search(r"/notas/(\d+)", pag).group(1)
    assert "Itens" in c.get(f"/notas/{nid}").get_data(as_text=True)

    # Produtos: aprovar em lote e individual
    prod = c.get(f"/empresas/{eid}/produtos").get_data(as_text=True)
    assert "Classificação dos produtos" in prod
    r = c.post(f"/empresas/{eid}/produtos/aprovar", data={"csrf": t, "lote": "confiaveis"})
    assert r.status_code == 302
    pend = c.get(f"/empresas/{eid}/produtos?status=pendente").get_data(as_text=True)
    m = re.search(r'name="produto_id" value="(\d+)"', pend)
    if m:
        r = c.post(f"/empresas/{eid}/produtos/aprovar",
                   data={"csrf": t, "produto_id": m.group(1), "cclasstrib": "000001", "acao": "aprovar"})
        assert r.status_code == 302

    # Arquivos
    pdf = c.get(f"/empresas/{eid}/relatorio.pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"
    for url in (f"/empresas/{eid}/produtos.xlsx", f"/empresas/{eid}/erros.xlsx"):
        x = c.get(url)
        assert x.status_code == 200 and x.data[:2] == b"PK"

    # Simulador e equipe
    assert c.post("/simulador", data={"csrf": t, "faturamento_mensal": "150.000,00",
                                      "compras_creditaveis_mensal": "80000", "pis_cofins_pct": "3.65",
                                      "icms_iss_pct": "12", "cbs_ref_pct": "8.8", "ibs_ref_pct": "17.7",
                                      "reducao_media_pct": "0"}).status_code == 200
    assert "Integração por API" in c.get("/equipe").get_data(as_text=True)


def test_csrf_obrigatorio(app):
    c = app.test_client()
    r = c.post("/entrar", data={"email": "a@b.com", "senha": "x"})
    assert r.status_code == 400


def test_isolamento_entre_escritorios(app):
    a, b = app.test_client(), app.test_client()
    ta = cadastrar(a, "a@a.com", "A")
    a.post("/enviar", data={"csrf": ta, "arquivos": (io.BytesIO(gerar_nota(1)), "n.xml")},
           content_type="multipart/form-data")
    eid = re.search(r"/empresas/(\d+)", a.get("/painel").get_data(as_text=True)).group(1)
    cadastrar(b, "b@b.com", "B")
    assert b.get(f"/empresas/{eid}").status_code == 404
    assert b.get(f"/empresas/{eid}/relatorio.pdf").status_code == 404
    assert b.get("/admin/").status_code == 403


def test_api(app):
    c = app.test_client()
    cadastrar(c)
    html = c.get("/equipe").get_data(as_text=True)
    token = re.search(r'class="token">([^<]+)<', html).group(1)
    h = {"Authorization": f"Bearer {token}"}
    assert c.get("/api/v1/empresas").status_code == 401
    r = c.post("/api/v1/validar", data=gerar_nota(3, erro="valor"), headers=h)
    assert r.status_code == 200 and r.json["status"] == "critico"
    r = c.post("/api/v1/auditar", data={"arquivo": (io.BytesIO(gerar_zip(5)), "x.zip")}, headers=h,
               content_type="multipart/form-data")
    assert r.status_code == 200 and r.json["notas"] == 5
    assert len(c.get("/api/v1/empresas", headers=h).json["empresas"]) == 1


def test_admin_tabela(app):
    c = app.test_client()
    t = cadastrar(c, "admin@x.com")
    assert c.get("/admin/").status_code == 200
    csv_atual = c.get("/admin/tabela/ncm.csv").data.decode("utf-8-sig")
    novo = csv_atual + "999999,Teste,000,000001,0,N,teste,S\n"
    r = c.post("/admin/tabela/ncm", data={"csrf": t, "arquivo": (io.BytesIO(novo.encode()), "ncm.csv")},
               content_type="multipart/form-data")
    assert r.status_code == 302
    assert "999999" in c.get("/admin/tabela/ncm").get_data(as_text=True)


def test_arquivo_invalido(app):
    c = app.test_client()
    t = cadastrar(c)
    r = c.post("/enviar", data={"csrf": t, "arquivos": (io.BytesIO(b"<html/>"), "x.xml")},
               content_type="multipart/form-data")
    assert r.status_code == 302
    assert "Arquivos não lidos" in c.get(r.headers["Location"]).get_data(as_text=True)
