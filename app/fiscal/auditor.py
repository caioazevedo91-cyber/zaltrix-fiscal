"""Auditoria das notas: confere o grupo IBS/CBS item a item e os totais.

Cada regra tem um código (R01, R02...) para aparecer nos relatórios e
poder ser ligada ou desligada no futuro. As mensagens são escritas para
o contador e o empresário entenderem sem consultar a nota técnica.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .parser import ItemNota, Nota
from .referencia import Referencia, eh_medicamento

CRITICO = "critico"
ATENCAO = "atencao"
INFO = "info"

ORDEM = {CRITICO: 0, ATENCAO: 1, INFO: 2}

REGRAS = {
    "R01": "Grupo IBS/CBS ausente no item",
    "R02": "CST do IBS/CBS ausente ou inválido",
    "R03": "cClassTrib ausente ou inválido",
    "R04": "cClassTrib não combina com o CST",
    "R05": "Alíquota da CBS diferente da vigente",
    "R06": "Alíquota do IBS estadual diferente da vigente",
    "R07": "Alíquota do IBS municipal diferente da vigente",
    "R08": "Valor da CBS não bate com base x alíquota",
    "R09": "Valor do IBS não bate com base x alíquota",
    "R10": "Base de cálculo ausente ou maior que o valor do item",
    "R11": "Totais de IBS/CBS da nota não batem com os itens",
    "R12": "NCM ausente ou inválido",
    "R13": "Classificação diferente da aprovada para o produto",
    "R14": "Classificação diferente da sugerida para o NCM",
    "R15": "Produto sujeito ao Imposto Seletivo",
    "R16": "Medicamento da lista de alíquota zero com IBS/CBS cobrado",
    "R17": "Medicamento sem a redução de 60% (ou com redução indevida)",
    "R18": "NF-e de saída referenciando cupom fiscal (NFC-e)",
    "R19": "NFC-e emitida para CNPJ",
}

# Base legal ou técnica de cada regra, mostrada junto do erro.
FUNDAMENTO = {
    "R01": "LC 214/2025 e leiaute da NF-e para a Reforma Tributária (grupo IBSCBS)",
    "R02": "Tabela de CST do IBS/CBS (Portal da NF-e)",
    "R03": "Tabela de Classificação Tributária do IBS/CBS (Portal da NF-e)",
    "R04": "Tabela de Classificação Tributária: os 3 primeiros dígitos do cClassTrib são o CST",
    "R05": "LC 214/2025, alíquotas do período de transição",
    "R06": "LC 214/2025, alíquotas do período de transição",
    "R07": "LC 214/2025, alíquotas do período de transição",
    "R08": "LC 214/2025: valor = base de cálculo x alíquota (com a redução aplicável)",
    "R09": "LC 214/2025: valor = base de cálculo x alíquota (com a redução aplicável)",
    "R10": "LC 214/2025, base de cálculo do IBS e da CBS",
    "R11": "Leiaute da NF-e: grupo de totais IBSCBSTot",
    "R12": "Nomenclatura Comum do Mercosul (NCM com 8 dígitos)",
    "R13": "Classificação aprovada pelo contador no cadastro do produto",
    "R14": "Regra de classificação por NCM cadastrada no sistema",
    "R15": "LC 214/2025, Imposto Seletivo (a partir de 2027)",
    "R16": "LC 214/2025, art. 146 (alíquota zero de medicamentos)",
    "R17": "LC 214/2025, art. 133 (redução de 60% para medicamentos)",
    "R18": "Ajuste SINIEF 7/2005, cláusula terceira, § 9º (incluído pelo Ajuste SINIEF 32/2025; efeitos a partir de 14/12/2026 pelo Ajuste SINIEF 29/2026)",
    "R19": "Ajuste SINIEF 19/2016 alterado pelo Ajuste SINIEF 11/2025 (NFC-e só para consumidor pessoa física, desde 03/11/2025)",
}

VEDACAO_REF_NFCE = "2026-12-14"
VEDACAO_NFCE_CNPJ = "2025-11-03"

TOL_ITEM = Decimal("0.01")
TOL_TOTAL = Decimal("0.05")


@dataclass
class Achado:
    regra: str
    severidade: str
    mensagem: str
    sugestao: str = ""
    n_item: int | None = None

    @property
    def titulo(self) -> str:
        return REGRAS.get(self.regra, self.regra)


@dataclass
class Contexto:
    """O que o auditor sabe sobre a empresa dona da nota."""

    regime: str | None = None  # simples, presumido, real
    produtos_aprovados: dict | None = None  # codigo -> (cst, cclasstrib)
    ano_forcado: int | None = None


def _fmt(v: Decimal | None) -> str:
    if v is None:
        return "vazio"
    return f"{v:.2f}".replace(".", ",")


def _simples(nota: Nota, ctx: Contexto) -> bool:
    if ctx.regime:
        return ctx.regime == "simples"
    return nota.emit_crt in {"1", "2", "4"}


def _red_item(item: ItemNota, ref: Referencia) -> Decimal:
    ct = ref.cclasstrib.get(item.cclasstrib or "")
    if ct is not None:
        return ct.reducao_pct
    if item.p_red_aliq is not None:
        return item.p_red_aliq
    return Decimal("0")


def auditar(nota: Nota, ref: Referencia, ctx: Contexto | None = None) -> list[Achado]:
    ctx = ctx or Contexto()
    achados: list[Achado] = []
    ano = ctx.ano_forcado or nota.ano
    aliq = ref.aliquota_do_ano(ano)
    simples = _simples(nota, ctx)
    aprovados = ctx.produtos_aprovados or {}

    for item in nota.itens:
        n = item.n_item
        ncm = "".join(ch for ch in (item.ncm or "") if ch.isdigit())
        regra_ncm = ref.regra_para_ncm(ncm)

        if len(ncm) != 8:
            achados.append(Achado("R12", ATENCAO, f"NCM '{item.ncm or ''}' não tem 8 dígitos.",
                                  "Corrija o NCM no cadastro do produto.", n))

        if regra_ncm and regra_ncm.imposto_seletivo and not item.tem_imposto_seletivo:
            if ano and ano >= 2027:
                achados.append(Achado("R15", CRITICO,
                    f"{regra_ncm.grupo}: a nota não traz o grupo do Imposto Seletivo.",
                    "Informe o grupo IS no item conforme a nota técnica vigente.", n))
            else:
                achados.append(Achado("R15", INFO,
                    f"{regra_ncm.grupo}: passa a ter Imposto Seletivo a partir de 2027.",
                    "Prepare o cadastro e o preço desses produtos.", n))

        if not item.tem_grupo_ibscbs:
            if simples:
                achados.append(Achado("R01", INFO,
                    "Item sem o grupo IBS/CBS. Para o Simples Nacional o preenchimento ainda é opcional.",
                    "Planeje o preenchimento antes da obrigatoriedade para o Simples.", n))
            else:
                achados.append(Achado("R01", CRITICO,
                    "Item sem o grupo IBS/CBS. A obrigação já vale para o regime regular e a nota pode ser rejeitada quando a validação for ligada.",
                    "Configure o emissor para gerar o grupo IBSCBS em todos os itens.", n))
            continue

        # CST e cClassTrib
        if not item.cst or item.cst not in ref.cst:
            achados.append(Achado("R02", CRITICO, f"CST '{item.cst or ''}' não existe na tabela oficial.",
                                  "Use um CST válido da tabela de IBS/CBS.", n))
        if not item.cclasstrib or item.cclasstrib not in ref.cclasstrib:
            sev = CRITICO if not item.cclasstrib else ATENCAO
            achados.append(Achado("R03", sev,
                f"cClassTrib '{item.cclasstrib or ''}' ausente ou fora da tabela cadastrada.",
                "Confira o código na tabela de classificação tributária.", n))
        elif item.cst and item.cclasstrib[:3] != item.cst:
            achados.append(Achado("R04", CRITICO,
                f"cClassTrib {item.cclasstrib} pertence ao CST {item.cclasstrib[:3]}, mas o item usa CST {item.cst}.",
                f"Use o CST {item.cclasstrib[:3]} ou troque o cClassTrib.", n))

        # Classificação esperada
        aprovado = aprovados.get(item.codigo or "")
        if aprovado:
            cst_ap, class_ap = aprovado
            if (item.cclasstrib or "") != class_ap or (item.cst or "") != cst_ap:
                achados.append(Achado("R13", CRITICO,
                    f"O produto foi aprovado com CST {cst_ap} / cClassTrib {class_ap}, mas a nota saiu com {item.cst} / {item.cclasstrib}.",
                    "Atualize o cadastro do produto no emissor com a classificação aprovada.", n))
        elif (regra_ncm and item.cclasstrib and item.cclasstrib != regra_ncm.cclasstrib
              and not (getattr(ref.cclasstrib.get(item.cclasstrib), "reducao_pct", None) == 100
                       and ref.na_lista_zero(ncm, item.ean, item.descricao) is not None)):
            achados.append(Achado("R14", ATENCAO,
                f"Para o NCM {ncm} ({regra_ncm.grupo}) a sugestão é CST {regra_ncm.cst} / cClassTrib {regra_ncm.cclasstrib}; a nota usa {item.cst} / {item.cclasstrib}.",
                "Revise a classificação do produto na tela Produtos.", n))

        # Base de cálculo
        limite = (item.v_prod or Decimal(0)) + (item.v_frete or 0) + (item.v_seg or 0) + (item.v_outro or 0)
        if item.v_bc is None:
            achados.append(Achado("R10", CRITICO, "Base de cálculo do IBS/CBS (vBC) não informada.",
                                  "Informe o vBC no grupo gIBSCBS.", n))
        elif item.v_bc > limite + TOL_ITEM:
            achados.append(Achado("R10", ATENCAO,
                f"Base de cálculo {_fmt(item.v_bc)} maior que o valor do item {_fmt(limite)}.",
                "Confira descontos, frete e outras despesas do item.", n))

        # Alíquotas vigentes
        if aliq is not None:
            for regra, nome, informado, vigente in (
                ("R05", "CBS", item.p_cbs, aliq.cbs),
                ("R06", "IBS estadual", item.p_ibs_uf, aliq.ibs_uf),
                ("R07", "IBS municipal", item.p_ibs_mun, aliq.ibs_mun),
            ):
                if vigente is None:
                    continue
                if informado is None or abs(informado - vigente) > Decimal("0.0001"):
                    achados.append(Achado(regra, CRITICO,
                        f"Alíquota da {nome} informada {_fmt(informado)}%, vigente em {ano}: {_fmt(vigente)}%.",
                        f"Ajuste a alíquota da {nome} no emissor para {_fmt(vigente)}%.", n))

        # Medicamentos (art. 133 e art. 146 da LC 214/2025): a redução vem do produto, não do código.
        regra_med = False
        red_med = None
        if eh_medicamento(ncm):
            zero = ref.na_lista_zero(ncm, item.ean, item.descricao)
            red_med = Decimal(100) if zero is not None else Decimal(60)
            if item.v_bc and item.p_cbs:
                cobrado = (item.v_cbs or Decimal(0)) + (item.v_ibs or Decimal(0))
                cheio = item.v_bc * item.p_cbs / 100
                fator_real = (item.v_cbs or Decimal(0)) / cheio if cheio else Decimal(0)
                if zero is not None and cobrado > TOL_ITEM:
                    regra_med = True
                    achados.append(Achado("R16", CRITICO,
                        f"{zero.principio_ativo.title()} está na lista de alíquota zero ({zero.finalidade}), mas a nota cobrou {_fmt(cobrado)} de IBS/CBS.",
                        "Classifique o medicamento como alíquota zero e zere o IBS/CBS.", n))
                elif zero is None and abs(fator_real - 1) <= Decimal("0.05"):
                    regra_med = True
                    achados.append(Achado("R17", CRITICO,
                        "Medicamento tributado sem a redução de 60%: a nota está destacando imposto a mais.",
                        "Aplique a redução de 60% (art. 133 da LC 214/2025) na classificação do produto.", n))
                elif zero is None and fator_real < Decimal("0.1"):
                    regra_med = True
                    achados.append(Achado("R17", CRITICO,
                        "Medicamento com IBS/CBS zerado, mas o princípio ativo não está na lista de alíquota zero cadastrada.",
                        "Confira a lista vigente; se o medicamento não estiver nela, aplique a redução de 60%.", n))

        # Valores calculados (para medicamentos já avisados acima, não repete o aviso)
        if item.v_bc is not None and not regra_med:
            fator = (Decimal(100) - (red_med if red_med is not None else _red_item(item, ref))) / Decimal(100)
            if item.p_cbs is not None:
                esperado = (item.v_bc * item.p_cbs / 100 * fator).quantize(Decimal("0.01"))
                if item.v_cbs is None or abs(item.v_cbs - esperado) > TOL_ITEM:
                    achados.append(Achado("R08", CRITICO,
                        f"CBS informada {_fmt(item.v_cbs)}, o cálculo dá {_fmt(esperado)}.",
                        "Recalcule a CBS: base x alíquota, aplicando a redução do cClassTrib.", n))
            p_ibs = (item.p_ibs_uf or 0) + (item.p_ibs_mun or 0)
            if item.p_ibs_uf is not None or item.p_ibs_mun is not None:
                esperado_ibs = (item.v_bc * p_ibs / 100 * fator).quantize(Decimal("0.01"))
                inf_ibs = item.v_ibs
                if inf_ibs is None and (item.v_ibs_uf is not None or item.v_ibs_mun is not None):
                    inf_ibs = (item.v_ibs_uf or 0) + (item.v_ibs_mun or 0)
                if inf_ibs is None or abs(inf_ibs - esperado_ibs) > TOL_ITEM * 2:
                    achados.append(Achado("R09", CRITICO,
                        f"IBS informado {_fmt(inf_ibs)}, o cálculo dá {_fmt(esperado_ibs)}.",
                        "Recalcule o IBS estadual e municipal sobre a base.", n))

    # Documento: NF-e que junta cupons (a "nota do mês" dos postos) e NFC-e para empresa
    data = (nota.emissao or "")[:10]
    cupons = [c for c in nota.referenciadas if len(c) == 44 and c[20:22] == "65"]
    if nota.modelo == "55" and nota.tipo_nf == "1" and cupons and nota.finalidade != "2":
        qtd = f"{len(cupons)} cupom(ns) fiscal(is)"
        if data >= VEDACAO_REF_NFCE:
            achados.append(Achado("R18", CRITICO,
                f"A NF-e cita {qtd} (NFC-e). Desde 14/12/2026 a SEFAZ rejeita NF-e de saída que referencia cupom.",
                "Emita a NF-e no momento da venda (no posto, durante o abastecimento), sem juntar cupons. "
                "Só a NF-e complementar pode citar cupom."))
        elif data:
            achados.append(Achado("R18", ATENCAO,
                f"A NF-e cita {qtd} (NFC-e). A partir de 14/12/2026 isso não será mais aceito.",
                "Mude o processo: quem precisa de NF-e deve pedir na hora da venda, não depois."))
    if nota.modelo == "65" and len("".join(c for c in (nota.dest_doc or "") if c.isdigit())) == 14 and data >= VEDACAO_NFCE_CNPJ:
        achados.append(Achado("R19", CRITICO,
            "Cupom fiscal (NFC-e) emitido para um CNPJ. Para empresa, o documento certo é a NF-e (modelo 55).",
            "Quando o cliente for empresa, emita NF-e na hora da venda."))

    # Totais
    itens_com_grupo = [i for i in nota.itens if i.tem_grupo_ibscbs]
    if itens_com_grupo:
        if not nota.tem_total_ibscbs:
            achados.append(Achado("R11", CRITICO, "Os itens têm IBS/CBS, mas a nota não traz o total (IBSCBSTot).",
                                  "Configure o emissor para gerar o grupo de totais IBSCBSTot."))
        else:
            soma_cbs = sum((i.v_cbs or Decimal(0)) for i in itens_com_grupo)
            soma_ibs = sum((i.v_ibs if i.v_ibs is not None else (i.v_ibs_uf or 0) + (i.v_ibs_mun or 0))
                           for i in itens_com_grupo)
            if nota.tot_v_cbs is None or abs(nota.tot_v_cbs - soma_cbs) > TOL_TOTAL:
                achados.append(Achado("R11", CRITICO,
                    f"Total de CBS da nota {_fmt(nota.tot_v_cbs)}, soma dos itens {_fmt(soma_cbs)}.",
                    "O total deve ser a soma dos itens."))
            if nota.tot_v_ibs is None or abs(nota.tot_v_ibs - Decimal(soma_ibs)) > TOL_TOTAL:
                achados.append(Achado("R11", CRITICO,
                    f"Total de IBS da nota {_fmt(nota.tot_v_ibs)}, soma dos itens {_fmt(Decimal(soma_ibs))}.",
                    "O total deve ser a soma dos itens."))

    achados.sort(key=lambda a: (ORDEM[a.severidade], a.n_item or 0, a.regra))
    return achados


def status_da_nota(achados: list[Achado]) -> str:
    sevs = {a.severidade for a in achados}
    if CRITICO in sevs:
        return "critico"
    if ATENCAO in sevs:
        return "atencao"
    return "ok"
