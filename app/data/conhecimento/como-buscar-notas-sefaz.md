titulo: Busca automática de notas na SEFAZ e leitura de DANFE
categoria: ajuda
validado: S

**Busca automática:** com o certificado digital A1 da empresa cadastrado na Focus NFe e o token de produção colado em Configurar emissão, ligue "Buscar as notas de compra na SEFAZ automaticamente". De hora em hora o Zaltrix busca todas as NF-e emitidas contra o CNPJ da empresa, confere com as regras da reforma e coloca na auditoria. Notas canceladas pelo fornecedor saem sozinhas.
Quando a SEFAZ manda só o resumo da nota, o sistema registra a "ciência da operação" (se a opção estiver ligada), que é o que libera o XML completo; ele chega numa busca seguinte.
Na tela da empresa, botão **Notas da SEFAZ**: lista tudo o que chegou, o que está aguardando XML e o botão **Buscar agora**. Quando chegam notas novas, aparece um alerta com quantas têm erro crítico.
**DANFE em PDF ou foto:** em Enviar notas, mande o PDF ou a foto. O sistema lê a chave de acesso (texto do PDF, código de barras ou QR Code da NFC-e) e busca o XML completo na SEFAZ. Foto: reta, nítida, com o código de barras inteiro. Sem token da Focus, a chave fica registrada aguardando o XML.
A busca na SEFAZ só traz notas em que a empresa é a destinatária (compras). Notas de venda vêm da emissão pelo Zaltrix ou do XML do emissor da empresa.
