"""Classificador tributário de produtos.

1. Procura a regra do NCM na tabela (a do prefixo mais longo vence).
2. Sem regra, e com a chave de IA configurada, pergunta a um modelo de IA
   qual a classificação provável, sempre limitada aos códigos cadastrados.
3. Sem nada disso, sugere tributação integral com confiança baixa.

A sugestão nunca é aplicada sozinha: o contador aprova ou corrige.
"""
from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass
from decimal import Decimal

from .referencia import Referencia

PADRAO_CST = "000"
PADRAO_CLASS = "000001"


@dataclass
class Sugestao:
    cst: str
    cclasstrib: str
    reducao_pct: Decimal
    imposto_seletivo: bool
    confianca: float
    fonte: str  # tabela, ia, padrao
    justificativa: str


def classificar(codigo: str | None, descricao: str | None, ncm: str | None,
                ref: Referencia, usar_ia: bool = True, ean: str | None = None) -> Sugestao:
    regra = ref.regra_para_ncm(ncm)
    zero = ref.na_lista_zero(ncm, ean, descricao)
    if zero is not None:
        cod = next((c for c in ref.cclasstrib.values() if c.cst == "200" and c.reducao_pct == 100
                    and "MEDICAMENTO" in c.descricao.upper()), None)
        return Sugestao(
            cst="200",
            cclasstrib=cod.codigo if cod else (regra.cclasstrib if regra else PADRAO_CLASS),
            reducao_pct=Decimal(100),
            imposto_seletivo=False,
            confianca=0.85 if cod else 0.6,
            fonte="tabela",
            justificativa=f"{zero.principio_ativo.title()} está na lista de alíquota zero ({zero.finalidade}; {zero.versao})."
            + ("" if cod else " Cadastre na tabela cClassTrib o código de alíquota zero de medicamentos e reclassifique."),
        )
    ncm_d = "".join(c for c in str(ncm or "") if c.isdigit())
    if ncm_d == "96190000":
        # mesmo NCM, dois tratamentos: absorventes/tampões/coletores (zero) x fraldas (60%)
        import re as _re
        desc = (descricao or "").upper()
        if _re.search(r"ABSORVENTE|TAMPAO|TAMPÃO|COLETOR MENSTRUAL|CALCINHA ABSORVENTE|PROTETOR DIARIO|PROTETOR DIÁRIO", desc):
            return Sugestao(cst="200", cclasstrib="200013", reducao_pct=Decimal(100), imposto_seletivo=False,
                            confianca=0.8, fonte="tabela",
                            justificativa="NCM 9619.00.00 com descrição de produto de saúde menstrual: alíquota zero "
                                          "(art. 147 da LC 214/2025), desde que cumpra as normas da Anvisa.")
    if regra is not None:
        conf = 0.9 if regra.validado else 0.75
        if len(regra.ncm_prefixo) <= 2:
            conf -= 0.1
        return Sugestao(
            cst=regra.cst,
            cclasstrib=regra.cclasstrib,
            reducao_pct=regra.reducao_pct,
            imposto_seletivo=regra.imposto_seletivo,
            confianca=round(conf, 2),
            fonte="tabela",
            justificativa=f"NCM {ncm} no grupo '{regra.grupo}'. {regra.fundamento}"
            + ("" if regra.validado else " (regra ainda não validada pelo especialista)"),
        )

    if usar_ia and os.environ.get("ANTHROPIC_API_KEY"):
        try:
            sug = _classificar_com_ia(descricao or "", ncm or "", ref)
            if sug is not None:
                return sug
        except Exception as e:  # a IA nunca derruba a auditoria
            return _padrao(ncm, f"IA indisponível ({type(e).__name__}); usada a regra padrão.")

    return _padrao(ncm, "Sem regra específica para este NCM; sugerida tributação integral.")


def _padrao(ncm, motivo) -> Sugestao:
    return Sugestao(PADRAO_CST, PADRAO_CLASS, Decimal(0), False, 0.5, "padrao",
                    f"NCM {ncm or 'não informado'}. {motivo} Revise.")


def _classificar_com_ia(descricao: str, ncm: str, ref: Referencia) -> Sugestao | None:
    opcoes = "\n".join(
        f"- {c.codigo} (CST {c.cst}): {c.descricao}" for c in ref.cclasstrib.values()
    )
    prompt = (
        "Você ajuda contadores brasileiros a classificar produtos para o IBS e a CBS "
        "(LC 214/2025). Escolha UM código da lista abaixo para o produto. "
        "Responda somente JSON no formato "
        '{"cclasstrib": "000001", "confianca": 0.0-1.0, "justificativa": "texto curto"}.\n\n'
        f"Produto: {descricao}\nNCM: {ncm}\n\nCódigos permitidos:\n{opcoes}"
    )
    body = json.dumps({
        "model": os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5"),
        "max_tokens": 300,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body,
        headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"],
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read())
    texto = "".join(b.get("text", "") for b in data.get("content", []))
    inicio, fim = texto.find("{"), texto.rfind("}")
    if inicio < 0:
        return None
    js = json.loads(texto[inicio:fim + 1])
    cod = str(js.get("cclasstrib", "")).zfill(6)
    ct = ref.cclasstrib.get(cod)
    if ct is None:
        return None
    conf = min(float(js.get("confianca", 0.6)), 0.8)  # IA nunca passa de 0.8
    return Sugestao(ct.cst, ct.codigo, ct.reducao_pct, False, round(conf, 2), "ia",
                    "Sugestão da IA: " + str(js.get("justificativa", ""))[:300])
