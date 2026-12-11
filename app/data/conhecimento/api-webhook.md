titulo: Integração por API e webhook (WhatsApp e CRM)
categoria: ajuda
validado: S

A chave de API fica em **Equipe e API**. Envie-a no cabeçalho Authorization: Bearer SUA_CHAVE.
- POST /api/v1/auditar: envia XML ou ZIP (campo arquivo; opcional cnpj).
- POST /api/v1/validar: confere um XML sem guardar, para o emissor validar antes de transmitir.
- GET /api/v1/empresas e GET /api/v1/notas/CHAVE: consultas.
- GET /api/v1/alertas e GET /api/v1/resumo: alertas e resumo do mês.
**Webhook**: cadastre uma URL https em Equipe e API. Cada alerta novo (envio com erro, mudança da lista de alíquota zero, resumo) é enviado para ela em JSON, para o seu CRM ou ferramenta de WhatsApp repassar ao cliente.
