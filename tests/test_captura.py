"""Versão 4.1: busca automática na SEFAZ (Focus NFe simulada) e leitura de DANFE em PDF e foto."""
import io
import json
import re

import pytest

from app import captura as cap
from app import create_app
from app.fiscal.exemplos import gerar_nota
from app.fiscal.parser import ler_nota
from tests.test_web import cadastrar

CNPJ_LOJA = "12345678000190"
FORNECEDOR = "11222333000181"


def _xml(n):
    x = gerar_nota(n, FORNECEDOR, "DISTRIBUIDORA DOCE LTDA")
    return ler_nota(x).chave, x


class SefazFalsa:
    """Imita a Focus NFe para notas recebidas: lista por versão, ciência, XML completo e cancelamento."""

    def __init__(self):
        self.notas = {}          # chave -> dict(xml, completa, situacao, versao)
        self.versao = 0
        self.chamadas = []

    def nova(self, n, completa=True):
        chave, xml = _xml(n)
        self.versao += 1
        self.notas[chave] = {"xml": xml, "completa": completa, "situacao": "autorizada", "versao": self.versao,
                             "manifestacao": None}
        return chave

    def mudar(self, chave, **kw):
        self.versao += 1
        self.notas[chave].update(kw, versao=self.versao)

    def __call__(self, metodo, url, corpo, cab):
        self.chamadas.append((metodo, url))
        caminho = url.split(".com.br", 1)[1]
        if metodo == "GET" and caminho.startswith("/v2/nfes_recebidas?"):
            v = int(re.search(r"versao=(\d+)", caminho).group(1))
            itens = [{"chave_nfe": k, "nome_emitente": "DISTRIBUIDORA DOCE LTDA", "documento_emitente": FORNECEDOR,
                      "valor_total": "150.00", "data_emissao": "2026-12-10T10:00:00-03:00", "situacao": d["situacao"],
                      "manifestacao_destinatario": d["manifestacao"], "nfe_completa": d["completa"], "versao": d["versao"]}
                     for k, d in sorted(self.notas.items(), key=lambda x: x[1]["versao"]) if d["versao"] > v][:100]
            maxv = max([i["versao"] for i in itens], default=v)
            return 200, json.dumps(itens).encode(), {"content-type": "application/json", "X-Max-Version": str(maxv),
                                                     "X-Total-Count": str(len(itens))}
        m = re.match(r"/v2/nfes_recebidas/(\d{44})/manifesto", caminho)
        if metodo == "POST" and m:
            d = self.notas.get(m.group(1))
            if d:
                d["manifestacao"] = json.loads(corpo)["tipo"]
            return 200, b'{"status_sefaz":"135","mensagem_sefaz":"Evento registrado"}', {}
        m = re.match(r"/v2/nfes_recebidas/(\d{44})\.xml", caminho)
        if metodo == "GET" and m:
            d = self.notas.get(m.group(1))
            if not d:
                return 404, b'{"codigo":"nao_encontrado"}', {}
            if not d["completa"]:
                return 200, b'<resNFe xmlns="http://www.portalfiscal.inf.br/nfe"><chNFe>' + m.group(1).encode() + b"</chNFe></resNFe>", {}
            return 200, d["xml"], {"content-type": "application/xml"}
        return 404, b"{}", {}


@pytest.fixture()
def sefaz():
    return SefazFalsa()


@pytest.fixture()
def app(tmp_path, sefaz):
    return create_app({"DATABASE": str(tmp_path / "c.db"), "TESTING": True, "USAR_IA": False, "FOCUS_TRANSPORTE": sefaz})


def _empresa(c, t, token=True, ligar=True):
    r = c.post("/empresas/nova", data={"csrf": t, "cnpj": CNPJ_LOJA, "razao_social": "LOJA TESTE LTDA",
                                       "regime": "presumido", "uf": "MG", "nicho": "varejo"})
    eid = int(re.search(r"/empresas/(\d+)", r.headers["Location"]).group(1))
    if token:
        d = {"csrf": t, "ambiente": "simulacao", "cfop": "5102", "icms_situacao": "00", "icms_aliquota": "18",
             "pis_aliquota": "0,65", "cofins_aliquota": "3", "token_producao": "tok-prod-777", "ciencia_automatica": "1"}
        if ligar:
            d["captura_automatica"] = "1"
        assert c.post(f"/empresas/{eid}/emissao/configurar", data=d).status_code == 302
    return eid


