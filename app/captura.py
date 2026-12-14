"""Captura de notas sem precisar pedir XML ao cliente.

1. Busca automática na SEFAZ: pela API da Focus NFe (com o certificado A1 que a empresa já
   cadastrou lá), lista as NF-e emitidas contra o CNPJ, registra a "ciência da operação" quando
   só veio o resumo, baixa o XML completo e coloca na auditoria. Notas canceladas saem da auditoria.
2. Leitura de DANFE (PDF ou foto): encontra a chave de acesso no texto do PDF, no código de barras
   (Code128) ou no QR Code da NFC-e, e com a chave busca o XML completo.
3. Rotina automática: roda sozinha de hora em hora.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime

from . import emissao as em

# ---------------------------------------------------------------- chave de acesso
def dv_chave(c43: str) -> int:
    pesos = [2, 3, 4, 5, 6, 7, 8, 9]
    s = sum(int(d) * pesos[i % 8] for i, d in enumerate(reversed(c43)))
    r = s % 11
    return 0 if r in (0, 1) else 11 - r


def chave_valida(c: str | None) -> bool:
    return bool(c) and len(c) == 44 and c.isdigit() and int(c[-1]) == dv_chave(c[:43]) and c[20:22] in ("55", "65")


def chaves_no_texto(texto: str) -> list[str]:
    """Acha chaves de 44 dígitos no texto, aceitando espaços e pontos entre os blocos."""
    achadas = []
    so_digitos = re.sub(r"(?<=\d)[ .\-/](?=\d)", "", texto or "")
    for m in re.finditer(r"\d{44,}", so_digitos):
        bloco = m.group()
        for i in range(0, len(bloco) - 43):
            c = bloco[i:i + 44]
            if chave_valida(c) and c not in achadas:
                achadas.append(c)
    return achadas


def cnpj_emitente_da_chave(chave: str) -> str:
    return chave[6:20]


# ---------------------------------------------------------------- Code128 (código de barras do DANFE)
def _tabela_code128() -> dict:
    from reportlab.graphics.barcode.code128 import _patterns
    larg = {}
    for valor, pad in _patterns.items():
        larg[tuple("ABCD".index(c.upper()) + 1 for c in pad)] = valor
    return larg


_C128 = None


def _simbolo(larguras, total_modulos=11):
    """Padrão Code128 mais próximo das larguras medidas (tolera borrão e tinta espalhada)."""
    soma = float(sum(larguras))
    if soma <= 0:
        return None, 99.0
    norm = [w * total_modulos / soma for w in larguras]
    # medida "borda a borda semelhante" (barra+espaço), que não sofre com tinta espalhada
    e = [norm[i] + norm[i + 1] for i in range(len(norm) - 1)]
    melhor, dist = None, 99.0
    for padrao, valor in _C128_ITENS:
        if len(padrao) != len(larguras):
            continue
        pe = [padrao[i] + padrao[i + 1] for i in range(len(padrao) - 1)]
        d = sum(abs(a - b) for a, b in zip(e, pe)) + 0.5 * sum(abs(a - b) for a, b in zip(norm, padrao))
        if d < dist:
            melhor, dist = valor, d
    return melhor, dist


_C128_ITENS: list = []


def _decodificar_linha(linha) -> str | None:
    """Decodifica uma linha de pixels binarizada (True = barra) como Code128."""
    global _C128, _C128_ITENS
    if _C128 is None:
        _C128 = _tabela_code128()
        _C128_ITENS = list(_C128.items()) + [((2, 3, 3, 1, 1, 1, 2), 106)]
    runs, atual, n = [], bool(linha[0]), 0
    for px in linha:
        if bool(px) == atual:
            n += 1
        else:
            runs.append((atual, n))
            atual, n = bool(px), 1
    runs.append((atual, n))
    larguras = [w for _, w in runs]
    cores = [c for c, _ in runs]
    for ini in range(len(runs) - 6):
        if not cores[ini]:
            continue
        v0, d0 = _simbolo(larguras[ini:ini + 6])
        if v0 not in (103, 104, 105) or d0 > 2.5:
            continue
        simbolos, k = [v0], ini + 6
        while k + 6 <= len(runs):
            v7, d7 = _simbolo(larguras[k:k + 7], 13) if k + 7 <= len(runs) else (None, 99.0)
            v6, d6 = _simbolo(larguras[k:k + 6])
            if v7 == 106 and d7 < 2.5 and (d7 <= d6 or v6 is None):
                simbolos.append(106)
                break
            if v6 is None or d6 > 3.0:
                break
            simbolos.append(v6)
            k += 6
        if len(simbolos) < 4 or simbolos[-1] != 106:
            continue
        dados, check = simbolos[1:-2], simbolos[-2]
        if (simbolos[0] + sum((i + 1) * v for i, v in enumerate(dados))) % 103 != check:
            continue
        conjunto = {103: "A", 104: "B", 105: "C"}[simbolos[0]]
        texto = ""
        for v in dados:
            if conjunto == "C":
                if v < 100:
                    texto += f"{v:02d}"
                elif v == 100:
                    conjunto = "B"
                elif v == 101:
                    conjunto = "A"
            else:
                if v == 99:
                    conjunto = "C"
                elif v == 100:
                    conjunto = "B"
                elif v == 101:
                    conjunto = "A"
                elif v < 96:
                    texto += chr(v + 32) if conjunto == "B" or v < 64 else chr(v - 64)
        return texto
    return None


def _chave_na_imagem_cinza(cinza) -> tuple[str | None, str]:
    import cv2
    import numpy as np

    # QR Code (NFC-e traz a chave no link)
    try:
        txt, _, _ = cv2.QRCodeDetector().detectAndDecode(cinza)
        for c in chaves_no_texto(re.sub(r"\D", " ", txt or "").replace(" ", "")) or chaves_no_texto(txt or ""):
            return c, "QR Code"
    except cv2.error:
        pass

    alvos = [cinza]
    try:
        ok, pontos = cv2.barcode.BarcodeDetector().detect(cinza)
        if ok and pontos is not None:
            for p in pontos:
                x, y, w, h = cv2.boundingRect(p.astype(np.int32))
                m = max(10, h)
                alvos.insert(0, cinza[max(0, y - m):y + h + m, max(0, x - 40):x + w + 40])
                # endireita a área do código (foto torta ou em perspectiva)
                q = p.astype(np.float32).reshape(4, 2)
                lados = [np.linalg.norm(q[i] - q[(i + 1) % 4]) for i in range(4)]
                if lados[0] < lados[1]:
                    q = np.roll(q, -1, axis=0)
                    lados = lados[1:] + lados[:1]
                larg, alt = int(max(lados[0], lados[2]) * 2), int(max(lados[1], lados[3]))
                if larg > 20 and alt > 5:
                    # margem para não cortar as barras das pontas
                    centro = q.mean(axis=0)
                    q2 = centro + (q - centro) * np.array([1.08, 1.0], np.float32)
                    destino = np.array([[0, alt], [0, 0], [larg, 0], [larg, alt]], np.float32)
                    for origem in (q2, q2[::-1].copy()):
                        M = cv2.getPerspectiveTransform(origem.astype(np.float32), destino)
                        alvos.insert(0, cv2.warpPerspective(cinza, M, (larg, alt), flags=cv2.INTER_CUBIC,
                                                            borderValue=255))
    except (cv2.error, AttributeError):
        pass
    for img in alvos:
        if img is None or img.size == 0:
            continue
        for angulo in (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE):
            base = img if angulo is None else cv2.rotate(img, angulo)
            for escala in (1.0, 2.0):
                im = base if escala == 1.0 else cv2.resize(base, None, fx=escala, fy=1.0, interpolation=cv2.INTER_CUBIC)
                _, bw = cv2.threshold(im, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                barras = bw < 128
                # só as linhas com muitas transições (parecem código de barras)
                trans = np.count_nonzero(np.diff(barras.view(np.uint8), axis=1), axis=1)
                linhas = np.where(trans >= 100)[0]
                if len(linhas) > 30:
                    linhas = linhas[np.linspace(0, len(linhas) - 1, 30).astype(int)]
                for y in linhas:
                    t = _decodificar_linha(barras[y])
                    if t and chave_valida(t):
                        return t, "código de barras"
    return None, ""


def _chave_por_ia(dados_imagem: bytes, tipo: str) -> str | None:
    """Último recurso: pede à IA para ler os 44 números da chave. O dígito verificador confere a resposta."""
    chave_api = os.environ.get("ANTHROPIC_API_KEY")
    if not chave_api:
        return None
    corpo = {"model": os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5"), "max_tokens": 100,
             "messages": [{"role": "user", "content": [
                 {"type": "image", "source": {"type": "base64", "media_type": tipo,
                                              "data": base64.b64encode(dados_imagem).decode()}},
                 {"type": "text", "text": "Esta imagem é um DANFE (nota fiscal brasileira). Responda somente com os 44 "
                                          "dígitos da CHAVE DE ACESSO, sem espaços. Se não conseguir ler, responda NADA."}]}]}
    try:
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(corpo).encode(),
                                     headers={"x-api-key": chave_api, "anthropic-version": "2023-06-01",
                                              "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=40) as r:
            resp = json.loads(r.read())
        texto = "".join(b.get("text", "") for b in resp.get("content", []))
    except Exception:
        return None
    achadas = chaves_no_texto(re.sub(r"\D", "", texto))
    return achadas[0] if achadas else None


EXTENSOES_DANFE = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")


def eh_danfe(nome: str) -> bool:
    return (nome or "").lower().endswith(EXTENSOES_DANFE)


def ler_chave_danfe(nome: str, dados: bytes) -> tuple[str | None, str]:
    """Devolve (chave, como_foi_lida)."""
    if len(dados) > 20 * 1024 * 1024:
        return None, "arquivo maior que 20 MB"
    nome = (nome or "").lower()
    imagens: list[tuple[bytes, str]] = []
    if nome.endswith(".pdf") or dados[:4] == b"%PDF":
        try:
            from pypdf import PdfReader
            leitor = PdfReader(io.BytesIO(dados))
            texto = " ".join((p.extract_text() or "") for p in leitor.pages[:5])
            achadas = chaves_no_texto(texto)
            if achadas:
                return achadas[0], "texto do PDF"
        except Exception:
            pass
        try:
            import numpy as np
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(dados)
            for i in range(min(len(doc), 3)):
                pil = doc[i].render(scale=3).to_pil().convert("L")
                chave, como = _chave_na_imagem_cinza(np.array(pil))
                if chave:
                    return chave, como + " (PDF escaneado)"
                b = io.BytesIO()
                pil.save(b, format="PNG")
                imagens.append((b.getvalue(), "image/png"))
        except Exception:
            pass
    else:
        try:
            import cv2
            import numpy as np
            img = cv2.imdecode(np.frombuffer(dados, np.uint8), cv2.IMREAD_GRAYSCALE)
            if img is not None:
                maior = max(img.shape)
                if maior > 3000:
                    f = 3000 / maior
                    img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
                chave, como = _chave_na_imagem_cinza(img)
                if chave:
                    return chave, como
                ok, png = cv2.imencode(".png", img)
                if ok:
                    imagens.append((png.tobytes(), "image/png"))
        except Exception:
            pass
    for img, tipo in imagens[:1]:
        chave = _chave_por_ia(img, tipo)
        if chave:
            return chave, "leitura por IA"
    return None, ""


# ---------------------------------------------------------------- banco
STATUS_CAPTURA = {"importada": "Importada", "aguardando_xml": "Aguardando XML da SEFAZ", "cancelada": "Cancelada",
                  "sem_acesso": "XML não disponível", "erro": "Erro"}


def _agora() -> str:
    return datetime.now(UTC).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")


def _registrar(db, escritorio_id, empresa_id, chave, origem, **campos):
    atual = db.execute("SELECT * FROM captura_notas WHERE empresa_id=? AND chave=?", (empresa_id, chave)).fetchone()
    if atual is None:
        cols = ["escritorio_id", "empresa_id", "chave", "origem", *campos]
        db.execute(f"INSERT INTO captura_notas ({', '.join(cols)}, atualizado_em) VALUES ({', '.join('?' * len(cols))}, ?)",
                   (escritorio_id, empresa_id, chave, origem, *campos.values(), _agora()))
    else:
        if atual["status"] == "importada" and campos.get("status") == "aguardando_xml":
            campos.pop("status")   # não volta para trás
        if campos:
            db.execute(f"UPDATE captura_notas SET {', '.join(f'{k}=?' for k in campos)}, atualizado_em=? WHERE id=?",
                       (*campos.values(), _agora(), atual["id"]))


def _config_captura(db, empresa) -> dict:
    cfg = em.carregar_config(db, empresa)
    cfg.setdefault("captura_automatica", False)
    cfg.setdefault("ciencia_automatica", True)
    cfg.setdefault("captura_versao", 0)
    return cfg


def _salvar_estado(db, empresa_id, **valores):
    r = db.execute("SELECT dados FROM emissao_config WHERE empresa_id=?", (empresa_id,)).fetchone()
    if r is None:
        return
    dados = json.loads(r["dados"] or "{}")
    dados.update(valores)
    db.execute("UPDATE emissao_config SET dados=? WHERE empresa_id=?", (json.dumps(dados, ensure_ascii=False), empresa_id))


def focus_da_empresa(cfg: dict, transporte=None) -> em.Focus:
    if not cfg.get("token_producao"):
        raise em.ErroEmissao("Para buscar notas na SEFAZ, cole o token de produção da Focus NFe em Configurar emissão.")
    return em.Focus("producao", cfg["token_producao"], transporte=transporte)


def _importar_xmls(db, ref, empresa, xmls: dict, usuario_id=None, usar_ia=False, origem="sefaz") -> dict:
    """Importa vários XMLs num único lote. Devolve {chave: nota_id}."""
    from .servicos import ErroEnvio, processar_envio
    if not xmls:
        return {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for chave, xml in xmls.items():
            z.writestr(f"NFe{chave}.xml", xml)
    nome = f"{'Busca automática SEFAZ' if origem == 'sefaz' else 'DANFE'} {datetime.now(em.BRASILIA):%d-%m-%Y %H-%M}.zip"
    try:
        processar_envio(db, ref, empresa["escritorio_id"], usuario_id, nome, buf.getvalue(),
                        empresa_id=empresa["id"], origem=origem, usar_ia=usar_ia)
    except ErroEnvio:
        db.rollback()
        return {}
    marcas = ",".join("?" * len(xmls))
    return {r["chave"]: r["id"] for r in db.execute(
        f"SELECT id, chave FROM notas WHERE empresa_id=? AND chave IN ({marcas})", (empresa["id"], *xmls))}


def _xml_completo(xml: bytes) -> bool:
    return bool(xml) and b"<infNFe" in xml and b"<resNFe" not in xml[:2000]


# ---------------------------------------------------------------- busca na SEFAZ
def sincronizar_empresa(db, empresa, ref, transporte=None, max_paginas: int = 20, usar_ia: bool = False) -> dict:
    """Busca as notas novas de uma empresa. Devolve um resumo."""
    cfg = _config_captura(db, empresa)
    foc = focus_da_empresa(cfg, transporte)
    versao = int(cfg.get("captura_versao") or 0)
    res = {"novas": 0, "importadas": 0, "aguardando": 0, "canceladas": 0, "ciencias": 0, "erros": []}
    baixar: dict[str, bytes] = {}
    for _ in range(max_paginas):
        st, itens, maxima, erro = foc.recebidas(empresa["cnpj"], versao)
        if st >= 400:
            res["erros"].append(em.mensagem_erro(erro) if erro else f"código {st}")
            break
        if not itens:
            break
        for it in itens:
            chave = str(it.get("chave_nfe") or it.get("chave") or "")
            if not chave_valida(chave):
                continue
            existe = db.execute("SELECT status FROM captura_notas WHERE empresa_id=? AND chave=?",
                                (empresa["id"], chave)).fetchone()
            if existe is None:
                res["novas"] += 1
            situacao = (it.get("situacao") or "autorizada").lower()
            base = dict(emitente_nome=(it.get("nome_emitente") or "")[:120],
                        emitente_doc=em.digitos(it.get("documento_emitente") or it.get("cnpj_emitente")) or cnpj_emitente_da_chave(chave),
                        valor=float(it.get("valor_total") or 0) or None, data_emissao=(it.get("data_emissao") or "")[:19],
                        situacao=situacao, manifestacao=it.get("manifestacao_destinatario"))
            if situacao.startswith("cancel") or situacao.startswith("deneg"):
                n = db.execute("SELECT id FROM notas WHERE empresa_id=? AND chave=?", (empresa["id"], chave)).fetchone()
                if n:
                    db.execute("DELETE FROM notas WHERE id=?", (n["id"],))
                _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", **base, status="cancelada",
                           mensagem="Nota cancelada pelo fornecedor: saiu da auditoria.")
                res["canceladas"] += 1
                continue
            if existe is not None and existe["status"] == "importada":
                _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", **base)
                continue
            completa = it.get("nfe_completa")
            if completa is False and not it.get("manifestacao_destinatario") and cfg.get("ciencia_automatica", True):
                try:
                    stm, jsm = foc.manifestar(chave, "ciencia")
                    if stm < 400:
                        base["manifestacao"] = "ciencia"
                        res["ciencias"] += 1
                except em.ErroEmissao as e:
                    res["erros"].append(str(e))
            if completa is False:
                _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", **base, status="aguardando_xml",
                           mensagem="A SEFAZ mandou só o resumo. Registramos a ciência; o XML completo chega numa próxima busca.")
                res["aguardando"] += 1
                continue
            stx, xml = foc.xml_recebida(chave)
            if stx == 200 and _xml_completo(xml):
                baixar[chave] = xml
                _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", **base, status="aguardando_xml",
                           mensagem="XML baixado, importando.")
            else:
                _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", **base, status="aguardando_xml",
                           mensagem="XML completo ainda não disponível na SEFAZ.")
                res["aguardando"] += 1
        if maxima <= versao:
            break
        versao = maxima
        if len(itens) < 100:
            break
    ids = _importar_xmls(db, ref, empresa, baixar, usar_ia=usar_ia)
    for chave in baixar:
        if chave in ids:
            _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", status="importada",
                       nota_id=ids[chave], mensagem="Importada e conferida automaticamente.")
            res["importadas"] += 1
        else:
            _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", status="erro",
                       mensagem="O XML veio, mas não pôde ser lido.")
    _salvar_estado(db, empresa["id"], captura_versao=versao, captura_em=_agora(),
                   captura_msg="; ".join(res["erros"])[:500] if res["erros"] else "")
    if res["importadas"]:
        _avisar_novas(db, empresa, list(ids.values()), res["importadas"])
    db.commit()
    return res


def _avisar_novas(db, empresa, nota_ids: list, qtd: int):
    from .alertas import criar_alerta
    marcas = ",".join("?" * len(nota_ids)) or "NULL"
    crit = db.execute(f"SELECT COUNT(*) FROM notas WHERE id IN ({marcas}) AND status='critico'", nota_ids).fetchone()[0]
    titulo = f"{qtd} nota(s) de compra capturada(s) na SEFAZ · {empresa['razao_social']}"
    msg = (f"{crit} com erro crítico. Abra a empresa para ver o que corrigir." if crit
           else "Todas conferidas, sem erro crítico.")
    criar_alerta(db, empresa["escritorio_id"], "captura", titulo, msg, f"/empresas/{empresa['id']}/captura", empresa["id"])


# ---------------------------------------------------------------- DANFE
@dataclass
class ResultadoDanfe:
    arquivo: str
    chave: str | None
    como: str
    status: str
    mensagem: str
    empresa_id: int | None = None
    nota_id: int | None = None


def processar_danfe(db, ref, escritorio_id: int, usuario_id, nome: str, dados: bytes, empresa_id: int | None,
                    transporte=None, usar_ia: bool = False) -> ResultadoDanfe:
    chave, como = ler_chave_danfe(nome, dados)
    if not chave:
        return ResultadoDanfe(nome, None, como, "erro",
                              "Não consegui ler a chave de acesso. Envie o PDF original ou uma foto nítida e reta do código de barras.")
    empresas = db.execute("SELECT * FROM empresas WHERE escritorio_id=?", (escritorio_id,)).fetchall()
    empresa = next((e for e in empresas if e["id"] == empresa_id), None) if empresa_id else None
    emit = cnpj_emitente_da_chave(chave)
    if empresa is None:
        empresa = next((e for e in empresas if e["cnpj"] == emit), None)
    if empresa is None and len(empresas) == 1:
        empresa = empresas[0]
    if empresa is None:
        return ResultadoDanfe(nome, chave, como, "erro", "Escolha a empresa antes de enviar o DANFE.")

    n = db.execute("SELECT id FROM notas WHERE empresa_id=? AND chave=?", (empresa["id"], chave)).fetchone()
    if n:
        _registrar(db, escritorio_id, empresa["id"], chave, "danfe", status="importada", nota_id=n["id"],
                   arquivo_nome=nome[:200], emitente_doc=emit, mensagem="Esta nota já estava no sistema.")
        db.commit()
        return ResultadoDanfe(nome, chave, como, "importada", "Esta nota já estava no sistema.", empresa["id"], n["id"])

    base = dict(arquivo_nome=nome[:200], emitente_doc=emit)
    if emit == empresa["cnpj"]:
        msg = ("Nota emitida pela própria empresa: o XML fica no emissor que ela usa. "
               "Envie o XML ou emita pelo Zaltrix para a nota entrar sozinha.")
        _registrar(db, escritorio_id, empresa["id"], chave, "danfe", **base, status="sem_acesso", mensagem=msg)
        db.commit()
        return ResultadoDanfe(nome, chave, como, "sem_acesso", msg, empresa["id"])

    cfg = _config_captura(db, empresa)
    if not cfg.get("token_producao"):
        msg = ("Chave lida. Para o sistema buscar o XML na SEFAZ sozinho, ligue a busca automática "
               "(token da Focus NFe em Configurar emissão). A nota fica na lista de pendentes.")
        _registrar(db, escritorio_id, empresa["id"], chave, "danfe", **base, status="aguardando_xml", mensagem=msg)
        db.commit()
        return ResultadoDanfe(nome, chave, como, "aguardando_xml", msg, empresa["id"])

    try:
        foc = focus_da_empresa(cfg, transporte)
        st, xml = foc.xml_recebida(chave)
        if st == 200 and _xml_completo(xml):
            ids = _importar_xmls(db, ref, empresa, {chave: xml}, usuario_id, usar_ia, origem="danfe")
            if chave in ids:
                _registrar(db, escritorio_id, empresa["id"], chave, "danfe", **base, status="importada",
                           nota_id=ids[chave], mensagem="XML buscado na SEFAZ e conferido.")
                db.commit()
                return ResultadoDanfe(nome, chave, como, "importada", "XML buscado na SEFAZ e conferido.",
                                      empresa["id"], ids[chave])
        if cfg.get("ciencia_automatica", True):
            foc.manifestar(chave, "ciencia")
        msg = "Pedimos o XML à SEFAZ (ciência da operação). Ele entra sozinho numa próxima busca automática."
    except em.ErroEmissao as e:
        msg = f"Chave lida, mas a busca do XML falhou: {e}"
    _registrar(db, escritorio_id, empresa["id"], chave, "danfe", **base, status="aguardando_xml", mensagem=msg)
    db.commit()
    return ResultadoDanfe(nome, chave, como, "aguardando_xml", msg, empresa["id"])


def tentar_pendentes_danfe(db, empresa, ref, transporte=None, usar_ia=False, limite=30) -> int:
    """DANFEs lidos que ainda esperam o XML: tenta baixar de novo."""
    cfg = _config_captura(db, empresa)
    if not cfg.get("token_producao"):
        return 0
    pend = db.execute("""SELECT chave FROM captura_notas WHERE empresa_id=? AND status='aguardando_xml'
                         ORDER BY atualizado_em LIMIT ?""", (empresa["id"], limite)).fetchall()
    if not pend:
        return 0
    foc = focus_da_empresa(cfg, transporte)
    xmls = {}
    for r in pend:
        try:
            st, xml = foc.xml_recebida(r["chave"])
        except em.ErroEmissao:
            break
        if st == 200 and _xml_completo(xml):
            xmls[r["chave"]] = xml
    ids = _importar_xmls(db, ref, empresa, xmls, usar_ia=usar_ia)
    for chave, nid in ids.items():
        _registrar(db, empresa["escritorio_id"], empresa["id"], chave, "sefaz", status="importada", nota_id=nid,
                   mensagem="XML chegou da SEFAZ e foi conferido.")
    db.commit()
    return len(ids)


# ---------------------------------------------------------------- rotina automática (de hora em hora)
INTERVALO_MIN = 55
_trava = threading.Lock()
_ultima_checagem = {"t": 0.0}


def rotina_captura(caminho_db: str, forcar: bool = False, transporte=None) -> dict | None:
    from .db import conectar, definir_parametro, parametro, referencia
    if not _trava.acquire(blocking=False):
        return None
    con = conectar(caminho_db)
    try:
        con.execute("BEGIN IMMEDIATE")
        ultima = parametro("captura_em", None, con)
        if not forcar and ultima:
            try:
                if (datetime.now(UTC).replace(tzinfo=None) - datetime.fromisoformat(ultima)).total_seconds() < INTERVALO_MIN * 60:
                    con.rollback()
                    return None
            except ValueError:
                pass
        definir_parametro("captura_em", datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds"), con)
        con.commit()
        ref = referencia(con)
        resumo = {"empresas": 0, "importadas": 0, "erros": 0}
        for e in con.execute("SELECT e.* FROM empresas e JOIN emissao_config c ON c.empresa_id=e.id "
                             "WHERE c.token_producao IS NOT NULL").fetchall():
            cfg = _config_captura(con, e)
            if not cfg.get("captura_automatica"):
                continue
            resumo["empresas"] += 1
            try:
                r = sincronizar_empresa(con, e, ref, transporte=transporte)
                resumo["importadas"] += r["importadas"]
                resumo["importadas"] += tentar_pendentes_danfe(con, e, ref, transporte=transporte)
            except Exception as ex:  # uma empresa com problema não para as outras
                con.rollback()
                resumo["erros"] += 1
                _salvar_estado(con, e["id"], captura_em=_agora(), captura_msg=str(ex)[:500])
                con.commit()
        return resumo
    finally:
        con.close()
        _trava.release()


def disparar_captura_se_preciso(app, forcar: bool = False) -> str:
    """Chamado nos acessos e pelo agendador: roda a busca em segundo plano no máximo de hora em hora."""
    agora = time.time()
    if not forcar and agora - _ultima_checagem["t"] < 300:
        return "verificado_ha_pouco"
    _ultima_checagem["t"] = agora
    threading.Thread(target=rotina_captura, args=(app.config["DATABASE"], forcar,
                                                  app.config.get("FOCUS_TRANSPORTE")), daemon=True).start()
    return "iniciada"
