"""Planos de assinatura. Ajuste preços e limites aqui."""

PLANOS = {
    "teste": {"nome": "Teste grátis", "preco": 0, "limite": 3, "publico": False},
    "empresa": {"nome": "Empresa", "preco": 149, "limite": 1, "publico": True,
                "descricao": "Para uma loja ou farmácia cuidar das próprias notas"},
    "start": {"nome": "Contador Start", "preco": 297, "limite": 15, "publico": True, "sob_consulta": True,
              "descricao": "Para escritórios pequenos"},
    "pro": {"nome": "Contador Pro", "preco": 697, "limite": 50, "publico": True, "sob_consulta": True,
            "descricao": "Para escritórios médios"},
    "plus": {"nome": "Contador Plus", "preco": 1497, "limite": 150, "publico": True, "sob_consulta": True,
             "descricao": "Para escritórios grandes"},
    "sob_medida": {"nome": "Sob medida", "preco": None, "limite": 1000, "publico": False},
}
PRECO_CNPJ_EXTRA = 12