def test_chave_e_code128():
    c43 = "3126121234567800019055001000000077100000077"
    ch = c43 + str(cap.dv_chave(c43))
    assert cap.chave_valida(ch) and not cap.chave_valida(ch[:-1] + "0" if ch[-1] != "0" else ch[:-1] + "1")
    assert cap.chaves_no_texto("CHAVE DE ACESSO " + " ".join(ch[i:i + 4] for i in range(0, 44, 4))) == [ch]


def _pdf_danfe(chave, com_texto=True):
    from reportlab.graphics.barcode import code128
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    cv = canvas.Canvas(b)
    cv.drawString(60, 780, "DANFE - Documento Auxiliar da Nota Fiscal Eletronica")
    code128.Code128(chave, barHeight=40, barWidth=1.0).drawOn(cv, 60, 700)
    if com_texto:
        cv.drawString(60, 680, "CHAVE DE ACESSO " + " ".join(chave[i:i + 4] for i in range(0, 44, 4)))
    cv.save()
    return b.getvalue()


def test_ler_danfe_pdf_e_foto():
    chave, _ = _xml(5)
    assert cap.ler_chave_danfe("n.pdf", _pdf_danfe(chave)) == (chave, "texto do PDF")
    ch, como = cap.ler_chave_danfe("scan.pdf", _pdf_danfe(chave, com_texto=False))
    assert ch == chave and "código de barras" in como
    import pypdfium2 as pdfium
    img = pdfium.PdfDocument(_pdf_danfe(chave, False))[0].render(scale=3).to_pil()
    j = io.BytesIO()
    img.rotate(180).save(j, "JPEG", quality=80)
    assert cap.ler_chave_danfe("foto.jpg", j.getvalue())[0] == chave
    assert cap.ler_chave_danfe("branco.png", _png_branco())[0] is None


def _png_branco():
    from PIL import Image
    b = io.BytesIO()
    Image.new("L", (400, 300), 255).save(b, "PNG")
    return b.getvalue()


def test_busca_automatica_completa(app, sefaz):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    k1, k2 = sefaz.nova(1), sefaz.nova(2)
    k3 = sefaz.nova(3, completa=False)          # só resumo: dá ciência e espera
    r = c.post(f"/empresas/{eid}/captura/buscar", data={"csrf": t})
    pag = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "2 nota(s) importada(s)" in pag and "1 aguardando" in pag
    assert sefaz.notas[k3]["manifestacao"] == "ciencia"
    assert pag.count("Importada") >= 2 and "DISTRIBUIDORA DOCE" in pag
    # as notas entraram na auditoria da empresa
    nid = re.search(r'href="/notas/(\d+)"', pag).group(1)
    assert "DISTRIBUIDORA DOCE" in c.get(f"/notas/{nid}").get_data(as_text=True)
    # SEFAZ libera o XML completo e o fornecedor cancela outra
    sefaz.mudar(k3, completa=True)
    sefaz.mudar(k1, situacao="cancelada")
    c.post(f"/empresas/{eid}/captura/buscar", data={"csrf": t})
    pag = c.get(f"/empresas/{eid}/captura").get_data(as_text=True)
    assert "Cancelada" in pag and pag.count(">Importada<") == 3   # 2 linhas + opção do filtro
    # alerta de notas novas
    assert "capturada(s) na SEFAZ" in c.get("/alertas").get_data(as_text=True)
    # busca sem nada novo pede só a partir da última versão
    antes = len(sefaz.chamadas)
    c.post(f"/empresas/{eid}/captura/buscar", data={"csrf": t})
    assert any(f"versao={sefaz.versao}" in u for _, u in sefaz.chamadas[antes:])


def test_rotina_de_hora_em_hora(app, sefaz):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    sefaz.nova(7)
    r = cap.rotina_captura(app.config["DATABASE"], forcar=True, transporte=sefaz)
    assert r == {"empresas": 1, "importadas": 1, "erros": 0}
    assert cap.rotina_captura(app.config["DATABASE"], transporte=sefaz) is None   # já rodou há menos de 1 hora
    assert "Ligada" in c.get("/captura").get_data(as_text=True)
    # empresa com busca desligada fica de fora
    c.post(f"/empresas/{eid}/emissao/configurar", data={"csrf": t, "ambiente": "simulacao", "cfop": "5102",
                                                       "icms_situacao": "00", "icms_aliquota": "18", "pis_aliquota": "0",
                                                       "cofins_aliquota": "0"})
    assert cap.rotina_captura(app.config["DATABASE"], forcar=True, transporte=sefaz)["empresas"] == 0


