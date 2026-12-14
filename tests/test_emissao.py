"""Versão 4.0: emissão de NF-e/NFC-e com conferência de IBS/CBS e SEFAZ (Focus NFe) simulada."""
import json
import re
from decimal import Decimal

import pytest

from app import create_app
from app import emissao as em
from app.fiscal.exemplos import gerar_nota
from app.fiscal.referencia import referencia_dos_csv
from tests.test_web import cadastrar, csrf

CNPJ_LOJA = "12345678000190"
CPF_OK = "52998224725"


class FocusFalsa:
    """Imita a API da Focus NFe: emite (processando), consulta (autorizado), cancela, CC-e e baixa arquivos."""

    def __init__(self, rejeitar=False, token_ruim=False):
        self.chamadas = []
        self.rejeitar = rejeitar
        self.token_ruim = token_ruim
        self.notas = {}

    def __call__(self, metodo, url, corpo, cab):
        self.chamadas.append((metodo, url, json.loads(corpo) if corpo else None, cab))
        assert cab["Authorization"].startswith("Basic ")
        if self.token_ruim:
            return 401, b'{"codigo":"nao_autorizado","mensagem":"token invalido"}', "application/json"
        caminho = url.split(".com.br", 1)[1]
        if metodo == "POST" and caminho.startswith("/v2/nfe?ref=") or caminho.startswith("/v2/nfce?ref="):
            ref = caminho.split("ref=")[1]
            if self.rejeitar:
                return 200, json.dumps({"status": "erro_autorizacao", "status_sefaz": "778",
                                        "mensagem_sefaz": "Informado NCM inexistente"}).encode(), "application/json"
            self.notas[ref] = "processando"
            return 202, json.dumps({"ref": ref, "status": "processando_autorizacao"}).encode(), "application/json"
        if metodo == "GET" and caminho.startswith("/v2/nfe/") and "?completa" in caminho:
            ref = caminho.split("/v2/nfe/")[1].split("?")[0]
            if ref not in self.notas:
                return 404, b'{"codigo":"nao_encontrado","mensagem":"Nota fiscal nao encontrada"}', "application/json"
            return 200, json.dumps({
                "status": "autorizado", "status_sefaz": "100", "mensagem_sefaz": "Autorizado o uso da NF-e",
                "chave_nfe": "NFe31261212345678000190550010000000771000000771"[3:], "numero": "77", "serie": "1",
                "caminho_xml_nota_fiscal": f"/arquivos/{ref}-nfe.xml", "caminho_danfe": f"/arquivos/{ref}.pdf"}).encode(), "application/json"
        if metodo == "GET" and caminho.startswith("/arquivos/") and caminho.endswith(".xml"):
            return 200, gerar_nota(77, CNPJ_LOJA, "LOJA TESTE LTDA"), "application/xml"
        if metodo == "GET" and caminho.startswith("/arquivos/") and caminho.endswith(".pdf"):
            return 200, b"%PDF-1.4 danfe", "application/pdf"
        if metodo == "DELETE":
            return 200, json.dumps({"status": "cancelado", "status_sefaz": "135", "mensagem_sefaz": "Evento registrado",
                                    "caminho_xml_cancelamento": "/arquivos/canc.xml"}).encode(), "application/json"
        if metodo == "POST" and caminho.endswith("/carta_correcao"):
            return 200, json.dumps({"status": "autorizado", "caminho_pdf_carta_correcao": "/arquivos/cce.pdf"}).encode(), "application/json"
        return 404, b"{}", "application/json"


@pytest.fixture()
def focus():
    return FocusFalsa()


@pytest.fixture()
def app(tmp_path, focus):
    return create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "USAR_IA": False,
                       "SUPERADMIN_EMAILS": ["admin@x.com"], "FOCUS_TRANSPORTE": focus})


def _empresa(c, t, regime="presumido"):
    r = c.post("/empresas/nova", data={"csrf": t, "cnpj": CNPJ_LOJA, "razao_social": "LOJA TESTE LTDA",
                                       "regime": regime, "uf": "MG", "nicho": "varejo"})
    return int(re.search(r"/empresas/(\d+)", r.headers["Location"]).group(1))


def _nota(t, **extra):
    d = {"csrf": t, "modelo": "55", "natureza_operacao": "Venda", "dest_doc": CPF_OK, "dest_nome": "Maria Cliente",
         "dest_logradouro": "Rua A", "dest_numero": "10", "dest_bairro": "Centro", "dest_municipio": "Passos",
         "dest_uf": "MG", "dest_cep": "37900-000", "forma_pagamento": "17", "modalidade_frete": "9",
         "item_codigo": ["CHO001", "ACU001"], "item_descricao": ["CHOCOLATE AO LEITE 90G", "ACUCAR CRISTAL 1KG"],
         "item_ncm": ["18063210", "17011400"], "item_cfop": ["", ""], "item_unidade": ["UN", "UN"],
         "item_quantidade": ["3", "2"], "item_valor_unitario": ["7,90", "5,29"], "item_desconto": ["", ""],
         "item_ean": ["", ""], "item_cclasstrib": ["", ""]}
    d.update(extra)
    return d


