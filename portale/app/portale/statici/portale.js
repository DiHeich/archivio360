"use strict";
const nota = document.getElementById("nota");
function mostra(el, x, y) {
  nota.textContent = el.dataset.nota;
  nota.hidden = false;
  const r = nota.getBoundingClientRect();
  nota.style.left = Math.max(4, Math.min(innerWidth - r.width - 4, x - r.width / 2)) + "px";
  nota.style.top = Math.max(4, y - r.height - 14) + "px";
}
for (const el of document.querySelectorAll("[data-nota]")) {
  el.addEventListener("pointermove", e => mostra(el, e.clientX, e.clientY));
  el.addEventListener("focus", () => { const r = el.getBoundingClientRect(); mostra(el, r.x + r.width / 2, r.y + 20); });
  for (const fine of ["pointerleave", "blur"]) el.addEventListener(fine, () => { nota.hidden = true; });
}
const zona = document.querySelector(".aggiungi"), campo = document.getElementById("file");
if (zona) {
  addEventListener("dragover", e => { e.preventDefault(); zona.classList.add("sopra"); });
  addEventListener("dragleave", e => { if (!e.relatedTarget) zona.classList.remove("sopra"); });
  addEventListener("drop", e => { e.preventDefault(); zona.classList.remove("sopra"); if (e.dataTransfer.files.length) { campo.files = e.dataTransfer.files; zona.scrollIntoView({ block: "nearest" }); } });
}
// I file possono essere grandi: il pulsante dice che stanno partendo.
for (const f of document.querySelectorAll(".aggiungi,.carico")) {
  const b = f.querySelector("button"), scritta = b.textContent;
  f.addEventListener("submit", () => { b.textContent = "Carico…"; });
  addEventListener("pageshow", () => { b.textContent = scritta; });
}
// Dopo una scelta si resta dove si era, invece di ripartire dall'alto.
try {
  const p = (JSON.parse(sessionStorage.getItem("punto")) || []).find(x => x.dove === location.pathname && Date.now() - x.quando < 15000);
  sessionStorage.removeItem("punto");
  if (p && !location.hash) {
    document.documentElement.classList.add("ripreso");
    scrollTo(0, p.y);
    // I caratteri arrivano dopo e cambiano le altezze: in fondo alla pagina il punto giusto si raggiunge solo allora.
    const qui = scrollY;
    if (qui !== p.y) addEventListener("load", () => document.fonts.ready.then(() => { if (Math.abs(scrollY - qui) < 80) scrollTo(0, p.y); }));
  }
} catch { /* senza memoria della sessione si riparte dall'alto */ }
// Un collegamento a una voce chiusa la apre.
function apri() {
  const x = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1))), d = x && x.closest("details");
  if (x && x.matches(".p-salute a[data-vecchia]")) location.replace(x.href);
  if (d && !d.open) { d.open = true; x.scrollIntoView(); }
}
addEventListener("hashchange", apri);
apri();
for (const a of document.querySelectorAll('a[href^="#"]')) a.addEventListener("click", () => { if (a.hash === location.hash) apri(); });
const indietro = document.querySelector(".ritorno a");
// La conferma si mette tra le voci che si stanno guardando: sopra la pagina coprirebbe il testo.
const conferma = document.querySelector("main>.avviso[role=status]");
if (conferma && document.documentElement.classList.contains("ripreso") && scrollY > 40) {
  const alto = indietro ? 72 : 8;
  const voce = [...document.querySelectorAll("main section,main .due,main section>details,main .confronto,main .gruppo-dati,.scelte>li,.solleciti>li,.righe-controllo>li")].find(x => {
    const y = x.getBoundingClientRect().top;
    return y >= alto && y < innerHeight - 160 && (x.tagName === "LI" || getComputedStyle(x.parentElement).display === "block");
  });
  if (voce) {
    conferma.classList.add("al-posto");
    if (voce.tagName === "LI") { const li = document.createElement("li"); li.className = "esito"; li.append(conferma); voce.before(li); } else voce.before(conferma);
  }
}
function ricorda(...punti) {
  try {
    if (indietro) punti.push({ dove: indietro.pathname, y: +sessionStorage.getItem("partenza:" + indietro.pathname) || 0 });
    sessionStorage.setItem("punto", JSON.stringify(punti.map(p => ({ ...p, quando: Date.now() }))));
  } catch { /* idem */ }
}
for (const f of document.querySelectorAll("form[method=post]:not(.aggiungi,.carico,.scrivi)"))
  f.addEventListener("submit", () => ricorda({ dove: location.pathname, y: scrollY }));
if (indietro) indietro.addEventListener("click", () => ricorda());
// Aprendo una voce si segna a che punto dell'elenco si era.
for (const a of document.querySelectorAll('main a[href*="ritorno="]'))
  a.addEventListener("click", () => { try { sessionStorage.setItem("partenza:" + location.pathname, scrollY); } catch { /* idem */ } });
// Da una barra delle spese si torna a tutte le spese nello stesso punto.
for (const a of document.querySelectorAll("a[data-segna]"))
  a.addEventListener("click", () => { try { sessionStorage.setItem("barre", scrollY); } catch { /* idem */ } });
for (const a of document.querySelectorAll("a[data-riprendi]"))
  a.addEventListener("click", () => { try { sessionStorage.setItem("punto", JSON.stringify([{ dove: location.pathname, y: +sessionStorage.getItem("barre") || 0, quando: Date.now() }])); } catch { /* idem */ } });
