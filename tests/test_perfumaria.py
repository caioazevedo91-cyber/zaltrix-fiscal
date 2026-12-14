"""Versão 4.3: Zaltrix Perfumaria (cadastro e fiscal de higiene pessoal, cosméticos e perfumes)."""
import io
import re

import pytest

from app import create_app
from app import perfumaria as pf
from app.fiscal.classificador import classificar
from app.fiscal.referencia import referencia_dos_csv
from tests.test_web import cadastrar

REF = referencia_dos_csv()


@pytest.mark.parametrize("desc,ncm,categoria,cclass,ncm_sug", [
    ("SH SEDA CERAMIDAS 325ML", "33051000", "shampoo", "000001", "33051000"),
    ("SAB DOVE ORIGINAL 90G", "34011190", "sab_barra", "200035", "34011190"),
    ("SAB LIQ PROTEX 250 ML", "34011190", "sab_liquido", "000001", "34013000"),
    ("SABONETE PROTEX REFIL 200ML", "", "sab_liquido", "000001", "34013000"),
    ("DESOD REXONA AERO MEN 150ML", "33072090", "desod_liquido", "000001", "33072010"),
    ("CR DENT COLGATE TOTAL 12 90G", "33061000", "creme_dental", "200035", "33061000"),
    ("FIO DENTAL ORAL B 50M", "33062000", "fio_dental", "000001", "33062000"),
    ("ESC DENT ORAL B INDICATOR", "96032100", "escova_dental", "200035", "96032100"),
    ("ABS ALWAYS NOTURNO C/8", "96190000", "absorvente", "200013", "96190000"),
    ("FRALDA PAMPERS CONFORT SEC G 34UN", "96190000", "fralda", "200035", "96190000"),
    ("PROT SOLAR EPISOL FPS 50 120G", "33049990", "protetor_solar", "000001", "33049990"),
    ("COND PANTENE 400ML", "33059000", "capilar_outros", "000001", "33059000"),
    ("CREME P/ PENTEAR SALON LINE 300G", "33059000", "capilar_outros", "000001", "33059000"),
    ("HIDRATANTE NIVEA MILK 400ML", "33049910", "creme_beleza", "000001", "33049910"),
    ("PAPEL HIG NEVE 12 ROLOS 30M", "48181000", "papel_hig", "200035", "48181000"),
    ("CREME HIDRATANTE EXTRATO DE AVEIA 200G", "", "creme_beleza", "000001", "33049910"),
])
def test_categorias(desc, ncm, categoria, cclass, ncm_sug):
    a = pf.analisar(desc, ncm, "", "", REF, "presumido")
    assert a.categoria.chave == categoria
    assert a.cclasstrib == cclass and a.ncm_sugerido == ncm_sug


def test_regras_de_conferencia():
    # sabonete líquido cadastrado com NCM de barra: redução indevida
    a = pf.analisar("SAB LIQ PROTEX 250ML", "34011190", "", "", REF, "simples")
    textos = " ".join(p.texto for p in a.problemas)
    assert "3401.30.00" in textos and "Anexo VIII" in textos and a.cest_sugerido == "20.037.00"
    assert not a.monofasico   # 3401.30.00 não é monofásico
    a = pf.analisar("SHAMPOO SEDA 325ML", "33051000", "2001700", "", REF, "simples")
    assert a.monofasico and any("PGDAS" in p.texto for p in a.problemas)          # monofásico no Simples
    # sabonete em barra com NCM errado: tratamento considera o NCM correto
    a = pf.analisar("SABONETE DOVE 90G", "33051000", "", "", REF)
    assert a.pior == "critico" and a.cclasstrib == "200035"
    # classificação usada nas notas diferente da esperada
    a = pf.analisar("PERFUME XYZ 100ML", "33030010", "2000700", "", REF, cclass_atual="200035")
    assert a.pior == "critico"
    # margem e preço sugerido
    a = pf.analisar("SHAMPOO SEDA 325ML", "33051000", "2001700", "", REF, custo=10, preco=12, margem_alvo=30)
    assert a.margem == 16.7 and a.preco_sugerido == 14.29
    assert pf.analisar("X", "33051000", "", "", REF, custo=10, preco=8).pior == "critico"
    # padronização
    a = pf.analisar("SH. SEDA 325 ML", "33051000", "", "", REF)
    assert a.descricao_padrao.startswith("SHAMPOO SEDA") and a.conteudo == "325ML" and a.marca == "SEDA"
    assert pf.ean_valido("7891150004467") and not pf.ean_valido("7891150004460")


