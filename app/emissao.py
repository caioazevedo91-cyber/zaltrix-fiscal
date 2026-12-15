"""Emissão de NF-e (modelo 55) e NFC-e (modelo 65) com IBS/CBS calculado e conferido antes de sair.

Como funciona:
1. O formulário vira um `Documento`: cada item recebe CST/cClassTrib (o aprovado pelo contador
   ou o sugerido pelo NCM), a redução e as alíquotas vigentes do ano; o sistema calcula IBS e CBS.
2. Antes de transmitir, o sistema monta uma prévia do XML e roda o mesmo auditor das notas
   recebidas. Com erro crítico, a nota não sai.
3. A transmissão à SEFAZ é feita pela API da Focus NFe (focusnfe.com.br): ela guarda o certificado
   digital A1 da empresa, assina o XML, fala com a SEFAZ de cada estado e cuida da contingência.
4. Autorizada, o XML oficial volta para o Zaltrix e entra na auditoria como nota de saída.

Sem token da Focus a empresa fica no modo "simulação": tudo acontece, menos a transmissão.
"""
from __future__ import annotations

import base64
import json
import secrets
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.sax.saxutils import escape

from .fiscal.auditor import ATENCAO, CRITICO, Contexto, auditar
from .fiscal.classificador import classificar
from .fiscal.parser import ler_nota
from .fiscal.referencia import Referencia, eh_medicamento

BRASILIA = timezone(timedelta(hours=-3))
D0 = Decimal(0)
CENT = Decimal("0.01")

URL_FOCUS = {"homologacao": "https://homologacao.focusnfe.com.br", "producao": "https://api.focusnfe.com.br"}

AMBIENTES = {"simulacao": "Simulação (sem valor fiscal)", "homologacao": "Homologação (teste na SEFAZ)",
             "producao": "Produção (nota válida)"}

STATUS = {"simulada": "Simulada", "processando": "Processando na SEFAZ", "autorizada": "Autorizada",
          "erro": "Rejeitada", "cancelada": "Cancelada", "denegada": "Denegada"}
STATUS_FOCUS = {"processando_autorizacao": "processando", "autorizado": "autorizada", "cancelado": "cancelada",
                "erro_autorizacao": "erro", "denegado": "denegada"}

FORMAS_PAGAMENTO = {"01": "Dinheiro", "03": "Cartão de crédito", "04": "Cartão de débito", "17": "PIX",
                    "15": "Boleto", "05": "Crédito loja", "90": "Sem pagamento", "99": "Outros"}
MODALIDADES_FRETE = {"9": "Sem frete", "0": "Por conta do emitente", "1": "Por conta do destinatário",
                     "2": "Por conta de terceiros"}
ICMS_NORMAL = {"00": "00 - Tributada integralmente", "20": "20 - Com redução de base", "40": "40 - Isenta",
               "41": "41 - Não tributada", "60": "60 - ICMS cobrado antes por substituição"}
ICMS_SIMPLES = {"102": "102 - Simples sem crédito", "101": "101 - Simples com crédito", "103": "103 - Isenção",
                "300": "300 - Imune", "400": "400 - Não tributada", "500": "500 - ICMS cobrado antes por ST"}
UFS = ["AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE", "PI",
       "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"]


class ErroEmissao(Exception):
    pass


def _cabecalhos(c) -> dict:
    """Aceita dicionário de cabeçalhos ou só o content-type (testes antigos)."""
    if isinstance(c, dict):
        return {str(k).lower(): v for k, v in c.items()}
    return {"content-type": c or ""}


# ---------------------------------------------------------------- configuração da empresa
def config_padrao(empresa) -> dict:
    simples = empresa["regime"] == "simples"
    real = empresa["regime"] == "real"
    return {
        "natureza_operacao": "Venda de mercadoria",
        "modelo": "55",
        "cfop": "5102",
        "icms_situacao": "102" if simples else "00",
        "icms_aliquota": "0" if simples else "18",
        "icms_origem": "0",
        "pis_situacao": "49" if simples else "01",
        "pis_aliquota": "0" if simples else ("1.65" if real else "0.65"),
        "cofins_situacao": "49" if simples else "01",
        "cofins_aliquota": "0" if simples else ("7.6" if real else "3"),
        "informar_ibscbs": not simples,        # no Simples o grupo é opcional em 2026
        "presenca_comprador": "1",
        "forma_pagamento": "17",
        "informacoes_adicionais": "",
    }


def carregar_config(db, empresa) -> dict:
    r = db.execute("SELECT * FROM emissao_config WHERE empresa_id=?", (empresa["id"],)).fetchone()
    cfg = config_padrao(empresa)
    ambiente, tok_h, tok_p = "simulacao", None, None
    if r is not None:
        try:
            cfg.update(json.loads(r["dados"] or "{}"))
        except ValueError:
            pass
        ambiente, tok_h, tok_p = r["ambiente"], r["token_homologacao"], r["token_producao"]
    cfg.update(ambiente=ambiente, token_homologacao=tok_h, token_producao=tok_p)
    return cfg


