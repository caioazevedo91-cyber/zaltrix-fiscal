import io
import re

from openpyxl import Workbook

from app import importar as imp
from app.db import conectar
from tests.test_web import app, cadastrar  # noqa: F401


def gerar_cnpj(base: int) -> str:
    d = [int(x) for x in f"{base:08d}0001"]
    for p in ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]):
        r = sum(a * b for a, b in zip(d, p)) % 11
        d.append(0 if r < 2 else 11 - r)
    return "".join(map(str, d))


def test_regras():
    assert imp.regime_de("Simples Nacional") == "simples" and imp.regime_de("Lucro Real") == "real"
    assert imp.regime_de("LUCRO PRESUMIDO") == "presumido" and imp.regime_de("MEI") == "simples"
    ids = {"farmacia", "mercado", "posto", "varejo", "industria", "servicos"}
    assert imp.setor_de("4771-7/01", "", ids) == "farmacia"
    assert imp.setor_de("4731-8/00", "", ids) == "posto"
    assert imp.setor_de("1091-1/01", "", ids) == "industria"
    assert imp.setor_de("", "Drogaria São José", ids) == "farmacia"
    assert imp.cnpj_valido(gerar_cnpj(12345678)) and not imp.cnpj_valido("12345678000100")


def test_csv_com_problemas():
    c1, c2 = gerar_cnpj(1111112), gerar_cnpj(22222223)
    texto = ("Relatório de clientes\n"
             "Código;CNPJ;Razão Social;Tributação;UF;CNAE Principal\n"
             f"1;{c1[1:]};FARMACIA A LTDA;Simples Nacional;mg;4771701\n"     # zero da frente comido pelo Excel
             f"2;{c2};POSTO B;Lucro Real;SP;4731800\n"
             f"3;{c2};POSTO B REPETIDO;Lucro Real;SP;4731800\n"
             "4;123;SEM CNPJ;;;\n").encode("cp1252")
    linhas = imp.ler_planilha("carteira.csv", texto)
    r = imp.analisar(linhas, {"farmacia", "posto", "varejo"}, set())
    assert [e["cnpj"] for e in r["novas"]] == [c1, c2]
    assert r["novas"][0]["nicho"] == "farmacia" and r["novas"][0]["uf"] == "MG"
    assert len(r["erros"]) == 2


def test_fluxo_400_empresas(app):
    c = app.test_client()
    t = cadastrar(c)
    con = conectar(app.config["DATABASE"])
    con.execute("UPDATE escritorios SET limite_cnpjs=500")
    con.commit()
    wb = Workbook()
    ws = wb.active
    ws.append(["CNPJ", "Razão social", "Regime", "UF", "CNAE"])
    cnaes = ["4771701", "4711302", "4731800", "5611201", "6201501", "4930202"]
    for i in range(400):
        ws.append([int(gerar_cnpj(30000000 + i)), f"EMPRESA {i} LTDA", ["Simples", "Presumido", "Real"][i % 3], "MG", cnaes[i % 6]])
    buf = io.BytesIO()
    wb.save(buf)
    r = c.post("/empresas/importar", data={"csrf": t, "planilha": (io.BytesIO(buf.getvalue()), "carteira.xlsx"),
                                            "regime_padrao": "simples"}, content_type="multipart/form-data")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Cadastrar 400 empresas" in html
    iid = re.search(r'name="importacao" value="(\d+)"', html).group(1)
    r = c.post("/empresas/importar", data={"csrf": t, "acao": "confirmar", "importacao": iid})
    assert r.status_code == 302
    assert con.execute("SELECT COUNT(*) FROM empresas").fetchone()[0] == 400
    assert con.execute("SELECT COUNT(*) FROM empresas WHERE nicho='farmacia' AND segmento='farmacia'").fetchone()[0] == 67
    # repetir não duplica e a importação não pode ser confirmada de novo
    assert c.post("/empresas/importar", data={"csrf": t, "acao": "confirmar", "importacao": iid}).status_code == 302
    assert con.execute("SELECT COUNT(*) FROM empresas").fetchone()[0] == 400
    assert c.get("/painel").status_code == 200
    assert c.get("/empresas/importar/modelo.xlsx").status_code == 200