def test_classificador_absorvente_x_fralda():
    assert classificar("a", "ABSORVENTE INTIMUS C/8", "96190000", REF, usar_ia=False).cclasstrib == "200013"
    assert classificar("b", "FRALDA HUGGIES M", "96190000", REF, usar_ia=False).cclasstrib == "200035"
    assert classificar("c", "CREME DENTAL", "33061000", REF, usar_ia=False).cclasstrib == "200035"


@pytest.fixture()
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "p.db"), "TESTING": True, "USAR_IA": False})


def _empresa(c, t, cnpj="12345678000190", regime="simples"):
    r = c.post("/empresas/nova", data={"csrf": t, "cnpj": cnpj, "razao_social": "FARMACIA BOA SAUDE",
                                       "regime": regime, "uf": "MG", "nicho": "farmacia"})
    return int(re.search(r"/empresas/(\d+)", r.headers["Location"]).group(1))


CSV = ("EAN;Código;Descrição;NCM;CEST;Custo;Preço\n"
       "7891150004467;1;SAB LIQ PROTEX 250 ML;34011190;;9,50;14,90\n"
       "7891024134702;2;CR DENT COLGATE TOTAL 12 90G;33061000;2002300;5,20;8,99\n"
       "7894900011517;3;DIPIRONA 500MG 10 COMP;30049099;;3,00;8,90\n"
       "7500435126939;4;ABS ALWAYS NOTURNO C/8;96190000;2004800;6,00;7,00\n").encode("utf-8")


