"""Mensagens prontas para tarefas que hoje são feitas à mão.

- Pedir ao cliente os XML do mês (WhatsApp ou e-mail).
- Pedir ao fornecedor a correção das notas com erro.
Os links abrem o WhatsApp ou o e-mail já com o texto; a pessoa só confere e envia.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

from .filtros import cnpj as fmt_cnpj, data as fmt_data

DIAS_SEM_ENVIO_ALERTA = 35


def link_whatsapp(texto: str) -> str:
    return "https://wa.me/?text=" + quote(texto)


def link_email(assunto: str, texto: str) -> str:
    return f"mailto:?subject={quote(assunto)}&body={quote(texto)}"


def dias_sem_envio(ultima_emissao: str | None) -> int | None:
    if not ultima_emissao:
        return None
    try:
        return (date.today() - date.fromisoformat(ultima_emissao[:10])).days
    except ValueError:
        return None


def mensagem_pedir_xml(empresa, resumo=None) -> dict:
    hoje = date.today()
    mes_ant = (hoje.replace(day=1).toordinal() - 1)
    ref = date.fromordinal(mes_ant)
    texto = (f"Olá! Para conferirmos o IBS e a CBS das notas da {empresa['razao_social']}, "
             f"por favor envie os arquivos XML de todas as notas de {ref.month:02d}/{ref.year} "
             "(vendas e compras). No sistema da loja, procure a opção \"Exportar XML\" do período. "
             "Pode mandar em um arquivo .zip. Obrigado!")
    return {"texto": texto, "whatsapp": link_whatsapp(texto),
            "email": link_email(f"XML das notas de {ref.month:02d}/{ref.year} - {empresa['razao_social']}", texto)}


def mensagem_fornecedor(fornecedor: dict, notas: list, cliente_nome: str) -> dict:
    linhas = [f"Olá, {fornecedor['emit_nome']}!",
              f"Somos da {cliente_nome}. Na conferência do IBS/CBS, encontramos problema em "
              f"{len(notas)} nota(s) emitida(s) por vocês (CNPJ {fmt_cnpj(fornecedor['emit_cnpj'])}):"]
    for n in notas[:15]:
        linhas.append(f"- NF {n['numero']} de {fmt_data(n['emissao'])}: {n['problema']}")
    linhas.append("Pedimos a carta de correção ou a nota complementar, para não perdermos o crédito. Obrigado!")
    texto = "\n".join(linhas)
    return {"texto": texto, "whatsapp": link_whatsapp(texto),
            "email": link_email(f"Correção de notas fiscais - {cliente_nome}", texto)}


def notas_com_erro_por_fornecedor(db, empresa_id: int) -> dict:
    rows = db.execute("""SELECT n.emit_cnpj, n.numero, n.emissao,
                         (SELECT a.mensagem FROM achados a WHERE a.nota_id=n.id AND a.severidade='critico' LIMIT 1) problema
                         FROM notas n WHERE n.empresa_id=? AND n.tipo='entrada' AND n.status='critico'
                         ORDER BY n.emissao DESC""", (empresa_id,)).fetchall()
    out: dict = {}
    for r in rows:
        out.setdefault(r["emit_cnpj"], []).append(dict(r))
    return out