def salvar_config(db, empresa, escritorio_id, ambiente, dados: dict, token_h: str | None, token_p: str | None):
    atual = db.execute("SELECT token_homologacao, token_producao FROM emissao_config WHERE empresa_id=?",
                       (empresa["id"],)).fetchone()
    # Campo de token vazio = manter o atual (a tela nunca mostra o token inteiro).
    if token_h is None and atual:
        token_h = atual["token_homologacao"]
    if token_p is None and atual:
        token_p = atual["token_producao"]
    if ambiente == "homologacao" and not token_h:
        raise ErroEmissao("Para usar a homologação, informe o token de homologação da Focus NFe.")
    if ambiente == "producao" and not token_p:
        raise ErroEmissao("Para emitir notas válidas, informe o token de produção da Focus NFe.")
    db.execute("""INSERT INTO emissao_config (empresa_id, escritorio_id, ambiente, token_homologacao, token_producao, dados, atualizado_em)
                  VALUES (?,?,?,?,?,?,datetime('now'))
                  ON CONFLICT(empresa_id) DO UPDATE SET ambiente=excluded.ambiente, token_homologacao=excluded.token_homologacao,
                  token_producao=excluded.token_producao, dados=excluded.dados, atualizado_em=excluded.atualizado_em""",
               (empresa["id"], escritorio_id, ambiente, token_h or None, token_p or None,
                json.dumps(dados, ensure_ascii=False)))


def mascarar(token: str | None) -> str:
    if not token:
        return ""
    return "•" * 8 + token[-4:]


# ---------------------------------------------------------------- números e documentos
def dec(v, padrao=D0) -> Decimal:
    """Aceita 1234.56, 1.234,56 e 1234,56."""
    if v is None:
        return padrao
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    v = str(v).strip().replace("R$", "").replace(" ", "")
    if not v:
        return padrao
    if "," in v:
        v = v.replace(".", "").replace(",", ".")
    try:
        return Decimal(v)
    except InvalidOperation:
        raise ErroEmissao(f"Valor inválido: {v}")