def test_calculo_documento():
    ref = referencia_dos_csv()
    emp = {"id": 1, "cnpj": CNPJ_LOJA, "razao_social": "LOJA", "regime": "presumido", "uf": "MG"}
    cfg = em.config_padrao(emp)
    dados = {"modelo": "55", "dest_doc": CPF_OK, "dest_nome": "Maria", "dest_logradouro": "Rua", "dest_bairro": "B",
             "dest_municipio": "Franca", "dest_uf": "SP",
             "itens": [{"codigo": "A", "descricao": "CHOCOLATE", "ncm": "18063210", "quantidade": "2",
                        "valor_unitario": "10,00", "desconto": "1"},
                       {"codigo": "B", "descricao": "ACUCAR", "ncm": "17011400", "quantidade": "1", "valor_unitario": "5"}]}
    doc = em.montar_documento(dados, emp, cfg, ref, {}, {})
    assert not doc.problemas
    a, b = doc.itens
    assert a.cfop == "6102"                       # outro estado: 5 vira 6
    assert a.v_bc == Decimal("19.00") and a.v_cbs == Decimal("0.17") and a.v_ibs == Decimal("0.02")
    assert b.cclasstrib == "200003" and b.v_cbs == 0   # cesta básica, alíquota zero
    assert doc.total == Decimal("24.00")
    achados, bloqueia = em.conferir(doc, ref, {})
    assert not bloqueia, [x.mensagem for x in achados]
    p = em.payload_focus(doc)
    assert p["local_destino"] == 2 and p["cpf_destinatario"] == CPF_OK and p["valor_total"] == 24.0
    assert p["items"][0]["ibs_cbs_classificacao_tributaria"] == "000001"
    assert p["items"][0]["cbs_aliquota"] == 0.9 and p["items"][0]["icms_valor"] == 3.42
    assert p["cbs_valor_total"] == 0.17 and p["items"][0]["valor_desconto"] == 1.0


def test_validacoes_e_bloqueio():
    ref = referencia_dos_csv()
    emp = {"id": 1, "cnpj": CNPJ_LOJA, "razao_social": "LOJA", "regime": "presumido", "uf": "MG"}
    cfg = em.config_padrao(emp)
    doc = em.montar_documento({"modelo": "55", "dest_doc": "11111111111", "itens": [
        {"codigo": "X", "descricao": "PRODUTO", "ncm": "1806", "valor_unitario": "0"}]}, emp, cfg, ref, {}, {})
    texto = " ".join(doc.problemas)
    assert "CPF do cliente não é válido" in texto and "NCM precisa ter 8" in texto and "maiores que zero" in texto
    # classificação aprovada diferente da escolhida: o auditor bloqueia (R13)
    doc = em.montar_documento({"modelo": "65", "itens": [
        {"codigo": "A", "descricao": "CHOCOLATE", "ncm": "18063210", "valor_unitario": "10", "cclasstrib": "200034"}]},
        emp, cfg, ref, {"A": ("000", "000001")}, {"200034": "200", "000001": "000"})
    achados, bloqueia = em.conferir(doc, ref, {"A": ("000", "000001")})
    assert bloqueia and any(a.regra == "R13" for a in achados)
    assert em.cnpj_valido(CNPJ_LOJA) is False or em.cnpj_valido("11222333000181")


