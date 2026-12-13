"""Atualização automática: sincronização com a fonte oficial, reconferência, rotina e radar."""
import io
import json
from datetime import date

from app import atualizacao as at
from app.db import conectar, parametro
from app.fiscal.exemplos import gerar_zip
from tests.test_web import app, cadastrar  # noqa: F401


def fonte_falsa(cclass_extra=True, aliquota=8.8, versao="1.5.0"):
    cst = {"situacoes": [{"cst": "000", "descricao": "Tributação integral"},
                         {"cst": "200", "descricao": "Alíquota reduzida"},
                         {"cst": "410", "descricao": "Imunidade e não incidência"},
                         {"cst": "999", "descricao": "Código novo de teste"}]}
    cls = [{"codigoClassificacaoTributaria": "000001", "cst": "000", "descricao": "Situações tributadas integralmente", "percentualReducaoCbs": 0},
           {"codigoClassificacaoTributaria": "200003", "cst": "200", "descricao": "Cesta básica - alíquota zero", "percentualReducaoCbs": 100},
           {"codigoClassificacaoTributaria": "200028", "cst": "200", "descricao": "Medicamentos - redução de 60%", "percentualReducaoCbs": 0.6},
           {"codigoClassificacaoTributaria": "410001", "cst": "410", "descricao": "Fornecimento com imunidade", "percentualReducaoCbs": 100},
           {"codigoClassificacaoTributaria": "200034", "cst": "200", "descricao": "Profissionais liberais - redução de 30%", "percentualReducaoCbs": 30}]
    if cclass_extra:
        cls.append({"codigoClassificacaoTributaria": "999999", "cst": "999", "descricao": "Código novo", "percentualReducaoCbs": 0})

    def buscar(caminho):
        if "situacoes" in caminho:
            return cst
        if "classificacoes" in caminho:
            return cls
        if "aliquota" in caminho:
            return {"aliquotaReferencia": aliquota}
        if "versao" in caminho:
            return {"versao": versao}
        raise ValueError(caminho)
    return buscar


def test_leitura_tolerante():
    assert at.ler_cst({"x": [{"codigo": "0", "nome": "Integral"}]}) == [("000", "Integral")]
    c = at.ler_cclasstrib([{"cClassTrib": "200028", "descricao": "Med", "pRedCBS": "60"}])
    assert c == [("200028", "200", "Med", 60.0)]
    assert at.ler_aliquota([{"aliquotaPropria": "8,85"}]) == (8.85, 8.85)
    assert at.ler_cclasstrib([{"codigo": "410999", "descricao": "Imune", "percentualReducaoCbs": 0.0,
                               "tipoAliquota": "Sem alíquota"}])[0][3] == 100
    assert at.ler_aliquota({"aliquotaPropria": 11.2, "aliquotaReferencia": 11.3}) == (11.3, 11.2)


def test_sincronizar_e_reconferir(app):  # noqa: F811
    c = app.test_client()
    t = cadastrar(c)
    z = gerar_zip(15, "12345678000190", "LOJA TESTE LTDA", taxa_erro=0.5, seed=4)
    c.post("/enviar", data={"csrf": t, "empresa_id": "", "arquivos": (io.BytesIO(z), "n.zip")}, content_type="multipart/form-data")

    caminho = app.config["DATABASE"]
    r = at.rotina_diaria(caminho, forcar=True, buscar=fonte_falsa())
    assert r["sincronizacao"]["mudou"] and "reconferencia" in r
    con = conectar(caminho)
    assert con.execute("SELECT reducao_pct FROM ref_cclasstrib WHERE cclasstrib='200028'").fetchone()[0] == 60
    assert con.execute("SELECT 1 FROM ref_cclasstrib WHERE cclasstrib='999999'").fetchone()
    assert parametro("calculadora_versao", con=con) == "1.5.0"
    assert con.execute("SELECT COUNT(*) FROM atualizacoes WHERE tipo='tabela'").fetchone()[0] >= 1
    assert con.execute("SELECT COUNT(*) FROM alertas WHERE titulo LIKE 'Regras da reforma atualizadas%'").fetchone()[0] == 1

    # segunda rodada sem mudança: não duplica, e não roda duas vezes no mesmo dia
    assert at.rotina_diaria(caminho, forcar=False, buscar=fonte_falsa()) is None
    r2 = at.rotina_diaria(caminho, forcar=True, buscar=fonte_falsa())
    assert not r2["sincronizacao"]["mudou"]
    con.close()

    pag = c.get("/atualizacoes").get_data(as_text=True)
    assert "Atualizações automáticas" in pag and "classificação tributária" in pag


