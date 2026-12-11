/* Assistente Zaltrix: chat flutuante em todas as telas e página cheia. */
(function () {
  var raiz = document.getElementById('assistente');
  if (!raiz) return;
  var csrf = raiz.getAttribute('data-csrf');
  var lista = raiz.querySelector('.as-mensagens');
  var form = raiz.querySelector('form');
  var campo = raiz.querySelector('textarea');
  var botaoAbrir = document.getElementById('as-abrir');
  var conversaId = null;
  try { conversaId = sessionStorage.getItem('zf_conversa'); } catch (e) {}

  function escapar(t) {
    return t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function formatar(t) {
    var linhas = escapar(t).split('\n'), html = '', emLista = false;
    linhas.forEach(function (l) {
      l = l.replace(/\[([^\]]+)\]\(((?:\/|https:\/\/)[^)\s]*)\)/g, '<a href="$2">$1</a>')
           .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
           .replace(/(^|\s)_([^_]+)_(?=\s|$|[.,;])/g, '$1<i>$2</i>');
      var item = /^\s*[-•]\s+/.test(l);
      if (item && !emLista) { html += '<ul>'; emLista = true; }
      if (!item && emLista) { html += '</ul>'; emLista = false; }
      html += item ? '<li>' + l.replace(/^\s*[-•]\s+/, '') + '</li>' : (l.trim() ? '<p>' + l + '</p>' : '');
    });
    if (emLista) html += '</ul>';
    return html;
  }
  function adicionar(papel, texto, id) {
    var d = document.createElement('div');
    d.className = 'as-msg ' + papel;
    d.innerHTML = papel === 'usuario' ? '<p>' + escapar(texto) + '</p>' : formatar(texto);
    if (papel === 'assistente' && id) {
      var av = document.createElement('div');
      av.className = 'as-avaliar';
      av.innerHTML = '<span>Ajudou?</span><button data-u="1" title="Sim">👍</button><button data-u="0" title="Não">👎</button>';
      av.addEventListener('click', function (ev) {
        var b = ev.target.closest('button'); if (!b) return;
        enviarJSON('/assistente/avaliar', {mensagem_id: id, util: b.getAttribute('data-u') === '1'});
        av.innerHTML = b.getAttribute('data-u') === '1' ? '<span>Obrigado!</span>' :
          '<span>Obrigado. <a href="#" class="as-suporte-link">Falar com o suporte</a></span>';
      });
      d.appendChild(av);
    }
    lista.appendChild(d);
    lista.scrollTop = lista.scrollHeight;
    return d;
  }
  function enviarJSON(url, dados) {
    return fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF': csrf},
                       body: JSON.stringify(dados), credentials: 'same-origin'}).then(function (r) { return r.json(); });
  }
  function perguntar(texto) {
    if (!texto.trim()) return;
    var sug = raiz.querySelector('.as-sugestoes'); if (sug) sug.remove();
    adicionar('usuario', texto);
    var esperando = adicionar('assistente', 'Consultando o sistema...');
    esperando.classList.add('as-carregando');
    campo.value = ''; campo.disabled = true;
    enviarJSON('/assistente/mensagem', {texto: texto, conversa_id: conversaId}).then(function (r) {
      esperando.remove();
      if (r.conversa_id) { conversaId = r.conversa_id; try { sessionStorage.setItem('zf_conversa', conversaId); } catch (e) {} }
      adicionar('assistente', r.texto || r.erro || 'Não consegui responder agora.', r.mensagem_id);
    }).catch(function () {
      esperando.remove();
      adicionar('assistente', 'Sem conexão com o servidor. Tente de novo.');
    }).finally(function () { campo.disabled = false; campo.focus(); });
  }
  function suporte() {
    adicionar('usuario', 'Quero falar com o suporte.');
    enviarJSON('/assistente/suporte', {conversa_id: conversaId}).then(function (r) {
      adicionar('assistente', r.chamado ? 'Abri o chamado **#' + r.chamado + '** com o resumo da conversa. A resposta chega em [Chamados](/chamados) e em Alertas.' :
        'Não consegui abrir o chamado agora. Tente de novo em instantes.');
    });
  }

  form.addEventListener('submit', function (e) { e.preventDefault(); perguntar(campo.value); });
  campo.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); perguntar(campo.value); }
  });
  raiz.addEventListener('click', function (e) {
    var s = e.target.closest('.as-sugestoes button');
    if (s) perguntar(s.textContent);
    if (e.target.closest('.as-suporte') || e.target.closest('.as-suporte-link')) { e.preventDefault(); suporte(); }
    if (e.target.closest('.as-nova')) {
      conversaId = null; try { sessionStorage.removeItem('zf_conversa'); } catch (er) {}
      lista.innerHTML = ''; adicionar('assistente', 'Nova conversa. Como posso ajudar?');
    }
    if (e.target.closest('.as-fechar')) raiz.classList.remove('aberto');
  });
  if (botaoAbrir) botaoAbrir.addEventListener('click', function () {
    raiz.classList.toggle('aberto'); if (raiz.classList.contains('aberto')) campo.focus();
  });

  if (conversaId) {
    fetch('/assistente/conversa/' + conversaId, {credentials: 'same-origin'}).then(function (r) {
      return r.ok ? r.json() : null;
    }).then(function (d) {
      if (!d || !d.mensagens.length) return;
      var sug = raiz.querySelector('.as-sugestoes'); if (sug) sug.remove();
      d.mensagens.forEach(function (m) { adicionar(m.papel, m.conteudo, m.util === null ? m.id : null); });
    }).catch(function () {});
  }
})();