// Con il tasto Indietro l'elenco può essere quello di prima: si rilegge, così le voci già sistemate spariscono.
addEventListener("pageshow", e => { if (e.persisted && location.pathname === "/controllare") location.reload(); });
// Un clic doppio non deve inviare due volte lo stesso modulo.
for (const f of document.querySelectorAll("form[method=post]"))
  f.addEventListener("submit", e => { if (f.dataset.inviato) e.preventDefault(); f.dataset.inviato = "1"; });
addEventListener("pageshow", () => { for (const f of document.querySelectorAll("form")) delete f.dataset.inviato; });
// Mentre Qwen4 risponde si rilegge solo l'ultima risposta.
const attesa = document.getElementById("ferma");
if (attesa) {
  const segui = async () => {
    try {
      const r = await fetch(attesa.dataset.parte, { redirect: "manual" });
      if (!r.ok) { if (r.type === "opaqueredirect") location.reload(); throw 0; }
      const nuova = new DOMParser().parseFromString(await r.text(), "text/html").querySelector(".risposta");
      const tutte = document.querySelectorAll(".risposta"), vecchia = tutte[tutte.length - 1];
      if (nuova && nuova.innerHTML !== vecchia.innerHTML) {
        const blocchi = x => [...x.querySelectorAll(":scope>:not(.passo)")];
        blocchi(nuova).slice(blocchi(vecchia).length).forEach(x => x.classList.add("nuovo"));
        vecchia.replaceWith(nuova);
      }
      if (nuova && !["attesa", "in_corso"].includes(nuova.dataset.stato)) return location.reload();
    } catch { /* il portale riparte: si riprova */ }
    setTimeout(segui, 700);
  };
  segui();
}
const domanda = document.getElementById("testo");
if (domanda) {
  domanda.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); domanda.form.requestSubmit(); } });
  for (const b of document.querySelectorAll("[data-esempio]")) b.addEventListener("click", () => { domanda.value = b.textContent; domanda.focus(); });
}
for (const b of document.querySelectorAll("[data-copia]")) b.addEventListener("click", async () => {
  await navigator.clipboard.writeText(document.querySelector(b.dataset.copia).value);
  b.textContent = "Copiato";
});
const menu = document.querySelector(".apri-menu");
if (menu) {
  const apri = si => { menu.setAttribute("aria-expanded", si); document.body.classList.toggle("menu-aperto", si); };
  menu.addEventListener("click", () => apri(menu.getAttribute("aria-expanded") !== "true"));
  addEventListener("keydown", e => { if (e.key === "Escape" && document.body.classList.contains("menu-aperto")) { apri(false); menu.focus(); } });
}
// Nelle impostazioni «Salva» compare solo quando c'è qualcosa da salvare.
for (const f of document.querySelectorAll(".voce>.comandi")) {
  const x = f.querySelector("select,input:not([type=hidden])");
  if (!x) continue;
  const prima = x.value, guarda = () => f.classList.toggle("cambiata", x.value !== prima);
  f.classList.add("modificabile");
  for (const e of ["input", "change"]) x.addEventListener(e, guarda);
  addEventListener("pageshow", guarda);
}
// Più voci insieme: si contano le spunte e restano solo le risposte che valgono per almeno una di loro.
const barra = document.querySelector("[data-barra]");
if (barra) {
  const modulo = document.getElementById("scelti"), detto = modulo.querySelector(".quante"), togli = modulo.querySelector(".togli"), annulla = barra.querySelector(".annulla");
  const voci = [...document.querySelectorAll('input[name="scelti"][form="scelti"]')];
  const gruppi = [...document.querySelectorAll("[data-tutti]")].map(t => ({ t, sue: voci.filter(v => (t.closest("details") || t.closest("section")).contains(v)) }));
  let ultima = null;
  const conta = () => {
    const si = voci.filter(v => v.checked), generi = new Set(si.flatMap(v => v.dataset.generi.split(" ")));
    detto.textContent = si.length === 1 ? "Una voce scelta" : `${si.length} voci scelte`;
    for (const b of modulo.querySelectorAll("[data-per]")) b.hidden = !b.dataset.per.split(" ").some(g => generi.has(g));
    modulo.hidden = !si.length;
    barra.hidden = !si.length && !annulla;
    for (const { t, sue } of gruppi) { const n = sue.filter(v => v.checked).length; t.checked = n > 0 && n === sue.length; t.indeterminate = n > 0 && n < sue.length; }
  };
  for (const { t, sue } of gruppi) {
    t.closest("label").hidden = false;
    t.addEventListener("change", () => { for (const v of sue) v.checked = t.checked; conta(); });
  }
  // Con Maiusc si scelgono tutte le voci tra l'ultima spunta e questa.
  for (const v of voci) v.addEventListener("click", e => {
    if (e.shiftKey && ultima) { const [a, z] = [voci.indexOf(ultima), voci.indexOf(v)].sort((x, y) => x - y); for (const x of voci.slice(a, z + 1)) x.checked = v.checked; }
    ultima = v;
    conta();
  });
  togli.hidden = false;
  togli.addEventListener("click", () => { for (const v of voci) v.checked = false; conta(); });
  addEventListener("pageshow", conta);
  conta();
}
