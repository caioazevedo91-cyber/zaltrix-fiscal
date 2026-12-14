-- Banco de dados do Zaltrix Fiscal. Cada escritório (cliente do SaaS) só
-- enxerga os próprios dados: toda tabela de negócio tem escritorio_id.

CREATE TABLE IF NOT EXISTS escritorios (
    id INTEGER PRIMARY KEY,
    nome TEXT NOT NULL,
    cnpj TEXT,
    plano TEXT NOT NULL DEFAULT 'teste',
    limite_cnpjs INTEGER NOT NULL DEFAULT 3,
    api_token TEXT UNIQUE,
    webhook_url TEXT,
    nome_exibicao TEXT,                         -- marca branca
    cor TEXT,
    logo BLOB,
    logo_tipo TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    nome TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL DEFAULT 'membro',      -- dono, membro
    superadmin INTEGER NOT NULL DEFAULT 0,     -- equipe da plataforma
    empresa_id INTEGER REFERENCES empresas(id) ON DELETE CASCADE,  -- preenchido = cliente que vê só essa empresa
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS empresas (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    cnpj TEXT NOT NULL,
    razao_social TEXT NOT NULL,
    regime TEXT NOT NULL DEFAULT 'presumido',  -- simples, presumido, real
    segmento TEXT NOT NULL DEFAULT 'geral',     -- geral, farmacia
    uf TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (escritorio_id, cnpj)
);

CREATE TABLE IF NOT EXISTS lotes (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER REFERENCES empresas(id) ON DELETE SET NULL,
    usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    arquivo_nome TEXT,
    total_arquivos INTEGER NOT NULL DEFAULT 0,
    total_notas INTEGER NOT NULL DEFAULT 0,
    notas_criticas INTEGER NOT NULL DEFAULT 0,
    notas_atencao INTEGER NOT NULL DEFAULT 0,
    arquivos_invalidos TEXT NOT NULL DEFAULT '[]',
    origem TEXT NOT NULL DEFAULT 'web',
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS notas (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    lote_id INTEGER REFERENCES lotes(id) ON DELETE SET NULL,
    chave TEXT NOT NULL,
    modelo TEXT, numero TEXT, serie TEXT, emissao TEXT,
    tipo TEXT NOT NULL DEFAULT 'saida',        -- saida, entrada
    emit_cnpj TEXT, emit_nome TEXT, dest_doc TEXT, dest_nome TEXT,
    valor_total REAL, v_cbs REAL, v_ibs REAL,
    status TEXT NOT NULL,                       -- ok, atencao, critico
    qtd_criticos INTEGER NOT NULL DEFAULT 0,
    qtd_atencao INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (empresa_id, chave)
);
CREATE INDEX IF NOT EXISTS ix_notas_empresa ON notas (empresa_id, status);

CREATE TABLE IF NOT EXISTS itens (
    id INTEGER PRIMARY KEY,
    nota_id INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    n_item INTEGER, codigo TEXT, ean TEXT, descricao TEXT, ncm TEXT, cfop TEXT,
    v_prod REAL, cst TEXT, cclasstrib TEXT, v_bc REAL,
    p_cbs REAL, v_cbs REAL, p_ibs_uf REAL, v_ibs_uf REAL, p_ibs_mun REAL, v_ibs_mun REAL
);
CREATE INDEX IF NOT EXISTS ix_itens_nota ON itens (nota_id);

CREATE TABLE IF NOT EXISTS achados (
    id INTEGER PRIMARY KEY,
    nota_id INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    n_item INTEGER,
    regra TEXT NOT NULL,
    severidade TEXT NOT NULL,
    mensagem TEXT NOT NULL,
    sugestao TEXT
);
CREATE INDEX IF NOT EXISTS ix_achados_nota ON achados (nota_id);

CREATE TABLE IF NOT EXISTS produtos (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    codigo TEXT NOT NULL,
    ean TEXT, descricao TEXT, ncm TEXT,
    lista_zero INTEGER NOT NULL DEFAULT 0,
    monofasico INTEGER NOT NULL DEFAULT 0,
    cst_sugerido TEXT, cclasstrib_sugerido TEXT, reducao_pct REAL,
    imposto_seletivo INTEGER NOT NULL DEFAULT 0,
    confianca REAL, fonte TEXT, justificativa TEXT,
    cst_usado TEXT, cclasstrib_usado TEXT,
    status TEXT NOT NULL DEFAULT 'pendente',   -- pendente, aprovado
    cst_aprovado TEXT, cclasstrib_aprovado TEXT,
    aprovado_por INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    aprovado_em TEXT,
    ocorrencias INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (empresa_id, codigo)
);

-- Tabelas de referência (globais, editadas pela equipe da plataforma)
CREATE TABLE IF NOT EXISTS ref_cst (cst TEXT PRIMARY KEY, descricao TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ref_cclasstrib (
    cclasstrib TEXT PRIMARY KEY, cst TEXT NOT NULL, descricao TEXT NOT NULL,
    reducao_pct REAL NOT NULL DEFAULT 0, validado TEXT NOT NULL DEFAULT 'N'
);
CREATE TABLE IF NOT EXISTS ref_aliquotas (
    ano INTEGER PRIMARY KEY, cbs REAL, ibs_uf REAL, ibs_mun REAL, observacao TEXT
);
CREATE TABLE IF NOT EXISTS ref_ncm (
    ncm_prefixo TEXT PRIMARY KEY, grupo TEXT NOT NULL, cst TEXT NOT NULL, cclasstrib TEXT NOT NULL,
    reducao_pct REAL NOT NULL DEFAULT 0, imposto_seletivo TEXT NOT NULL DEFAULT 'N',
    fundamento TEXT, validado TEXT NOT NULL DEFAULT 'N'
);

CREATE TABLE IF NOT EXISTS auditoria_log (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER, usuario_id INTEGER,
    acao TEXT NOT NULL, detalhe TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ref_lista_zero (
    id INTEGER PRIMARY KEY,
    principio_ativo TEXT NOT NULL, ncm TEXT, ean TEXT, finalidade TEXT, versao TEXT,
    validado TEXT NOT NULL DEFAULT 'N'
);
CREATE TABLE IF NOT EXISTS ref_monofasico (
    ncm_prefixo TEXT PRIMARY KEY, grupo TEXT, validado TEXT NOT NULL DEFAULT 'N'
);

-- Central de alertas de cada escritório
CREATE TABLE IF NOT EXISTS alertas (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER REFERENCES empresas(id) ON DELETE CASCADE,
    tipo TEXT NOT NULL,            -- envio, lista_zero, regra, resumo
    titulo TEXT NOT NULL,
    mensagem TEXT NOT NULL,
    link TEXT,
    lido INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_alertas ON alertas (escritorio_id, lido, id);

-- Base de conhecimento usada pelo assistente
CREATE TABLE IF NOT EXISTS artigos (
    id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE,
    titulo TEXT NOT NULL,
    categoria TEXT NOT NULL DEFAULT 'ajuda',   -- ajuda, legislacao, regra, farmacia
    conteudo TEXT NOT NULL,
    fonte TEXT,
    fonte_url TEXT,
    validado TEXT NOT NULL DEFAULT 'N',
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS artigos_fts USING fts5(
    titulo, conteudo, content='artigos', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS artigos_ai AFTER INSERT ON artigos BEGIN
  INSERT INTO artigos_fts(rowid, titulo, conteudo) VALUES (new.id, new.titulo, new.conteudo);
END;
CREATE TRIGGER IF NOT EXISTS artigos_ad AFTER DELETE ON artigos BEGIN
  INSERT INTO artigos_fts(artigos_fts, rowid, titulo, conteudo) VALUES ('delete', old.id, old.titulo, old.conteudo);
END;
CREATE TRIGGER IF NOT EXISTS artigos_au AFTER UPDATE ON artigos BEGIN
  INSERT INTO artigos_fts(artigos_fts, rowid, titulo, conteudo) VALUES ('delete', old.id, old.titulo, old.conteudo);
  INSERT INTO artigos_fts(rowid, titulo, conteudo) VALUES (new.id, new.titulo, new.conteudo);
END;

-- Assistente de IA
CREATE TABLE IF NOT EXISTS conversas (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    titulo TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS mensagens (
    id INTEGER PRIMARY KEY,
    conversa_id INTEGER NOT NULL REFERENCES conversas(id) ON DELETE CASCADE,
    papel TEXT NOT NULL,           -- usuario, assistente
    conteudo TEXT NOT NULL,
    ferramentas TEXT,              -- ferramentas usadas (JSON)
    modo TEXT,                     -- ia, basico
    util INTEGER,                  -- avaliação do cliente: 1 útil, 0 não útil
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_mensagens ON mensagens (conversa_id, id);

-- Chamados para atendimento humano (quando a IA não resolve)
CREATE TABLE IF NOT EXISTS chamados (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    conversa_id INTEGER REFERENCES conversas(id) ON DELETE SET NULL,
    assunto TEXT NOT NULL,
    descricao TEXT,
    status TEXT NOT NULL DEFAULT 'aberto',   -- aberto, respondido, fechado
    resposta TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    atualizado_em TEXT
);

-- Parâmetros da plataforma (ex.: data da última atualização das regras)
CREATE TABLE IF NOT EXISTS parametros (chave TEXT PRIMARY KEY, valor TEXT);

-- Tarefas da rotina do escritório (criadas pelo contador, pelo sistema ou pelo copiloto)
CREATE TABLE IF NOT EXISTS tarefas (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    titulo TEXT NOT NULL,
    vencimento TEXT NOT NULL,
    feito INTEGER NOT NULL DEFAULT 0,
    feito_em TEXT,
    chave TEXT,                    -- tarefas automáticas (ex.: erros-notas)
    criado_por INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_tarefas ON tarefas (escritorio_id, feito, vencimento);

-- Histórico das atualizações automáticas (tabelas oficiais, calculadora, legislação, rotina)
CREATE TABLE IF NOT EXISTS atualizacoes (
    id INTEGER PRIMARY KEY,
    tipo TEXT NOT NULL,            -- tabela, calculadora, lei, rotina
    titulo TEXT NOT NULL,
    detalhe TEXT,
    fonte TEXT,
    link TEXT,
    status TEXT NOT NULL DEFAULT 'aplicada',   -- aplicada, pendente, aprovada, descartada
    dados TEXT,
    aprovado_por INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    aprovado_em TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_atualizacoes ON atualizacoes (status, id);

-- Emissão de NF-e / NFC-e (4.0). A transmissão à SEFAZ é feita pela API da Focus NFe;
-- sem token, a empresa fica no modo "simulação" (gera a prévia e confere, sem valor fiscal).
CREATE TABLE IF NOT EXISTS emissao_config (
    empresa_id INTEGER PRIMARY KEY REFERENCES empresas(id) ON DELETE CASCADE,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    ambiente TEXT NOT NULL DEFAULT 'simulacao',   -- simulacao, homologacao, producao
    token_homologacao TEXT,
    token_producao TEXT,
    dados TEXT NOT NULL DEFAULT '{}',              -- padrões da empresa (JSON)
    atualizado_em TEXT
);

CREATE TABLE IF NOT EXISTS emissoes (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    ref TEXT NOT NULL UNIQUE,
    modelo TEXT NOT NULL DEFAULT '55',             -- 55 NF-e, 65 NFC-e
    ambiente TEXT NOT NULL,
    status TEXT NOT NULL,                          -- simulada, processando, autorizada, erro, cancelada, denegada
    dest_doc TEXT, dest_nome TEXT,
    valor_total REAL, v_cbs REAL, v_ibs REAL,
    chave TEXT, numero TEXT, serie TEXT,
    mensagem TEXT,
    caminho_xml TEXT, caminho_danfe TEXT,
    formulario TEXT, payload TEXT, resposta TEXT, eventos TEXT NOT NULL DEFAULT '[]',
    xml BLOB,
    nota_id INTEGER REFERENCES notas(id) ON DELETE SET NULL,
    usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    atualizado_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_emissoes ON emissoes (empresa_id, id);
-- 3.4: importação da carteira por planilha (conferência antes de gravar)
CREATE TABLE IF NOT EXISTS importacoes (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    usuario_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    arquivo TEXT,
    dados TEXT NOT NULL,
    concluida INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Captura de notas (4.2): busca automática na SEFAZ via Focus NFe e leitura de DANFE (PDF/foto).
CREATE TABLE IF NOT EXISTS captura_notas (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    chave TEXT NOT NULL,
    origem TEXT NOT NULL,                 -- sefaz, danfe
    emitente_nome TEXT, emitente_doc TEXT,
    valor REAL, data_emissao TEXT,
    situacao TEXT, manifestacao TEXT,
    status TEXT NOT NULL,                 -- importada, aguardando_xml, cancelada, sem_acesso, erro
    mensagem TEXT,
    arquivo_nome TEXT,
    nota_id INTEGER REFERENCES notas(id) ON DELETE SET NULL,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    atualizado_em TEXT,
    UNIQUE (empresa_id, chave)
);
CREATE INDEX IF NOT EXISTS ix_captura ON captura_notas (empresa_id, status);

-- Perfumaria (4.3): cadastro e fiscal da perfumaria (higiene pessoal, cosméticos e perfumes).
CREATE TABLE IF NOT EXISTS perfumaria_itens (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    codigo TEXT NOT NULL,
    ean TEXT, descricao TEXT NOT NULL, ncm TEXT, cest TEXT,
    custo REAL, preco REAL, estoque REAL,
    origem TEXT NOT NULL DEFAULT 'planilha',   -- planilha, notas
    cclass_atual TEXT,
    aprovado INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    atualizado_em TEXT,
    UNIQUE (empresa_id, codigo)
);
-- Base compartilhada por código de barras: o que um contador aprova vale para todos os clientes.
CREATE TABLE IF NOT EXISTS perfumaria_base (
    ean TEXT PRIMARY KEY,
    descricao TEXT, marca TEXT, categoria TEXT, ncm TEXT, cest TEXT,
    aprovacoes INTEGER NOT NULL DEFAULT 1,
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ===================== FARMÁCIA (5.0) =====================
-- Lote e validade de cada item das notas (grupo rastro, obrigatório para medicamentos)
CREATE TABLE IF NOT EXISTS lotes_nota (
    id INTEGER PRIMARY KEY,
    nota_id INTEGER NOT NULL REFERENCES notas(id) ON DELETE CASCADE,
    n_item INTEGER, ean TEXT, codigo TEXT, descricao TEXT,
    lote TEXT, qtd REAL, fabricacao TEXT, validade TEXT
);
CREATE INDEX IF NOT EXISTS ix_lotes_nota ON lotes_nota (nota_id);

-- Tabela CMED (Anvisa): preço fábrica (PF) e preço máximo ao consumidor (PMC) por alíquota de ICMS
CREATE TABLE IF NOT EXISTS cmed (
    ean TEXT PRIMARY KEY,
    ggrem TEXT, registro TEXT, produto TEXT, apresentacao TEXT, laboratorio TEXT, substancia TEXT,
    classe TEXT, tipo TEXT, regime TEXT, tarja TEXT,
    lista TEXT,                          -- Positiva, Negativa, Neutra (crédito de PIS/Cofins)
    restricao_hospitalar TEXT,
    pf_sem REAL, pf TEXT, pmc TEXT        -- pf/pmc: JSON {"18": 12.34, ...}
);

-- Estoque informado pela loja (planilha do sistema da farmácia)
CREATE TABLE IF NOT EXISTS estoque (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    ean TEXT, codigo TEXT NOT NULL, descricao TEXT,
    qtd REAL, lote TEXT NOT NULL DEFAULT '', validade TEXT,
    custo REAL, preco REAL,
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (empresa_id, codigo, lote)
);
CREATE INDEX IF NOT EXISTS ix_estoque ON estoque (empresa_id, ean);

-- Clientes (consentimento para WhatsApp, LGPD) e lembretes de recompra
CREATE TABLE IF NOT EXISTS clientes (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    cpf TEXT NOT NULL, nome TEXT, telefone TEXT,
    aceita_whatsapp INTEGER NOT NULL DEFAULT 0,
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (escritorio_id, cpf)
);
CREATE TABLE IF NOT EXISTS lembretes (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    cpf TEXT NOT NULL, ean TEXT NOT NULL, data_prevista TEXT NOT NULL,
    status TEXT NOT NULL,              -- enviado, ignorado
    usuario_id INTEGER, criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (escritorio_id, cpf, ean, data_prevista)
);

-- Classificação padrão da central (redes e franquias): vale para todas as lojas pelo código de barras
CREATE TABLE IF NOT EXISTS padrao_classificacao (
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    ean TEXT NOT NULL,
    descricao TEXT, cst TEXT NOT NULL, cclasstrib TEXT NOT NULL,
    usuario_id INTEGER, atualizado_em TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (escritorio_id, ean)
);
-- Campanhas (recompra, sumidos, sazonais) enviadas ao CRM
CREATE TABLE IF NOT EXISTS campanhas (
    id INTEGER PRIMARY KEY,
    escritorio_id INTEGER NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE,
    empresa_id INTEGER REFERENCES empresas(id) ON DELETE SET NULL,
    tipo TEXT NOT NULL, nome TEXT NOT NULL, mensagem TEXT NOT NULL,
    publico INTEGER NOT NULL DEFAULT 0, destino TEXT, resultado TEXT,
    usuario_id INTEGER, criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
