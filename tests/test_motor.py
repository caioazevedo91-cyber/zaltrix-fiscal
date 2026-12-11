from decimal import Decimal

import pytest

from app.fiscal.auditor import Contexto, auditar, status_da_nota
from app.fiscal.classificador import classificar
from app.fiscal.exemplos import gerar_nota
from app.fiscal.parser import XMLInvalido, ler_nota
from app.fiscal.referencia import referencia_dos_csv
from app.fiscal.simulador import Premissas, simular

REF = referencia_dos_csv()


def regras(xml, ctx=None):
    return {a.regra for a in auditar(ler_nota(xml), REF, ctx)}


def test_nota_correta_sem_erros():
    nota = ler_nota(gerar_nota(1, seed=3))
    achados = [a for a in auditar(nota, REF) if a.severidade != "info"]
    assert achados == []
    assert nota.chave and len(nota.chave) == 44
    assert nota.itens[0].p_cbs == Decimal("0.9000")


@pytest.mark.parametrize("erro,regra", [
    ("sem_grupo", "R01"),
    ("aliquota", "R05"),
    ("valor", "R08"),
    ("cst_class", "R04"),
    ("total", "R11"),
    ("ncm", "R12"),
    ("classificacao", "R14"),
])
def test_erros_detectados(erro, regra):
    assert regra in regras(gerar_nota(5, erro=erro, seed=11))


def test_simples_sem_grupo_e_info():
    nota = ler_nota(gerar_nota(2, erro="sem_grupo", crt="1"))
    achados = auditar(nota, REF)
    assert status_da_nota(achados) in {"ok"}
    assert any(a.regra == "R01" and a.severidade == "info" for a in achados)


def test_produto_aprovado_diferente():
    nota = ler_nota(gerar_nota(1, seed=3))
    cod = nota.itens[0].codigo
    ctx = Contexto(produtos_aprovados={cod: ("200", "200034")})
    assert "R13" in {a.regra for a in auditar(nota, REF, ctx)}


def test_xml_invalido():
    with pytest.raises(XMLInvalido):
        ler_nota(b"<html><body>oi</body></html>")
    with pytest.raises(XMLInvalido):
        ler_nota(b"isto nao e xml")


def test_xxe_bloqueado():
    xml = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>'
    with pytest.raises(XMLInvalido):
        ler_nota(xml)


def test_classificador():
    s = classificar("VIN001", "VINHO TINTO", "22042100", REF, usar_ia=False)
    assert s.cclasstrib == "000001" and s.imposto_seletivo and s.fonte == "tabela"
    s = classificar("CAF", "CAFE", "09012100", REF, usar_ia=False)
    assert s.cst == "200" and s.reducao_pct == 100
    s = classificar("X", "COISA", "84713012", REF, usar_ia=False)
    assert s.fonte == "padrao" and s.confianca == 0.5


def test_simulador():
    linhas = simular(Premissas(faturamento_mensal=100000, compras_creditaveis_mensal=60000))
    assert [l.ano for l in linhas] == list(range(2026, 2034))
    assert linhas[0].diferenca == 0
