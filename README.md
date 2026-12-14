# Zaltrix Fiscal 5.0

Sistema online (SaaS) da reforma tributária para escritórios de contabilidade e empresas de qualquer setor: audita o IBS e a CBS das notas fiscais (NF-e e NFC-e), organiza a rotina do contador e mostra a receita de consultoria que cada cliente pode gerar, com um copiloto de IA que consulta a carteira e cria tarefas.

## Novidades da versão 5.0 (farmácias)

| Módulo | O que faz |
| --- | --- |
| Guardião do preço máximo (CMED) | Confere cada venda contra o PMC e cada compra contra o PF da tabela CMED da Anvisa, pelo código de barras e na alíquota de ICMS da empresa. Mostra o valor cobrado acima do teto, o valor pago a mais a cada distribuidor (com a cobrança pronta no WhatsApp ou e-mail) e os remédios vendidos bem abaixo do teto (margem possível) |
| Campanhas de WhatsApp tiradas das notas | Pelas NFC-e com CPF: clientes de remédio de uso contínuo cuja recompra está vencendo, clientes sumidos e clientes de remédio com imposto menor na reforma. Gera a mensagem de cada cliente e envia ao CRM pelo webhook (ou planilha) |
| Comparativo anônimo | Preço de venda, custo de compra e classificação de IBS/CBS de cada produto contra a mediana de outras empresas que vendem o mesmo código de barras (mínimo de 3, sem nomes). Mostra a economia possível na compra e os produtos classificados diferente da maioria |
| Consultor fiscal no WhatsApp | O dono da empresa pergunta no WhatsApp ("quanto pago de imposto na dipirona?", "tem nota com erro?") e o copiloto responde só com os dados daquela empresa. Funciona em modo de teste sem as chaves da Meta |
| Copiloto | Quatro ferramentas novas: imposto de um produto (2026, 2027 e 2033), preço máximo, comparativo e clientes para campanha, também no modo básico (sem chave de IA) |

### Como ligar (equipe da plataforma)

1. **Tabela CMED:** em Administração › Tabela CMED, envie a lista de preços de medicamentos da Anvisa (.xlsx ou .csv). Repita todo mês, quando a Anvisa publicar a nova lista. A demonstração vem com uma tabela fictícia, marcada como EXEMPLO.
2. **WhatsApp:** na Meta (developers.facebook.com › WhatsApp › Cloud API), crie o app e o número. No Render, em Environment, preencha `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID`, `WHATSAPP_VERIFY_TOKEN` (uma senha que você inventa) e `WHATSAPP_APP_SECRET`. Na Meta, cadastre o webhook `https://SEU-SITE/whatsapp/webhook` com a mesma senha e assine o campo `messages`.
3. **Celular dos clientes:** em cada empresa › Reforma e diagnóstico › Celular (WhatsApp).
4. **CRM:** a URL do webhook em Equipe e API recebe as campanhas (`"tipo": "campanha"`, com CPF, nome, produto e mensagem de cada cliente).

## Novidades da versão 3.0

| Módulo | O que faz |
| --- | --- |
| Soluções por setor | 22 setores (comércio, supermercado, posto, restaurante, hotelaria, indústria, distribuidora, serviços, profissionais liberais, saúde, educação, construção, imobiliária, transporte, agro, e-commerce, academia, beleza, oficina, tecnologia, bebidas, farmácia) com tratamento na reforma, dores, soluções, automações e checklist do contador |
| Reforma e diagnóstico da empresa | Simulação 2026–2033, risco de 0 a 100, diagnóstico, checklist, tarefas e mensagem pronta para o WhatsApp do cliente |
| Tarefas | Rotina do escritório por empresa; o sistema cria e fecha sozinho a tarefa de corrigir notas com erro crítico |
| Radar de fornecedores | Fornecedores que mandam nota de compra errada para toda a carteira, crédito em risco e pedido de correção pronto |
| Oportunidades | Serviços de consultoria indicados por empresa, honorários configuráveis, proposta pronta e o custo em horas da conferência manual |
| Ferramentas | Simulação pelo SPED (EFD ICMS/IPI + EFD Contribuições), precificação com IBS/CBS por fora, Simples dentro ou fora do DAS e capital de giro do split payment |
| Copiloto IA | Além de consultar, cria e conclui tarefas, mostra a reforma de cada empresa, fornecedores com erro e oportunidades |
| Atualização automática | Todo dia sincroniza CST, cClassTrib, alíquota da CBS e versão da calculadora com a API de dados abertos da Receita Federal, reconfere as notas e avisa os escritórios; nada é apagado sem revisão |
| Rotina do contador | Tarefas criadas sozinhas: pedir XML no começo do mês, cobrar quem está sem notas, fechar a conferência e enviar o relatório |
| Radar da legislação | Toda semana a IA pesquisa Diário Oficial, Receita, Comitê Gestor, Senado e notas técnicas; a equipe aprova em Atualizações antes de avisar os clientes (precisa de ANTHROPIC_API_KEY) |

## O que já vinha da versão 2.1

