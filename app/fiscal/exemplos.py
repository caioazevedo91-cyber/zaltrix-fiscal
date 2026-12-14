"""Gera NF-e e NFC-e de exemplo (fictícias) para testes, demonstração e treinamento.

As notas imitam uma loja de festas e doces, uma farmácia e um distribuidor
e trazem erros de propósito, para mostrar o auditor funcionando.
"""
from __future__ import annotations

import io
import random
import zipfile
from decimal import ROUND_HALF_UP, Decimal

NS = "http://www.portalfiscal.inf.br/nfe"
D0 = Decimal(0)

PRODUTOS = [
    ("CHO001", "CHOCOLATE AO LEITE 90G", "18063210", Decimal("7.90")),
    ("CHO002", "BOMBOM SORTIDO CX 250G", "18069000", Decimal("19.90")),
    ("BAL001", "BALA DE GOMA 500G", "17049020", Decimal("12.50")),
    ("CHI001", "CHICLETE HORTELA 100UN", "17041000", Decimal("24.00")),
    ("VIN001", "VINHO TINTO MALBEC 750ML", "22042100", Decimal("69.90")),
    ("VIN002", "ESPUMANTE BRUT 750ML", "22041010", Decimal("54.90")),
    ("FES001", "KIT FESTA DECORACAO BALOES", "95059000", Decimal("39.90")),
    ("FES002", "VELA DE ANIVERSARIO NUMERAL", "34060000", Decimal("6.50")),
    ("DES001", "COPO DESCARTAVEL 200ML C/100", "39241000", Decimal("8.90")),
    ("CAF001", "CAFE TORRADO MOIDO 500G", "09012100", Decimal("21.90")),
    ("LEI001", "LEITE CONDENSADO 395G", "04029900", Decimal("7.49")),
    ("ACU001", "ACUCAR CRISTAL 1KG", "17011400", Decimal("5.29")),
]

# (código, descrição, NCM, preço, EAN, tipo) — tipo: med (redução 60%), zero (lista zero), hig (Anexo VIII, 60%), cheio
PRODUTOS_FARMACIA = [
    ("MED001", "DIPIRONA SODICA 500MG 10 COMP", "30049099", Decimal("8.90"), "7891000000011", "med"),
    ("MED002", "LOSARTANA POTASSICA 50MG 30 COMP", "30049069", Decimal("14.50"), "7891000000028", "med"),
    ("MED003", "METFORMINA 850MG 30 COMP", "30049069", Decimal("11.20"), "7891000000035", "med"),
    ("MED004", "AMOXICILINA 500MG 21 CAPS", "30041019", Decimal("24.90"), "7891000000042", "med"),
    ("MED005", "ABACAVIR 300MG 60 COMP", "30049069", Decimal("189.00"), "7891000000059", "zero"),
    ("PER001", "PERFUME FEMININO 100ML", "33030010", Decimal("129.90"), "7891000000066", "cheio"),
    ("DER001", "PROTETOR SOLAR FPS50 200ML", "33049990", Decimal("69.90"), "7891000000073", "cheio"),
    ("HIG001", "CREME DENTAL 90G", "33061000", Decimal("6.49"), "7891000000080", "hig"),
    ("SUP001", "SUPLEMENTO VITAMINA C 60 CAPS", "21069030", Decimal("39.90"), "7891000000097", "cheio"),
]

ERROS = ["sem_grupo", "aliquota", "valor", "cst_class", "total", "ncm", "classificacao"]
ERROS_FARMACIA = ["med_sem_reducao", "zero_cobrado", "sem_grupo", "valor", "total"]


