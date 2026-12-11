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
    con.execute("INSERT INTO alertas (escritorio_id, tipo, titulo, mensagem, link) VALUES (?,?,?,?,?)",
                (eid, "regra", "Bem-vindo à versão 2.0",
                 "Novas soluções: radar da lista de alíquota zero, recuperação do monofásico, créditos nas compras e o assistente.",
                 "/assistente"))
    con.commit()
    print("\nPronto. Entre com", EMAIL, "/", SENHA)


if __name__ == "__main__":
    main()
