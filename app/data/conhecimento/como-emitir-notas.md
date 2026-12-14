titulo: Como emitir NF-e e NFC-e pelo Zaltrix
categoria: ajuda
validado: S

Vá em **Emitir nota** no menu (ou no botão verde da empresa). Escolha NF-e (venda para empresas ou com entrega) ou NFC-e (cupom do balcão), preencha o cliente e os produtos e clique em **Conferir antes de emitir**.
O Zaltrix calcula o IBS e a CBS de cada item: usa a classificação aprovada pelo contador na tela Produtos ou, se o produto ainda não foi aprovado, a sugerida pelo NCM. Depois roda as mesmas 17 regras da auditoria. Se houver erro crítico, a nota não sai até ser corrigida.
Para emitir de verdade, cada empresa precisa de uma conta na Focus NFe (focusnfe.com.br) com o certificado digital A1 enviado no painel dela; para NFC-e também o CSC da SEFAZ. Os tokens da Focus são colados em **Configurar emissão**.
Ambientes: **Simulação** (sem token, nada vai para a SEFAZ), **Homologação** (teste na SEFAZ, sem valor fiscal) e **Produção** (nota válida). Comece pela homologação.
Nota autorizada: baixe o XML e o DANFE na própria tela; em produção ela entra sozinha na auditoria como nota de saída. Nota rejeitada: o motivo da SEFAZ aparece em português; use **Corrigir e emitir de novo**.
Cancelamento: na tela da nota, informe o motivo (15 a 255 letras). Em geral o prazo é de 24 horas após a autorização. Carta de correção: só para NF-e e para dados que não mudam valores, impostos, cliente ou data.
ICMS, PIS e Cofins seguem os padrões definidos em Configurar emissão; confirme-os com o contador responsável.
