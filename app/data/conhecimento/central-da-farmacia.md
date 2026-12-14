titulo: Central da Farmácia: preço, margem, reforma, clientes e rede
categoria: farmacia
fonte: Zaltrix Fiscal 5.0; CMED/Anvisa (PF e PMC); LC 214/2025
fonte_url: https://www.gov.br/anvisa/pt-br/assuntos/medicamentos/cmed/precos
validado: N

O menu **Farmácia** reúne tudo o que a farmácia usa no dia a dia, calculado a partir das notas de compra e de venda:
- **Guardião do PMC**: vendas e preços cadastrados acima do preço máximo ao consumidor da CMED, com a alíquota de ICMS da loja.
- **Margem até o teto**: produtos vendidos muito abaixo do PMC e quanto a loja ganharia subindo até um percentual do teto (padrão 95%).
- **Compras acima do PF**: o distribuidor não pode cobrar acima do preço fábrica. O sistema agrupa por distribuidor e monta a mensagem pedindo nota de crédito.
- **Comparativo de preços (anônimo)**: preço mediano de cada produto (pelo código de barras) em outras farmácias que usam o sistema, no Brasil ou só no estado, com filtro de perfumaria e dermocosméticos. Só aparece produto vendido por 3 farmácias ou mais e ninguém é identificado. Quem sai do comparativo também deixa de ver o dos outros.
- **Preço certo pós-reforma**: para cada produto, o preço que mantém a margem de hoje quando o IBS/CBS estiver cheio (2033), respeitando o PMC; impacto por categoria (medicamentos 60%, lista zero, higiene do Anexo VIII 60%, saúde menstrual zero, perfumaria cheia) e a **margem da perfumaria** depois da reforma.
- **Capital de giro do split payment**: quanto do caixa deixa de entrar por mês e o capital de giro extra necessário.
- **Recompra e clientes sumidos**: remédios de uso contínuo perto de acabar e clientes que pararam de comprar.
- **Campanhas**: recompra, sumidos, perfumaria e datas sazonais (Dia das Mães, Dia dos Pais, Namorados, Black Friday, Natal, verão...). Só entra quem autorizou (LGPD); toda mensagem tem SAIR; campanhas de data não anunciam medicamentos. Envio direto para o Zaltrix CRM (endereço e chave da API externa), planilha Excel ou link do WhatsApp um a um.
- **Redes e franquias**: ranking de lojas, índice de risco por loja (Excel por franqueado), **classificação padrão da central** (escolhida uma vez pelo código de barras, vale para todas as lojas e para as próximas notas) e campanhas da central para todas as lojas ou por loja.
- No **Copiloto/WhatsApp**: pergunte "qual o imposto do perfume X?" e a IA responde a classificação, a alíquota estimada, o monofásico e o CEST.
As alíquotas de 2033 são estimativas de referência; os valores oficiais serão definidos até 2032.
