"""Dados de demonstração do Zaltrix Farma: rede com 3 lojas, distribuidores, CMED de exemplo e clientes.

Tudo fictício (EAN com dígito válido, mas sem relação com produtos reais). Datas relativas a hoje.
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from ..fiscal.exemplos import NS, _chave

D0 = Decimal(0)


def _ean(base12: str) -> str:
    s = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(base12)))
    return base12 + str((10 - s % 10) % 10)


# (código, descrição, NCM, PF 18%, PMC 18%, tipo, lista, vendas/dia por loja, uso contínuo)
PRODUTOS = [
    ("LOS50", "LOSARTANA POTASSICA 50MG 30 COMP", "30049069", "9.80", "13.55", "med", "Negativa", 2.0),
    ("MET850", "METFORMINA 850MG 30 COMP", "30049069", "6.40", "8.85", "med", "Negativa", 1.6),
    ("SIN20", "SINVASTATINA 20MG 30 COMP", "30049069", "11.20", "15.48", "med", "Negativa", 1.2),
    ("LEV50", "LEVOTIROXINA SODICA 50MCG 30 COMP", "30049039", "10.10", "13.96", "med", "Negativa", 0.9),
    ("OME20", "OMEPRAZOL 20MG 28 CAPS", "30049099", "8.90", "12.30", "med", "Negativa", 1.4),
    ("ANL5", "ANLODIPINO 5MG 30 COMP", "30049069", "7.30", "10.09", "med", "Negativa", 1.1),
    ("SER50", "SERTRALINA 50MG 30 COMP", "30049079", "19.90", "27.51", "med", "Negativa", 0.6),
    ("DIP500", "DIPIRONA SODICA 500MG 10 COMP", "30049099", "3.10", "4.29", "med", "Negativa", 3.0),
    ("AMO500", "AMOXICILINA 500MG 21 CAPS", "30041019", "14.70", "20.32", "med", "Negativa", 0.8),
    ("IBU600", "IBUPROFENO 600MG 20 COMP", "30049099", "9.40", "12.99", "med", "Negativa", 1.0),
    ("SHA01", "SHAMPOO ANTICASPA 200ML", "33051000", None, None, "perf", None, 0.7),
    ("CRD01", "CREME DENTAL 90G", "33061000", None, None, "hig", None, 1.5),
    ("PRO50", "PROTETOR SOLAR FPS50 200ML", "33049990", None, None, "perf", None, 0.5),
]
EAN = {p[0]: _ean(f"789{(100000000 + i * 7919) % 1000000000:09d}") for i, p in enumerate(PRODUTOS)}

DISTRIBUIDORES = [("44555666000177", "DISTRIBUIDORA FARMA MINAS LTDA", Decimal("1.00")),
                  ("55666777000188", "MEDFARMA DISTRIBUIDORA SA", Decimal("0.96")),
                  ("66777888000199", "SUL DE MINAS MEDICAMENTOS LTDA", Decimal("0.99"))]

LOJAS = [("45678901000123", "DROGARIA SAUDE MAIS CENTRO LTDA", 1.4),
         ("45678901000204", "DROGARIA SAUDE MAIS BAIRRO LTDA", 1.0),
         ("45678901000395", "DROGARIA SAUDE MAIS SHOPPING LTDA", 0.7)]

NOMES = ["MARIA APARECIDA SILVA", "JOSE CARLOS SOUZA", "ANA PAULA OLIVEIRA", "ANTONIO PEREIRA", "FRANCISCA LIMA",
         "JOAO BATISTA COSTA", "TEREZINHA RODRIGUES", "PEDRO HENRIQUE ALVES", "LUCIA HELENA GOMES", "SEBASTIAO RIBEIRO",
         "RAIMUNDA CARVALHO", "MARCOS ANTONIO MARTINS", "SANDRA REGINA ROCHA", "PAULO ROBERTO DIAS", "VERA LUCIA NUNES",
         "CARLOS EDUARDO MOREIRA", "ROSANGELA FERREIRA", "LUIZ FERNANDO CASTRO", "IVONE MARIA BARBOSA", "GERALDO MENDES"]


def _cpf(n: int) -> str:
    base = f"{(123456789 + n * 1111111) % 1000000000:09d}"
    d = [int(x) for x in base]
    for k in (10, 11):
        s = sum(v * (k - i) for i, v in enumerate(d))
        d.append((s * 10 % 11) % 10)
    return "".join(map(str, d))


CLIENTES = [(_cpf(i), NOMES[i], f"35999{10000 + i * 371:05d}"[:11]) for i in range(len(NOMES))]


def _q(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _tipo_fiscal(tipo):
    if tipo == "med":
        return "200", "200032", Decimal("0.4")
    if tipo == "hig":
        return "200", "200035", Decimal("0.4")
    return "000", "000001", Decimal(1)


def nota(numero: int, emit: tuple, dest: tuple | None, itens: list[dict], quando: date, modelo: str, crt="1") -> bytes:
    det, tot, tbc, tcbs, tibs = [], D0, D0, D0, D0
    for n, it in enumerate(itens, start=1):
        vprod = (it["preco"] * it["qtd"]).quantize(Decimal("0.01"))
        cst, cclass, fator = _tipo_fiscal(it["tipo"])
        vcbs = (vprod * Decimal("0.9") / 100 * fator).quantize(Decimal("0.01"))
        vibs = (vprod * Decimal("0.1") / 100 * fator).quantize(Decimal("0.01"))
        tot, tbc, tcbs, tibs = tot + vprod, tbc + vprod, tcbs + vcbs, tibs + vibs
        extra = ""
        if it.get("lote"):
            extra += (f"<rastro><nLote>{it['lote']}</nLote><qLote>{it['qtd']}</qLote>"
                      f"<dFab>{it['fab']}</dFab><dVal>{it['val']}</dVal></rastro>")
        if it.get("pmc"):
            extra += f"<med><cProdANVISA>1{abs(hash(it['cod'])) % 10**12:012d}</cProdANVISA><vPMC>{it['pmc']}</vPMC></med>"
        det.append(
            f'<det nItem="{n}"><prod><cProd>{it["cod"]}</cProd><cEAN>{it["ean"]}</cEAN><xProd>{it["desc"]}</xProd>'
            f'<NCM>{it["ncm"]}</NCM><CFOP>{it.get("cfop", "5102")}</CFOP><uCom>UN</uCom><qCom>{it["qtd"]}</qCom>'
            f'<vUnCom>{it["preco"]}</vUnCom><vProd>{_q(vprod)}</vProd><cEANTrib>{it["ean"]}</cEANTrib><indTot>1</indTot>{extra}</prod>'
            f"<imposto><IBSCBS><CST>{cst}</CST><cClassTrib>{cclass}</cClassTrib><gIBSCBS><vBC>{_q(vprod)}</vBC>"
            f"<gIBSUF><pIBSUF>0.1000</pIBSUF><vIBSUF>{_q(vibs)}</vIBSUF></gIBSUF><gIBSMun><pIBSMun>0.0000</pIBSMun>"
            f"<vIBSMun>0.00</vIBSMun></gIBSMun><vIBS>{_q(vibs)}</vIBS><gCBS><pCBS>0.9000</pCBS><vCBS>{_q(vcbs)}</vCBS>"
            f"</gCBS></gIBSCBS></IBSCBS></imposto></det>")
    chave = _chave(emit[0], quando.year, modelo, numero)
    dest_xml = ""
    if dest:
        tag = "CNPJ" if len(dest[0]) == 14 else "CPF"
        dest_xml = f"<dest><{tag}>{dest[0]}</{tag}><xNome>{dest[1]}</xNome></dest>"
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="{NS}" versao="4.00"><NFe xmlns="{NS}">'
           f'<infNFe Id="NFe{chave}" versao="4.00"><ide><cUF>31</cUF><natOp>VENDA</natOp><mod>{modelo}</mod>'
           f"<serie>1</serie><nNF>{numero}</nNF><dhEmi>{quando.isoformat()}T10:00:00-03:00</dhEmi><tpNF>1</tpNF></ide>"
           f"<emit><CNPJ>{emit[0]}</CNPJ><xNome>{emit[1]}</xNome><enderEmit><xMun>PASSOS</xMun><UF>MG</UF></enderEmit>"
           f"<CRT>{crt}</CRT></emit>{dest_xml}" + "".join(det)
           + f"<total><ICMSTot><vProd>{_q(tot)}</vProd><vNF>{_q(tot)}</vNF></ICMSTot><IBSCBSTot><vBCIBSCBS>{_q(tbc)}</vBCIBSCBS>"
           f"<gIBS><gIBSUF><vIBSUF>{_q(tibs)}</vIBSUF></gIBSUF><gIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun><vIBS>{_q(tibs)}</vIBS></gIBS>"
           f"<gCBS><vCBS>{_q(tcbs)}</vCBS></gCBS></IBSCBSTot></total>"
           f"</infNFe></NFe><protNFe><infProt><chNFe>{chave}</chNFe></infProt></protNFe></nfeProc>")
    return xml.encode("utf-8")


def cmed_csv() -> bytes:
    """CMED de exemplo, no mesmo formato de colunas da lista oficial."""
    linhas = ["LISTA DE PREÇOS DE MEDICAMENTOS - EXEMPLO ZALTRIX (fictício)", "",
              "SUBSTÂNCIA;CNPJ;LABORATÓRIO;CÓDIGO GGREM;REGISTRO;EAN 1;EAN 2;EAN 3;PRODUTO;APRESENTAÇÃO;CLASSE TERAPÊUTICA;"
              "TIPO DE PRODUTO (STATUS DO PRODUTO);REGIME DE PREÇO;PF Sem Impostos;PF 0%;PF 12%;PF 17%;PF 18%;PF 19%;PF 20%;"
              "PF 22%;PMC 0%;PMC 12%;PMC 17%;PMC 18%;PMC 19%;PMC 20%;PMC 22%;RESTRIÇÃO HOSPITALAR;"
              "LISTA DE CONCESSÃO DE CRÉDITO TRIBUTÁRIO (PIS/COFINS);TARJA"]
    for i, (cod, desc, ncm, pf, pmc, tipo, lista, _) in enumerate(PRODUTOS):
        if tipo != "med":
            continue
        pf18, pmc18 = Decimal(pf), Decimal(pmc)
        def em(v18, al):
            base = v18 * Decimal("0.82")
            return _q(base / (1 - Decimal(al) / 100)).replace(".", ",")
        subst = desc.split(" ")[0]
        linhas.append(";".join([subst, "11111111000191", "LAB EXEMPLO", f"5{i:014d}", f"1000{i:09d}", EAN[cod], "", "",
                                subst, desc.split(" ", 1)[1], "C1A - EXEMPLO", "Genérico", "Regulado",
                                em(pf18, 0)] + [em(pf18, a) for a in (0, 12, 17, 18, 19, 20, 22)]
                               + [em(pmc18, a) for a in (0, 12, 17, 18, 19, 20, 22)] + ["Não", lista, "Venda sob prescrição"]))
    return "\n".join(linhas).encode("utf-8")


def gerar(hoje: date | None = None, dias: int = 75, seed: int = 11):
    """Devolve {cnpj_loja: [(nome_arquivo, xml), ...]}."""
    hoje = hoje or date.today()
    rnd = random.Random(seed)
    saida = {l[0]: [] for l in LOJAS}
    numero = 1000
    precos_loja = {}
    for li, (cnpj, nome, fator_loja) in enumerate(LOJAS):
        for cod, desc, ncm, pf, pmc, tipo, lista, vd in PRODUTOS:
            base = Decimal(pmc) * Decimal("0.92") if pmc else Decimal({"SHA01": "24.90", "CRD01": "7.99", "PRO50": "69.90"}[cod])
            if li == 1:
                base *= Decimal("1.07")          # loja do bairro com preço diferente (divergência na rede)
            precos_loja[(cnpj, cod)] = base.quantize(Decimal("0.01"))
        precos_loja[(LOJAS[0][0], "SIN20")] = (Decimal("15.48") * Decimal("1.06")).quantize(Decimal("0.01"))   # acima do PMC
        # compras: a cada ~10 dias, de distribuidores alternados, com lote e validade
        for k, d in enumerate(range(dias, 0, -10)):
            quando = hoje - timedelta(days=d)
            dist = DISTRIBUIDORES[(k + li) % len(DISTRIBUIDORES)]
            itens = []
            for cod, desc, ncm, pf, pmc, tipo, lista, vd in PRODUTOS:
                qtd = int(vd * fator_loja * 10 * rnd.uniform(0.9, 1.25)) + 1
                custo_base = Decimal(pf) if pf else precos_loja[(cnpj, cod)] * Decimal("0.55")
                custo = (custo_base * dist[2]).quantize(Decimal("0.01"))
                if dist[0] == DISTRIBUIDORES[2][0] and cod == "LOS50":
                    custo = (Decimal(pf) * Decimal("1.09")).quantize(Decimal("0.01"))      # acima do PF
                validade = quando + timedelta(days=rnd.choice([400, 540, 700]))
                if cod == "AMO500" and k == 1:
                    validade = hoje + timedelta(days=24)                                  # vence logo, pouco giro
                if cod == "AMO500" and k == 2 and li == 2:
                    validade = hoje - timedelta(days=5)                                   # já venceu (pouco giro)
                    qtd = 30
                if cod == "PRO50" and li == 0 and d < 30:
                    continue                                                              # parou de comprar: vai faltar
                if cod == "IBU600" and k == 2 and li == 2:
                    validade = hoje + timedelta(days=50)                                  # transferir para o centro
                    qtd = 40
                itens.append({"cod": "D" + cod, "desc": desc, "ncm": ncm, "ean": EAN[cod], "qtd": qtd, "preco": custo,
                              "tipo": tipo, "cfop": "5405", "lote": f"L{quando:%y%m}{cod[:3]}{li}",
                              "fab": (quando - timedelta(days=60)).isoformat(), "val": validade.isoformat(),
                              "pmc": pmc if tipo == "med" else None})
            numero += 1
            saida[cnpj].append((f"compra_{numero}.xml", nota(numero, (dist[0], dist[1]), (cnpj, nome), itens, quando, "55", crt="3")))
        # vendas diárias (NFC-e)
        for d in range(dias, -1, -1):
            quando = hoje - timedelta(days=d)
            for cod, desc, ncm, pf, pmc, tipo, lista, vd in PRODUTOS:
                q = vd * fator_loja
                n = int(q) + (1 if rnd.random() < q - int(q) else 0)
                if cod == "AMO500" or (cod == "IBU600" and li == 2):
                    n = 1 if rnd.random() < 0.15 else 0                                   # pouco giro
                for _ in range(n):
                    numero += 1
                    item = {"cod": cod, "desc": desc, "ncm": ncm, "ean": EAN[cod], "qtd": 1,
                            "preco": precos_loja[(cnpj, cod)], "tipo": tipo}
                    saida[cnpj].append((f"nfce_{numero}.xml", nota(numero, (cnpj, nome), None, [item], quando, "65")))
        # clientes de uso contínuo: compram de 30 em 30 dias (alguns atrasam, um sumiu)
        continuos = ["LOS50", "MET850", "SIN20", "LEV50", "OME20", "ANL5", "SER50"]
        for ci, (cpf, nm, tel) in enumerate(CLIENTES):
            if ci % len(LOJAS) != li:
                continue
            cod = continuos[ci % len(continuos)]
            p = next(x for x in PRODUTOS if x[0] == cod)
            primeira = dias - (ci * 3) % 25
            ciclo = 30 + (ci % 4) * 3
            if ci == 7:
                primeira, ciclo = dias, 30
            ultimo_ciclo = primeira - (60 if ci == 7 else 0)
            d = primeira
            while d >= 0:
                if ci == 7 and d < primeira:
                    break                                                                 # cliente que sumiu
                numero += 1
                item = {"cod": cod, "desc": p[1], "ncm": p[2], "ean": EAN[cod], "qtd": 1,
                        "preco": precos_loja[(cnpj, cod)], "tipo": "med"}
                saida[cnpj].append((f"nfce_{numero}.xml", nota(numero, (cnpj, nome), (cpf, nm), [item],
                                                               hoje - timedelta(days=d), "65")))
                d -= ciclo
            _ = ultimo_ciclo
    return saida


def zip_da_loja(arquivos) -> bytes:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, xml in arquivos:
            z.writestr(nome, xml)
    return buf.getvalue()
