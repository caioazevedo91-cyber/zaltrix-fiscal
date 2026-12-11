"""Central de alertas, resumo mensal e envio para WhatsApp/CRM por webhook.

O webhook é uma URL configurada pelo escritório (tela Equipe e API). Cada
alerta novo é enviado para ela em JSON; o CRM ou a ferramenta de WhatsApp
do escritório repassa a mensagem ao cliente.
"""
from __future__ import annotations

import json
import threading
import urllib.request
from datetime import date

from .filtros import brl


def criar_alerta(db, escritorio_id: int, tipo: str, titulo: str, mensagem: str,
                 link: str | None = None, empresa_id: int | None = None) -> int:
    aid = db.execute(
        "INSERT INTO alertas (escritorio_id, empresa_id, tipo, titulo, mensagem, link) VALUES (?,?,?,?,?,?)",
        (escritorio_id, empresa_id, tipo, titulo[:200], mensagem[:2000], link)).lastrowid
    esc = db.execute("SELECT webhook_url FROM escritorios WHERE id=?", (escritorio_id,)).fetchone()
    if esc and esc["webhook_url"]:
        enviar_webhook(esc["webhook_url"], {"tipo": tipo, "titulo": titulo, "mensagem": mensagem,
                                            "link": link, "empresa_id": empresa_id, "alerta_id": aid})
    return aid


def enviar_webhook(url: str, dados: dict, em_segundo_plano: bool = True):
    """Envia o alerta sem travar a tela; falhas não derrubam o sistema."""
    def _enviar():
        try:
            req = urllib.request.Request(url, data=json.dumps(dados, ensure_ascii=False).encode(),
                                         headers={"content-type": "application/json"})
            urllib.request.urlopen(req, timeout=10).close()
        except Exception:
            pass
    if not url.startswith("https://"):
        return
    if em_segundo_plano:
        threading.Thread(target=_enviar, daemon=True).start()
    else:
        _enviar()


FILTRO_CLIENTE = "(? IS NULL OR empresa_id=? OR (empresa_id IS NULL AND tipo='regra'))"


def nao_lidos(db, escritorio_id: int, empresa_restrita: int | None = None) -> int:
    return db.execute(f"SELECT COUNT(*) FROM alertas WHERE escritorio_id=? AND lido=0 AND {FILTRO_CLIENTE}",
                      (escritorio_id, empresa_restrita, empresa_restrita)).fetchone()[0]


def resumo_mensal(db, escritorio_id: int, mes: str | None = None) -> dict:
    """Resumo do mês (AAAA-MM) para o escritório: texto pronto para WhatsApp ou e-mail."""
    mes = mes or date.today().strftime("%Y-%m")
    esc = db.execute("SELECT nome FROM escritorios WHERE id=?", (escritorio_id,)).fetchone()
    linhas = db.execute("""
        SELECT e.id, e.razao_social, COUNT(n.id) notas, COALESCE(SUM(n.status='critico'),0) cr,
               COALESCE(SUM(n.status='atencao'),0) at, COALESCE(SUM(n.valor_total),0) valor
        FROM empresas e LEFT JOIN notas n ON n.empresa_id=e.id AND substr(n.emissao,1,7)=?
        WHERE e.escritorio_id=? GROUP BY e.id ORDER BY cr DESC""", (mes, escritorio_id)).fetchall()
    pend = db.execute("SELECT COUNT(*) FROM produtos WHERE escritorio_id=? AND status='pendente'",
                      (escritorio_id,)).fetchone()[0]
    total = sum(l["notas"] for l in linhas)
    cr = sum(l["cr"] for l in linhas)
    partes = [f"*Resumo fiscal de {mes[5:7]}/{mes[:4]} — {esc['nome'] if esc else ''}*",
              f"{total} notas analisadas; {cr} com erro crítico."]
    for l in linhas[:10]:
        if l["notas"]:
            partes.append(f"• {l['razao_social']}: {l['notas']} notas, {l['cr']} críticas ({brl(l['valor'])})")
    if pend:
        partes.append(f"{pend} produtos aguardam aprovação da classificação tributária.")
    novidades = db.execute("""SELECT titulo FROM alertas WHERE escritorio_id=? AND tipo IN ('lista_zero','regra')
                              AND substr(criado_em,1,7)=? ORDER BY id DESC LIMIT 5""", (escritorio_id, mes)).fetchall()
    if novidades:
        partes.append("Mudanças de regra no mês:")
        partes += [f"• {n['titulo']}" for n in novidades]
    return {"mes": mes, "notas": total, "criticas": cr, "produtos_pendentes": pend,
            "empresas": [dict(l) for l in linhas], "texto": "\n".join(partes)}
