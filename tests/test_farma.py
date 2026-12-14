"""Central da Farmácia (5.0): CMED, preço, estoque e validade pelas notas, compras, recompra, painéis."""
import io
import re
from datetime import date, timedelta

import pytest

from app import create_app
from app.db import conectar
from app.farma import clientes as cl
from app.farma import cmed as cm
from app.farma import exemplo as ex
from app.farma import operacao as op
from app.farma import painel as pn
from app.farma.util import data_iso
from app.fiscal.parser import ler_nota
from tests.test_web import cadastrar


def test_parser_le_lote_validade_e_pmc():
    hoje = date.today()
    item = {"cod": "X", "desc": "LOSARTANA 50MG 30 COMP", "ncm": "30049069", "ean": ex.EAN["LOS50"], "qtd": 12,
            "preco": __import__("decimal").Decimal("9.80"), "tipo": "med", "lote": "AB123", "fab": "2026-01-01",
            "val": "2027-06-30", "pmc": "13.55"}
    n = ler_nota(ex.nota(1, ("44555666000177", "DIST"), ("45678901000123", "LOJA"), [item], hoje, "55"))
    i = n.itens[0]
    assert i.qtd == 12 and str(i.v_unit) == "9.80" and str(i.v_pmc) == "13.55"
    assert i.lotes == [{"lote": "AB123", "qtd": __import__("decimal").Decimal("12"), "fabricacao": "2026-01-01",
                        "validade": "2027-06-30"}]


def test_cmed_leitura_e_teto():
    linhas = cm.ler_cmed("cmed.csv", ex.cmed_csv())
    reg = next(r for r in linhas if r["ean"] == ex.EAN["LOS50"])
    assert reg["lista"] == "Negativa" and reg["pmc"]["18"] == 13.55 and reg["pf"]["18"] == 9.8
    assert "0" in reg["pmc"] and "22" in reg["pmc"]
    assert cm.pmc({"pmc": {"17": 10.0, "18": 10.5}}, 17.5) in (10.0, 10.5)
    from openpyxl import Workbook
    wb = Workbook()
    for linha in ex.cmed_csv().decode().splitlines():
        wb.active.append(linha.split(";"))
    b = io.BytesIO()
    wb.save(b)
    assert len(cm.ler_cmed("cmed.xlsx", b.getvalue())) == len(linhas)
    with pytest.raises(Exception):
        cm.ler_cmed("x.csv", b"a;b\n1;2\n")


def test_utilitarios():
    assert data_iso("31/12/2027") == "2027-12-31" and data_iso("02/2027") == "2027-02-28" and data_iso(46000) == "2025-12-09"
    assert cl.unidades_embalagem("LOSARTANA 50MG C/30 COMP") == 30 and cl.unidades_embalagem("OMEPRAZOL 20MG 28 CAPS") == 28
    assert cl.unidades_embalagem("DIPIRONA GOTAS 20ML") is None
    assert cl.eh_uso_continuo("METFORMINA 850MG") and not cl.eh_uso_continuo("DIPIRONA 500MG")


