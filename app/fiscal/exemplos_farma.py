"""Dados fictícios da versão 5.0 para demonstração e testes.

- Tabela CMED de exemplo (só os códigos de barras fictícios das notas de exemplo).
- Cinco farmácias da mesma região com vendas com CPF (clientes de uso contínuo,
  clientes sumidos), compras de dois distribuidores e preços diferentes entre si,
  para o Guardião do preço máximo, as campanhas e o comparativo terem o que mostrar.
"""
from __future__ import annotations

import csv
import io
import random
import zipfile
from datetime import date, timedelta
from decimal import Decimal

from .exemplos import D0, PRODUTOS_FARMACIA, _montar

ALIQUOTAS = [0, 12, 17, 18, 19, 20]
# EAN: (PF 18%, PMC 18%) — preços fictícios
TETOS = {
    "7891000000011": (6.40, 9.10),     # dipirona
    "7891000000028": (9.20, 19.90),    # losartana (folga grande até o teto)
    "7891000000035": (8.10, 11.90),    # metformina
    "7891000000042": (17.80, 27.50),   # amoxicilina
    "7891000000059": (140.00, 210.00), # abacavir
}


def cmed_exemplo_csv() -> bytes:
    """CSV no formato da lista oficial da CMED (com linha de título antes do cabeçalho)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["LISTA DE PREÇOS DE MEDICAMENTOS - EXEMPLO FICTÍCIO (NÃO USE EM PRODUÇÃO)"])
    w.writerow(["SUBSTÂNCIA", "CNPJ", "LABORATÓRIO", "EAN 1", "EAN 2", "EAN 3", "PRODUTO", "APRESENTAÇÃO",
                "TIPO DE PRODUTO (STATUS DO PRODUTO)", "REGIME DE PREÇO", "PF Sem Impostos"]
               + [f"PF {a}%" for a in ALIQUOTAS] + ["PF 12% ALC"] + [f"PMC {a}%" for a in ALIQUOTAS])
    for cod, desc, ncm, preco, ean, tipo in PRODUTOS_FARMACIA:
        if ean not in TETOS:
            continue
        pf18, pmc18 = TETOS[ean]
        sem_pf, sem_pmc = pf18 * 0.82, pmc18 * 0.82
        nome = desc.split(" ")[0] + (" " + desc.split(" ")[1] if desc.split(" ")[1].isalpha() else "")
        w.writerow([nome, "00000000000000", "LABORATORIO EXEMPLO LTDA", ean, "", "", nome,
                    desc.replace(nome, "").strip(), "Genérico", "Regulado", f"{sem_pf:.2f}".replace(".", ",")]
                   + [f"{(pf18 if a == 18 else sem_pf / (1 - a / 100)):.2f}".replace(".", ",") for a in ALIQUOTAS]
                   + [f"{sem_pf:.2f}".replace(".", ",")]
                   + [f"{(pmc18 if a == 18 else sem_pmc / (1 - a / 100)):.2f}".replace(".", ",") for a in ALIQUOTAS])
    return buf.getvalue().encode("utf-8")


NOMES = ["MARIA APARECIDA SILVA", "JOSE CARLOS SOUZA", "ANA PAULA OLIVEIRA", "ANTONIO PEREIRA", "FRANCISCA LIMA",
         "JOAO BATISTA COSTA", "LUCIA HELENA ROCHA", "PEDRO HENRIQUE ALVES", "CARLA MENDES", "PAULO ROBERTO DIAS",
         "SANDRA REGINA MOURA", "MARCOS VINICIUS RIBEIRO", "TEREZINHA FARIA", "RAFAEL NUNES", "VERA LUCIA PINTO",
         "GERALDO MAGALHAES", "BEATRIZ CAMPOS", "SEBASTIAO TEIXEIRA", "ROSANGELA MARTINS", "LUIZ FERNANDO CRUZ"]

FARMACIAS = [
    # cnpj, nome, fator de preço de venda, fator de preço de compra, classifica a amoxicilina errado
    ("45678901000123", "FARMACIA SAUDE PASSOS LTDA", Decimal("1.06"), Decimal("1.10"), True),
    ("56789012000134", "DROGARIA BEM ESTAR LTDA", Decimal("0.97"), Decimal("0.98"), False),
    ("67890123000145", "FARMACIA POPULAR SUL DE MINAS LTDA", Decimal("0.94"), Decimal("0.95"), False),
    ("78901234000156", "DROGARIA VIDA E SAUDE ME", Decimal("1.00"), Decimal("1.00"), False),
    ("89012345000167", "FARMACIA SAO JOSE PASSOS LTDA", Decimal("0.99"), Decimal("0.97"), False),
]
DISTRIBUIDORES = (("44555666000177", "DISTRIBUIDORA FARMA MINAS LTDA"), ("55666777000188", "MEDFARMA DISTRIBUIDORA SA"))


def _cpf(rnd: random.Random) -> str:
    base = [rnd.randint(0, 9) for _ in range(9)]
    for _ in range(2):
        s = sum(d * p for d, p in zip(base, range(len(base) + 1, 1, -1)))
        base.append(0 if s % 11 < 2 else 11 - s % 11)
    return "".join(map(str, base))


def _item(prod, qtd, fator_preco, errado=False, compra=False):
    cod, desc, ncm, preco, ean, tipo = prod
    if tipo == "med":
        cst, cclass, f = "200", "200032", Decimal("0.4")
    elif tipo == "zero":
        cst, cclass, f = "200", "200009", D0
    else:
        cst, cclass, f = "000", "000001", Decimal(1)
    if errado:
        cst, cclass, f = "000", "000001", Decimal(1)
    p = (preco * (Decimal("0.6") if compra else 1) * fator_preco).quantize(Decimal("0.01"))
    return {"cod": ("D" if compra else "") + cod, "desc": desc, "ncm": ncm, "preco": p, "qtd": Decimal(qtd), "ean": ean,
            "cst": cst, "cclass": cclass, "fator": f, "p_cbs": Decimal("0.90")}


def gerar_zip_farmacia_rede(indice: int, hoje: date | None = None, vendas: int = 45, compras: int = 10) -> bytes:
    """Notas dos últimos ~5 meses de uma das farmácias de FARMACIAS (índice 0 a 4)."""
    hoje = hoje or date.today()
    cnpj, nome, fv, fc, erra_amox = FARMACIAS[indice]
    rnd = random.Random(100 + indice)
    clientes = [(_cpf(random.Random(f"{indice}-{i}")), NOMES[(i + indice * 3) % len(NOMES)]) for i in range(16)]
    buf = io.BytesIO()
    num = 20000 + indice * 1000
    por_cod = {p[0]: p for p in PRODUTOS_FARMACIA}

    def venda(z, dia: date, cliente, prods):
        nonlocal num
        num += 1
        itens = [_item(por_cod[c], q, fv, errado=(erra_amox and c == "MED004")) for c, q in prods]
        z.writestr(f"nfce_{num}.xml", _montar(num, cnpj, nome, itens, modelo="65", dest=cliente, data=dia.isoformat()))

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        # uso contínuo: compram a cada ~30 dias; a próxima compra vence por agora (recompra)
        for i, cli in enumerate(clientes[:6]):
            med = "MED002" if i % 2 == 0 else "MED003"
            for k in range(4, 0, -1):
                venda(z, hoje - timedelta(days=30 * k - 2 + rnd.randint(-2, 2)), cli, [(med, 1)])
        # clientes que sumiram: compravam todo mês e pararam há 3 meses
        for cli in clientes[6:9]:
            for k in (5, 4, 3):
                venda(z, hoje - timedelta(days=30 * k + rnd.randint(0, 5)), cli, [("MED002", 1), ("HIG001", 2)])
        # vendas avulsas (abacavir = alíquota zero; amoxicilina, dipirona, perfumaria)
        for n in range(vendas):
            cli = clientes[9 + n % 7]
            escolha = rnd.sample(["MED001", "MED004", "MED005", "PER001", "DER001", "SUP001", "MED001"], k=rnd.randint(1, 3))
            venda(z, hoje - timedelta(days=rnd.randint(1, 150)), cli, [(c, rnd.randint(1, 2)) for c in dict.fromkeys(escolha)])
        # compras dos distribuidores (MEDFARMA cobra mais caro da primeira farmácia)
        for n in range(compras):
            dcnpj, dnome = DISTRIBUIDORES[n % 2]
            fator = fc if (indice != 0 or dcnpj == DISTRIBUIDORES[1][0]) else Decimal("0.98")
            prods = [p for p in PRODUTOS_FARMACIA if p[5] in ("med", "zero")]
            itens = [_item(p, rnd.randint(10, 40), fator, compra=True) for p in rnd.sample(prods, k=3)]
            num += 1
            z.writestr(f"compra_{num}.xml", _montar(num, dcnpj, dnome, itens, dest=(cnpj, nome),
                                                    data=(hoje - timedelta(days=rnd.randint(5, 140))).isoformat()))
    return buf.getvalue()
