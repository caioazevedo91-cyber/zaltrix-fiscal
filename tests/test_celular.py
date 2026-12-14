import json
from tests.test_web import app  # noqa: F401



def test_app_instalavel(app):
    client = app.test_client()
    r = client.get("/sw.js")
    assert r.status_code == 200 and b"serviceWorker" not in r.data and b"fetch" in r.data
    assert r.headers.get("Service-Worker-Allowed") == "/"
    assert client.get("/offline").status_code == 200
    m = json.loads(client.get("/static/manifest.webmanifest").data)
    assert m["display"] == "standalone" and any(i["purpose"] == "maskable" for i in m["icons"])


def test_paginas_da_loja(app):
    c = app.test_client()
    assert c.get("/privacidade").status_code == 200
    assert c.get("/excluir-conta").status_code == 200
    j = json.loads(c.get("/.well-known/assetlinks.json").data)
    assert j[0]["target"]["package_name"] == "br.com.zaltrix.fiscal" and len(j[0]["target"]["sha256_cert_fingerprints"]) >= 1


def test_excluir_conta(app):
    from tests.test_web import cadastrar
    c = app.test_client()
    t = cadastrar(c, email="sai@x.com")
    r = c.post("/excluir-conta", data={"csrf": t, "senha": "errada"})
    assert c.get("/painel").status_code == 200
    r = c.post("/excluir-conta", data={"csrf": t, "senha": "Senha1234"})
    assert r.status_code == 302
    assert c.get("/painel").status_code == 302
    from app.db import conectar
    con = conectar(app.config["DATABASE"])
    assert con.execute("SELECT COUNT(*) FROM usuarios WHERE email='sai@x.com'").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM escritorios").fetchone()[0] == 0