def test_fluxo_completo_pela_tela(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    assert "Nenhum produto ainda" in c.get(f"/empresas/{eid}/perfumaria").get_data(as_text=True)
    r = c.post(f"/empresas/{eid}/perfumaria/importar", data={"csrf": t, "so_perfumaria": "1",
                                                             "planilha": (io.BytesIO(CSV), "produtos.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "3 produto(s) de perfumaria importado(s); 1 de outras seções" in html
    assert "SABONETE LIQUIDO PROTEX 250ML" in html and "3401.30.00" in html and "Alíquota zero (saúde menstrual)" in html
    # aprovar o sabonete: corrige NCM/CEST/descrição e alimenta a base compartilhada
    so_protex = c.get(f"/empresas/{eid}/perfumaria?q=PROTEX").get_data(as_text=True)
    sid = re.search(r'name="ids" value="(\d+)"', so_protex).group(1)
    c.post(f"/empresas/{eid}/perfumaria/aprovar", data={"csrf": t, "ids": [sid]})
    html = c.get(f"/empresas/{eid}/perfumaria?q=PROTEX").get_data(as_text=True)
    assert "base Zaltrix (aprovado 1x)" in html and 'title="Aprovado"' in html
    # exportação
    x = c.get(f"/empresas/{eid}/perfumaria.xlsx")
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(x.data)).active
    linhas = [[cel.value for cel in row] for row in ws.iter_rows(values_only=False)]
    assert linhas[0][9] == "NCM correto" and len(linhas) == 4
    # consulta rápida
    html = c.get("/perfumaria/consulta?descricao=FRALDA+HUGGIES+M+32UN").get_data(as_text=True)
    assert "Redução de 60% (Anexo VIII)" in html and "9619.00.00" in html


def test_base_compartilhada_entre_escritorios(app):
    c1 = app.test_client()
    t1 = cadastrar(c1, email="a@a.com")
    e1 = _empresa(c1, t1)
    planilha = b"EAN;Descricao;NCM\n7891150004467;PRODUTO X 250ML;34011190\n"
    c1.post(f"/empresas/{e1}/perfumaria/importar", data={"csrf": t1, "planilha": (io.BytesIO(planilha), "p.csv")},
            content_type="multipart/form-data")
    # o primeiro escritório corrige a descrição para algo reconhecível e aprova
    c1.post(f"/empresas/{e1}/perfumaria/importar", data={"csrf": t1, "planilha": (io.BytesIO(
        b"EAN;Descricao;NCM\n7891150004467;SABONETE LIQUIDO PROTEX 250ML;34011190\n"), "p.csv")},
        content_type="multipart/form-data")
    html = c1.get(f"/empresas/{e1}/perfumaria").get_data(as_text=True)
    sid = re.search(r'name="ids" value="(\d+)"', html).group(1)
    c1.post(f"/empresas/{e1}/perfumaria/aprovar", data={"csrf": t1, "ids": [sid]})
    # outro escritório, outro nome para o mesmo EAN: a base resolve
    c2 = app.test_client()
    t2 = cadastrar(c2, email="b@b.com")
    e2 = _empresa(c2, t2, cnpj="11222333000181")
    c2.post(f"/empresas/{e2}/perfumaria/importar", data={"csrf": t2, "planilha": (io.BytesIO(planilha), "p.csv")},
            content_type="multipart/form-data")
    html = c2.get(f"/empresas/{e2}/perfumaria").get_data(as_text=True)
    assert "Sabonete líquido" in html and "SABONETE LIQUIDO PROTEX 250ML" in html and "base Zaltrix" in html


def test_fornecedores(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    with app.app_context():
        from app.db import conectar
        con = conectar(app.config["DATABASE"])
        esc = con.execute("SELECT escritorio_id FROM empresas WHERE id=?", (eid,)).fetchone()[0]
        nid = con.execute("""INSERT INTO notas (escritorio_id, empresa_id, chave, numero, emissao, tipo, emit_cnpj, emit_nome,
                             valor_total, status) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                          (esc, eid, "1" * 44, "55", "2026-12-01", "entrada", "11222333000181", "DISTRIBUIDORA BELEZA",
                           300, "ok")).lastrowid
        con.executemany("INSERT INTO itens (nota_id, n_item, codigo, descricao, ncm, v_prod, cst, cclasstrib) VALUES (?,?,?,?,?,?,?,?)", [
            (nid, 1, "A", "PERFUME FLORAL 100ML", "33030010", 100, "200", "200035"),       # redução indevida
            (nid, 2, "B", "CREME DENTAL SORRISO 90G", "33061000", 50, "000", "000001"),   # deixou de reduzir
            (nid, 3, "C", "SHAMPOO SEDA 325ML", "33051000", 30, "000", "000001")])        # certo
        con.commit()
        con.close()
    html = c.get(f"/empresas/{eid}/perfumaria/fornecedores").get_data(as_text=True)
    assert "DISTRIBUIDORA BELEZA" in html and "crédito de IBS/CBS pode ser glosado" in html
    assert "preço de compra mais alto" in html and "SHAMPOO SEDA" not in html


def test_planilha_xlsx_e_erros(app):
    from openpyxl import Workbook
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    wb = Workbook()
    ws = wb.active
    ws.append(["Relatório de produtos"])
    ws.append(["Cod Barras", "Produto", "NCM", "Preço Custo", "Preço Venda"])
    ws.append([7891150004467, "DESOD REXONA AERO 150ML", "3307.20.90", 8.5, 15.9])
    b = io.BytesIO()
    wb.save(b)
    r = c.post(f"/empresas/{eid}/perfumaria/importar", data={"csrf": t, "planilha": (io.BytesIO(b.getvalue()), "p.xlsx")},
               content_type="multipart/form-data", follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "1 produto(s) de perfumaria importado(s)" in html and "3307.20.10" in html and "7891150004467" in html
    r = c.post(f"/empresas/{eid}/perfumaria/importar", data={"csrf": t, "planilha": (io.BytesIO(b"a;b\n1;2\n"), "p.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "coluna de descrição" in r.get_data(as_text=True)
