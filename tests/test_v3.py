"""Versão 3.0: reforma por nicho, tarefas, fornecedores, oportunidades, ferramentas e copiloto."""
import io
import re

from app.assistente.ferramentas import Contexto, executar
from app.db import conectar
from app.fiscal.exemplos import gerar_zip
from app import nichos as nx
from app.sped import exemplo, juntar, ler_sped
from tests.test_web import app, cadastrar, csrf  # noqa: F401


def _envio(c, t, n=20, taxa=0.6):
    z = gerar_zip(n, "12345678000190", "LOJA TESTE LTDA", taxa_erro=taxa, seed=3)
    r = c.post("/enviar", data={"csrf": t, "empresa_id": "", "arquivos": (io.BytesIO(z), "n.zip")},
               content_type="multipart/form-data")
    assert r.status_code == 302
    return int(re.search(r"/empresas/(\d+)", c.get("/painel").get_data(as_text=True)).group(1))


def test_sped_exemplo():
    icms, ctb = exemplo()
    r = juntar([ler_sped(icms), ler_sped(ctb)])
    assert len(r) == 1
    v = r[0].valores()
    assert v["faturamento"] == 182400
    assert abs(v["compras_pct"] - 71.5) < 0.1
    assert abs(v["icms_iss_pct"] - 7.2) < 0.01
    assert abs(v["pis_cofins_pct"] - 3.36) < 0.01


def test_calculadoras():
    cfg = dict(nx.CONFIG_PADRAO)
    p = nx.calc_preco(100, 18, 20, 0, 0, cfg)
    assert p["novo"] > p["liquido"] > 0
    s = nx.calc_simples(80000, 100, 10, 40, 40, 0, cfg)
    assert s["cred_fora"] > s["cred_dentro"]
    assert nx.calc_split(100000, 100, 10, 30)["capital"] == 10000


def test_reforma_tarefas_oportunidades(app):  # noqa: F811
    c = app.test_client()
    t = cadastrar(c)
    eid = _envio(c, t)

    # tarefa automática criada pelas notas com erro crítico
    tarefas = c.get("/tarefas").get_data(as_text=True)
    assert "nota(s) com erro crítico" in tarefas

    pag = c.get(f"/empresas/{eid}/reforma").get_data(as_text=True)
    assert "Reforma e diagnóstico" in pag and "Checklist do contador" in pag
    r = c.post(f"/empresas/{eid}/reforma", data={"csrf": t, "acao": "dados", "nicho": "restaurante", "faturamento": "150000",
                                                "compras_pct": "35", "pis_cofins_pct": "3,65", "icms_iss_pct": "3,2",
                                                "reducao_pct": "40", "telefone": "(35) 99999-0000"})
    assert r.status_code == 302
    c.post(f"/empresas/{eid}/reforma", data={"csrf": t, "acao": "diag", "b2b": "on", "contr": "on", "margem": "on"})
    c.post(f"/empresas/{eid}/reforma", data={"csrf": t, "acao": "checklist", "c0": "on"})
    pag = c.get(f"/empresas/{eid}/reforma").get_data(as_text=True)
    assert "Bares, restaurantes" in pag and "wa.me/5535999990000" in pag
    assert "Revisão de contratos" in pag

    op = c.get("/oportunidades").get_data(as_text=True)
    assert "LOJA TESTE LTDA" in op and "Enviar proposta" in op
    c.post("/oportunidades", data={"csrf": t, "h3": "999", "cbs": "9", "ibs": "18"})
    assert "R$ 999,00" in c.get("/oportunidades").get_data(as_text=True)

    # tarefa manual, concluir e excluir
    c.post("/tarefas", data={"csrf": t, "acao": "criar", "empresa_id": eid, "titulo": "Ligar para o cliente",
                             "vencimento": "2030-01-01"})
    pag = c.get("/tarefas").get_data(as_text=True)
    assert "Ligar para o cliente" in pag
    tid = re.findall(r'name="id" value="(\d+)"', pag)[0]
    c.post("/tarefas", data={"csrf": t, "acao": "feito", "id": tid})
    assert c.post("/tarefas", data={"csrf": t, "acao": "excluir", "id": tid, "voltar": "//evil.com"}).headers["Location"] == "/tarefas"

    assert "Agenda" in c.get("/painel").get_data(as_text=True)
    assert c.get("/fornecedores").status_code == 200
    for aba in ("sped", "preco", "simples", "split"):
        assert c.get(f"/ferramentas?aba={aba}").status_code == 200


def test_sped_aplicar(app):  # noqa: F811
    c = app.test_client()
    t = cadastrar(c)
    pag = c.post("/ferramentas", data={"csrf": t, "aba": "sped", "acao": "exemplo"}).get_data(as_text=True)
    assert "COMERCIAL EXEMPLO LTDA" in pag and "Cadastrar a empresa" in pag
    campos = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', pag.split("acao\" value=\"aplicar\"")[1].split("</form>")[0]))
    campos.update(csrf=t, aba="sped", acao="aplicar")
    r = c.post("/ferramentas", data=campos)
    assert r.status_code == 302 and "/reforma" in r.headers["Location"]
    assert "182400" in c.get(r.headers["Location"]).get_data(as_text=True)


def test_copiloto_ferramentas(app):  # noqa: F811
    c = app.test_client()
    t = cadastrar(c)
    eid = _envio(c, t)
    con = conectar(app.config["DATABASE"])
    esc = con.execute("SELECT escritorio_id FROM empresas WHERE id=?", (eid,)).fetchone()[0]
    ctx = Contexto(db=con, escritorio_id=esc, usuario_id=None, conversa_id=None)
    r = executar(ctx, "criar_tarefa", {"empresa_id": eid, "titulo": "Revisar classificação", "dias": 5})
    assert r["tarefa"]
    assert any(x["titulo"] == "Revisar classificação" for x in executar(ctx, "listar_tarefas", {})["tarefas"])
    assert executar(ctx, "concluir_tarefa", {"tarefa_id": r["tarefa"]})["status"] == "concluída"
    assert "risco_0_100" in executar(ctx, "reforma_empresa", {"empresa_id": eid})
    assert "oportunidades" in executar(ctx, "oportunidades_consultoria", {})
    assert "fornecedores" in executar(ctx, "fornecedores_com_erro", {})
    # outro escritório não enxerga a empresa
    outro = Contexto(db=con, escritorio_id=esc + 999, usuario_id=None, conversa_id=None)
    assert "erro" in executar(outro, "criar_tarefa", {"empresa_id": eid, "titulo": "x"})
    # usuário cliente (portal) não cria tarefa
    cliente = Contexto(db=con, escritorio_id=esc, usuario_id=None, conversa_id=None, empresa_restrita=eid)
    assert "erro" in executar(cliente, "criar_tarefa", {"empresa_id": eid, "titulo": "x"})


def test_nichos_publico_e_carteira(app):  # noqa: F811
    c = app.test_client()
    pag = c.get("/nichos?n=bebidas").get_data(as_text=True)
    assert "Adegas, bebidas e tabacarias" in pag and "Imposto Seletivo" in pag and "Supermercados" in pag
    t = cadastrar(c)
    eid = _envio(c, t)
    c.post(f"/empresas/{eid}/reforma", data={"csrf": t, "acao": "dados", "nicho": "bebidas", "faturamento": "1000"})
    pag = c.get("/nichos?n=bebidas").get_data(as_text=True)
    assert "LOJA TESTE LTDA" in pag and "1 na carteira" in pag
    assert c.get("/ferramentas?aba=nichos").status_code == 302