def _q(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _p(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.0001")))


def _chave(cnpj: str, ano: int, modelo: str, numero: int) -> str:
    """Chave de exemplo com dígito verificador válido (módulo 11)."""
    c43 = f"31{str(ano)[2:]}10{cnpj}{modelo}001{numero:09d}1{numero:08d}"[:43].ljust(43, "0")
    pesos = [2, 3, 4, 5, 6, 7, 8, 9]
    r = sum(int(d) * pesos[i % 8] for i, d in enumerate(reversed(c43))) % 11
    return c43 + str(0 if r in (0, 1) else 11 - r)


def _montar(numero, cnpj_emit, nome_emit, itens, ano=2026, crt="3", modelo="55", dest=None,
            sem_grupo=False, erro_total=False) -> bytes:
    """itens: lista de dicts com cod, desc, ncm, preco, qtd, ean, cst, cclass, fator, p_cbs, extra_cbs."""
    pibsuf, pibsmun = Decimal("0.10"), Decimal("0.00")
    det, tot_prod, tot_bc, tot_cbs, tot_ibs = [], D0, D0, D0, D0
    for n, it in enumerate(itens, start=1):
        vprod = (it["preco"] * it["qtd"]).quantize(Decimal("0.01"))
        tot_prod += vprod
        grupo = ""
        if not sem_grupo:
            vbc, f = vprod, it["fator"]
            vcbs = (vbc * it["p_cbs"] / 100 * f).quantize(Decimal("0.01")) + it.get("extra_cbs", D0)
            vibsuf = (vbc * pibsuf / 100 * f).quantize(Decimal("0.01"))
            vibsmun = (vbc * pibsmun / 100 * f).quantize(Decimal("0.01"))
            vibs = vibsuf + vibsmun
            tot_bc, tot_cbs, tot_ibs = tot_bc + vbc, tot_cbs + vcbs, tot_ibs + vibs
            grupo = (
                f"<IBSCBS><CST>{it['cst']}</CST><cClassTrib>{it['cclass']}</cClassTrib><gIBSCBS>"
                f"<vBC>{_q(vbc)}</vBC><gIBSUF><pIBSUF>{_p(pibsuf)}</pIBSUF><vIBSUF>{_q(vibsuf)}</vIBSUF></gIBSUF>"
                f"<gIBSMun><pIBSMun>{_p(pibsmun)}</pIBSMun><vIBSMun>{_q(vibsmun)}</vIBSMun></gIBSMun>"
                f"<vIBS>{_q(vibs)}</vIBS><gCBS><pCBS>{_p(it['p_cbs'])}</pCBS><vCBS>{_q(vcbs)}</vCBS></gCBS>"
                f"</gIBSCBS></IBSCBS>"
            )
        det.append(
            f'<det nItem="{n}"><prod><cProd>{it["cod"]}</cProd><cEAN>{it.get("ean") or "SEM GTIN"}</cEAN>'
            f'<xProd>{it["desc"]}</xProd><NCM>{it["ncm"]}</NCM><CFOP>5102</CFOP><uCom>UN</uCom>'
            f'<qCom>{it["qtd"]}</qCom><vUnCom>{it["preco"]}</vUnCom><vProd>{_q(vprod)}</vProd><indTot>1</indTot>'
            f"</prod><imposto>{grupo}</imposto></det>"
        )
    if erro_total:
        tot_cbs += Decimal("5.00")
    tot = "" if sem_grupo else (
        f"<IBSCBSTot><vBCIBSCBS>{_q(tot_bc)}</vBCIBSCBS><gIBS><gIBSUF><vIBSUF>{_q(tot_ibs)}</vIBSUF></gIBSUF>"
        f"<gIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun><vIBS>{_q(tot_ibs)}</vIBS></gIBS>"
        f"<gCBS><vCBS>{_q(tot_cbs)}</vCBS></gCBS></IBSCBSTot>"
    )
    chave = _chave(cnpj_emit, ano, modelo, numero)
    mes = 1 + (numero % 10)
    dia = 1 + (numero % 27)
    dest_doc, dest_nome = dest or ("12345678909", "CONSUMIDOR EXEMPLO")
    tag_doc = "CNPJ" if len(dest_doc) == 14 else "CPF"
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="{NS}" versao="4.00"><NFe xmlns="{NS}">'
        f'<infNFe Id="NFe{chave}" versao="4.00"><ide><cUF>31</cUF><natOp>VENDA</natOp><mod>{modelo}</mod>'
        f"<serie>1</serie><nNF>{numero}</nNF><dhEmi>{ano}-{mes:02d}-{dia:02d}T10:00:00-03:00</dhEmi><tpNF>1</tpNF></ide>"
        f"<emit><CNPJ>{cnpj_emit}</CNPJ><xNome>{nome_emit}</xNome><enderEmit><xMun>PASSOS</xMun><UF>MG</UF></enderEmit>"
        f"<CRT>{crt}</CRT></emit><dest><{tag_doc}>{dest_doc}</{tag_doc}><xNome>{dest_nome}</xNome></dest>"
        + "".join(det)
        + f"<total><ICMSTot><vProd>{_q(tot_prod)}</vProd><vNF>{_q(tot_prod)}</vNF></ICMSTot>{tot}</total>"
        f"</infNFe></NFe><protNFe><infProt><chNFe>{chave}</chNFe></infProt></protNFe></nfeProc>"
    )
    return xml.encode("utf-8")


def gerar_nota(numero: int, cnpj_emit: str = "12345678000190", nome_emit: str = "LOJA EXEMPLO FESTAS LTDA",
               erro: str | None = None, ano: int = 2026, crt: str = "3", seed: int | None = None) -> bytes:
    rnd = random.Random(seed if seed is not None else numero)
    escolhidos = rnd.sample(PRODUTOS, k=rnd.randint(2, 5))
    itens = []
    for i, (cod, desc, ncm, preco) in enumerate(escolhidos, start=1):
        cst, cclass, fator = "000", "000001", Decimal(1)
        if ncm.startswith(("0901", "170114")):
            cst, cclass, fator = "200", "200003", D0
        it = {"cod": cod, "desc": desc, "ncm": ncm, "preco": preco, "qtd": Decimal(rnd.randint(1, 6)),
              "cst": cst, "cclass": cclass, "fator": fator, "p_cbs": Decimal("0.90")}
        if i == 1:
            if erro == "ncm":
                it["ncm"] = "180632"
            elif erro == "classificacao":
                it.update(cst="200", cclass="200034", fator=Decimal("0.4"))
            elif erro == "aliquota":
                it["p_cbs"] = Decimal("1.65")
            elif erro == "valor":
                it["extra_cbs"] = Decimal("1.37")
            elif erro == "cst_class":
                it.update(cst="000", cclass="200003")
        itens.append(it)
    return _montar(numero, cnpj_emit, nome_emit, itens, ano=ano, crt=crt,
                   sem_grupo=erro == "sem_grupo", erro_total=erro == "total")


def gerar_nota_farmacia(numero: int, cnpj_emit: str, nome_emit: str, erro: str | None = None,
                        seed: int | None = None, ano: int = 2026, crt: str = "3") -> bytes:
    """NFC-e de farmácia: medicamentos com redução de 60%, lista zero e perfumaria."""
    rnd = random.Random(seed if seed is not None else numero)
    escolhidos = rnd.sample(PRODUTOS_FARMACIA, k=rnd.randint(2, 5))
    if erro == "zero_cobrado" and not any(p[5] == "zero" for p in escolhidos):
        escolhidos[0] = PRODUTOS_FARMACIA[4]
    if erro == "med_sem_reducao" and not any(p[5] == "med" for p in escolhidos):
        escolhidos[0] = PRODUTOS_FARMACIA[0]
    itens = []
    for cod, desc, ncm, preco, ean, tipo in escolhidos:
        if tipo == "med":
            cst, cclass, fator = "200", "200032", Decimal("0.4")
            if erro == "med_sem_reducao":
                cst, cclass, fator = "000", "000001", Decimal(1)
                erro = "feito"
        elif tipo == "hig":
            cst, cclass, fator = "200", "200035", Decimal("0.4")
        elif tipo == "zero":
            cst, cclass, fator = "200", "200009", D0
            if erro == "zero_cobrado":
                fator = Decimal("0.4")
                erro = "feito"
        else:
            cst, cclass, fator = "000", "000001", Decimal(1)
        it = {"cod": cod, "desc": desc, "ncm": ncm, "preco": preco, "qtd": Decimal(rnd.randint(1, 3)), "ean": ean,
              "cst": cst, "cclass": cclass, "fator": fator, "p_cbs": Decimal("0.90")}
        if erro == "valor":
            it["extra_cbs"] = Decimal("0.83")
            erro = "feito"
        itens.append(it)
    return _montar(numero, cnpj_emit, nome_emit, itens, ano=ano, crt=crt, modelo="65",
                   sem_grupo=erro == "sem_grupo", erro_total=erro == "total")


def gerar_nota_compra(numero: int, cnpj_fornecedor: str, nome_fornecedor: str, cnpj_cliente: str,
                      nome_cliente: str, erro: str | None = None, seed: int | None = None) -> bytes:
    """NF-e de um distribuidor para a farmácia (nota de entrada para a farmácia)."""
    rnd = random.Random(seed if seed is not None else numero)
    itens = []
    for cod, desc, ncm, preco, ean, tipo in rnd.sample(PRODUTOS_FARMACIA, k=rnd.randint(3, 6)):
        fator = Decimal("0.4") if tipo in ("med", "hig") else D0 if tipo == "zero" else Decimal(1)
        cst, cclass = (("200", "200032") if tipo == "med" else ("200", "200035") if tipo == "hig"
                       else ("200", "200009") if tipo == "zero" else ("000", "000001"))
        itens.append({"cod": "D" + cod, "desc": desc, "ncm": ncm, "preco": (preco * Decimal("0.6")).quantize(Decimal("0.01")),
                      "qtd": Decimal(rnd.randint(10, 60)), "ean": ean, "cst": cst, "cclass": cclass,
                      "fator": fator, "p_cbs": Decimal("0.90")})
    if erro == "valor":
        itens[0]["extra_cbs"] = Decimal("3.10")
    return _montar(numero, cnpj_fornecedor, nome_fornecedor, itens, dest=(cnpj_cliente, nome_cliente),
                   sem_grupo=erro == "sem_grupo")


def gerar_zip(qtd: int = 30, cnpj_emit: str = "12345678000190", nome_emit: str = "LOJA EXEMPLO FESTAS LTDA",
              taxa_erro: float = 0.4, seed: int = 7) -> bytes:
    rnd = random.Random(seed)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in range(1, qtd + 1):
            erro = rnd.choice(ERROS) if rnd.random() < taxa_erro else None
            z.writestr(f"nfe_{n:05d}.xml", gerar_nota(1000 + n, cnpj_emit, nome_emit, erro=erro, seed=seed + n))
    return buf.getvalue()


def gerar_zip_farmacia(qtd: int, cnpj: str, nome: str, taxa_erro: float = 0.35, seed: int = 5,
                       compras: int = 0, fornecedores=(("44555666000177", "DISTRIBUIDORA FARMA MINAS LTDA"),
                                                       ("55666777000188", "MEDFARMA DISTRIBUIDORA SA")),
                       crt: str = "3") -> bytes:
    rnd = random.Random(seed)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in range(1, qtd + 1):
            erro = rnd.choice(ERROS_FARMACIA) if rnd.random() < taxa_erro else None
            z.writestr(f"nfce_{n:05d}.xml", gerar_nota_farmacia(5000 + n, cnpj, nome, erro=erro, seed=seed + n, crt=crt))
        for n in range(1, compras + 1):
            f_cnpj, f_nome = fornecedores[n % len(fornecedores)]
            erro = "valor" if (f_cnpj == fornecedores[-1][0] and n % 3 == 0) else None
            z.writestr(f"compra_{n:05d}.xml",
                       gerar_nota_compra(9000 + n, f_cnpj, f_nome, cnpj, nome, erro=erro, seed=seed * 3 + n))
    return buf.getvalue()