def test_simulacao_pela_tela(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    pag = c.get(f"/empresas/{eid}/emitir").get_data(as_text=True)
    assert "Nova nota fiscal" in pag and "Simulação" in pag
    r = c.post(f"/empresas/{eid}/emitir", data=_nota(t, acao="conferir"))
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Nota conferida" in html and "200003" in html
    r = c.post(f"/empresas/{eid}/emitir", data=_nota(t, acao="emitir"))
    assert r.status_code == 302
    ver = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Simulada" in ver and "Maria Cliente" in ver
    emid = r.headers["Location"].rsplit("/", 1)[1]
    xml = c.get(f"/emissoes/{emid}/xml")
    assert b"SEM VALOR FISCAL" in xml.data and b"<IBSCBS>" in xml.data
    lista = c.get(f"/empresas/{eid}/notas-emitidas").get_data(as_text=True)
    assert "Maria Cliente" in lista
    # refazer a partir da nota anterior
    assert "CHOCOLATE AO LEITE" in c.get(f"/empresas/{eid}/emitir?de={emid}").get_data(as_text=True)
    r = c.post(f"/emissoes/{emid}/cancelar", data={"csrf": t, "justificativa": "Cliente desistiu da compra"})
    assert "Cancelada" in c.get(f"/emissoes/{emid}").get_data(as_text=True)


def test_emissao_bloqueada_com_erro(app):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    r = c.post(f"/empresas/{eid}/emitir", data=_nota(t, acao="emitir", dest_doc="123"))
    assert r.status_code == 400 and "não foi enviada" in r.get_data(as_text=True)
    assert c.get(f"/empresas/{eid}/notas-emitidas").get_data(as_text=True).count("Maria Cliente") == 0


def test_homologacao_e_producao(app, focus):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    # sem token não deixa ir para produção
    r = c.post(f"/empresas/{eid}/emissao/configurar", data={"csrf": t, "ambiente": "producao", "cfop": "5102",
                                                           "icms_situacao": "00", "icms_aliquota": "18",
                                                           "pis_aliquota": "0,65", "cofins_aliquota": "3"})
    assert r.status_code == 200 and "token de produção" in r.get_data(as_text=True)
    r = c.post(f"/empresas/{eid}/emissao/configurar", data={"csrf": t, "ambiente": "producao", "cfop": "5102",
                                                           "icms_situacao": "00", "icms_aliquota": "18",
                                                           "pis_aliquota": "0,65", "cofins_aliquota": "3",
                                                           "informar_ibscbs": "1", "token_producao": "tok-prod-123456"})
    assert r.status_code == 302
    cfg_html = c.get(f"/empresas/{eid}/emissao/configurar").get_data(as_text=True)
    assert "tok-prod-123456" not in cfg_html and "3456" in cfg_html

    r = c.post(f"/empresas/{eid}/emitir", data=_nota(t, acao="emitir"))
    assert r.status_code == 302
    metodo, url, corpo, cab = focus.chamadas[0]
    assert metodo == "POST" and url.startswith("https://api.focusnfe.com.br/v2/nfe?ref=zx")
    assert corpo["cpf_destinatario"] == CPF_OK and corpo["items"][1]["ibs_cbs_classificacao_tributaria"] == "200003"
    import base64
    assert base64.b64decode(cab["Authorization"][6:]) == b"tok-prod-123456:"

    ver = c.get(r.headers["Location"]).get_data(as_text=True)   # consulta e autoriza
    assert "Autorizada" in ver and "Ver na auditoria" in ver and "DANFE" in ver
    emid = r.headers["Location"].rsplit("/", 1)[1]
    assert c.get(f"/emissoes/{emid}/danfe").data.startswith(b"%PDF")
    # XML oficial entrou na auditoria como nota de saída
    emp = c.get(f"/empresas/{eid}").get_data(as_text=True)
    assert "LOJA TESTE LTDA" in emp
    r = c.post(f"/emissoes/{emid}/carta-correcao", data={"csrf": t, "correcao": "Endereço correto: Rua A, 100"})
    assert "Carta de correção registrada" in c.get(f"/emissoes/{emid}").get_data(as_text=True)
    c.post(f"/emissoes/{emid}/cancelar", data={"csrf": t, "justificativa": "Nota emitida em duplicidade"})
    ver = c.get(f"/emissoes/{emid}").get_data(as_text=True)
    assert "Cancelada" in ver and "Ver na auditoria" not in ver


def test_rejeicao_e_token_ruim(tmp_path):
    falsa = FocusFalsa(rejeitar=True)
    app = create_app({"DATABASE": str(tmp_path / "r.db"), "TESTING": True, "USAR_IA": False, "FOCUS_TRANSPORTE": falsa})
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    c.post(f"/empresas/{eid}/emissao/configurar", data={"csrf": t, "ambiente": "homologacao", "cfop": "5102",
                                                       "icms_situacao": "00", "icms_aliquota": "18", "pis_aliquota": "0",
                                                       "cofins_aliquota": "0", "token_homologacao": "tok-h-9999"})
    r = c.post(f"/empresas/{eid}/emitir", data=_nota(t, acao="emitir"))
    assert falsa.chamadas[0][1].startswith("https://homologacao.focusnfe.com.br")
    ver = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Rejeitada" in ver and "NCM inexistente" in ver and "Corrigir e emitir de novo" in ver

    falsa.token_ruim = True
    r = c.post(f"/empresas/{eid}/emissao/testar", data={"csrf": t, "ambiente": "homologacao"})
    assert "recusou o token" in c.get(r.headers["Location"]).get_data(as_text=True)


def test_nfce_e_simples(app, focus):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t, regime="simples")
    c.post(f"/empresas/{eid}/emissao/configurar", data={"csrf": t, "ambiente": "producao", "cfop": "5102",
                                                       "icms_situacao": "102", "icms_aliquota": "0", "pis_situacao": "49",
                                                       "pis_aliquota": "0", "cofins_situacao": "49", "cofins_aliquota": "0",
                                                       "token_producao": "tok-p-1111"})
    d = _nota(t, acao="emitir", modelo="65", dest_doc="", dest_nome="")
    r = c.post(f"/empresas/{eid}/emitir", data=d)
    assert r.status_code == 302, r.get_data(as_text=True)[:3000]
    corpo = focus.chamadas[0][2]
    assert "/v2/nfce?ref=" in focus.chamadas[0][1]
    assert corpo["items"][0]["icms_situacao_tributaria"] == "102"
    assert "ibs_cbs_situacao_tributaria" not in corpo["items"][0]   # Simples: IBS/CBS opcional, desligado por padrão
    assert "logradouro_destinatario" not in corpo