def test_fonte_fora_do_ar_nao_apaga(app):  # noqa: F811
    caminho = app.config["DATABASE"]
    con = conectar(caminho)
    antes = con.execute("SELECT COUNT(*) FROM ref_cclasstrib").fetchone()[0]

    def quebrada(caminho):
        raise OSError("sem rede")
    r = at.sincronizar_tabelas(con, date(2027, 2, 1), quebrada)
    assert not r["mudou"] and r["erros"]
    assert con.execute("SELECT COUNT(*) FROM ref_cclasstrib").fetchone()[0] == antes
    assert parametro("sincronizacao_status", con=con) == "erro"


def test_rotina_do_contador(app):  # noqa: F811
    c = app.test_client()
    t = cadastrar(c)
    z = gerar_zip(5, "12345678000190", "LOJA TESTE LTDA", taxa_erro=0, seed=4)
    c.post("/enviar", data={"csrf": t, "empresa_id": "", "arquivos": (io.BytesIO(z), "n.zip")}, content_type="multipart/form-data")
    con = conectar(app.config["DATABASE"])
    n1 = at.rotina_escritorios(con, date(2027, 3, 2))
    n2 = at.rotina_escritorios(con, date(2027, 3, 3))  # não repete no mesmo mês
    assert n1 >= 1 and n2 == 0
    con.execute("UPDATE tarefas SET feito=1")
    assert at.rotina_escritorios(con, date(2027, 3, 4)) == 0  # mesmo concluída, não recria
    assert at.rotina_escritorios(con, date(2027, 3, 26)) >= 2  # fechamento e relatório
    titulos = [r[0] for r in con.execute("SELECT titulo FROM tarefas")]
    assert any("Pedir os XML de 02/2027" in x for x in titulos)


def test_radar_com_aprovacao(app):  # noqa: F811
    c = app.test_client()
    cadastrar(c, email="admin@x.com", escritorio="Plataforma")
    con = conectar(app.config["DATABASE"])
    resposta = {"content": [{"type": "text", "text": json.dumps({"itens": [
        {"titulo": "Resolução do Senado fixa a alíquota de referência da CBS", "resumo": "A CBS de 2027 foi fixada.",
         "fonte": "Senado Federal", "link": "https://www.congressonacional.leg.br/x", "tipo": "aliquota"}]})}]}
    assert at.radar_legislacao(con, chamar=lambda corpo: resposta) == 1
    assert at.radar_legislacao(con, chamar=lambda corpo: resposta) == 0  # não duplica
    con.commit()
    aid = con.execute("SELECT id FROM atualizacoes WHERE tipo='lei'").fetchone()[0]
    con.close()
    pag = c.get("/atualizacoes").get_data(as_text=True)
    assert "Para aprovar" in pag
    import re
    t = re.search(r'name="csrf" value="([^"]+)"', pag).group(1)
    c.post("/atualizacoes", data={"csrf": t, "acao": "aprovar", "id": aid})
    assert "Novidade da reforma" in c.get("/alertas").get_data(as_text=True)


def test_cron_endpoint(app):  # noqa: F811
    r = app.test_client().get("/cron/diario")
    assert r.status_code == 200 and r.get_json()["rotina"] in ("iniciada", "ja_rodou_hoje")