@pytest.fixture(scope="module")
def rede(tmp_path_factory):
    """Rede de demonstração completa (3 lojas, ~3.700 notas)."""
    caminho = str(tmp_path_factory.mktemp("farma") / "f.db")
    app = create_app({"DATABASE": caminho, "TESTING": True, "USAR_IA": False, "SUPERADMIN_EMAILS": ["admin@x.com"]})
    c = app.test_client()
    t = cadastrar(c, email="admin@x.com", escritorio="Rede Saúde Mais")
    # CMED (só a plataforma atualiza)
    r = c.post("/farma/cmed", data={"csrf": t, "arquivo": (io.BytesIO(ex.cmed_csv()), "cmed.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "Tabela CMED atualizada: 10" in r.get_data(as_text=True)
    dados = ex.gerar()
    for cnpj, nome, _ in ex.LOJAS:
        r = c.post("/empresas/nova", data={"csrf": t, "cnpj": cnpj, "razao_social": nome, "regime": "simples", "uf": "MG"})
        eid = int(re.search(r"/empresas/(\d+)", r.headers["Location"]).group(1))
        r = c.post("/enviar", data={"csrf": t, "empresa_id": str(eid),
                                    "arquivos": [(io.BytesIO(ex.zip_da_loja(dados[cnpj])), f"{cnpj}.zip")]},
                   content_type="multipart/form-data")
        assert r.status_code == 302
    return app, c, t


def test_hoje_e_rede(rede):
    app, c, t = rede
    html = c.get("/farmacia").get_data(as_text=True)
    for txt in ("Produtos vencidos no estoque", "Preço acima do teto da CMED", "Distribuidor cobrou acima do PF",
                "Clientes para lembrar da recompra", "Produtos em falta que vendem"):
        assert txt in html, txt
    html = c.get("/farma/rede").get_data(as_text=True)
    assert "Mesmo produto, preço diferente" in html and "DROGARIA SAUDE MAIS SHOPPING" in html


def test_precos(rede):
    app, c, t = rede
    con = conectar(app.config["DATABASE"])
    centro = con.execute("SELECT id FROM empresas WHERE cnpj=?", (ex.LOJAS[0][0],)).fetchone()[0]
    html = c.get(f"/farma/precos?loja={centro}").get_data(as_text=True)
    assert "SINVASTATINA 20MG 30 COMP" in html and "Vendas acima do preço máximo" in html
    # alíquota do ICMS muda o teto
    c.post("/farma/precos/aliquota", data={"csrf": t, "loja": centro, "aliquota": "22"})
    assert "22,0" in c.get(f"/farma/precos?loja={centro}").get_data(as_text=True)
    c.post("/farma/precos/aliquota", data={"csrf": t, "loja": centro, "aliquota": "18"})


def test_estoque_validade(rede):
    app, c, t = rede
    html = c.get("/farma/estoque").get_data(as_text=True)
    assert "AMOXICILINA 500MG 21 CAPS" in html and "Vencido" in html and "Transferir para DROGARIA SAUDE MAIS CENTRO" in html
    con = conectar(app.config["DATABASE"])
    v = op.vencimentos(con, 1)
    assert any(x["dias"] < 0 and x["sev"] == "critico" for x in v)
    # planilha de estoque passa a valer para a loja
    lid = con.execute("SELECT id FROM empresas WHERE cnpj=?", (ex.LOJAS[1][0],)).fetchone()[0]
    venc = (date.today() + timedelta(days=20)).strftime("%d/%m/%Y")
    csv = f"EAN;Descrição;Estoque;Lote;Validade;Custo;Preço\n{ex.EAN['OME20']};OMEPRAZOL 20MG 28 CAPS;80;ZZ9;{venc};8,90;11,30\n".encode()
    r = c.post("/farma/estoque/importar", data={"csrf": t, "loja": str(lid), "planilha": (io.BytesIO(csv), "est.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "1 linhas (1 com validade)" in html and "ZZ9" in html
    est = op.estoque_atual(con, lid)
    assert est[ex.EAN["OME20"]]["fonte"] == "planilha" and est[ex.EAN["OME20"]]["qtd"] == 80


def test_compras(rede):
    app, c, t = rede
    con = conectar(app.config["DATABASE"])
    centro = con.execute("SELECT id FROM empresas WHERE cnpj=?", (ex.LOJAS[0][0],)).fetchone()[0]
    html = c.get(f"/farma/compras?loja={centro}&cobertura=20").get_data(as_text=True)
    assert "Em falta" in html and "PROTETOR SOLAR FPS50 200ML" in html and "MEDFARMA DISTRIBUIDORA" in html
    assert "acima do preço fábrica (PF)" in html
    x = c.get(f"/farma/compras/pedido.xlsx?loja={centro}&cobertura=20")
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(x.data))
    assert any("MEDFARMA" in n for n in wb.sheetnames)


def test_clientes_recompra(rede):
    app, c, t = rede
    html = c.get("/farma/clientes").get_data(as_text=True)
    assert "Sem telefone" in html or "Sem autorização" in html
    con = conectar(app.config["DATABASE"])
    lista = cl.recompras(con, 1)
    assert {"lembrar_hoje", "sumido"} <= {r["status"] for r in lista}
    alvo = next(r for r in lista if r["status"] == "lembrar_hoje")
    # sem consentimento não há link; com consentimento aparece o WhatsApp
    assert cl.link(alvo, "Farmácia") is None
    c.post("/farma/clientes/consentimento", data={"csrf": t, "cpf": alvo["cpf"], "telefone": "35999990000", "aceita": "1"})
    html = c.get("/farma/clientes").get_data(as_text=True)
    assert "https://wa.me/5535999990000" in html and "Para não receber mais lembretes, responda SAIR" in html
    c.post("/farma/clientes/lembrete", data={"csrf": t, "cpf": alvo["cpf"], "chave": alvo["chave"], "fim": alvo["fim"],
                                             "acao": "enviado"})
    assert "Enviado" in c.get("/farma/clientes").get_data(as_text=True)
    # importação de clientes com coluna de autorização
    planilha = b"CPF;Nome;Celular;Aceita WhatsApp\n529.982.247-25;Fulana;(35) 99888-7777;Sim\n"
    r = c.post("/farma/clientes/importar", data={"csrf": t, "planilha": (io.BytesIO(planilha), "c.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "1 cliente(s) importado(s); 1 autorizaram" in r.get_data(as_text=True)


def test_cmed_so_plataforma(tmp_path):
    app = create_app({"DATABASE": str(tmp_path / "x.db"), "TESTING": True, "USAR_IA": False})
    c = app.test_client()
    t = cadastrar(c)
    r = c.post("/farma/cmed", data={"csrf": t, "arquivo": (io.BytesIO(ex.cmed_csv()), "cmed.csv")},
               content_type="multipart/form-data")
    assert r.status_code == 403
    assert c.get("/farmacia").status_code == 302   # sem loja: vai cadastrar


def _clonar_escritorios(con, n=3, fator=1.1):
    """Cria outros escritórios com as mesmas vendas (preços diferentes) para o comparativo anônimo."""
    loja = con.execute("SELECT * FROM empresas WHERE cnpj=?", (ex.LOJAS[0][0],)).fetchone()
    for k in range(n):
        esc = con.execute("INSERT INTO escritorios (nome) VALUES (?)", (f"Outra {k}",)).lastrowid
        emp = con.execute("INSERT INTO empresas (escritorio_id, cnpj, razao_social, regime, uf) VALUES (?,?,?,?,?)",
                          (esc, f"1111111100{k:02d}91", f"OUTRA {k}", "simples", "MG")).lastrowid
        for nota in con.execute("SELECT * FROM notas WHERE empresa_id=? AND tipo='saida' LIMIT 400", (loja["id"],)).fetchall():
            d = dict(nota)
            d.pop("id")
            d.update(escritorio_id=esc, empresa_id=emp, chave=d["chave"][:-4] + f"{k}{d['chave'][-3:]}")
            nid = con.execute(f"INSERT INTO notas ({','.join(d)}) VALUES ({','.join('?' * len(d))})", list(d.values())).lastrowid
            for it in con.execute("SELECT * FROM itens WHERE nota_id=?", (nota["id"],)).fetchall():
                i = dict(it)
                i.pop("id")
                i["nota_id"] = nid
                i["v_unit"] = (i["v_unit"] or 0) * (fator + k * 0.05)
                con.execute(f"INSERT INTO itens ({','.join(i)}) VALUES ({','.join('?' * len(i))})", list(i.values()))
    con.commit()


def test_hub_e_paginas_novas(rede):
    app, c, t = rede
    html = c.get("/farmacia").get_data(as_text=True)
    for txt in ("Margem até o teto", "Comparativo de preços", "Compras acima do PF", "Preço certo pós-reforma",
                "Campanhas", "Ranking e risco por loja"):
        assert txt in html, txt
    html = c.get("/farma/cobrancas").get_data(as_text=True)
    assert "SUL DE MINAS MEDICAMENTOS" in html and "Pedimos a emissão de nota de crédito" in html
    assert "Margem possível até o teto" in c.get("/farma/margem").get_data(as_text=True)
    html = c.get("/farma/reforma").get_data(as_text=True)
    assert "Medicamentos (redução de 60%)" in html and "Capital de giro do split payment" in html
    assert "Perfumaria e cosméticos" in html
    x = c.get("/farma/reforma/precos.xlsx")
    assert x.status_code == 200 and x.data[:2] == b"PK"


def test_comparativo_anonimo(rede):
    app, c, t = rede
    con = conectar(app.config["DATABASE"])
    html = c.get("/farma/comparativo").get_data(as_text=True)
    assert "Seu preço x o mercado" in html
    _clonar_escritorios(con)
    from app.farma import mercado as mk
    e = con.execute("SELECT * FROM empresas WHERE cnpj=?", (ex.LOJAS[0][0],)).fetchone()
    r = mk.comparativo(con, e)
    assert r["linhas"] and all(l["n"] >= 3 for l in r["linhas"])
    assert r["abaixo"] > 0          # os outros vendem 10-20% mais caro
    # quem sai do comparativo some da base
    con.execute("UPDATE escritorios SET comparativo_anonimo=0 WHERE nome='Outra 0'")
    con.commit()
    assert not mk.comparativo(con, e)["linhas"]
    con.execute("UPDATE escritorios SET comparativo_anonimo=1")
    con.commit()
    assert "mais caros que o mercado" in c.get("/farma/comparativo?regiao=1").get_data(as_text=True)


def test_campanhas_e_crm(rede, monkeypatch):
    app, c, t = rede
    con = conectar(app.config["DATABASE"])
    from app.farma import campanhas as cp
    assert [s["nome"] for s in cp.calendario(2027)][:3] == ["Dia da Mulher", "Semana do Bebê (abril)", "Dia das Mães"]
    assert cp.calendario(2027)[2]["data"] == date(2027, 5, 9) and cp._black_friday(2026) == date(2026, 11, 27)
    html = c.get("/farma/campanhas?tipo=sumidos").get_data(as_text=True)
    assert "ficaram de fora" in html
    # autoriza todos os clientes das notas e monta a campanha
    for (cpf,) in con.execute("SELECT DISTINCT dest_doc FROM notas WHERE length(dest_doc)=11").fetchall():
        con.execute("INSERT OR REPLACE INTO clientes (escritorio_id, cpf, nome, telefone, aceita_whatsapp) VALUES (1,?,?,?,1)",
                    (cpf, "MARIA SILVA", "35999990001"))
    # algumas vendas de protetor solar com CPF na nota
    cpf = con.execute("SELECT cpf FROM clientes LIMIT 1").fetchone()[0]
    con.execute("""UPDATE notas SET dest_doc=? WHERE id IN (SELECT n.id FROM notas n JOIN itens i ON i.nota_id=n.id
                   WHERE n.tipo='saida' AND i.descricao LIKE 'PROTETOR SOLAR%' LIMIT 5)""", (cpf,))
    con.commit()
    pub = cp.publico(con, 1, "perfumaria")
    assert pub["contatos"]
    enviados = {}

    def falso(url, chave, nome, texto, contatos, ocasiao="", timeout=20):
        enviados.update(url=url, chave=chave, n=len(contatos), texto=texto)
        return {"ok": True, "campanha_id": "abc"}
    monkeypatch.setattr(cp, "enviar_crm", falso)
    r = c.post("/farma/campanhas/crm", data={"csrf": t, "crm_url": "https://x.supabase.co/functions/v1/api-externa",
                                             "crm_chave": "zx_" + "a" * 48}, follow_redirects=True)
    assert "CRM ligado" in r.get_data(as_text=True)
    r = c.post("/farma/campanhas", data={"csrf": t, "tipo": "perfumaria", "destino": "crm",
                                         "mensagem": "Oi {nome}, novidades!"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "Campanha enviada ao CRM" in html and enviados["chave"].startswith("zx_") and "SAIR" in enviados["texto"]
    x = c.post("/farma/campanhas", data={"csrf": t, "tipo": "sazonal", "sazonal": "natal", "destino": "planilha"})
    assert x.data[:2] == b"PK"
    assert cp.personalizar("Olá {nome}", {"nome": "JOAO PEREIRA"}) == "Olá Joao"


def test_rede_ranking_risco_e_padrao(rede):
    app, c, t = rede
    con = conectar(app.config["DATABASE"])
    html = c.get("/farma/lojas").get_data(as_text=True)
    assert "DROGARIA SAUDE MAIS CENTRO" in html and "Classificação padrão da central" in html
    x = c.get("/farma/lojas/risco.xlsx")
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(x.data)).active
    assert ws.max_row == 4 and ws["G2"].value is not None
    # duas lojas com classificações diferentes para o mesmo EAN -> padrão da central unifica
    ids = [r[0] for r in con.execute("SELECT id FROM empresas WHERE escritorio_id=1 ORDER BY id LIMIT 2")]
    ean = ex.EAN["LOS50"]
    con.execute("UPDATE produtos SET status='aprovado', cst_aprovado='200', cclasstrib_aprovado='200032' WHERE empresa_id=? AND ean=?", (ids[0], ean))
    con.execute("UPDATE produtos SET status='aprovado', cst_aprovado='000', cclasstrib_aprovado='000001' WHERE empresa_id=? AND ean=?", (ids[1], ean))
    con.commit()
    assert ean in c.get("/farma/lojas").get_data(as_text=True)
    r = c.post("/farma/lojas/padrao", data={"csrf": t, "ean": ean, "cst": "200", "cclasstrib": "200032"}, follow_redirects=True)
    assert "Padrão da central aplicado" in r.get_data(as_text=True)
    classes = {tuple(x) for x in con.execute("SELECT cst_aprovado, cclasstrib_aprovado FROM produtos WHERE escritorio_id=1 AND ean=?", (ean,))}
    assert classes == {("200", "200032")}
