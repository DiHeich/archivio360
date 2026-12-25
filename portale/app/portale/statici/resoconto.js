"use strict";
// Il resoconto della casa: si corregge nella casella, il server ricalcola e rimanda la pagina intera già pronta.
(() => {
  const gettone = document.querySelector("#corpo-resoconto").dataset.csrf;
  const radice = () => document.getElementById("resoconto");
  const caselle = () => [...radice().querySelectorAll(".cella")];
  let aperta = null, occupato = false;

  // Filtri e ordine restano dopo una correzione e cambiando anno, finché la scheda del browser è aperta.
  let vista = { filtri: {}, colonna: "", verso: 1 }, tieni = "", posti = [];
  try { vista = JSON.parse(sessionStorage.getItem("resoconto")) || vista; } catch { /* senza memoria si parte dal foglio intero */ }
  const soldi = n => (n < 0 ? "−" : "") + (Math.abs(n) / 100).toFixed(2).replace(/\B(?=(\d{3})+\.)/g, "’");
  const segnato = n => (n > 0 ? "+" : "") + soldi(n);
  const piatto = t => String(t ?? "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  function passa(k, v, f) {
    if (["genere", "chi", "regola"].includes(k)) return v === f;
    if (k === "nome") return piatto(f).split(/\s+/).every(p => piatto(v).includes(p));
    if (k === "data") return !!v && v.split("-").reverse().join(".").includes(f.trim().replaceAll("/", "."));
    if (k === "anno") return String(v ?? "").includes(f.trim());
    if (v === null) return false;
    const t = f.replace(/[\s'’]/g, "").replace(/[−–]/g, "-").replace(/,/g, "."), n = v / 100;
    let m = t.match(/^(-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)$/);
    if (m) return n >= +m[1] && n <= +m[2];
    m = t.match(/^([<>])(=?)(-?\d+(?:\.\d+)?)$/);
    if (m) return m[1] === ">" ? n > +m[3] || !!m[2] && n === +m[3] : n < +m[3] || !!m[2] && n === +m[3];
    return /^[<>]=?-?$/.test(t) || n.toFixed(2).includes(t);
  }
  function mostraVista() {
    const tabella = radice().querySelector(".foglio table"), attivi = Object.entries(vista.filtri).filter(([, f]) => f.trim()), k = vista.colonna;
    for (const p of posti) p.corpo.insertBefore(p.riga, p.fine);
    tabella.querySelector(".in-ordine")?.remove();
    const viste = posti.filter(p => { const si = p.riga.dataset.chiave === tieni || attivi.every(([c, f]) => passa(c, p.dati[c], f)); p.riga.hidden = !si; return si; });
    const conta = new Map(posti.map(p => [p.corpo, 0]));
    for (const p of viste) conta.set(p.corpo, conta.get(p.corpo) + 1);
    for (const [corpo, n] of conta) { corpo.hidden = !!k || !n; corpo.querySelector(".somma-foglio").hidden = attivi.length > 0; }
    if (k) {
      const corpo = document.createElement("tbody");
      corpo.className = "in-ordine";
      const testo = ["nome", "genere", "chi", "regola"].includes(k), regole = JSON.parse(radice().dataset.regole), nomi = { io: radice().dataset.io, altro: radice().dataset.altro, insieme: "Tutti e due", entrata: "Entrata", incompleta: "Zz" };
      const v = p => k === "chi" ? nomi[p.dati.chi] : k === "regola" ? regole[p.dati.regola][0] : p.dati[k];
      corpo.append(...[...viste].sort((a, b) => {
        const x = v(a), y = v(b);
        if (x === null || y === null) return (x === null) - (y === null);  // chi non ha il dato resta in fondo in tutti e due i versi
        return vista.verso * (testo ? x.localeCompare(y, "it", { numeric: true }) : x < y ? -1 : x > y ? 1 : 0);
      }).map(p => p.riga));
      tabella.tHead.after(corpo);
    }
    for (const th of tabella.tHead.querySelectorAll("th")) {
      const c = th.dataset.colonna, campo = th.querySelector("input,select");
      if (c === k) th.setAttribute("aria-sort", vista.verso > 0 ? "ascending" : "descending"); else th.removeAttribute("aria-sort");
      if (campo !== document.activeElement) campo.value = vista.filtri[c] || "";
      campo.classList.toggle("attivo", !!vista.filtri[c]?.trim());
    }
    const somma = f => viste.reduce((t, p) => t + (f(p) || 0), 0), spesa = c => somma(p => p.dati.chi === "entrata" ? 0 : p.dati[c]);
    const [nome, importo, paga, , mia, sua, saldo] = radice().querySelector("#somma-visibile").children;
    nome.textContent = attivi.length ? viste.length === 1 ? "Totale della riga visibile" : `Totale delle ${viste.length} righe visibili` : radice().dataset.anno ? `Totale ${radice().dataset.anno}` : "Totale";
    importo.textContent = soldi(spesa("importo"));
    mia.textContent = soldi(spesa("mia"));
    sua.textContent = soldi(spesa("sua"));
    const parte = somma(p => p.riga.dataset.aperta === "1" ? p.dati.effetto : 0);
    saldo.textContent = segnato(somma(p => p.riga.dataset.aperta === "1" ? 0 : p.dati.effetto));
    if (parte) { const s = document.createElement("span"); s.className = "sotto-nome"; s.textContent = `${segnato(parte)} a parte`; saldo.append(s); }
    paga.textContent = "";
    const due = document.createElement("span");
    due.className = "due-paganti";
    for (const [c, classe, chi] of [["pago_io", "mia", radice().dataset.io], ["pago_altro", "sua", radice().dataset.altro]]) {
      const n = document.createElement("span"), i = document.createElement("i"), q = document.createElement("span");
      n.className = "nome-chi"; i.className = "campione " + classe; q.className = "n"; q.textContent = soldi(spesa(c));
      n.append(i, chi);
      due.append(n, q);
    }
    paga.append(due);
    radice().querySelector(".foglio tfoot").hidden = !attivi.length && !k && conta.size === 1;  // con un anno solo c'è già il suo totale
    const detto = radice().querySelector(".filtri-foglio");
    detto.hidden = !attivi.length && !k;
    detto.querySelector("p").textContent = attivi.length ? `${viste.length} ${viste.length === 1 ? "riga" : "righe"} su ${posti.length}. I totali della tabella contano solo quello che vedi; il saldo in alto conta tutto.` : "In ordine di colonna, senza la divisione per anno.";
    try { sessionStorage.setItem("resoconto", JSON.stringify(vista)); } catch { /* idem */ }
    const prime = [...tabella.querySelectorAll(".cella")].filter(x => !x.closest("tr").hidden);
    if (!prime.some(x => x.tabIndex === 0)) { for (const x of tabella.querySelectorAll(".cella")) x.tabIndex = -1; if (prime[0]) prime[0].tabIndex = 0; }
  }
  document.addEventListener("input", e => {
    const th = e.target.closest("#resoconto thead th");
    if (!th) return;
    tieni = "";
    vista.filtri[th.dataset.colonna] = e.target.value;
    mostraVista();
  });

  function prepara() {
    posti = [...radice().querySelectorAll(".foglio tbody tr[data-chiave]")].map(riga => ({ riga, corpo: riga.parentElement, fine: riga.parentElement.querySelector(".somma-foglio"), dati: JSON.parse(riga.dataset.numeri) }));
    const titoli = [...radice().querySelectorAll("thead .ordina")].map(x => x.textContent);
    for (const r of radice().querySelectorAll(".foglio tbody tr:not(.anno-foglio),.foglio tfoot tr")) {
      let i = 0;
      for (const x of r.children) { x.dataset.titolo = titoli[i]; i += x.colSpan; }
    }
    const fuori = radice().querySelector(".lista-fuori");
    if (fuori) for (const r of fuori.tBodies[0].rows) [...r.cells].forEach((x, i) => { x.dataset.titolo = fuori.tHead.rows[0].cells[i].textContent; });
    for (const t of radice().querySelectorAll("table")) t.querySelectorAll(".cella").forEach((x, i) => { x.tabIndex = i ? -1 : 0; });
    for (const el of radice().querySelectorAll("[data-nota]")) {
      el.addEventListener("pointermove", e => mostra(el, e.clientX, e.clientY));
      el.addEventListener("focus", () => { const r = el.getBoundingClientRect(); mostra(el, r.x + r.width / 2, r.y); });
      for (const fine of ["pointerleave", "blur"]) el.addEventListener(fine, () => { nota.hidden = true; });
    }
    mostraVista();
  }
  function scegli(x) {
    if (!x) return;
    for (const y of x.closest("table").querySelectorAll('.cella[tabindex="0"]')) y.tabIndex = -1;
    x.tabIndex = 0;
    x.focus();
  }
  const trova = (chiave, campo) => caselle().find(x => x.dataset.campo === campo && x.closest("tr").dataset.chiave === chiave);
  function dico(testo, guasto) {
    const e = radice().querySelector(".esito-foglio");
    e.textContent = testo;
    e.classList.toggle("guasto", !!guasto);
  }

  async function manda(dati) {
    const corpo = new FormData();
    for (const [k, v] of Object.entries({ csrf: gettone, anno: radice().dataset.anno, ...dati })) corpo.append(k, v);
    let r;
    try { r = await fetch("/casa/resoconto", { method: "POST", body: corpo, redirect: "manual" }); }
    catch { throw new Error("Il portale non risponde: la modifica non è salvata. Riprova."); }
    if (!(r.headers.get("content-type") || "").includes("json")) throw new Error("La pagina è scaduta: ricaricala e riprova.");
    const x = await r.json();
    if (!r.ok) throw new Error(x.errore);
    const conFiltri = radice().querySelector(".foglio").classList.contains("con-filtri"), foglio = radice().querySelector(".foglio"), su = foglio.scrollTop, lato = foglio.scrollLeft;
    const aperti = [...radice().querySelectorAll("details[id][open]")].map(d => d.id);
    document.getElementById("corpo-resoconto").innerHTML = x.pagina;
    for (const id of aperti) document.getElementById(id)?.setAttribute("open", "");
    const nuovo = radice().querySelector(".foglio");
    nuovo.classList.toggle("con-filtri", conFiltri);
    radice().querySelector("[data-mostra-filtri]").setAttribute("aria-expanded", conFiltri);
    nota.hidden = true;
    prepara();
    nuovo.scrollTop = su;
    nuovo.scrollLeft = lato;
    dico(x.detto);
  }

  function chiudi() {
    if (!aperta) return;
    const { x, prima } = aperta;
    aperta = null;
    x.classList.remove("scrive", "sbagliata");
    x.innerHTML = prima;
  }
  function errore(x, testo) {
    x.querySelector(".perche")?.remove();
    const s = document.createElement("span"), campo = x.querySelector("input,select");
    s.className = "perche"; s.id = "perche"; s.setAttribute("role", "alert"); s.textContent = testo;
    x.classList.add("sbagliata");
    x.append(s);
    campo.setAttribute("aria-invalid", "true"); campo.setAttribute("aria-describedby", "perche");
  }
  // `dopo` è la casella dove andare quando è salvata, come [chiave, campo].
  async function salva(dopo) {
    if (!aperta || occupato) return;
    const { x, campo, prima } = aperta, chiave = x.closest("tr").dataset.chiave, quale = campo.value, quanto = x.querySelector("label input");
    if (quale === x.dataset.valore && !quanto) { chiudi(); if (dopo) scegli(trova(...dopo)); return; }
    occupato = true;
    tieni = chiave;  // la riga appena corretta resta in vista anche se non passa più il filtro
    x.classList.add("salva");
    dico("Salvo…");
    try {
      await manda({ azione: "cambia", chiave, campo: x.dataset.campo, valore: quale, quanto: quanto ? quanto.value : "" });
      aperta = null;
      if (dopo) scegli(trova(...dopo));
    } catch (e) {
      x.classList.remove("salva");
      dico("Non salvato", true);
      if (aperta) { aperta.prima = prima; errore(x, e.message); }
    }
    occupato = false;
  }
  const qui = x => [x.closest("tr").dataset.chiave, x.dataset.campo];

  function apri(x, scritto) {
    if (occupato || aperta?.x === x) return;
    if (aperta) return salva(qui(x)).then(() => {});
    scegli(x);
    nota.hidden = true;
    const tipo = x.dataset.campo, r = radice().dataset, scelte = tipo === "pagata" ? [["io", r.io], ["altro", r.altro], ["meta", "Metà a testa"], ["insieme", "Tutti e due, altri importi"]] : tipo === "genere" ? JSON.parse(r.generi).map(g => [g, g])
      : tipo === "regola" ? [...JSON.parse(x.dataset.scelte), "mano"].map(k => [k, k === "mano" ? "Scrivo io la quota" : JSON.parse(r.regole)[k][0]]) : null;
    const campo = document.createElement(scelte ? "select" : "input"), prima = x.innerHTML;
    x.textContent = "";
    if (scelte) {
      if (!scelte.some(s => s[0] === x.dataset.valore)) scelte.unshift(["", "Scegli"]);
      let dove = campo;
      if (x.dataset.avviso) { dove = document.createElement("optgroup"); dove.label = x.dataset.avviso; campo.append(dove); }  // nell'elenco aperto l'avviso si legge prima di scegliere
      for (const [v, t] of scelte) dove.append(new Option(t, v, false, v === x.dataset.valore));
    } else {
      campo.type = tipo === "data" ? "date" : "text";
      if (["importo", "mia", "sua"].includes(tipo)) campo.inputMode = "decimal";
      if (tipo === "anno") { campo.inputMode = "numeric"; campo.maxLength = 4; }
      campo.value = scritto ?? x.dataset.valore;
    }
    campo.setAttribute("aria-label", x.dataset.titolo + ", " + (x.closest("tr").querySelector(".testo")?.textContent || x.dataset.valore));
    x.classList.add("scrive");
    x.append(campo);
    if (x.dataset.avviso) {
      const s = document.createElement("span");
      s.className = "avvisa"; s.id = "avvisa"; s.textContent = x.dataset.avviso;
      x.append(s);
      campo.setAttribute("aria-describedby", "avvisa");
    }
    aperta = { x, campo, prima };
    campo.focus();
    if (scelte) {
      try { campo.showPicker(); } catch { /* si apre con un altro clic */ }
      campo.addEventListener("change", () => {
        if (campo.value === "insieme") return insieme(x);
        if (tipo === "regola" && campo.value === "mano") { const [chiave] = qui(x); chiudi(); return apri(trova(chiave, "mia")); }
        if (campo.value) salva(qui(x));
      });
      if (campo.value === "insieme") insieme(x);
    } else if (scritto === undefined && campo.type === "text") campo.select();
  }
  function insieme(x) {
    if (x.querySelector("label")) return;
    const l = document.createElement("label"), i = document.createElement("input");
    i.inputMode = "decimal";
    i.value = x.closest("tr").dataset.chi === "insieme" ? x.closest("tr").dataset.suo : "50%";
    l.append(`Quanto ha pagato ${radice().dataset.altro}`, i);
    x.append(l);
    i.focus();
    i.select();
  }

  let daTogliere = null;
  function chiediTogli(b) {
    const riga = b.closest("tr"), dati = JSON.parse(riga.dataset.numeri), r = radice().dataset, d = document.getElementById("conferma-togli"), aperta_ = riga.dataset.aperta === "1", n = dati.effetto || 0;
    const deve = x => x ? `${x > 0 ? r.io : r.altro} deve a ${x > 0 ? r.altro : r.io} CHF ${soldi(Math.abs(x))}` : "siete in pari";
    const prima = +r.saldo + (aperta_ ? +r.aperto : 0);
    daTogliere = b;
    d.querySelector(".che").textContent = `${dati.nome}, CHF ${soldi(dati.importo)}`;
    d.querySelector(".effetto").textContent = !n ? "Il saldo non cambia." : `${aperta_ ? "Il saldo non cambia. Contando anche le fatture non ancora nel saldo, adesso" : "Adesso"} ${deve(prima)}. Dopo ${deve(prima - n)}.`;
    d.showModal();
  }

  function vicina(x, giu, lato) {
    if (lato) { const riga = [...x.closest("tr").querySelectorAll(".cella")]; return riga[riga.indexOf(x) + lato]; }
    const righe = [...x.closest("table").querySelectorAll("tr[data-chiave]")].filter(r => !r.hidden && !r.parentElement.hidden && r.querySelector(".cella"));
    for (let i = righe.indexOf(x.closest("tr")) + giu; righe[i]; i += giu) { const y = righe[i].querySelector(`.cella[data-campo="${x.dataset.campo}"]`); if (y) return y; }
  }
  document.addEventListener("click", async e => {
    const ordina = e.target.closest("#resoconto .ordina");
    if (ordina) {
      const c = ordina.closest("th").dataset.colonna, numero = !["nome", "genere", "chi", "regola"].includes(c), primo = numero ? -1 : 1;
      tieni = "";
      if (vista.colonna !== c) Object.assign(vista, { colonna: c, verso: primo });
      else if (vista.verso === primo) vista.verso = -primo;
      else vista.colonna = "";
      return mostraVista();
    }
    if (e.target.closest("#resoconto [data-pulisci]")) { tieni = ""; vista = { filtri: {}, colonna: "", verso: 1 }; return mostraVista(); }
    const pdf = e.target.closest("#resoconto [data-pdf]");
    if (pdf && !radice().querySelector(".filtri-foglio").hidden) {  // con un filtro o un ordine si esporta quello che si vede
      e.preventDefault();
      const corpo = new FormData();
      corpo.append("csrf", gettone);
      corpo.append("anno", radice().dataset.anno);
      corpo.append("chiavi", JSON.stringify([...radice().querySelectorAll(".foglio tr[data-chiave]")].filter(r => !r.hidden && !r.parentElement.hidden).map(r => r.dataset.chiave)));
      dico("Preparo il PDF…");
      try {
        const r = await fetch(pdf.pathname, { method: "POST", body: corpo, redirect: "manual" });
        if (!r.ok) throw new Error((r.headers.get("content-type") || "").includes("json") ? (await r.json()).errore : "La pagina è scaduta: ricaricala e riprova.");
        const a = document.createElement("a");
        a.href = URL.createObjectURL(await r.blob());
        a.download = "Spese della casa, righe scelte.pdf";
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
        dico("PDF scaricato");
      } catch (x) { dico(x instanceof TypeError ? "Il portale non risponde. Riprova." : x.message, true); }
      return;
    }
    const mostra_ = e.target.closest("#resoconto [data-mostra-filtri]");
    if (mostra_) { mostra_.setAttribute("aria-expanded", radice().querySelector(".foglio").classList.toggle("con-filtri")); return; }
    if (e.target.closest('#resoconto [href="#fuori"]')) document.getElementById("fuori").open = true;
    if (e.target.closest("[data-lascia]")) return document.getElementById("conferma-togli").close();
    let b = e.target.closest("#resoconto [data-azione]");
    if (b?.dataset.azione === "togli") return chiediTogli(b);
    if (e.target.closest("[data-conferma]")) { b = daTogliere; document.getElementById("conferma-togli").close(); }
    if (b) {
      if (occupato) return;
      chiudi();
      occupato = true;
      try { await manda({ azione: b.dataset.azione, chiave: b.dataset.azione === "aggiungi" ? document.getElementById("vecchia").value : b.closest("[data-chiave]")?.dataset.chiave || "" }); }
      catch (x) { dico(x.message, true); }
      occupato = false;
      return;
    }
    const x = e.target.closest("#resoconto .cella");
    if (x && !e.target.closest("a,button")) apri(x);
    else if (!x && aperta) salva();
  });
  document.addEventListener("focusout", () => setTimeout(() => {
    if (aperta && !occupato && document.hasFocus() && !aperta.x.contains(document.activeElement) && !aperta.x.classList.contains("sbagliata")) salva();
  }));
  document.addEventListener("keydown", e => {
    const x = e.target.closest?.("#resoconto .cella");
    if (!x || e.target.closest("a,button")) return;
    if (aperta?.x === x) {
      if (e.key === "Escape") { e.preventDefault(); chiudi(); dico("Lasciato com'era"); scegli(x); }
      else if (e.key === "Enter" && !(e.target.tagName === "SELECT" && !x.querySelector("label"))) { e.preventDefault(); salva(qui(vicina(x, e.shiftKey ? -1 : 1) || x)); }
      else if (e.key === "Tab" && !(e.target.tagName === "SELECT" && x.querySelector("label") && !e.shiftKey)) { e.preventDefault(); salva(qui(vicina(x, 0, e.shiftKey ? -1 : 1) || x)); }
      return;
    }
    const passo = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (passo) { e.preventDefault(); scegli(vicina(x, ...passo)); }
    else if (e.key === "Enter" || e.key === "F2") { e.preventDefault(); apri(x); }
    else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey && e.key !== " " && !["pagata", "genere", "data", "regola"].includes(x.dataset.campo)) { e.preventDefault(); apri(x, e.key); }
    else if (e.key === "z" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); radice().querySelector('[data-azione="annulla"]:not(:disabled)')?.click(); }
  });
  prepara();
})();
