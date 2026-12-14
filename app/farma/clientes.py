"""Clientes e recompra de medicamentos de uso contínuo.

Pelas NFC-e com CPF, o sistema sabe quem comprou qual remédio, quando e quantas unidades.
Com o tamanho da embalagem (30 comprimidos, 60 cápsulas...) e a dose diária (padrão: 1 por dia),
calcula quando o remédio vai acabar e monta a lista de quem lembrar hoje, com a mensagem pronta no WhatsApp.
Só entra na lista de envio quem autorizou receber mensagens (LGPD).
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import cmed as cm
from .operacao import chave
from .util import PlanilhaInvalida, digitos, ler_linhas, mapear_cabecalho, norm, wa_link

# princípios ativos e termos comuns de uso contínuo (hipertensão, diabetes, colesterol, tireoide, estômago,
# saúde mental, anticoncepcional...). A classe terapêutica da CMED complementa a lista.
USO_CONTINUO = [
    "LOSARTANA", "VALSARTANA", "OLMESARTANA", "CANDESARTANA", "IRBESARTANA", "TELMISARTANA", "ENALAPRIL", "CAPTOPRIL",
    "RAMIPRIL", "ANLODIPINO", "NIFEDIPINO", "HIDROCLOROTIAZIDA", "CLORTALIDONA", "INDAPAMIDA", "FUROSEMIDA",
    "ESPIRONOLACTONA", "ATENOLOL", "PROPRANOLOL", "CARVEDILOL", "METOPROLOL", "BISOPROLOL", "NEBIVOLOL", "METILDOPA",
    "METFORMINA", "GLIBENCLAMIDA", "GLICLAZIDA", "GLIMEPIRIDA", "SITAGLIPTINA", "VILDAGLIPTINA", "LINAGLIPTINA",
    "DAPAGLIFLOZINA", "EMPAGLIFLOZINA", "INSULINA", "SINVASTATINA", "ATORVASTATINA", "ROSUVASTATINA", "PRAVASTATINA",
    "EZETIMIBA", "CIPROFIBRATO", "FENOFIBRATO", "LEVOTIROXINA", "OMEPRAZOL", "PANTOPRAZOL", "ESOMEPRAZOL",
    "LANSOPRAZOL", "SERTRALINA", "FLUOXETINA", "ESCITALOPRAM", "CITALOPRAM", "PAROXETINA", "VENLAFAXINA",
    "DESVENLAFAXINA", "DULOXETINA", "BUPROPIONA", "MIRTAZAPINA", "TRAZODONA", "AMITRIPTILINA", "NORTRIPTILINA",
    "QUETIAPINA", "RISPERIDONA", "OLANZAPINA", "ARIPIPRAZOL", "LITIO", "CARBAMAZEPINA", "VALPROATO", "DIVALPROATO",
    "LAMOTRIGINA", "TOPIRAMATO", "LEVETIRACETAM", "FENITOINA", "FENOBARBITAL", "PREGABALINA", "GABAPENTINA",
    "DONEPEZILA", "MEMANTINA", "RIVASTIGMINA", "LEVODOPA", "PRAMIPEXOL", "ALOPURINOL", "VARFARINA", "RIVAROXABANA",
    "APIXABANA", "DABIGATRANA", "CLOPIDOGREL", "ACIDO ACETILSALICILICO 100", "AAS 100", "DIGOXINA", "AMIODARONA",
    "TANSULOSINA", "FINASTERIDA", "DUTASTERIDA", "ALENDRONATO", "RISEDRONATO", "ETINILESTRADIOL", "LEVONORGESTREL",
    "DROSPIRENONA", "GESTODENO", "DESOGESTREL", "CIPROTERONA", "DIENOGESTE", "PREDNISONA", "HIDROXICLOROQUINA",
    "METOTREXATO", "MONTELUCASTE", "BUDESONIDA", "FORMOTEROL", "SALMETEROL", "TIOTROPIO",
]
CLASSES_CONTINUO = ("ANTI-HIPERTENSIVO", "ANTIHIPERTENSIVO", "ANTIDIABETICO", "HIPOLIPEMIANTE", "ANTIDEPRESSIVO",
                    "ANTIEPILEPTICO", "ANTIPSICOTICO", "ANTICONCEPCIONA", "HORMONIO TIREOID", "DIURETICO",
                    "BETABLOQUEADOR", "ANTIULCEROSO", "INIBIDOR DA BOMBA")
RX_UNIDADES = re.compile(r"(?:C/|COM |X|CX |CX\.|^|\s)(\d{1,3})\s*(?:COMP(?:RIMIDOS?)?|CPR|CP|CAPS(?:ULAS?)?|CAP|DRG|DRAGEAS?|"
                         r"COMPRIMIDOS? REVESTIDOS?|CR|COMP REV|CAPS DURA|SACHES?|UN(?:IDADES?)?)\b")


def unidades_embalagem(descricao: str) -> int | None:
    d = norm(descricao)
    m = RX_UNIDADES.search(d)
    if not m:
        return None
    n = int(m.group(1))
    return n if 4 <= n <= 200 else None


def eh_uso_continuo(descricao: str, reg: dict | None = None) -> bool:
    d = norm(descricao)
    if any(p in d for p in USO_CONTINUO):
        return True
    if reg:
        alvo = norm((reg.get("substancia") or "") + " " + (reg.get("classe") or ""))
        return any(p in alvo for p in USO_CONTINUO) or any(c in alvo for c in CLASSES_CONTINUO)
    return False


def recompras(con, escritorio_id: int, hoje: date | None = None, antecedencia: int = 3) -> list[dict]:
    """Uma linha por cliente+remédio de uso contínuo, com a data prevista para acabar."""
    hoje = hoje or date.today()
    linhas = con.execute("""SELECT n.dest_doc cpf, n.dest_nome, n.empresa_id, e.razao_social loja, substr(n.emissao,1,10) d,
                            i.ean, i.codigo, i.descricao, COALESCE(i.qtd,1) qtd
                            FROM itens i JOIN notas n ON n.id=i.nota_id JOIN empresas e ON e.id=n.empresa_id
                            WHERE n.escritorio_id=? AND n.tipo='saida' AND length(n.dest_doc)=11
                            ORDER BY n.emissao""", (escritorio_id,)).fetchall()
    tabela = cm.por_ean(con, [r["ean"] for r in linhas])
    ultimo = {}
    for r in linhas:
        reg = tabela.get(digitos(r["ean"]))
        desc = r["descricao"] or ""
        if not eh_uso_continuo(desc, reg):
            continue
        und = unidades_embalagem(desc) or unidades_embalagem((reg or {}).get("apresentacao") or "")
        if not und:
            continue
        k = (r["cpf"], chave(r["ean"], r["codigo"]))
        ultimo[k] = {"cpf": r["cpf"], "nome_nota": r["dest_nome"], "loja": r["loja"], "empresa_id": r["empresa_id"],
                     "chave": k[1], "ean": digitos(r["ean"]), "descricao": desc, "data": r["d"],
                     "dias": int(und * r["qtd"]), "compras": ultimo.get(k, {}).get("compras", 0) + 1}
    clientes = {c["cpf"]: c for c in con.execute("SELECT * FROM clientes WHERE escritorio_id=?", (escritorio_id,))}
    enviados = {(r["cpf"], r["ean"], r["data_prevista"]): r["status"] for r in con.execute(
        "SELECT cpf, ean, data_prevista, status FROM lembretes WHERE escritorio_id=?", (escritorio_id,))}
    out = []
    for (cpf, k), u in ultimo.items():
        try:
            fim = date.fromisoformat(u["data"]) + timedelta(days=u["dias"])
        except ValueError:
            continue
        falta = (fim - hoje).days
        c = clientes.get(cpf)
        if falta < -30:
            status = "sumido"            # deveria ter voltado há mais de 30 dias
        elif falta < 0:
            status = "atrasado"
        elif falta <= antecedencia:
            status = "lembrar_hoje"
        elif falta <= 10:
            status = "em_breve"
        else:
            status = "em_dia"
        nome = (c["nome"] if c and c["nome"] else u["nome_nota"] or "").strip()
        out.append({**u, "fim": fim.isoformat(), "falta": falta, "status": status, "nome": nome,
                    "telefone": c["telefone"] if c else None, "aceita": bool(c and c["aceita_whatsapp"]),
                    "enviado": enviados.get((cpf, u["chave"], fim.isoformat()))})
    ordem = {"lembrar_hoje": 0, "atrasado": 1, "em_breve": 2, "sumido": 3, "em_dia": 4}
    out.sort(key=lambda x: (ordem[x["status"]], x["falta"]))
    return out


def mensagem(r: dict, farmacia: str) -> str:
    primeiro = (r["nome"] or "").split(" ")[0].title() or "tudo bem"
    produto = re.sub(r"\s+", " ", r["descricao"]).title()
    if r["status"] in ("atrasado", "sumido"):
        corpo = f"Olá, {primeiro}! Aqui é da {farmacia}. Pelo nosso controle, o seu {produto} já deve ter acabado. Quer que a gente separe para você?"
    else:
        dia = date.fromisoformat(r["fim"]).strftime("%d/%m")
        corpo = f"Olá, {primeiro}! Aqui é da {farmacia}. O seu {produto} deve acabar por volta de {dia}. Quer que a gente separe para você?"
    return corpo + " Responda SIM. Para não receber mais lembretes, responda SAIR."


def link(r: dict, farmacia: str) -> str | None:
    if not r.get("telefone") or not r.get("aceita"):
        return None
    return wa_link(r["telefone"], mensagem(r, farmacia))


COLUNAS_CLIENTES = {
    "cpf": ("CPF", "CPF/CNPJ", "DOCUMENTO", "CPF DO CLIENTE"),
    "nome": ("NOME", "CLIENTE", "NOME DO CLIENTE"),
    "telefone": ("TELEFONE", "CELULAR", "WHATSAPP", "FONE", "TEL", "CELULAR/WHATSAPP"),
    "aceita": ("ACEITA WHATSAPP", "ACEITA", "CONSENTIMENTO", "AUTORIZA", "AUTORIZA WHATSAPP", "OPT IN", "LGPD"),
}


def ler_planilha_clientes(nome: str, dados: bytes) -> list[dict]:
    linhas = ler_linhas(nome, dados)
    cab, mapa = mapear_cabecalho(linhas, COLUNAS_CLIENTES, "cpf")
    if cab is None:
        raise PlanilhaInvalida("Não encontrei a coluna de CPF. Use um cabeçalho como 'CPF; Nome; Celular; Aceita WhatsApp'.")
    out = []
    for row in linhas[cab + 1:]:
        def v(c):
            j = mapa.get(c)
            return row[j] if j is not None and j < len(row) else ""
        cpf = digitos(v("cpf")).zfill(11) if digitos(v("cpf")) else ""
        if len(cpf) != 11:
            continue
        ac = norm(v("aceita"))
        out.append({"cpf": cpf, "nome": str(v("nome") or "").strip()[:80], "telefone": digitos(v("telefone"))[:13],
                    "aceita": 1 if ac in ("S", "SIM", "1", "X", "TRUE", "VERDADEIRO", "YES", "Y", "AUTORIZA") else 0,
                    "tem_coluna_aceite": "aceita" in mapa})
    if not out:
        raise PlanilhaInvalida("Nenhum CPF válido encontrado.")
    return out