| Módulo | O que faz |
| --- | --- |
| Auditor de XML | Lê milhares de notas de uma vez (.xml ou .zip) e confere 17 regras: grupo IBS/CBS, CST, cClassTrib, alíquotas do ano, valores, base de cálculo, totais, NCM, Imposto Seletivo e medicamentos |
| Módulo farmácia | Confere a redução de 60% e a alíquota zero de medicamentos (art. 133 e 146 da LC 214/2025) pelo código de barras ou princípio ativo |
| Radar da lista de alíquota zero | Ao importar uma lista nova, avisa cada farmácia dos produtos que mudaram e devolve-os para revisão |
| Recuperação do monofásico | Estima o PIS/Cofins pago a mais no Simples sobre medicamentos, perfumaria e higiene, mês a mês |
| Créditos nas compras | IBS/CBS das notas dos fornecedores e quais fornecedores mandam nota com erro (crédito em risco) |
| Alertas e resumo mensal | Central de alertas, resumo do mês pronto para WhatsApp e webhook para o CRM |
| Assistente de IA | Chat em todas as telas que consulta os dados do escritório e a base de conhecimento, explica erros, estima valores e abre chamado quando não resolve (docs/ASSISTENTE.md) |
| Base de conhecimento | Artigos de ajuda e legislação com fonte e validação, editados pela Administração |
| Saúde fiscal | Nota de 0 a 100 por empresa, histórico mês a mês e comparação anônima com o mesmo segmento |
| Fundamento de cada erro | Cada erro mostra a base legal ou técnica e a data da última atualização das regras |
| Portal do cliente | O escritório cria acesso para o cliente, que vê só a própria empresa (inclusive no assistente) |
| Marca do escritório | Logo, cor e nome do escritório nas telas e no PDF |
| Automações | Pedir XML ao cliente e cobrar fornecedor com mensagem pronta no WhatsApp ou e-mail; aviso de empresas sem notas há mais de 35 dias |
| Correção para o ERP | CSV com a classificação aprovada de cada produto, pronto para importar |
| Indicadores do negócio | Receita recorrente, clientes ativos, notas, saúde média e chamados na Administração |
| App no celular | Pode ser instalado na tela inicial do celular pelo navegador ("Adicionar à tela inicial") |
| Classificador | Sugere o CST e o cClassTrib de cada produto pelo NCM; com a chave de IA ligada, classifica também os produtos sem regra |
| Aprovação de produtos | O contador aprova a classificação; a partir daí, toda nota que sair diferente é marcada como erro |
| Painel multiclientes | Todas as empresas do escritório numa tela, com situação, erros mais frequentes e filtros |
| Relatórios | Diagnóstico em PDF com o nome do escritório, erros em Excel e produtos em Excel para subir no ERP |
| Simulador | Estimativa do impacto da transição de 2026 a 2033 |
| Contas e equipe | Cadastro de escritórios, vários usuários, limite de empresas por plano |
| API | Integração com ERPs e emissores (enviar notas, validar antes de transmitir, consultar resultados) |
| Administração | Tabelas de regras editáveis em CSV, base de conhecimento, chamados, métricas do assistente e planos dos clientes |

## Testar no seu computador (Windows ou Mac)