def test_enviar_danfe_pela_tela(app, sefaz):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    chave = sefaz.nova(9)
    r = c.post("/enviar", data={"csrf": t, "empresa_id": str(eid),
                                "arquivos": [(io.BytesIO(_pdf_danfe(chave)), "danfe.pdf")]},
               content_type="multipart/form-data")
    assert r.status_code == 302 and f"/empresas/{eid}/captura" in r.headers["Location"]
    pag = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "1 importado(s)" in pag and "Importada" in pag
    # DANFE de nota que a SEFAZ ainda não liberou: fica aguardando e a rotina importa depois
    ch2 = sefaz.nova(10, completa=False)
    c.post("/enviar", data={"csrf": t, "empresa_id": str(eid), "arquivos": [(io.BytesIO(_pdf_danfe(ch2)), "d2.pdf")]},
           content_type="multipart/form-data")
    assert sefaz.notas[ch2]["manifestacao"] == "ciencia"
    sefaz.notas[ch2]["completa"] = True
    with app.app_context():
        from app.db import conectar, referencia
        con = conectar(app.config["DATABASE"])
        e = con.execute("SELECT * FROM empresas WHERE id=?", (eid,)).fetchone()
        assert cap.tentar_pendentes_danfe(con, e, referencia(con), transporte=sefaz) == 1
        con.close()
    # imagem ilegível
    r = c.post("/enviar", data={"csrf": t, "empresa_id": str(eid), "arquivos": [(io.BytesIO(_png_branco()), "x.png")]},
               content_type="multipart/form-data", follow_redirects=True)
    assert "Não consegui ler a chave" in r.get_data(as_text=True)


def test_danfe_sem_token_e_venda_propria(app, sefaz):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t, token=False)
    chave, _ = _xml(11)
    r = c.post("/enviar", data={"csrf": t, "empresa_id": str(eid), "arquivos": [(io.BytesIO(_pdf_danfe(chave)), "a.pdf")]},
               content_type="multipart/form-data", follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "aguardando o XML" in html and "Aguardando XML da SEFAZ" in html
    # DANFE de venda da própria empresa
    propria = ler_nota(gerar_nota(12, CNPJ_LOJA, "LOJA TESTE LTDA")).chave
    r = c.post("/enviar", data={"csrf": t, "empresa_id": str(eid), "arquivos": [(io.BytesIO(_pdf_danfe(propria)), "v.pdf")]},
               content_type="multipart/form-data", follow_redirects=True)
    assert "emitida pela própria empresa" in r.get_data(as_text=True)
    # sem token não deixa ligar a busca
    r = c.post(f"/empresas/{eid}/emissao/configurar", data={"csrf": t, "ambiente": "simulacao", "cfop": "5102",
                                                           "icms_situacao": "00", "icms_aliquota": "18", "pis_aliquota": "0",
                                                           "cofins_aliquota": "0", "captura_automatica": "1"})
    assert r.status_code == 200 and "token de produção" in r.get_data(as_text=True)


def test_config_preserva_estado_da_busca(app, sefaz):
    c = app.test_client()
    t = cadastrar(c)
    eid = _empresa(c, t)
    sefaz.nova(1)
    c.post(f"/empresas/{eid}/captura/buscar", data={"csrf": t})
    # salvar a configuração de novo não pode zerar a versão (senão reimporta tudo)
    c.post(f"/empresas/{eid}/emissao/configurar", data={"csrf": t, "ambiente": "simulacao", "cfop": "5102",
                                                       "icms_situacao": "00", "icms_aliquota": "18", "pis_aliquota": "0",
                                                       "cofins_aliquota": "0", "captura_automatica": "1"})
    antes = len(sefaz.chamadas)
    c.post(f"/empresas/{eid}/captura/buscar", data={"csrf": t})
    assert any(f"versao={sefaz.versao}" in u for _, u in sefaz.chamadas[antes:])
