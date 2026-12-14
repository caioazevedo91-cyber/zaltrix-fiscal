"""Versão 5.0: preço máximo (CMED), campanhas das notas, comparativo anônimo e consultor no WhatsApp."""
import io
import json
import re

from app.assistente.ferramentas import Contexto, executar
from app.assistente.motor import responder_basico
from app.cmed import importar, ler_tabela, teto
from app.db import conectar, referencia
from app.fiscal.exemplos_farma import FARMACIAS, cmed_exemplo_csv, gerar_zip_farmacia_rede
from app.fiscal.parser import ler_nota
from app.servicos import processar_envio
from app.whatsapp import chave_telefone, para_whatsapp
from tests.test_web import app, cadastrar, csrf  # noqa: F401


def _rede(app, email="ana@escritorio.com"):
    """Cadastra o escritório e as 5 farmácias de exemplo; devolve o cliente, o csrf e o id da primeira farmácia."""
    c = app.test_client()
    t = cadastrar(c, email=email)
    con = conectar(app.config["DATABASE"])
    esc = con.execute("SELECT escritorio_id FROM usuarios WHERE email=?", (email,)).fetchone()[0]
    con.execute("UPDATE escritorios SET limite_cnpjs=20 WHERE id=?", (esc,))
    importar(con, ler_tabela("cmed.csv", cmed_exemplo_csv()), "teste")
    ref = referencia(con)
    ids = []
    for i, (cnpj, nome, *_r) in enumerate(FARMACIAS):
        fid = con.execute("INSERT INTO empresas (escritorio_id, cnpj, razao_social, regime, uf, segmento) VALUES (?,?,?,?,?,?)",
                          (esc, cnpj, nome, "simples", "MG", "farmacia")).lastrowid
        processar_envio(con, ref, esc, None, "rede.zip", gerar_zip_farmacia_rede(i), empresa_id=fid, usar_ia=False)
        ids.append(fid)
    con.execute("UPDATE empresas SET telefone='(35) 99999-0001' WHERE id=?", (ids[0],))
    con.commit()
    con.close()
    return c, t, ids[0], esc


def test_parser_guarda_quantidade_e_preco_unitario():
    from app.fiscal.exemplos import gerar_nota_farmacia
    n = ler_nota(gerar_nota_farmacia(1, "45678901000123", "FARMACIA X"))
    i = n.itens[0]
    assert i.q_com and i.v_un_com and abs(float(i.q_com) * float(i.v_un_com) - float(i.v_prod)) < 0.02


def test_tabela_cmed_e_teto():
    regs = ler_tabela("lista.csv", cmed_exemplo_csv())
    assert len(regs) == 5
    dip = next(r for r in regs if r["ean"] == "7891000000011")
    assert dip["precos"]["pmc"]["18"] == 9.10 and "12" in dip["precos"]["pf"]
    assert teto(dip["precos"], "pmc", 18) == (9.10, "18")
    assert teto(dip["precos"], "pmc", 18.5)[1] == "18"   # coluna ausente: usa a alíquota abaixo
    try:
        ler_tabela("x.csv", b"a;b\n1;2\n")
        assert False
    except Exception as e:
        assert "cabeçalho" in str(e)


def test_telefone_e_formatacao_whatsapp():
    assert chave_telefone("5535999990001") == chave_telefone("(35) 99999-0001") == chave_telefone("553599990001")
    assert chave_telefone("123") is None
    t = para_whatsapp("**Total**: [abrir](/empresas/1/cmed)", "https://zaltrix.app/")
    assert t == "*Total*: abrir: https://zaltrix.app/empresas/1/cmed"


def test_farmacia_completa(app):
    c, t, fid, esc = _rede(app)
    # Guardião do preço máximo
    h = c.get(f"/empresas/{fid}/cmed").get_data(as_text=True)
    assert "Vendas acima do preço máximo" in h and "DIPIRONA" in h and "MEDFARMA" in h and "Cobrar no WhatsApp" in h
    r = c.post(f"/empresas/{fid}/cmed", data={"csrf": t, "icms": "12"})
    assert r.status_code == 302
    assert "12%" in c.get(f"/empresas/{fid}/cmed").get_data(as_text=True)
    c.post(f"/empresas/{fid}/cmed", data={"csrf": t, "icms": "18"})

    # Campanhas
    h = c.get(f"/empresas/{fid}/campanhas").get_data(as_text=True)
    assert "Lembrete de recompra" in h and "***." in h
    r = c.post(f"/empresas/{fid}/campanhas", data={"csrf": t, "tipo": "recompra",
                                                   "mensagem": "Oi {nome}, seu {produto} na {farmacia}"})
    assert r.status_code == 302
    cid = int(re.search(r"/campanhas/(\d+)", r.headers["Location"]).group(1))
    h = c.get(f"/campanhas/{cid}").get_data(as_text=True)
    assert "FARMACIA SAUDE PASSOS LTDA" in h and "Oi " in h
    csv = c.get(f"/campanhas/{cid}.csv").get_data(as_text=True)
    assert csv.splitlines()[0].endswith("cpf;nome;produto;ultima_compra;mensagem")
    r = c.post(f"/campanhas/{cid}", data={"csrf": t}, follow_redirects=True)
    assert "webhook" in r.get_data(as_text=True)   # sem CRM configurado, orienta

    # Comparativo
    h = c.get(f"/empresas/{fid}/comparativo").get_data(as_text=True)
    assert "economia possível" in h and "200032" in h
    # Página da empresa mostra os atalhos de farmácia
    assert "Preço máximo (CMED)" in c.get(f"/empresas/{fid}").get_data(as_text=True)