def q2(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def digitos(v) -> str:
    return "".join(c for c in str(v or "") if c.isdigit())


def cpf_valido(c: str) -> bool:
    if len(c) != 11 or c == c[0] * 11:
        return False
    for n in (9, 10):
        s = sum(int(c[i]) * (n + 1 - i) for i in range(n))
        if (s * 10 % 11) % 10 != int(c[n]):
            return False
    return True


def cnpj_valido(c: str) -> bool:
    if len(c) != 14 or c == c[0] * 14:
        return False
    for n in (12, 13):
        pesos = list(range(n - 7, 1, -1)) + list(range(9, 1, -1))
        s = sum(int(c[i]) * pesos[i] for i in range(n))
        d = 11 - s % 11
        if (0 if d >= 10 else d) != int(c[n]):
            return False
    return True


# ---------------------------------------------------------------- documento
@dataclass
class ItemEmissao:
    codigo: str
    descricao: str
    ncm: str
    cfop: str
    unidade: str
    quantidade: Decimal
    valor_unitario: Decimal
    desconto: Decimal = D0
    ean: str = ""
    cst: str = ""
    cclasstrib: str = ""
    fonte: str = ""             # aprovado, sugerido, manual
    v_prod: Decimal = D0
    v_bc: Decimal = D0
    reducao: Decimal = D0
    p_cbs: Decimal | None = None
    v_cbs: Decimal = D0
    p_ibs_uf: Decimal | None = None
    v_ibs_uf: Decimal = D0
    p_ibs_mun: Decimal | None = None
    v_ibs_mun: Decimal = D0
    v_icms: Decimal = D0
    v_pis: Decimal = D0
    v_cofins: Decimal = D0

    @property
    def v_ibs(self) -> Decimal:
        return self.v_ibs_uf + self.v_ibs_mun

    @property
    def v_liquido(self) -> Decimal:
        return self.v_prod - self.desconto


@dataclass
class Documento:
    modelo: str
    empresa: dict
    cfg: dict
    ano: int
    data_emissao: str
    natureza: str
    dest: dict
    itens: list[ItemEmissao] = field(default_factory=list)
    forma_pagamento: str = "17"
    modalidade_frete: str = "9"
    informacoes: str = ""
    informar_ibscbs: bool = True
    problemas: list[str] = field(default_factory=list)   # erros de preenchimento (bloqueiam)
    avisos: list[str] = field(default_factory=list)

    @property
    def total_produtos(self) -> Decimal:
        return sum((i.v_prod for i in self.itens), D0)

    @property
    def total_desconto(self) -> Decimal:
        return sum((i.desconto for i in self.itens), D0)

    @property
    def total(self) -> Decimal:
        return self.total_produtos - self.total_desconto

    @property
    def v_cbs(self) -> Decimal:
        return sum((i.v_cbs for i in self.itens), D0)

    @property
    def v_ibs(self) -> Decimal:
        return sum((i.v_ibs for i in self.itens), D0)

    @property
    def v_bc(self) -> Decimal:
        return sum((i.v_bc for i in self.itens), D0)

    @property
    def interestadual(self) -> bool:
        return bool(self.dest.get("uf")) and bool(self.empresa.get("uf")) and self.dest["uf"] != self.empresa["uf"]


def ler_formulario(form) -> dict:
    """Converte o formulário (request.form) em dicionário simples para guardar e refazer a nota."""
    def lista(nome):
        return [v.strip() for v in form.getlist(nome)]
    campos = ("codigo", "descricao", "ncm", "cfop", "unidade", "quantidade", "valor_unitario", "desconto", "ean",
              "cclasstrib")
    colunas = {c: lista(f"item_{c}") for c in campos}
    n = max((len(v) for v in colunas.values()), default=0)
    itens = []
    for k in range(n):
        it = {c: (colunas[c][k] if k < len(colunas[c]) else "") for c in campos}
        if any(it[c] for c in ("codigo", "descricao", "valor_unitario")):
            itens.append(it)
    dados = {k: (form.get(k) or "").strip() for k in (
        "modelo", "natureza_operacao", "dest_doc", "dest_nome", "dest_ie", "dest_email", "dest_logradouro",
        "dest_numero", "dest_bairro", "dest_municipio", "dest_uf", "dest_cep", "forma_pagamento",
        "modalidade_frete", "informacoes")}
    dados["itens"] = itens
    return dados


def montar_documento(dados: dict, empresa, cfg: dict, ref: Referencia, aprovados: dict, cclass_validos: dict,
                     agora: datetime | None = None, usar_ia: bool = False) -> Documento:
    agora = agora or datetime.now(BRASILIA)
    empresa = dict(empresa)
    modelo = "65" if dados.get("modelo") == "65" else "55"
    doc = Documento(
        modelo=modelo, empresa=empresa, cfg=cfg, ano=agora.year,
        data_emissao=agora.astimezone(BRASILIA).isoformat(timespec="seconds"),
        natureza=(dados.get("natureza_operacao") or cfg["natureza_operacao"])[:60],
        dest={"doc": digitos(dados.get("dest_doc")), "nome": (dados.get("dest_nome") or "").strip()[:60],
              "ie": digitos(dados.get("dest_ie")), "email": (dados.get("dest_email") or "").strip()[:60],
              "logradouro": (dados.get("dest_logradouro") or "").strip()[:60],
              "numero": (dados.get("dest_numero") or "").strip()[:60] or "S/N",
              "bairro": (dados.get("dest_bairro") or "").strip()[:60],
              "municipio": (dados.get("dest_municipio") or "").strip()[:60],
              "uf": (dados.get("dest_uf") or "").strip().upper()[:2], "cep": digitos(dados.get("dest_cep"))[:8]},
        forma_pagamento=dados.get("forma_pagamento") if dados.get("forma_pagamento") in FORMAS_PAGAMENTO else cfg["forma_pagamento"],
        modalidade_frete=dados.get("modalidade_frete") if dados.get("modalidade_frete") in MODALIDADES_FRETE else "9",
        informacoes=(dados.get("informacoes") or cfg.get("informacoes_adicionais") or "")[:2000],
        informar_ibscbs=bool(cfg.get("informar_ibscbs", True)) or empresa.get("regime") != "simples",
    )
    p = doc.problemas
    d = doc.dest

    # Destinatário
    if d["doc"]:
        if len(d["doc"]) == 11 and not cpf_valido(d["doc"]):
            p.append("O CPF do cliente não é válido.")
        elif len(d["doc"]) == 14 and not cnpj_valido(d["doc"]):
            p.append("O CNPJ do cliente não é válido.")
        elif len(d["doc"]) not in (11, 14):
            p.append("Informe o CPF (11 dígitos) ou o CNPJ (14 dígitos) do cliente.")
    if modelo == "65" and len(d["doc"]) == 14:
        p.append("Cliente com CNPJ não pode receber cupom (NFC-e) desde 03/11/2025. Troque o tipo para NF-e (modelo 55): "
                 "ela sai agora, na venda. Depois não dá para transformar cupons em NF-e (regra de 14/12/2026).")
    if modelo == "55":
        if not d["doc"]:
            p.append("A NF-e precisa do CPF ou CNPJ do cliente.")
        for campo, nome in (("nome", "nome"), ("logradouro", "endereço"), ("bairro", "bairro"),
                            ("municipio", "cidade"), ("uf", "UF")):
            if not d[campo]:
                p.append(f"Informe o {nome} do cliente.")
        if d["uf"] and d["uf"] not in UFS:
            p.append("UF do cliente inválida.")
        if d["cep"] and len(d["cep"]) != 8:
            p.append("O CEP do cliente precisa ter 8 dígitos.")
        if len(d["doc"]) == 11 and doc.interestadual:
            doc.avisos.append("Venda para consumidor final de outro estado: confira se há DIFAL de ICMS a recolher.")
    if not empresa.get("uf"):
        p.append("Cadastre a UF da empresa emitente (editar empresa).")

    # Itens
    if not dados.get("itens"):
        p.append("Inclua pelo menos um produto.")
    if len(dados.get("itens") or []) > 990:
        p.append("A nota aceita até 990 itens.")
    aliq = ref.aliquota_do_ano(doc.ano)
    if doc.informar_ibscbs and (aliq is None or aliq.cbs is None):
        p.append(f"As alíquotas de IBS/CBS de {doc.ano} ainda não estão cadastradas. Aguarde a atualização das tabelas.")
    for n, it in enumerate(dados.get("itens") or [], start=1):
        try:
            qtd = dec(it.get("quantidade"), Decimal(1))
            unit = dec(it.get("valor_unitario"))
            desc = dec(it.get("desconto"))
        except ErroEmissao as e:
            p.append(f"Item {n}: {e}")
            continue
        ncm = digitos(it.get("ncm"))
        cfop = digitos(it.get("cfop")) or cfg["cfop"]
        if doc.interestadual and cfop.startswith("5"):
            cfop = "6" + cfop[1:]
        item = ItemEmissao(
            codigo=(it.get("codigo") or f"ITEM{n}").strip()[:60], descricao=(it.get("descricao") or "").strip()[:120],
            ncm=ncm, cfop=cfop, unidade=(it.get("unidade") or "UN").strip().upper()[:6] or "UN",
            quantidade=qtd, valor_unitario=unit, desconto=q2(desc), ean=digitos(it.get("ean")))
        if not item.descricao:
            p.append(f"Item {n}: informe a descrição.")
        if len(ncm) != 8:
            p.append(f"Item {n} ({item.descricao or item.codigo}): o NCM precisa ter 8 dígitos.")
        if len(cfop) != 4:
            p.append(f"Item {n}: CFOP inválido.")
        if qtd <= 0 or unit <= 0:
            p.append(f"Item {n} ({item.descricao or item.codigo}): quantidade e valor precisam ser maiores que zero.")
        item.v_prod = q2(qtd * unit)
        if item.desconto >= item.v_prod > 0:
            p.append(f"Item {n}: o desconto não pode ser maior que o valor do produto.")

        # Classificação: aprovada > escolhida na tela > sugerida pelo NCM
        manual = (it.get("cclasstrib") or "").strip()
        aprovado = aprovados.get(item.codigo)
        if manual and manual in cclass_validos:
            item.cclasstrib, item.cst, item.fonte = manual, cclass_validos[manual], "manual"
            if aprovado and aprovado[1] != manual:
                item.fonte = "manual (diferente da aprovada)"
        elif aprovado:
            item.cst, item.cclasstrib, item.fonte = aprovado[0], aprovado[1], "aprovado"
        else:
            s = classificar(item.codigo, item.descricao, ncm, ref, usar_ia=usar_ia, ean=item.ean)
            item.cst, item.cclasstrib, item.fonte = s.cst, s.cclasstrib, "sugerido"
        if manual and manual not in cclass_validos:
            p.append(f"Item {n}: cClassTrib {manual} não existe na tabela.")

        # IBS/CBS
        item.v_bc = item.v_liquido
        ct = ref.cclasstrib.get(item.cclasstrib)
        item.reducao = ct.reducao_pct if ct is not None else D0
        if eh_medicamento(ncm) and item.cst == "200":
            item.reducao = Decimal(100) if ref.na_lista_zero(ncm, item.ean, item.descricao) is not None else Decimal(60)
        if doc.informar_ibscbs and aliq is not None and aliq.cbs is not None:
            fator = (Decimal(100) - item.reducao) / Decimal(100)
            item.p_cbs, item.p_ibs_uf, item.p_ibs_mun = aliq.cbs, aliq.ibs_uf or D0, aliq.ibs_mun or D0
            item.v_cbs = q2(item.v_bc * item.p_cbs / 100 * fator)
            item.v_ibs_uf = q2(item.v_bc * item.p_ibs_uf / 100 * fator)
            item.v_ibs_mun = q2(item.v_bc * item.p_ibs_mun / 100 * fator)

        # ICMS, PIS e Cofins pelos padrões da empresa
        if cfg["icms_situacao"] in ("00", "20"):
            item.v_icms = q2(item.v_liquido * dec(cfg["icms_aliquota"]) / 100)
        if cfg["pis_situacao"] in ("01", "02"):
            item.v_pis = q2(item.v_liquido * dec(cfg["pis_aliquota"]) / 100)
        if cfg["cofins_situacao"] in ("01", "02"):
            item.v_cofins = q2(item.v_liquido * dec(cfg["cofins_aliquota"]) / 100)
        doc.itens.append(item)
    if cfg["icms_situacao"] == "20":
        doc.avisos.append("ICMS 20 (redução de base): confira o percentual de redução no painel da Focus NFe.")
    return doc


# ---------------------------------------------------------------- payload da Focus NFe
def _n(v: Decimal, casas=2) -> float:
    return float(v.quantize(Decimal(1).scaleb(-casas), rounding=ROUND_HALF_UP))


def payload_focus(doc: Documento) -> dict:
    cfg, e, d = doc.cfg, doc.empresa, doc.dest
    p = {
        "natureza_operacao": doc.natureza,
        "data_emissao": doc.data_emissao,
        "tipo_documento": 1,
        "finalidade_emissao": 1,
        "cnpj_emitente": e["cnpj"] if len(e["cnpj"]) == 14 else None,
        "presenca_comprador": int(cfg.get("presenca_comprador") or 1),
        "consumidor_final": 1 if (doc.modelo == "65" or len(d["doc"]) != 14 or not d["ie"]) else 0,
        "modalidade_frete": int(doc.modalidade_frete),
        "valor_produtos": _n(doc.total_produtos),
        "valor_desconto": _n(doc.total_desconto),
        "valor_total": _n(doc.total),
        "formas_pagamento": [{"forma_pagamento": doc.forma_pagamento,
                              "valor_pagamento": _n(doc.total if doc.forma_pagamento != "90" else D0)}],
    }
    if len(e["cnpj"]) == 11:
        p.pop("cnpj_emitente")
        p["cpf_emitente"] = e["cnpj"]
    if doc.informacoes:
        p["informacoes_adicionais_contribuinte"] = doc.informacoes
    if doc.modelo == "55":
        p["local_destino"] = 2 if doc.interestadual else 1
    if d["doc"]:
        p["cnpj_destinatario" if len(d["doc"]) == 14 else "cpf_destinatario"] = d["doc"]
    if d["nome"]:
        p["nome_destinatario"] = d["nome"]
    if doc.modelo == "55":
        p.update(logradouro_destinatario=d["logradouro"], numero_destinatario=d["numero"],
                 bairro_destinatario=d["bairro"], municipio_destinatario=d["municipio"], uf_destinatario=d["uf"])
        if d["cep"]:
            p["cep_destinatario"] = d["cep"]
        if d["ie"] and len(d["doc"]) == 14:
            p["indicador_inscricao_estadual_destinatario"] = 1
            p["inscricao_estadual_destinatario"] = d["ie"]
        else:
            p["indicador_inscricao_estadual_destinatario"] = 9
        if d["email"]:
            p["email_destinatario"] = d["email"]

    itens = []
    for n, i in enumerate(doc.itens, start=1):
        x = {
            "numero_item": n, "codigo_produto": i.codigo, "descricao": i.descricao, "codigo_ncm": i.ncm,
            "cfop": i.cfop, "unidade_comercial": i.unidade, "quantidade_comercial": float(i.quantidade),
            "valor_unitario_comercial": float(i.valor_unitario), "valor_bruto": _n(i.v_prod),
            "unidade_tributavel": i.unidade, "quantidade_tributavel": float(i.quantidade),
            "valor_unitario_tributavel": float(i.valor_unitario),
            "codigo_barras_comercial": i.ean or "SEM GTIN", "codigo_barras_tributavel": i.ean or "SEM GTIN",
            "inclui_no_total": 1,
            "icms_origem": int(cfg.get("icms_origem") or 0),
            "icms_situacao_tributaria": cfg["icms_situacao"],
            "pis_situacao_tributaria": cfg["pis_situacao"],
            "cofins_situacao_tributaria": cfg["cofins_situacao"],
        }
        if i.desconto:
            x["valor_desconto"] = _n(i.desconto)
        if cfg["icms_situacao"] in ("00", "20"):
            x.update(icms_modalidade_base_calculo=3, icms_base_calculo=_n(i.v_liquido),
                     icms_aliquota=float(dec(cfg["icms_aliquota"])), icms_valor=_n(i.v_icms))
        for t, v in (("pis", i.v_pis), ("cofins", i.v_cofins)):
            st = cfg[f"{t}_situacao"]
            if st in ("01", "02") or st >= "49":
                base = i.v_liquido if st in ("01", "02") else D0
                aliq = dec(cfg[f"{t}_aliquota"]) if st in ("01", "02") else D0
                x.update({f"{t}_base_calculo": _n(base), f"{t}_aliquota_porcentual": float(aliq), f"{t}_valor": _n(v)})
        if doc.informar_ibscbs and i.p_cbs is not None:
            x.update(
                ibs_cbs_situacao_tributaria=i.cst, ibs_cbs_classificacao_tributaria=i.cclasstrib,
                ibs_cbs_base_calculo=_n(i.v_bc),
                ibs_uf_aliquota=_n(i.p_ibs_uf, 4), ibs_uf_valor=_n(i.v_ibs_uf),
                ibs_mun_aliquota=_n(i.p_ibs_mun, 4), ibs_mun_valor=_n(i.v_ibs_mun),
                ibs_valor_total=_n(i.v_ibs), cbs_aliquota=_n(i.p_cbs, 4), cbs_valor=_n(i.v_cbs))
        itens.append(x)
    p["items"] = itens
    if doc.informar_ibscbs and doc.itens and doc.itens[0].p_cbs is not None:
        p.update(ibs_cbs_base_calculo=_n(doc.v_bc), ibs_uf_valor_total=_n(sum((i.v_ibs_uf for i in doc.itens), D0)),
                 ibs_mun_valor_total=_n(sum((i.v_ibs_mun for i in doc.itens), D0)),
                 ibs_valor_total=_n(doc.v_ibs), cbs_valor_total=_n(doc.v_cbs))
    return p


# ---------------------------------------------------------------- prévia em XML (mesmo leiaute da NF-e)
NS = "http://www.portalfiscal.inf.br/nfe"


def _s(v) -> str:
    return escape(str(v or ""))


def _q(v: Decimal) -> str:
    return str(q2(v))


def _p4(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.0001")))


def xml_previa(doc: Documento, numero: int = 0) -> bytes:
    e, d = doc.empresa, doc.dest
    crt = "1" if e.get("regime") == "simples" else "3"
    det = []
    for n, i in enumerate(doc.itens, start=1):
        grupo = ""
        if doc.informar_ibscbs and i.p_cbs is not None:
            grupo = (f"<IBSCBS><CST>{i.cst}</CST><cClassTrib>{i.cclasstrib}</cClassTrib><gIBSCBS>"
                     f"<vBC>{_q(i.v_bc)}</vBC><gIBSUF><pIBSUF>{_p4(i.p_ibs_uf)}</pIBSUF><vIBSUF>{_q(i.v_ibs_uf)}</vIBSUF></gIBSUF>"
                     f"<gIBSMun><pIBSMun>{_p4(i.p_ibs_mun)}</pIBSMun><vIBSMun>{_q(i.v_ibs_mun)}</vIBSMun></gIBSMun>"
                     f"<vIBS>{_q(i.v_ibs)}</vIBS><gCBS><pCBS>{_p4(i.p_cbs)}</pCBS><vCBS>{_q(i.v_cbs)}</vCBS></gCBS>"
                     f"</gIBSCBS></IBSCBS>")
        det.append(
            f'<det nItem="{n}"><prod><cProd>{_s(i.codigo)}</cProd><cEAN>{_s(i.ean or "SEM GTIN")}</cEAN>'
            f"<xProd>{_s(i.descricao)}</xProd><NCM>{_s(i.ncm)}</NCM><CFOP>{_s(i.cfop)}</CFOP><uCom>{_s(i.unidade)}</uCom>"
            f"<qCom>{i.quantidade}</qCom><vUnCom>{i.valor_unitario}</vUnCom><vProd>{_q(i.v_prod)}</vProd>"
            + (f"<vDesc>{_q(i.desconto)}</vDesc>" if i.desconto else "")
            + f"<indTot>1</indTot></prod><imposto>{grupo}</imposto></det>")
    tot = ""
    if doc.informar_ibscbs and doc.itens and doc.itens[0].p_cbs is not None:
        tot = (f"<IBSCBSTot><vBCIBSCBS>{_q(doc.v_bc)}</vBCIBSCBS><gIBS>"
               f"<gIBSUF><vIBSUF>{_q(sum((i.v_ibs_uf for i in doc.itens), D0))}</vIBSUF></gIBSUF>"
               f"<gIBSMun><vIBSMun>{_q(sum((i.v_ibs_mun for i in doc.itens), D0))}</vIBSMun></gIBSMun>"
               f"<vIBS>{_q(doc.v_ibs)}</vIBS></gIBS><gCBS><vCBS>{_q(doc.v_cbs)}</vCBS></gCBS></IBSCBSTot>")
    dest = ""
    if d["doc"] or d["nome"]:
        tag = "CNPJ" if len(d["doc"]) == 14 else "CPF"
        ident = f"<{tag}>{d['doc']}</{tag}>" if d["doc"] else ""
        dest = f"<dest>{ident}<xNome>{_s(d['nome'])}</xNome></dest>"
    chave = f"PREVIA{e['cnpj']}{numero:09d}"
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><NFe xmlns="{NS}"><infNFe Id="NFe{chave}" versao="4.00">'
           f"<ide><natOp>{_s(doc.natureza)}</natOp><mod>{doc.modelo}</mod><serie>0</serie><nNF>{numero}</nNF>"
           f"<dhEmi>{doc.data_emissao}</dhEmi><tpNF>1</tpNF><tpAmb>2</tpAmb></ide>"
           f"<emit><CNPJ>{_s(e['cnpj'])}</CNPJ><xNome>{_s(e['razao_social'])}</xNome><enderEmit><UF>{_s(e.get('uf'))}</UF>"
           f"</enderEmit><CRT>{crt}</CRT></emit>{dest}" + "".join(det)
           + f"<total><ICMSTot><vProd>{_q(doc.total_produtos)}</vProd><vDesc>{_q(doc.total_desconto)}</vDesc>"
           f"<vNF>{_q(doc.total)}</vNF></ICMSTot>{tot}</total>"
           f"<infAdic><infCpl>DOCUMENTO SEM VALOR FISCAL - PREVIA GERADA PELO ZALTRIX FISCAL</infCpl></infAdic>"
           f"</infNFe></NFe>")
    return xml.encode("utf-8")


def conferir(doc: Documento, ref: Referencia, aprovados: dict):
    """Roda o auditor na prévia. Devolve (achados, bloqueia)."""
    if not doc.itens:
        return [], True
    nota = ler_nota(xml_previa(doc))
    ctx = Contexto(regime=doc.empresa.get("regime"), produtos_aprovados=aprovados)
    achados = auditar(nota, ref, ctx)
    bloqueia = bool(doc.problemas) or any(a.severidade == CRITICO for a in achados)
    return achados, bloqueia


def resumo_achados(achados) -> dict:
    return {"criticos": sum(a.severidade == CRITICO for a in achados),
            "atencao": sum(a.severidade == ATENCAO for a in achados)}


# ---------------------------------------------------------------- cliente da Focus NFe
class Focus:
    """Chamadas à API da Focus NFe. `transporte` permite testar sem internet."""

    def __init__(self, ambiente: str, token: str, transporte=None, timeout: int = 40):
        if ambiente not in URL_FOCUS:
            raise ErroEmissao("Ambiente de emissão inválido.")
        if not token:
            raise ErroEmissao("Token da Focus NFe não configurado para este ambiente.")
        self.base = URL_FOCUS[ambiente]
        self.token = token
        self.timeout = timeout
        self.transporte = transporte or self._http
        self.ultimos_cabecalhos: dict = {}

    def _http(self, metodo: str, url: str, corpo: bytes | None, cabecalhos: dict):
        req = urllib.request.Request(url, data=corpo, method=metodo, headers=cabecalhos)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, r.read(), {k.lower(): v for k, v in r.headers.items()}
        except urllib.error.HTTPError as e:
            return e.code, e.read(), {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ErroEmissao(f"Não foi possível falar com a Focus NFe ({e}). Tente de novo em instantes.") from e

    def _chamar(self, metodo, caminho, dados=None):
        auth = base64.b64encode(f"{self.token}:".encode()).decode()
        cab = {"Authorization": f"Basic {auth}", "Accept": "application/json"}
        corpo = None
        if dados is not None:
            corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8")
            cab["Content-Type"] = "application/json"
        status, bruto, cabecalhos = self.transporte(metodo, self.base + caminho, corpo, cab)
        self.ultimos_cabecalhos = _cabecalhos(cabecalhos)
        try:
            js = json.loads(bruto.decode("utf-8") or "{}") if bruto else {}
        except (ValueError, UnicodeDecodeError):
            js = {"mensagem": bruto[:300].decode("utf-8", "replace") if bruto else ""}
        if status == 401:
            raise ErroEmissao("A Focus NFe recusou o token. Confira o token em Configurar emissão.")
        return status, js

    def emitir(self, ref, modelo, payload):
        return self._chamar("POST", f"/v2/{'nfce' if modelo == '65' else 'nfe'}?ref={ref}", payload)

    def consultar(self, ref, modelo):
        return self._chamar("GET", f"/v2/{'nfce' if modelo == '65' else 'nfe'}/{ref}?completa=0")

    def cancelar(self, ref, modelo, justificativa):
        return self._chamar("DELETE", f"/v2/{'nfce' if modelo == '65' else 'nfe'}/{ref}", {"justificativa": justificativa})

    def carta_correcao(self, ref, correcao):
        return self._chamar("POST", f"/v2/nfe/{ref}/carta_correcao", {"correcao": correcao})

    def baixar(self, caminho: str):
        """Baixa arquivos (XML, DANFE) pelo caminho devolvido pela Focus."""
        if not caminho:
            raise ErroEmissao("Arquivo ainda não disponível.")
        url = caminho if caminho.startswith("http") else self.base + caminho
        if not url.startswith(("https://api.focusnfe.com.br", "https://homologacao.focusnfe.com.br")):
            raise ErroEmissao("Endereço de arquivo inesperado.")
        auth = base64.b64encode(f"{self.token}:".encode()).decode()
        status, bruto, cabecalhos = self.transporte("GET", url, None, {"Authorization": f"Basic {auth}"})
        if status != 200:
            raise ErroEmissao(f"Não consegui baixar o arquivo na Focus NFe (código {status}).")
        return bruto, _cabecalhos(cabecalhos).get("content-type", "")

    # ------------------------------------------------ notas recebidas (emitidas contra o CNPJ)
    def recebidas(self, cnpj: str, versao: int = 0):
        """Lista até 100 notas recebidas com versão maior que `versao`. Devolve (status, itens, versão máxima)."""
        status, js = self._chamar("GET", f"/v2/nfes_recebidas?cnpj={cnpj}&versao={int(versao)}")
        itens = js if isinstance(js, list) else []
        try:
            maxima = int(self.ultimos_cabecalhos.get("x-max-version") or 0)
        except ValueError:
            maxima = 0
        if not maxima and itens:
            maxima = max(int(i.get("versao") or 0) for i in itens)
        return status, itens, maxima, (js if isinstance(js, dict) else {})

    def manifestar(self, chave: str, tipo: str = "ciencia"):
        return self._chamar("POST", f"/v2/nfes_recebidas/{chave}/manifesto", {"tipo": tipo})

    def xml_recebida(self, chave: str):
        """XML completo de uma nota recebida. Devolve (status, bytes)."""
        auth = base64.b64encode(f"{self.token}:".encode()).decode()
        status, bruto, _ = self.transporte("GET", f"{self.base}/v2/nfes_recebidas/{chave}.xml", None,
                                           {"Authorization": f"Basic {auth}", "Accept": "application/xml"})
        if status == 401:
            raise ErroEmissao("A Focus NFe recusou o token. Confira o token em Configurar emissão.")
        return status, bruto or b""


def mensagem_erro(js: dict) -> str:
    """Junta as mensagens de erro da Focus/SEFAZ em português simples."""
    partes = []
    if js.get("mensagem_sefaz"):
        partes.append(f"SEFAZ {js.get('status_sefaz') or ''}: {js['mensagem_sefaz']}".strip())
    if js.get("mensagem") and js.get("mensagem") not in partes:
        partes.append(js["mensagem"])
    for e in js.get("erros") or []:
        if isinstance(e, dict):
            campo = f" (campo {e['campo']})" if e.get("campo") else ""
            partes.append(f"{e.get('mensagem', '')}{campo}")
    return " · ".join(p for p in partes if p)[:1500] or "A Focus NFe não informou o motivo."


def nova_ref(escritorio_id: int, empresa_id: int) -> str:
    return f"zx{escritorio_id}e{empresa_id}{datetime.now(BRASILIA).strftime('%y%m%d%H%M%S')}{secrets.token_hex(2)}"


def aplicar_resposta(emissao: dict, status_http: int, js: dict) -> dict:
    """Traduz a resposta da Focus para as colunas da tabela emissoes."""
    st = STATUS_FOCUS.get(js.get("status") or "")
    novo = {}
    if st:
        novo["status"] = st
    elif status_http >= 400:
        novo["status"] = "erro" if emissao.get("status") in (None, "processando") else emissao["status"]
    for col, chave in (("chave", "chave_nfe"), ("numero", "numero"), ("serie", "serie"),
                       ("caminho_xml", "caminho_xml_nota_fiscal"), ("caminho_danfe", "caminho_danfe")):
        if js.get(chave):
            novo[col] = str(js[chave])
    if novo.get("status") in ("erro", "denegada") or status_http >= 400:
        novo["mensagem"] = mensagem_erro(js)
    elif novo.get("status") == "autorizada":
        novo["mensagem"] = js.get("mensagem_sefaz") or "Autorizado o uso da NF-e"
    elif novo.get("status") == "processando":
        novo["mensagem"] = "A SEFAZ está processando a nota. Isso costuma levar poucos segundos."
    novo["resposta"] = json.dumps(js, ensure_ascii=False)[:20000]
    return novo
