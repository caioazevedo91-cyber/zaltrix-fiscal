# Assistente de IA

## Como funciona

O assistente aparece no canto de todas as telas e na página **Assistente**. Ele trabalha em dois modos:

| Modo | Quando | O que faz |
| --- | --- | --- |
| IA | Com a variável `ANTHROPIC_API_KEY` configurada | Conversa livre: entende a pergunta, consulta o sistema com 16 ferramentas e responde em linguagem simples, com links e fontes |
| Básico | Sem chave, ou se a IA cair | Responde às perguntas mais comuns (situação das empresas, uma nota, uma regra, monofásico, compras, alertas, artigos da base) |

### O que ele consulta (ferramentas)

Painel do escritório, busca de empresa, resumo da empresa, lista de notas, detalhe de uma nota, explicação das regras R01–R17, produtos, sugestão de classificação, base de conhecimento, estimativa do monofásico, créditos nas compras, alertas, resumo do mês, simulador, últimos envios e abertura de chamado.

### Limites de segurança

- Só enxerga os dados do escritório de quem está conectado (testado em `tests/test_v2.py`).
- Não roda comandos livres no banco e **não altera nada**: aprovar produtos, excluir e enviar notas continuam com o cliente. O assistente manda o link da tela certa.
- A única ação dele é abrir chamado para o suporte humano.
- Limite de 120 perguntas por escritório por hora, para controlar o custo.
- Descrições de produto e outros dados das notas são tratados como dados, nunca como instrução.

## Como chegar a 90% de resolução sem humano

A meta é realista para dúvidas de uso do sistema e de leitura dos erros. Para dúvidas de interpretação da lei, depende de a base de conhecimento estar completa e atualizada. O ciclo é:

1. **Medir:** em Administração > Chamados e métricas, acompanhe "% resolvidas sem chamado", as avaliações 👍/👎 e as últimas perguntas.
2. **Encontrar lacunas:** perguntas com 👎 ou que viraram chamado mostram o que falta.
3. **Escrever o artigo:** em Administração > Base de conhecimento, crie o artigo com fonte. O assistente usa na hora.
4. **Validar:** o especialista marca "validado". Sem validação, o assistente avisa o cliente para confirmar com o contador.
5. **Avisar:** marque "Avisar todos os escritórios" quando for uma mudança de norma. Vira alerta e vai para o webhook (WhatsApp/CRM).

Faça esse ciclo toda semana nos primeiros meses.

## Configuração

| Variável | Para quê | Padrão |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | Liga o modo IA (chave em console.anthropic.com) | vazio (modo básico) |
| `ASSISTENTE_MODELO` | Modelo usado no chat | `claude-sonnet-5-5` |
| `ANTHROPIC_MODEL` | Modelo usado na classificação de produtos sem regra | `claude-haiku-5-5` |

Para reduzir custo, troque `ASSISTENTE_MODELO` por `claude-haiku-5-5` (mais barato, um pouco menos preciso). Confira os preços atuais em docs.claude.com.

## WhatsApp e CRM

- `POST /api/v1/assistente` com `{"texto": "...", "conversa_id": opcional}` e a chave de API do escritório: o robô de WhatsApp do seu CRM pode repassar as perguntas do cliente ao assistente.
- O webhook (tela Equipe e API) recebe cada alerta novo em JSON para o CRM avisar o cliente.
