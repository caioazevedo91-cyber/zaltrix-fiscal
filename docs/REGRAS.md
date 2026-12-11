# Regras de auditoria

Cada regra aparece nas telas e relatórios com o código abaixo. Gravidade: **crítico** (risco de rejeição, multa ou perda de crédito), **atenção** (provável erro, revisar) e **informativo**.

| Código | O que confere | Gravidade |
| --- | --- | --- |
| R01 | Item sem o grupo IBSCBS | Crítico no regime regular; informativo no Simples Nacional |
| R02 | CST ausente ou fora da tabela | Crítico |
| R03 | cClassTrib ausente (crítico) ou fora da tabela cadastrada (atenção) | Crítico / Atenção |
| R04 | Os 3 primeiros dígitos do cClassTrib não batem com o CST | Crítico |
| R05 | Alíquota da CBS diferente da vigente no ano da emissão | Crítico |
| R06 | Alíquota do IBS estadual diferente da vigente | Crítico |
| R07 | Alíquota do IBS municipal diferente da vigente | Crítico |
| R08 | Valor da CBS diferente de base × alíquota × (1 − redução), tolerância R$ 0,01 | Crítico |
| R09 | Valor do IBS diferente de base × alíquota × (1 − redução), tolerância R$ 0,02 | Crítico |
| R10 | Base de cálculo ausente (crítico) ou maior que produto + frete + seguro + outras (atenção) | Crítico / Atenção |
| R11 | Grupo de totais IBSCBSTot ausente, ou totais diferentes da soma dos itens | Crítico |
| R12 | NCM sem 8 dígitos | Atenção |
| R13 | Produto aprovado com uma classificação e a nota saiu com outra | Crítico |
| R14 | Classificação da nota diferente da sugerida para o NCM (produto ainda não aprovado) | Atenção |
| R15 | Produto sujeito ao Imposto Seletivo: informativo até 2026; crítico a partir de 2027 se a nota não trouxer o grupo IS | Informativo / Crítico |
| R16 | Medicamento da lista de alíquota zero (por código de barras ou princípio ativo) com IBS/CBS cobrado | Crítico |
| R17 | Medicamento (NCM 3003/3004) fora da lista zero sem a redução de 60%, ou com IBS/CBS zerado indevidamente | Crítico |

## Pontos que o especialista tributário precisa confirmar

1. Códigos de cClassTrib e percentuais de redução da tabela `cclasstrib.csv` contra a tabela oficial do Portal da NF-e.
2. Lista de NCM da Cesta Básica Nacional (Anexo I), medicamentos (Anexo VI) e alimentos com redução de 60% (Anexo VII).
3. Regra R10: composição exata da base de cálculo a partir de 2027 (exclusões de tributos e descontos).
4. Regra R15: layout do grupo do Imposto Seletivo quando a nota técnica for publicada.
5. Lista de medicamentos com alíquota zero (tabela `lista_zero`): hoje tem só exemplos; importar a lista oficial vigente a cada atualização (a cada 120 dias).
6. Lista de NCM monofásicos (tabela `monofasico`): conferir as exceções por NCM da Lei 10.147/2000.
7. Código de cClassTrib de alíquota zero para medicamentos: cadastrar na tabela `cclasstrib` (CST 200, redução 100, descrição contendo "medicamento") para o classificador sugerir automaticamente.
8. Alíquotas de 2027 em diante (`aliquotas.csv`): a CBS fica vazia até a publicação da alíquota de referência, e a regra R05 não é aplicada enquanto estiver vazia.

Para mudar uma regra no código, edite `app/fiscal/auditor.py`. Para mudar tabelas, use a tela Administração (não precisa de programador).
