"""Leitor de NF-e (modelo 55) e NFC-e (modelo 65) com o grupo IBS/CBS da reforma.

Lê o XML de forma tolerante: aceita <nfeProc> ou <NFe>, com ou sem namespace,
e não depende da ordem dos campos. Nunca resolve entidades externas (segurança).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from lxml import etree

_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, remove_comments=True, huge_tree=False
)


class XMLInvalido(Exception):
    """O arquivo não é uma NF-e/NFC-e que o sistema consiga ler."""


def _local(tag) -> str:
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def _child(el, *path):
    """Primeiro descendente direto seguindo o caminho de nomes locais."""
    cur = el
    for name in path:
        if cur is None:
            return None
        nxt = None
        for c in cur:
            if _local(c.tag) == name:
                nxt = c
                break
        cur = nxt
    return cur


def _find(el, name):
    """Primeiro descendente (qualquer profundidade) com esse nome local."""
    if el is None:
        return None
    for c in el.iter():
        if _local(c.tag) == name:
            return c
    return None


def _text(el, *path) -> str | None:
    node = _child(el, *path)
    if node is None or node.text is None:
        return None
    return node.text.strip()


def _dec(value: str | None) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


@dataclass
class ItemNota:
    n_item: int
    codigo: str | None
    ean: str | None
    descricao: str | None
    ncm: str | None
    cfop: str | None
    v_prod: Decimal | None
    v_desc: Decimal | None
    v_frete: Decimal | None
    v_seg: Decimal | None
    v_outro: Decimal | None
    tem_grupo_ibscbs: bool = False
    cst: str | None = None
    cclasstrib: str | None = None
    v_bc: Decimal | None = None
    p_ibs_uf: Decimal | None = None
    v_ibs_uf: Decimal | None = None
    p_ibs_mun: Decimal | None = None
    v_ibs_mun: Decimal | None = None
    v_ibs: Decimal | None = None
    p_cbs: Decimal | None = None
    v_cbs: Decimal | None = None
    # farmácia: quantidade, preço unitário, lote/validade (rastro) e dados do medicamento (grupo med)
    qtd: Decimal | None = None
    v_unit: Decimal | None = None
    unidade: str | None = None
    reg_anvisa: str | None = None
    v_pmc: Decimal | None = None
    lotes: list = field(default_factory=list)
    p_red_aliq: Decimal | None = None
    tem_imposto_seletivo: bool = False


@dataclass
class Nota:
    chave: str | None
    modelo: str | None
    numero: str | None
    serie: str | None
    emissao: str | None
    tipo_nf: str | None  # 0 entrada, 1 saída
    emit_cnpj: str | None
    emit_nome: str | None
    emit_uf: str | None
    emit_crt: str | None  # 1/2/4 = Simples / MEI
    dest_doc: str | None
    dest_nome: str | None
    v_nf: Decimal | None
    v_prod_total: Decimal | None
    itens: list[ItemNota] = field(default_factory=list)
    tem_total_ibscbs: bool = False
    tot_v_bc: Decimal | None = None
    tot_v_ibs: Decimal | None = None
    tot_v_cbs: Decimal | None = None
    finalidade: str | None = None  # finNFe: 1 normal, 2 complementar, 3 ajuste, 4 devolução
    referenciadas: list[str] = field(default_factory=list)  # chaves de NF-e/NFC-e citadas em NFref

    @property
    def ano(self) -> int | None:
        if self.emissao and len(self.emissao) >= 4 and self.emissao[:4].isdigit():
            return int(self.emissao[:4])
        return None


def ler_nota(conteudo: bytes) -> Nota:
    """Converte o XML em um objeto Nota. Levanta XMLInvalido se não for NF-e."""
    try:
        root = etree.fromstring(conteudo, parser=_PARSER)
    except etree.XMLSyntaxError as e:
        raise XMLInvalido(f"XML malformado: {e}") from e

    inf = _find(root, "infNFe")
    if inf is None:
        raise XMLInvalido("O arquivo não contém uma NF-e ou NFC-e (grupo infNFe ausente).")

    chave = (inf.get("Id") or "").replace("NFe", "") or None
    if chave is None:
        prot_chave = _find(root, "chNFe")
        chave = prot_chave.text.strip() if prot_chave is not None and prot_chave.text else None

    ide = _child(inf, "ide")
    emit = _child(inf, "emit")
    dest = _child(inf, "dest")
    total = _child(inf, "total")

    nota = Nota(
        chave=chave,
        modelo=_text(ide, "mod"),
        numero=_text(ide, "nNF"),
        serie=_text(ide, "serie"),
        emissao=_text(ide, "dhEmi") or _text(ide, "dEmi"),
        tipo_nf=_text(ide, "tpNF"),
        emit_cnpj=_text(emit, "CNPJ") or _text(emit, "CPF"),
        emit_nome=_text(emit, "xNome"),
        emit_uf=_text(emit, "enderEmit", "UF"),
        emit_crt=_text(emit, "CRT"),
        dest_doc=(_text(dest, "CNPJ") or _text(dest, "CPF")) if dest is not None else None,
        dest_nome=_text(dest, "xNome") if dest is not None else None,
        v_nf=_dec(_text(total, "ICMSTot", "vNF")),
        v_prod_total=_dec(_text(total, "ICMSTot", "vProd")),
        finalidade=_text(ide, "finNFe"),
    )
    if ide is not None:
        for nref in ide:
            if _local(nref.tag) == "NFref":
                ch = _text(nref, "refNFe") or _text(nref, "refNFeSig")
                if ch:
                    nota.referenciadas.append("".join(c for c in ch if c.isdigit()))

    for det in inf:
        if _local(det.tag) != "det":
            continue
        prod = _child(det, "prod")
        imp = _child(det, "imposto")
        item = ItemNota(
            n_item=int(det.get("nItem") or len(nota.itens) + 1),
            codigo=_text(prod, "cProd"),
            ean=_text(prod, "cEAN"),
            descricao=_text(prod, "xProd"),
            ncm=_text(prod, "NCM"),
            cfop=_text(prod, "CFOP"),
            v_prod=_dec(_text(prod, "vProd")),
            v_desc=_dec(_text(prod, "vDesc")),
            v_frete=_dec(_text(prod, "vFrete")),
            v_seg=_dec(_text(prod, "vSeg")),
            v_outro=_dec(_text(prod, "vOutro")),
        )
        if prod is not None:
            item.qtd = _dec(_text(prod, "qCom"))
            item.v_unit = _dec(_text(prod, "vUnCom"))
            item.unidade = _text(prod, "uCom")
            med = _child(prod, "med")
            if med is not None:
                item.reg_anvisa = _text(med, "cProdANVISA")
                item.v_pmc = _dec(_text(med, "vPMC"))
            for r in prod:
                if _local(r.tag) == "rastro":
                    item.lotes.append({"lote": _text(r, "nLote"), "qtd": _dec(_text(r, "qLote")),
                                       "fabricacao": _text(r, "dFab"), "validade": _text(r, "dVal")})
        grupo = _child(imp, "IBSCBS") if imp is not None else None
        if imp is not None and _child(imp, "IS") is not None:
            item.tem_imposto_seletivo = True
        if grupo is not None:
            item.tem_grupo_ibscbs = True
            item.cst = _text(grupo, "CST")
            item.cclasstrib = _text(grupo, "cClassTrib")
            g = _child(grupo, "gIBSCBS")
            if g is not None:
                item.v_bc = _dec(_text(g, "vBC"))
                item.p_ibs_uf = _dec(_text(g, "gIBSUF", "pIBSUF"))
                item.v_ibs_uf = _dec(_text(g, "gIBSUF", "vIBSUF"))
                item.p_ibs_mun = _dec(_text(g, "gIBSMun", "pIBSMun"))
                item.v_ibs_mun = _dec(_text(g, "gIBSMun", "vIBSMun"))
                item.v_ibs = _dec(_text(g, "vIBS"))
                item.p_cbs = _dec(_text(g, "gCBS", "pCBS"))
                item.v_cbs = _dec(_text(g, "gCBS", "vCBS"))
                red = _find(g, "pRedAliq")
                item.p_red_aliq = _dec(red.text.strip()) if red is not None and red.text else None
        nota.itens.append(item)

    tot = _child(total, "IBSCBSTot") if total is not None else None
    if tot is not None:
        nota.tem_total_ibscbs = True
        nota.tot_v_bc = _dec(_text(tot, "vBCIBSCBS"))
        gibs = _child(tot, "gIBS")
        gcbs = _child(tot, "gCBS")
        nota.tot_v_ibs = _dec(_text(gibs, "vIBS")) if gibs is not None else None
        nota.tot_v_cbs = _dec(_text(gcbs, "vCBS")) if gcbs is not None else None

    if not nota.itens:
        raise XMLInvalido("A nota não tem itens (grupo det ausente).")
    return nota
