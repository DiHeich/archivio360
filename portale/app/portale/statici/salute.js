"use strict";
const nastro = document.querySelector(".nastro"), scelto = nastro && nastro.querySelector("[aria-current]:not(.tutti)");
if (scelto) nastro.scrollLeft = scelto.offsetLeft - nastro.offsetLeft - nastro.clientWidth / 2 + scelto.offsetWidth;
const lettura = document.getElementById("lettura-punto");
if (lettura) document.addEventListener("click", e => {
  if (e.target.matches("#lettura-punto button") || !e.target.closest(".eventi a, #lettura-punto")) {
    lettura.hidden = true;
    document.querySelector(".eventi a[aria-current]")?.removeAttribute("aria-current");
  }
});
for (const punto of document.querySelectorAll(".eventi a")) {
  // Sul telefono il primo tocco mostra i dati, il secondo segue il collegamento.
  let tocco = false;
  punto.addEventListener("pointerdown", e => { tocco = e.pointerType === "touch"; });
  punto.addEventListener("click", e => {
    if (!tocco || !e.detail || punto.hasAttribute("aria-current")) return;
    e.preventDefault();
    document.querySelector(".eventi a[aria-current]")?.removeAttribute("aria-current");
    punto.setAttribute("aria-current", "true");
    document.getElementById("nota").hidden = true;
    lettura.querySelector("span").textContent = punto.dataset.nota;
    lettura.querySelector("a").href = punto.getAttribute("href");
    lettura.hidden = false;
  });
}
