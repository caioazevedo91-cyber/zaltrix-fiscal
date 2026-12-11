# Como escalar para milhares de clientes

## O que já está pronto

- **Multiescritório:** cada cliente tem os próprios dados, usuários, plano, limite de empresas, chave de API e webhook. Um único servidor atende todos.
- **Regras e conhecimento fora do código:** tabelas (NCM, cClassTrib, alíquotas, lista de alíquota zero, monofásico) e artigos do assistente são editados pela Administração e valem na hora para todos.
- **Atualização em massa:** ao importar uma lista nova de alíquota zero, o radar avisa só as farmácias afetadas e devolve os produtos para revisão.
- **Suporte automático:** assistente de IA com métricas de resolução, chamados para humano e base de conhecimento.
- **Integrações:** API (auditar, validar antes de transmitir, consultar, alertas, resumo, assistente) e webhook.
- **Motor fiscal separado da web** (`app/fiscal/`), reaproveitável em outro produto, app ou ERP parceiro.
- **Docker** e `render.yaml` para publicar.
- **Banco antigo atualiza sozinho:** colunas novas entram na inicialização (`MIGRACOES` em `app/db.py`).

## Capacidade estimada por fase

| Fase | Clientes (escritórios) | Infraestrutura |
| --- | --- | --- |
| Atual | até ~100–200 | 1 servidor, SQLite com disco permanente |
| Crescimento | até ~2.000 | PostgreSQL gerenciado, 2+ servidores web, fila para envios grandes, XML em armazenamento (S3) |
| Escala | milhares | Leitura de notas em workers separados, cache, réplicas de leitura, monitoramento e alertas de erro |

Os números são estimativas: dependem de quantas notas cada cliente envia por mês. Meça antes de migrar.

## Próximos passos, em ordem

| Quando | O que fazer | Por quê |
| --- | --- | --- |
| Antes do 1º cliente pago | Especialista valida tabelas e artigos (docs/REGRAS.md) | Confiança nas regras e nas respostas da IA |
| Antes do 1º cliente pago | Termos de uso, privacidade e contrato (LGPD; dados de saúde em farmácia) com advogado | Obrigação legal |
| Antes do 1º cliente pago | Configurar `ANTHROPIC_API_KEY` e testar o assistente com 20 perguntas reais | Qualidade do suporte |
| Até 20 clientes | Cobrança recorrente (Asaas, Iugu, Pagar.me ou Stripe) ligada ao campo `plano` | Parar de cobrar à mão |
| Até 20 clientes | E-mail transacional (recuperação de senha, resumo mensal por e-mail) | Autonomia do cliente |
| Até 20 clientes | Monitoramento de erros (Sentry) e backup diário do banco | Operação segura |
| ~100 clientes | PostgreSQL + fila (Redis com RQ ou Celery) + XML no S3 | Vários servidores e envios de 20 mil notas sem travar |
| Fase 2 do produto | Busca automática das notas na Sefaz com certificado A1 | Cliente não precisa enviar XML |
| Fase 2 do produto | Margem sob o preço teto (CMED) e estoque da virada 2026–2027 | Novos módulos pagos para farmácias |
| Fase 3 do produto | Cruzamento das notas com o SPED e ICMS-ST por estado | Novos módulos pagos |

## Trocar para PostgreSQL (resumo para o desenvolvedor)

1. Criar o banco no provedor e a variável `DATABASE_URL`.
2. Trocar `app/db.py` para usar `psycopg` e adaptar `schema.sql` (`INTEGER PRIMARY KEY` → `SERIAL`/`IDENTITY`, `datetime('now')` → `now()`, FTS5 → `tsvector` com dicionário `portuguese`).
3. Marcadores `?` → `%s` (ajuste central em `get_db`).
4. `SUM(status='ok')` → `COUNT(*) FILTER (WHERE status='ok')`.
5. Rodar a suíte de testes (`python -m pytest`) contra o PostgreSQL.
