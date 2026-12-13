"""Cria uma conta de demonstração com 3 empresas e notas fictícias.

Uso:  python scripts/demo.py
Login: demo@zaltrix.com.br / Demo12345
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from werkzeug.security import generate_password_hash  # noqa: E402

from app import create_app  # noqa: E402
from app.db import conectar, referencia  # noqa: E402
from app.fiscal.exemplos import gerar_zip, gerar_zip_farmacia  # noqa: E402
from app.servicos import processar_envio  # noqa: E402

EMAIL = "demo@zaltrix.com.br"
SENHA = "Demo12345"

EMPRESAS = [
    ("12345678000190", "DOCES E FESTAS PASSOS LTDA", "presumido", 60, 0.45, 7),
    ("23456789000101", "ADEGA SUL DE MINAS LTDA", "real", 35, 0.25, 21),
    ("34567890000112", "EMPORIO CENTRAL ME", "simples", 25, 0.3, 33),
]


def main():
    app = create_app()
    con = conectar(app.config["DATABASE"])
    if con.execute("SELECT 1 FROM usuarios WHERE email=?", (EMAIL,)).fetchone():
        print("A conta de demonstração já existe:", EMAIL, SENHA)
        return
    eid = con.execute("INSERT INTO escritorios (nome, cnpj, plano, limite_cnpjs, api_token) VALUES (?,?,?,?,?)",
                      ("Contabilidade Demonstração", "11222333000144", "pro", 80, "zf_demo_token_troque")).lastrowid
    con.execute("INSERT INTO usuarios (escritorio_id, nome, email, senha_hash, papel, superadmin) VALUES (?,?,?,?,?,1)",
                (eid, "Usuário Demo", EMAIL, generate_password_hash(SENHA), "dono"))
    ref = referencia(con)
    for cnpj, nome, regime, qtd, taxa, seed in EMPRESAS:
        con.execute("INSERT INTO empresas (escritorio_id, cnpj, razao_social, regime, uf) VALUES (?,?,?,?,?)",
                    (eid, cnpj, nome, regime, "MG"))
        z = gerar_zip(qtd, cnpj, nome, taxa_erro=taxa, seed=seed)
        r = processar_envio(con, ref, eid, None, f"notas_{cnpj}.zip", z, usar_ia=False)
        print(f"{nome}: {r.total_notas} notas, {r.notas_criticas} críticas")
    # Farmácia do Simples Nacional: vendas com erros de medicamento e compras de dois distribuidores
    fcnpj, fnome = "45678901000123", "FARMACIA SAUDE PASSOS LTDA"
    fid = con.execute("INSERT INTO empresas (escritorio_id, cnpj, razao_social, regime, uf, segmento) VALUES (?,?,?,?,?,?)",
                      (eid, fcnpj, fnome, "simples", "MG", "farmacia")).lastrowid
    z = gerar_zip_farmacia(80, fcnpj, fnome, taxa_erro=0.35, seed=12, compras=20, crt="1")
    r = processar_envio(con, ref, eid, None, "farmacia_2026.zip", z, empresa_id=fid, usar_ia=False)
    print(f"{fnome}: {r.total_notas} notas, {r.notas_criticas} críticas")
    # 3.0: nicho, simulação e diagnóstico de cada empresa
    import json
    dados = {
        "12345678000190": ("varejo", 180000, 60, 3.65, 7, 0, {"margem": 1, "cartao": 1, "vol": 1}),
        "23456789000101": ("bebidas", 320000, 70, 3.65, 12, 0, {"b2b": 1, "sel": 1, "contr": 1}),
        "34567890000112": ("mercado", 95000, 70, 2.5, 5, 35, {"margem": 1, "cartao": 1}),
        fcnpj: ("farmacia", 140000, 65, 2, 6, 60, {"cartao": 1, "vol": 1}),
    }
    for cnpj, (nicho, fat, cp, pc, ii, red, diag) in dados.items():
        con.execute("""UPDATE empresas SET nicho=?, faturamento=?, compras_pct=?, pis_cofins_pct=?, icms_iss_pct=?,
                       reducao_pct=?, diagnostico=? WHERE escritorio_id=? AND cnpj=?""",
                    (nicho, fat, cp, pc, ii, red, json.dumps(diag), eid, cnpj))
    from datetime import date, timedelta
    for i, (cnpj, titulo, dias) in enumerate([
            ("23456789000101", "Mapear vinhos e destilados com Imposto Seletivo", -2),
            ("12345678000190", "Revisar NCM e classificação do cadastro", 0),
            ("34567890000112", "Mapear itens da cesta básica nacional", 3),
            (fcnpj, "Separar perfumaria e medicamentos no cadastro", 6)]):
        emp = con.execute("SELECT id FROM empresas WHERE escritorio_id=? AND cnpj=?", (eid, cnpj)).fetchone()
        con.execute("INSERT INTO tarefas (escritorio_id, empresa_id, titulo, vencimento) VALUES (?,?,?,?)",
                    (eid, emp[0], titulo, (date.today() + timedelta(days=dias)).isoformat()))
    con.execute("INSERT INTO alertas (escritorio_id, tipo, titulo, mensagem, link) VALUES (?,?,?,?,?)",
                (eid, "regra", "Novidades da versão 3.0",
                 "Reforma por nicho, tarefas, radar de fornecedores, oportunidades de consultoria, ferramentas e o copiloto que cria tarefas.",
                 "/oportunidades"))
    con.execute("INSERT INTO alertas (escritorio_id, tipo, titulo, mensagem, link) VALUES (?,?,?,?,?)",
                (eid, "regra", "Bem-vindo à versão 2.0",
                 "Novas soluções: radar da lista de alíquota zero, recuperação do monofásico, créditos nas compras e o assistente.",
                 "/assistente"))
    con.commit()
    print("\nPronto. Entre com", EMAIL, "/", SENHA)


if __name__ == "__main__":
    main()