def test_campanha_vai_para_o_crm(app, monkeypatch):
    c, t, fid, esc = _rede(app)
    enviados = []
    monkeypatch.setattr("app.alertas.enviar_webhook", lambda url, dados, em_segundo_plano=True: enviados.append(dados))
    con = conectar(app.config["DATABASE"])
    con.execute("UPDATE escritorios SET webhook_url='https://crm.exemplo/entrada' WHERE id=?", (esc,))
    con.commit(); con.close()
    r = c.post(f"/empresas/{fid}/campanhas", data={"csrf": t, "tipo": "inativos", "mensagem": "Volte, {nome}"})
    cid = int(re.search(r"/campanhas/(\d+)", r.headers["Location"]).group(1))
    c.post(f"/campanhas/{cid}", data={"csrf": t})
    assert enviados and enviados[0]["tipo"] == "campanha" and enviados[0]["clientes"]
    assert len(enviados[0]["clientes"][0]["cpf"]) == 11 and enviados[0]["clientes"][0]["mensagem"].startswith("Volte, ")


def test_comparativo_respeita_anonimato_e_saida(app):
    c, t, fid, esc = _rede(app)
    con = conectar(app.config["DATABASE"])
    from app.comparativo import comparar
    r = comparar(con, con.execute("SELECT * FROM empresas WHERE id=?", (fid,)).fetchone())
    assert r["comparaveis"] and all((l["venda"] or {"empresas": 9})["empresas"] >= 3 for l in r["linhas"])
    assert r["divergentes"] == 1 and r["economia"] > 0
    con.close()
    r = c.post("/comparativo/participar", data={"csrf": t, "participar": "0"}, follow_redirects=True)
    assert "saiu do comparativo" in r.get_data(as_text=True)
    assert "saiu do comparativo" in c.get(f"/empresas/{fid}/comparativo").get_data(as_text=True)


def test_copiloto_responde_perguntas_de_farmacia(app):
    c, t, fid, esc = _rede(app)
    con = conectar(app.config["DATABASE"])
    ctx = Contexto(con, esc, None, None, empresa_restrita=fid)
    r = executar(ctx, "imposto_produto", {"empresa_id": fid, "produto": "dipirona"})
    p = r["produtos"][0]
    assert "DIPIRONA" in p["produto"] and p["reducao_pct"] == 60 and p["imposto_pct"]["regime_final_2033"] > 0
    assert executar(ctx, "imposto_produto", {"empresa_id": fid, "produto": "abacavir"})["produtos"][0]["reducao_pct"] == 100
    assert executar(ctx, "preco_maximo_cmed", {"empresa_id": fid})["total_comprado_acima_do_pf"] > 0
    for pergunta, esperado in [("Quanto pago de imposto na dipirona?", "Regime final"),
                               ("Algum remédio acima do preço máximo?", "PMC"),
                               ("Estou comprando mais caro que as outras farmácias?", "Economia possível"),
                               ("Quais clientes estão para recomprar?", "recompra")]:
        resp = responder_basico(Contexto(con, esc, None, None, empresa_restrita=fid), pergunta)["texto"]
        assert esperado in resp, (pergunta, resp)
    con.close()


def test_whatsapp_simulacao_e_webhook(app):
    c, t, fid, esc = _rede(app)
    h = c.get("/whatsapp").get_data(as_text=True)
    assert "Modo de teste" in h and "1</div>" in h.replace(" ", "") or "1<span" in h
    r = c.post("/whatsapp", data={"csrf": t, "empresa_id": str(fid), "texto": "Quanto pago de imposto na dipirona?"})
    h = r.get_data(as_text=True)
    assert r.status_code == 200 and "DIPIRONA" in h and "*" in h
    # Mensagem real chegando pela Meta (sem CSRF), de número cadastrado e de número desconhecido
    corpo = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "5535999990001", "id": "wamid.1", "type": "text", "text": {"body": "tem nota com erro?"}},
        {"from": "5511988887777", "id": "wamid.2", "type": "text", "text": {"body": "oi"}}]}}]}]}
    r = c.post("/whatsapp/webhook", data=json.dumps(corpo), content_type="application/json")
    assert r.status_code == 200
    c.post("/whatsapp/webhook", data=json.dumps(corpo), content_type="application/json")   # reenvio da Meta
    con = conectar(app.config["DATABASE"])
    msgs = con.execute("SELECT telefone, direcao, status, empresa_id FROM whatsapp_mensagens WHERE status<>'simulada' ORDER BY id").fetchall()
    assert [m["status"] for m in msgs] == ["recebida", "modo de teste (chaves da Meta não configuradas)",
                                           "sem_cadastro", "modo de teste (chaves da Meta não configuradas)"]
    assert msgs[0]["empresa_id"] == fid and msgs[2]["empresa_id"] is None
    con.close()


def test_whatsapp_verificacao_e_assinatura(app, monkeypatch):
    c = app.test_client()
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "segredo")
    assert c.get("/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=segredo&hub.challenge=42").get_data(as_text=True) == "42"
    assert c.get("/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=errado&hub.challenge=42").status_code == 403
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "abc")
    assert c.post("/whatsapp/webhook", data="{}", content_type="application/json",
                  headers={"X-Hub-Signature-256": "sha256=errada"}).status_code == 403


def test_admin_importa_cmed(app):
    c = app.test_client()
    t = cadastrar(c, email="admin@x.com")
    r = c.post("/admin/cmed", data={"csrf": t, "versao": "CMED teste",
                                    "arquivo": (io.BytesIO(cmed_exemplo_csv()), "cmed.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    h = r.get_data(as_text=True)
    assert "5 códigos de barras" in h and "CMED teste" in h
    c2 = app.test_client()
    t2 = cadastrar(c2, email="outro@x.com", escritorio="Outro")
    assert c2.get("/admin/cmed").status_code == 403
