// Ajustes para celular: menu "Mais", tabelas em cartões, instalação do app.
(function () {
  // 1) Tabelas viram cartões no celular: cada célula ganha o nome da coluna
  document.querySelectorAll("table").forEach(function (t) {
    var cab = Array.prototype.map.call(t.querySelectorAll("thead th"), function (th) { return th.textContent.trim(); });
    if (!cab.length) { var p = t.querySelector("tr"); if (p && p.querySelector("th")) cab = Array.prototype.map.call(p.children, function (c) { return c.textContent.trim(); }); }
    if (!cab.length) return;
    t.classList.add("responsiva");
    t.querySelectorAll("tbody tr").forEach(function (tr) {
      Array.prototype.forEach.call(tr.children, function (td, i) { if (td.tagName === "TD" && cab[i] && !td.hasAttribute("data-rotulo")) td.setAttribute("data-rotulo", cab[i]); });
    });
  });
  // linhas clicáveis continuam funcionando
  // 2) Menu "Mais" usa os mesmos links do menu do topo
  var folha = document.querySelector(".folha-mais");
  if (folha) {
    var links = folha.querySelector(".folha-links");
    document.querySelectorAll(".menu a").forEach(function (a) { links.appendChild(a.cloneNode(true)); });
    var sair = document.querySelector(".conta form");
    if (sair) { var f = sair.cloneNode(true); f.className = "folha-sair"; links.appendChild(f); }
    var abrir = function () { folha.hidden = false; document.body.classList.add("sem-rolagem"); };
    var fechar = function () { folha.hidden = true; document.body.classList.remove("sem-rolagem"); };
    document.querySelector(".abrir-mais").addEventListener("click", abrir);
    folha.querySelector(".fechar-mais").addEventListener("click", fechar);
    folha.querySelector(".folha-fundo").addEventListener("click", fechar);
  }
  // 3) Instalar como app
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {}); });
  }
  var pedido = null;
  var botoes = document.querySelectorAll(".instalar-app");
  var instalado = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault(); pedido = e;
    botoes.forEach(function (b) { b.hidden = false; });
  });
  botoes.forEach(function (b) {
    b.addEventListener("click", function () {
      if (!pedido) return;
      pedido.prompt(); pedido.userChoice.finally(function () { pedido = null; botoes.forEach(function (x) { x.hidden = true; }); });
    });
  });
  var ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
  if (ios && !instalado) { var d = document.querySelector(".dica-ios"); if (d) d.hidden = false; }
  if (instalado) document.documentElement.classList.add("app-instalado");
})();
