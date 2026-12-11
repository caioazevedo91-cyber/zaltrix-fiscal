"""Relatório em PDF (com a marca do escritório) e exportações em Excel."""
from __future__ import annotations

import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .fiscal.auditor import REGRAS

AZUL = colors.HexColor("#1f4e79")


def _cnpj(c: str | None) -> str:
    c = c or ""
    if len(c) == 14:
        return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    return c


def _data(v) -> str:
    v = (v or "")[:10]
    return f"{v[8:10]}/{v[5:7]}/{v[:4]}" if len(v) == 10 and v[4] == "-" else v


REGIMES = {"simples": "Simples Nacional", "presumido": "Lucro Presumido", "real": "Lucro Real"}


def _brl(v) -> str:
    v = v or 0
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pdf_empresa(db, escritorio, empresa) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                            topMargin=1.6 * cm, bottomMargin=1.6 * cm,
                            title=f"Diagnóstico IBS/CBS - {empresa['razao_social']}")
    st = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=st["Heading1"], textColor=AZUL, fontSize=17, spaceAfter=4)
    h2 = ParagraphStyle("h2", parent=st["Heading2"], textColor=AZUL, fontSize=12.5, spaceBefore=12)
    p = ParagraphStyle("p", parent=st["BodyText"], fontSize=10, leading=13.5)
    small = ParagraphStyle("s", parent=p, fontSize=8.5, leading=11, textColor=colors.HexColor("#555555"))
    cell = ParagraphStyle("c", parent=p, fontSize=8.5, leading=10.5)

    eid = empresa["id"]
    tot = db.execute("""SELECT COUNT(*) n, SUM(status='ok') ok, SUM(status='atencao') at, SUM(status='critico') cr,
                        MIN(emissao) ini, MAX(emissao) fim, SUM(valor_total) valor
                        FROM notas WHERE empresa_id=?""", (eid,)).fetchone()
    n = tot["n"] or 0
    pct_ok = (tot["ok"] or 0) / n * 100 if n else 0
    por_regra = db.execute("""SELECT a.regra, a.severidade, COUNT(*) q, COUNT(DISTINCT a.nota_id) notas
                              FROM achados a JOIN notas nt ON nt.id=a.nota_id
                              WHERE nt.empresa_id=? AND a.severidade!='info'
                              GROUP BY a.regra, a.severidade ORDER BY notas DESC""", (eid,)).fetchall()
    prod = db.execute("""SELECT COUNT(*) t, SUM(status='aprovado') ap, SUM(imposto_seletivo) iseletivo
                         FROM produtos WHERE empresa_id=?""", (eid,)).fetchone()
    criticas = db.execute("""SELECT numero, serie, emissao, valor_total, qtd_criticos FROM notas
                             WHERE empresa_id=? AND status='critico' ORDER BY qtd_criticos DESC, emissao DESC LIMIT 40""",
                          (eid,)).fetchall()

    topo = []
    if escritorio["logo"]:
        from reportlab.platypus import Image as RLImage
        from reportlab.lib.utils import ImageReader
        ir = ImageReader(io.BytesIO(escritorio["logo"]))
        w, h = ir.getSize()
        alt = 1.4 * cm
        topo.append(RLImage(io.BytesIO(escritorio["logo"]), width=alt * w / h, height=alt, hAlign="LEFT"))
    if escritorio["cor"]:
        h1.textColor = colors.HexColor(escritorio["cor"])
        h2.textColor = colors.HexColor(escritorio["cor"])
    el = topo + [
        Paragraph(f"<b>{escritorio['nome_exibicao'] or escritorio['nome']}</b>", small),
        Paragraph("Diagnóstico de IBS e CBS nas notas fiscais", h1),
        Paragraph(f"{empresa['razao_social']} &middot; CNPJ {_cnpj(empresa['cnpj'])} &middot; {REGIMES.get(empresa['regime'], empresa['regime'])}", p),
        Paragraph(f"Período das notas: {_data(tot['ini'])} a {_data(tot['fim'])} &middot; "
                  f"emitido em {datetime.now():%d/%m/%Y}", small),
        Spacer(1, 10),
    ]
    resumo = [["Notas analisadas", "Sem erro", "Com atenção", "Com erro crítico", "Valor total"],
              [str(n), f"{tot['ok'] or 0} ({pct_ok:.0f}%)", str(tot["at"] or 0), str(tot["cr"] or 0), _brl(tot["valor"])]]
    t = Table(resumo, colWidths=[3.3 * cm] * 4 + [4 * cm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), AZUL), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 9), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"), ("FONTSIZE", (0, 1), (-1, 1), 12),
        ("TOPPADDING", (0, 1), (-1, 1), 8), ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
        ("TEXTCOLOR", (3, 1), (3, 1), colors.HexColor("#b42318")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
    ]))
    el.append(t)

    from .saude import da_empresa
    sd = da_empresa(db, eid)
    if sd["nota"] is not None:
        cor = {"boa": "#0f7b5f", "atencao": "#a15c00", "critica": "#b42318"}.get(sd["classe"], "#555555")
        el += [Spacer(1, 8), Paragraph(f'Saúde fiscal: <font color="{cor}"><b>{sd["nota"]} de 100 ({sd["rotulo"]})</b></font>', p)]

    conclusao = ("Todas as notas analisadas estão com o IBS e a CBS corretos." if n and not tot["cr"] and not tot["at"]
                 else f"{tot['cr'] or 0} nota(s) têm erro que pode gerar rejeição, multa ou perda de crédito. "
                      "As correções estão listadas abaixo, da mais frequente para a menos frequente.")
    el += [Spacer(1, 8), Paragraph(conclusao, p)]

    if por_regra:
        el.append(Paragraph("Erros encontrados", h2))
        linhas = [["Regra", "O que está errado", "Gravidade", "Notas"]]
        for r in por_regra:
            linhas.append([r["regra"], Paragraph(REGRAS.get(r["regra"], ""), cell),
                           "Crítico" if r["severidade"] == "critico" else "Atenção", str(r["notas"])])
        t = Table(linhas, colWidths=[1.4 * cm, 10.6 * cm, 2.2 * cm, 1.6 * cm], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ]))
        el.append(t)

    el.append(Paragraph("Cadastro de produtos", h2))
    el.append(Paragraph(
        f"{prod['t'] or 0} produtos vendidos; {prod['ap'] or 0} com classificação tributária aprovada; "
        f"{(prod['t'] or 0) - (prod['ap'] or 0)} aguardando revisão. "
        f"{prod['iseletivo'] or 0} produto(s) terão Imposto Seletivo a partir de 2027.", p))

    if criticas:
        el.append(Paragraph("Notas com erro crítico (até 40)", h2))
        linhas = [["Número", "Série", "Emissão", "Valor", "Erros críticos"]]
        linhas += [[c["numero"], c["serie"], _data(c["emissao"]), _brl(c["valor_total"]), str(c["qtd_criticos"])]
                   for c in criticas]
        t = Table(linhas, colWidths=[2.8 * cm, 1.6 * cm, 3 * cm, 3.4 * cm, 3 * cm], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ]))
        el.append(t)

    from .db import parametro
    atual = parametro("regras_atualizadas_em", con=db)
    el += [Spacer(1, 14), Paragraph(
        "Relatório gerado automaticamente a partir dos XML enviados. As regras seguem a LC 214/2025 e as notas "
        f"técnicas vigentes (regras do sistema atualizadas em {_data(atual)}) e devem ser conferidas pelo "
        "contador responsável.", small)]
    doc.build(el)
    return buf.getvalue()