1. Instale o Python 3.12 ou mais novo em [python.org](https://www.python.org/downloads/). No Windows, marque a opção "Add Python to PATH".
2. Descompacte esta pasta, abra o Terminal (Mac) ou o Prompt de Comando (Windows) e entre nela:
   `cd caminho/da/pasta/zaltrix-fiscal`
3. Instale as dependências:
   `pip install -r requirements.txt`
4. Crie a conta de demonstração com 4 empresas (uma farmácia) e notas fictícias:
   `python scripts/demo.py`
5. Ligue o sistema:
   `python run.py`
6. Abra o navegador em `http://localhost:5000` e entre com **demo@zaltrix.com.br** e senha **Demo12345**.

Para testar o envio, use os arquivos da pasta `exemplos/`.

## Colocar no ar (produção)

1. O código deve estar num repositório do GitHub com `render.yaml`, `Dockerfile` e a pasta `app` na raiz.
2. Em render.com, entre com o GitHub e clique em **New > Blueprint**. Escolha o repositório, nome `zaltrix-fiscal`, branch `main`, caminho em branco.
3. Preencha `SUPERADMIN_EMAILS` com o seu e-mail e `ANTHROPIC_API_KEY` com a chave da IA (console.anthropic.com).
4. Confirme. O plano usado é o pago mais simples com disco permanente de 5 GB (confira o valor no Render).
5. Quando aparecer **Live**, abra o endereço do serviço, clique em **Criar conta** com o mesmo e-mail do passo 3: essa conta vira a administradora da plataforma.
6. Para usar um domínio próprio (ex.: `fiscal.zaltrix.com.br`), vá em **Settings > Custom Domains**.

Para uma demonstração no plano grátis: troque `plan: starter` por `plan: free`, apague o bloco `disk` e crie a variável `CRIAR_DEMO=1` (login demo@zaltrix.com.br / Demo12345; os dados somem quando o serviço dorme).

## Tarefas para o especialista tributário (antes de vender)

As tabelas de regras e os artigos de legislação vêm preenchidos com o que está na LC 214/2025, mas **estão marcados como "validado = N"**. A lista de alíquota zero traz só 3 exemplos: ela precisa ser substituída pela lista oficial vigente. O especialista deve:

1. Entrar em **Administração**, baixar cada tabela em CSV e conferir no Excel.
2. Conferir os códigos de cClassTrib com a tabela oficial publicada no Portal da NF-e.
3. Completar as regras por NCM (principalmente Anexos I, VI e VII da LC 214/2025).
4. Marcar `validado = S` nas linhas conferidas e enviar o CSV de volta.
5. Atualizar a tabela de alíquotas quando a alíquota de referência da CBS de 2027 for publicada.
6. Importar a lista oficial de medicamentos com alíquota zero e conferir a lista de NCM monofásicos (exceções).
7. Revisar os artigos da base de conhecimento e marcar "validado".

Detalhes de cada regra em `docs/REGRAS.md`.

## O que fica para você ajustar

- Preços e limites dos planos: `app/planos.py` (já com Empresa R$ 149, Start R$ 297, Pro R$ 697 e Plus R$ 1.497).
- Nome e textos da página inicial: `app/templates/inicio.html`.
- Cores: `app/static/style.css` (primeiras linhas).
- Cobrança automática (cartão/boleto/Pix): ainda manual. Ver `docs/ESCALAR.md`.

## Para o desenvolvedor

- Python 3.12+, Flask, SQLite (WAL), lxml, ReportLab, openpyxl. Sem framework de front-end.
- Testes: `python -m pytest` (41 testes, incluindo portal do cliente e marca; motor fiscal, farmácia, radar, telas, isolamento entre escritórios, API, administração, assistente com IA simulada e migração de banco).
- Estrutura:
  - `app/fiscal/` motor fiscal independente da web (leitor de XML, auditor, classificador, simulador, gerador de exemplos)
  - `app/data/` tabelas de referência iniciais em CSV
  - `app/web.py`, `app/auth.py`, `app/admin.py`, `app/api.py` telas e API
  - `app/servicos.py` processamento dos envios; `app/relatorios.py` PDF e Excel
  - `app/farmacia.py` radar, monofásico e créditos; `app/alertas.py` alertas, resumo e webhook
  - `app/assistente/` assistente de IA (ferramentas, motor, rotas); `app/conhecimento.py` e `app/data/conhecimento/` base de conhecimento
- Segurança: senhas com hash, proteção CSRF, bloqueio após tentativas de login, XML lido sem entidades externas, isolamento por escritório em todas as consultas, limite de tamanho de envio.
- Roteiro de crescimento: `docs/ESCALAR.md`.

## Atualização automática

- A rotina diária roda no primeiro acesso do dia e pelo endereço `/cron/diario`, chamado todo dia às 06:17 pelo GitHub Actions (`.github/workflows/rotina-diaria.yml`).
- Fonte oficial: API de dados abertos da Calculadora de Tributos da Receita Federal (`CALCULADORA_URL`, padrão `https://piloto-cbs.tributos.gov.br/servico/calculadora-consumo/api`).
- A tela **Atualizações** mostra a última sincronização, o histórico das regras e, para a equipe da plataforma, o que precisa de aprovação.
- Para desligar: `ROTINA_AUTOMATICA=0`.


## Emissão de NF-e e NFC-e (versão 4.0)

Menu **Emitir nota**. O sistema calcula IBS/CBS item a item (classificação aprovada ou sugerida pelo NCM),
confere a nota com as regras da auditoria antes de transmitir e envia à SEFAZ pela API da **Focus NFe**.

- Cada empresa: conta na Focus NFe com o certificado A1 (e o CSC, para NFC-e); tokens colados em *Configurar emissão*.
- Ambientes: simulação (sem token), homologação (teste) e produção.
- Autorizada em produção: o XML oficial entra na auditoria como nota de saída. Cancelamento e carta de correção na tela da nota.
- Código: `app/emissao.py` (cálculo, prévia, cliente Focus) e `app/web_emissao.py` (telas).

## Busca automática na SEFAZ e leitura de DANFE (versão 4.2)

- **Busca na SEFAZ:** com o token de produção da Focus NFe (certificado A1 cadastrado lá) e a opção ligada em
  *Configurar emissão*, o sistema busca de hora em hora as NF-e emitidas contra o CNPJ, registra a ciência quando
  só vem o resumo, baixa o XML completo e coloca na auditoria. Canceladas saem sozinhas. Tela: empresa › *Notas da SEFAZ*.
- **DANFE em PDF ou foto:** em *Enviar notas*. Lê a chave pelo texto do PDF, código de barras (Code128) ou QR Code
  da NFC-e (IA como reserva, se houver ANTHROPIC_API_KEY) e busca o XML na SEFAZ.
- **Automação:** `/cron/captura` chamado de hora em hora pelo GitHub Actions (`captura-sefaz.yml`) e também
  disparado pelos acessos ao sistema. Código: `app/captura.py` e `app/web_captura.py`.
