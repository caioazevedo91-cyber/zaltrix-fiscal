"""Acesso ao banco de dados (SQLite).

SQLite atende bem os primeiros centenas de escritórios. Para crescer além
disso, o plano é migrar para PostgreSQL (ver docs/ESCALAR.md): as consultas
foram escritas em SQL padrão para facilitar a troca.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from flask import current_app, g

from .fiscal.referencia import ler_csv, montar_referencia, Referencia

SCHEMA = Path(__file__).resolve().parent / "schema.sql"


def conectar(caminho: str) -> sqlite3.Connection:
    con = sqlite3.connect(caminho, timeout=30, detect_types=sqlite3.PARSE_DECLTYPES)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = conectar(current_app.config["DATABASE"])
    return g.db


def fechar_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# Colunas novas de cada versão: bancos antigos ganham as colunas na inicialização.
MIGRACOES = [
    ("itens", "qtd", "REAL"), ("itens", "v_unit", "REAL"), ("itens", "unidade", "TEXT"),
    ("itens", "reg_anvisa", "TEXT"), ("itens", "v_pmc", "REAL"),
    ("empresas", "aliquota_icms_med", "REAL"),
    ("escritorios", "comparativo_anonimo", "INTEGER NOT NULL DEFAULT 1"),
    ("escritorios", "crm_url", "TEXT"), ("escritorios", "crm_chave", "TEXT"),
    ("empresas", "margem_perfumaria", "REAL"),
    ("escritorios", "webhook_url", "TEXT"),
    ("empresas", "segmento", "TEXT NOT NULL DEFAULT 'geral'"),
    ("itens", "ean", "TEXT"),
    ("produtos", "ean", "TEXT"),
    ("produtos", "lista_zero", "INTEGER NOT NULL DEFAULT 0"),
    ("produtos", "monofasico", "INTEGER NOT NULL DEFAULT 0"),
    ("escritorios", "nome_exibicao", "TEXT"),
    ("escritorios", "cor", "TEXT"),
    ("escritorios", "logo", "BLOB"),
    ("escritorios", "logo_tipo", "TEXT"),
    ("usuarios", "empresa_id", "INTEGER REFERENCES empresas(id) ON DELETE CASCADE"),
    # 3.0: reforma por nicho
    ("escritorios", "config", "TEXT"),
    ("empresas", "nicho", "TEXT"),
    ("empresas", "telefone", "TEXT"),
    ("empresas", "faturamento", "REAL"),
    ("empresas", "compras_pct", "REAL"),
    ("empresas", "pis_cofins_pct", "REAL"),
    ("empresas", "icms_iss_pct", "REAL"),
    ("empresas", "reducao_pct", "REAL"),
    ("empresas", "diagnostico", "TEXT"),
    ("empresas", "checklist", "TEXT"),
]


def _migrar(con: sqlite3.Connection):
    for tabela, coluna, tipo in MIGRACOES:
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({tabela})")}
        if coluna not in cols:
            con.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")


def inicializar(caminho: str):
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    con = conectar(caminho)
    # Tabelas antigas primeiro, depois as colunas novas, depois o restante do esquema.
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    _migrar(con)
    if con.execute("SELECT COUNT(*) FROM ref_cst").fetchone()[0] == 0:
        carregar_referencias_padrao(con)
    # 3.0: medicamentos com redução de 60% usam o cClassTrib 200032 (200009 é a alíquota zero na tabela oficial)
    if not con.execute("SELECT 1 FROM ref_cclasstrib WHERE cclasstrib='200032'").fetchone():
        con.execute("INSERT INTO ref_cclasstrib (cclasstrib, cst, descricao, reducao_pct, validado) VALUES "
                    "('200032','200','Fornecimento dos medicamentos registrados na Anvisa ou produzidos por farmácias de manipulação - redução de 60%',60,'N')")
        con.execute("UPDATE ref_cclasstrib SET descricao='Fornecimento dos medicamentos registrados na Anvisa (alíquota zero)', "
                    "reducao_pct=100 WHERE cclasstrib='200009'")
        con.execute("UPDATE ref_ncm SET cclasstrib='200032' WHERE cclasstrib='200009' AND ncm_prefixo IN ('3003','3004')")
    # 4.3: higiene do Anexo VIII (redução de 60%) e saúde menstrual (alíquota zero)
    con.executemany("INSERT OR IGNORE INTO ref_cclasstrib (cclasstrib, cst, descricao, reducao_pct, validado) VALUES (?,?,?,?,'N')", [
        ("200035", "200", "Produtos de higiene pessoal e limpeza do Anexo VIII da LC 214/2025 - redução de 60%", 60),
        ("200013", "200", "Produtos de cuidados básicos à saúde menstrual (art. 147 da LC 214/2025) - alíquota zero", 100)])
    con.executemany("INSERT OR IGNORE INTO ref_ncm (ncm_prefixo, grupo, cst, cclasstrib, reducao_pct, imposto_seletivo, fundamento, validado)"
                    " VALUES (?,?,'200','200035',60,'N',?,'N')", [
        ("34011190", "Sabonetes de toucador", "Anexo VIII (art. 136): redução de 60%"),
        ("34011900", "Sabões em barra", "Anexo VIII (art. 136): redução de 60%"),
        ("33061000", "Cremes dentais", "Anexo VIII (art. 136): redução de 60%"),
        ("96032100", "Escovas de dentes", "Anexo VIII (art. 136): redução de 60%"),
        ("48181000", "Papel higiênico", "Anexo VIII (art. 136): redução de 60%"),
        ("38089419", "Água sanitária", "Anexo VIII (art. 136): redução de 60%"),
        ("96190000", "Fraldas e absorventes", "Fraldas: Anexo VIII (60%). Absorventes, tampões e coletores: alíquota zero (art. 147, cClassTrib 200013)")])
    if con.execute("SELECT COUNT(*) FROM ref_monofasico").fetchone()[0] == 0:
        carregar_tabelas_farmacia(con)
    from .conhecimento import carregar_artigos_padrao
    carregar_artigos_padrao(con)
    con.execute("INSERT OR IGNORE INTO parametros (chave, valor) VALUES ('regras_atualizadas_em', date('now'))")
    con.commit()
    con.close()


def carregar_tabelas_farmacia(con: sqlite3.Connection):
    con.executemany("INSERT OR REPLACE INTO ref_monofasico (ncm_prefixo, grupo, validado) VALUES (?,?,?)",
                    [(r["ncm_prefixo"], r["grupo"], r["validado"]) for r in ler_csv("monofasico.csv")])
    if con.execute("SELECT COUNT(*) FROM ref_lista_zero").fetchone()[0] == 0:
        con.executemany(
            "INSERT INTO ref_lista_zero (principio_ativo, ncm, ean, finalidade, versao, validado) VALUES (?,?,?,?,?,?)",
            [(r["principio_ativo"], r["ncm"], r["ean"], r["finalidade"], r["versao"], r["validado"])
             for r in ler_csv("lista_zero.csv")])


def carregar_referencias_padrao(con: sqlite3.Connection):
    con.executemany("INSERT OR REPLACE INTO ref_cst (cst, descricao) VALUES (?, ?)",
                    [(r["cst"], r["descricao"]) for r in ler_csv("cst.csv")])
    con.executemany(
        "INSERT OR REPLACE INTO ref_cclasstrib (cclasstrib, cst, descricao, reducao_pct, validado) VALUES (?,?,?,?,?)",
        [(r["cclasstrib"], r["cst"], r["descricao"], float(r["reducao_pct"] or 0), r["validado"])
         for r in ler_csv("cclasstrib.csv")])
    con.executemany(
        "INSERT OR REPLACE INTO ref_aliquotas (ano, cbs, ibs_uf, ibs_mun, observacao) VALUES (?,?,?,?,?)",
        [(int(r["ano"]), _f(r["cbs"]), _f(r["ibs_uf"]), _f(r["ibs_mun"]), r["observacao"])
         for r in ler_csv("aliquotas.csv")])
    con.executemany(
        "INSERT OR REPLACE INTO ref_ncm (ncm_prefixo, grupo, cst, cclasstrib, reducao_pct, imposto_seletivo, fundamento, validado)"
        " VALUES (?,?,?,?,?,?,?,?)",
        [(r["ncm_prefixo"], r["grupo"], r["cst"], r["cclasstrib"], float(r["reducao_pct"] or 0),
          r["imposto_seletivo"], r["fundamento"], r["validado"]) for r in ler_csv("ncm_regras.csv")])


def _f(v):
    v = (v or "").strip()
    return float(v) if v else None


def _s(v):
    """Converte números do banco em texto sem perder casas (0.9 -> '0.9')."""
    if v is None:
        return None
    return format(v, "f").rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def referencia(con: sqlite3.Connection | None = None) -> Referencia:
    con = con or get_db()
    cst = [dict(r) for r in con.execute("SELECT * FROM ref_cst")]
    cls = [dict(r, reducao_pct=_s(r["reducao_pct"])) for r in con.execute("SELECT * FROM ref_cclasstrib")]
    aliq = [dict(r, cbs=_s(r["cbs"]), ibs_uf=_s(r["ibs_uf"]), ibs_mun=_s(r["ibs_mun"]))
            for r in con.execute("SELECT * FROM ref_aliquotas")]
    ncm = [dict(r, reducao_pct=_s(r["reducao_pct"])) for r in con.execute("SELECT * FROM ref_ncm")]
    zero = [dict(r) for r in con.execute("SELECT * FROM ref_lista_zero")]
    mono = [dict(r) for r in con.execute("SELECT * FROM ref_monofasico")]
    return montar_referencia(cst, cls, aliq, ncm, zero, mono)


def registrar(acao: str, detalhe: str = "", escritorio_id=None, usuario_id=None):
    db = get_db()
    db.execute("INSERT INTO auditoria_log (escritorio_id, usuario_id, acao, detalhe) VALUES (?,?,?,?)",
               (escritorio_id, usuario_id, acao, detalhe[:500]))


def parametro(chave: str, padrao=None, con=None):
    con = con or get_db()
    r = con.execute("SELECT valor FROM parametros WHERE chave=?", (chave,)).fetchone()
    return r["valor"] if r else padrao


def definir_parametro(chave: str, valor: str, con=None):
    con = con or get_db()
    con.execute("INSERT INTO parametros (chave, valor) VALUES (?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
                (chave, valor))
