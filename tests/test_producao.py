import re

from app import create_app, _sincronizar_superadmins
from app.db import conectar
from tests.test_web import app, cadastrar, csrf  # noqa: F401


def test_demo_nunca_e_admin(tmp_path):
    db = str(tmp_path / "d.db")
    a = create_app({"DATABASE": db, "TESTING": True, "SUPERADMIN_EMAILS": ["demo@zaltrix.com.br", "dono@zaltrix.com.br"]})
    c = a.test_client()
    cadastrar(c, email="demo@zaltrix.com.br")
    c2 = a.test_client()
    cadastrar(c2, email="dono@zaltrix.com.br", escritorio="Zaltrix")
    con = conectar(db)
    adm = dict(con.execute("SELECT email, superadmin FROM usuarios").fetchall())
    assert adm == {"demo@zaltrix.com.br": 0, "dono@zaltrix.com.br": 1}
    con.execute("UPDATE usuarios SET superadmin=1")
    con.commit()
    _sincronizar_superadmins(db, ["dono@zaltrix.com.br"])
    assert dict(con.execute("SELECT email, superadmin FROM usuarios").fetchall())["demo@zaltrix.com.br"] == 0


def test_senha_provisoria_e_troca(app):
    c = app.test_client()
    t = cadastrar(c)
    c.post("/equipe", data={"csrf": t, "acao": "adicionar", "nome": "Bia", "email": "bia@x.com", "senha": "Senha1234", "papel": "membro"})
    con = conectar(app.config["DATABASE"])
    uid = con.execute("SELECT id FROM usuarios WHERE email='bia@x.com'").fetchone()[0]
    r = c.post("/equipe", data={"csrf": t, "acao": "nova_senha", "usuario_id": uid}, follow_redirects=True)
    prov = re.search(r"Senha provisória de Bia: ([a-z0-9-]{14})", r.get_data(as_text=True)).group(1)
    b = app.test_client()
    tb = csrf(b)
    assert b.post("/entrar", data={"csrf": tb, "email": "bia@x.com", "senha": prov}).status_code == 302
    tb = csrf(b, "/minha-senha")
    r = b.post("/minha-senha", data={"csrf": tb, "atual": prov, "nova": "Outra9876", "confirmar": "Outra9876"})
    assert r.headers["Location"].endswith("/painel")


def test_admin_gera_senha(app):
    c = app.test_client()
    cadastrar(c, email="cli@x.com")
    a = app.test_client()
    t = cadastrar(a, email="admin@x.com", escritorio="Zaltrix")
    r = a.post("/admin/senha-provisoria", data={"csrf": t, "email": "cli@x.com"}, follow_redirects=True)
    assert "Senha provisória de" in r.get_data(as_text=True)