def _planilha(titulo, cabecalho, linhas) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = titulo[:30]
    ws.append(cabecalho)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E79")
    for l in linhas:
        ws.append(list(l))
    for i, h in enumerate(cabecalho, start=1):
        largura = max([len(str(h))] + [len(str(l[i - 1] or "")) for l in linhas[:300]])
        ws.column_dimensions[get_column_letter(i)].width = min(max(10, largura + 2), 60)
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def excel_produtos(db, empresa_id) -> bytes:
    rows = db.execute("""SELECT codigo, descricao, ncm, cst_usado, cclasstrib_usado, cst_sugerido, cclasstrib_sugerido,
                         status, cst_aprovado, cclasstrib_aprovado, imposto_seletivo, confianca, fonte, justificativa,
                         ocorrencias FROM produtos WHERE empresa_id=? ORDER BY descricao""", (empresa_id,)).fetchall()
    cab = ["Código", "Descrição", "NCM", "CST na nota", "cClassTrib na nota", "CST sugerido", "cClassTrib sugerido",
           "Status", "CST aprovado", "cClassTrib aprovado", "Imposto Seletivo", "Confiança", "Fonte", "Justificativa",
           "Vezes vendido"]
    linhas = [(r["codigo"], r["descricao"], r["ncm"], r["cst_usado"], r["cclasstrib_usado"], r["cst_sugerido"],
               r["cclasstrib_sugerido"], r["status"], r["cst_aprovado"], r["cclasstrib_aprovado"],
               "Sim" if r["imposto_seletivo"] else "Não", r["confianca"], r["fonte"], r["justificativa"], r["ocorrencias"])
              for r in rows]
    return _planilha("Produtos", cab, linhas)


def excel_achados(db, empresa_id) -> bytes:
    rows = db.execute("""SELECT n.numero, n.serie, n.emissao, n.chave, a.n_item, i.codigo, i.descricao, a.regra,
                         a.severidade, a.mensagem, a.sugestao FROM achados a JOIN notas n ON n.id=a.nota_id
                         LEFT JOIN itens i ON i.nota_id=n.id AND i.n_item=a.n_item
                         WHERE n.empresa_id=? ORDER BY n.emissao DESC, n.numero, a.n_item""", (empresa_id,)).fetchall()
    cab = ["Número", "Série", "Emissão", "Chave", "Item", "Código", "Produto", "Regra", "Gravidade", "Problema", "Como corrigir"]
    return _planilha("Erros", cab, [tuple(r) for r in rows])


def csv_correcao(db, empresa_id, somente_aprovados=True) -> bytes:
    """Arquivo de correção do cadastro para importar no ERP (separador ;, UTF-8 com BOM para o Excel).

    Colunas: código do produto, descrição, NCM, CST e cClassTrib a usar, situação.
    Usa a classificação aprovada; sem aprovação, a sugerida (marcada como "sugerida").
    """
    import csv
    filtro = "AND status='aprovado'" if somente_aprovados else ""
    rows = db.execute(f"""SELECT codigo, ean, descricao, ncm, status, cst_aprovado, cclasstrib_aprovado, cst_sugerido,
                          cclasstrib_sugerido, cst_usado, cclasstrib_usado FROM produtos
                          WHERE empresa_id=? {filtro} ORDER BY codigo""", (empresa_id,)).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["codigo", "ean", "descricao", "ncm", "cst_ibs_cbs", "cclasstrib", "situacao", "mudou"])
    for r in rows:
        cst = r["cst_aprovado"] or r["cst_sugerido"]
        cls = r["cclasstrib_aprovado"] or r["cclasstrib_sugerido"]
        mudou = "sim" if (cst, cls) != (r["cst_usado"], r["cclasstrib_usado"]) else "nao"
        w.writerow([r["codigo"], r["ean"] or "", r["descricao"], r["ncm"], cst, cls,
                    "aprovada" if r["status"] == "aprovado" else "sugerida", mudou])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
