"""Regras de documento para postos e varejo: NF-e que junta cupons (R18) e NFC-e para CNPJ (R19)."""
from app.db import conectar
from app.fiscal.auditor import auditar
from app.fiscal.parser import ler_nota

CUPOM = "35261211222333000181650010000001231000001234"   # posições 21-22 = 65 (NFC-e)
NFE = "35261211222333000181550010000004561000004567"


def _xml(mod="55", data="2026-12-15", fin="1", refs=(), dest="12345678000195"):
    nref = "".join(f"<NFref><refNFe>{r}</refNFe></NFref>" for r in refs)
    doc = f"<CNPJ>{dest}</CNPJ>" if len(dest) == 14 else f"<CPF>{dest}</CPF>"
    return f"""<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe{NFE}" versao="4.00">
<ide><mod>{mod}</mod><serie>1</serie><nNF>456</nNF><dhEmi>{data}T10:00:00-03:00</dhEmi><tpNF>1</tpNF><finNFe>{fin}</finNFe>{nref}</ide>
<emit><CNPJ>11222333000181</CNPJ><xNome>POSTO TESTE</xNome><enderEmit><UF>SP</UF></enderEmit><CRT>3</CRT></emit>
<dest>{doc}<xNome>FROTA LTDA</xNome></dest>
<det nItem="1"><prod><cProd>1</cProd><cEAN>SEM GTIN</cEAN><xProd>GASOLINA COMUM</xProd><NCM>27101259</NCM><CFOP>5656</CFOP>
<uCom>L</uCom><qCom>40</qCom><vUnCom>6.00</vUnCom><vProd>240.00</vProd></prod><imposto></imposto></det>
<total><ICMSTot><vProd>240.00</vProd><vNF>240.00</vNF></ICMSTot></total></infNFe></NFe></nfeProc>""".encode()


def _regras(xml, ref):
    return {a.regra: a.severidade for a in auditar(ler_nota(xml), ref)}


def _ref(tmp_path):
    from app import create_app
    from app.db import referencia
    app = create_app({"DATABASE": str(tmp_path / "t.db"), "TESTING": True, "USAR_IA": False})
    return referencia(conectar(app.config["DATABASE"]))


def test_nfe_que_junta_cupons(tmp_path):
    ref = _ref(tmp_path)
    nota = ler_nota(_xml(refs=[CUPOM, CUPOM]))
    assert nota.finalidade == "1" and len(nota.referenciadas) == 2
    assert _regras(_xml(refs=[CUPOM]), ref).get("R18") == "critico"
    assert _regras(_xml(refs=[CUPOM], data="2026-12-10"), ref).get("R18") == "atencao"
    assert "R18" not in _regras(_xml(refs=[CUPOM], fin="2"), ref)       # complementar pode
    assert "R18" not in _regras(_xml(refs=[NFE]), ref)                  # NF-e citando NF-e pode
    assert "R18" not in _regras(_xml(), ref)


def test_cupom_para_cnpj(tmp_path):
    ref = _ref(tmp_path)
    assert _regras(_xml(mod="65"), ref).get("R19") == "critico"
    assert "R19" not in _regras(_xml(mod="65", dest="52998224725"), ref)
    assert "R19" not in _regras(_xml(mod="65", data="2025-10-01"), ref)


def test_emissao_trava_cupom_para_cnpj():
    from app import emissao as em
    from tests.test_emissao import CNPJ_LOJA, referencia_dos_csv
    ref = referencia_dos_csv()
    emp = {"id": 1, "cnpj": CNPJ_LOJA, "razao_social": "POSTO", "regime": "presumido", "uf": "SP"}
    item = [{"codigo": "1", "descricao": "GASOLINA", "ncm": "27101259", "valor_unitario": "6"}]
    doc = em.montar_documento({"modelo": "65", "dest_doc": "11222333000181", "itens": item}, emp,
                              em.config_padrao(emp), ref, {}, {})
    assert any("Cliente com CNPJ não pode receber cupom" in x for x in doc.problemas)
    doc = em.montar_documento({"modelo": "65", "dest_doc": "52998224725", "itens": item}, emp,
                              em.config_padrao(emp), ref, {}, {})
    assert not any("CNPJ não pode receber cupom" in x for x in doc.problemas)


def test_pagina_do_posto(tmp_path):
    from app import create_app
    app = create_app({"DATABASE": str(tmp_path / "p.db"), "TESTING": True, "USAR_IA": False})
    html = app.test_client().get("/nichos").get_data(as_text=True)
    assert "Postos de combustível" in html
