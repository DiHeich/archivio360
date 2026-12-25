"""Scarica da mySES le fatture nuove e i consumi di tutto lo stabile, una volta alla settimana o quando dice l'utente. Legge soltanto: non apre pagine di pagamento, dati cliente o lettura contatore.

Uso:  python myses.py            un giro, se è il momento scelto nelle impostazioni
      python myses.py ora        un giro subito
      python myses.py collega    chiede e-mail e password, le mette in Gestione credenziali di Windows e fa la prima prova
      python myses.py controlla  apre solo la pagina d'ingresso, senza credenziali
      python myses.py scollega   toglie e-mail e password

Se l'accesso non riesce si ferma e non riprova più da solo: troppi tentativi bloccherebbero il conto. Riparte con «collega».
"""
import base64
import getpass
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import casa_comune
import comune
import segreti_windows

DATI = Path(__file__).resolve().parents[1] / "dati"
POSTA = Path(os.environ.get("SCANSIONI_CARTELLA") or Path(__file__).resolve().parents[2] / "scansione") / "posta"
CREDENZIALE = "Portale Archivio360 - mySES"
SITO = "https://my.ses.ch"
# Il programma che guida il browser: versione fissa, scaricata dal registro npm e controllata prima di ogni uso.
VERSIONE = "0.45.1"
PACCO = f"https://registry.npmjs.org/@agent-browser/cli-win32-x64-msvc/-/cli-win32-x64-msvc-{VERSIONE}.tgz"
PACCO_SHA512 = "9sarQzsBXqY5RqMi1ub+8IdPe6vHQMH9WaLEr3LQt2hnddsIV81EKLtXkhriAH9NbA36OWk4kb7VgTu9zs2Ydw=="
SHA256 = "a90d64f8b010b0fcba570b4835ccbf8e5b6ca3b0ac9bc325ecb03fa96b19fa29"
CHROME = [Path(os.environ.get(k, "C:/")) / "Google/Chrome/Application/chrome.exe" for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]


class NonAperto(Exception):
    """La pagina d'ingresso non è arrivata. La password non è stata scritta, quindi si può riprovare senza rischi."""


class Fermo(Exception):
    """L'accesso non è riuscito: non si riprova finché l'utente non ricollega."""


class Guasto(Exception):
    """Qualcosa non va, ma l'accesso no: si riprova al prossimo giro."""


# ---------- il programma del browser ----------
def programma():
    exe = DATI / "strumenti" / f"agent-browser-{VERSIONE}.exe"
    if not exe.is_file():
        with urllib.request.urlopen(PACCO, timeout=120) as r:
            pacco = r.read(80_000_000)
        if base64.b64encode(hashlib.sha512(pacco).digest()).decode() != PACCO_SHA512:
            raise Guasto("Il programma scaricato non è quello previsto: non lo uso")
        with tarfile.open(fileobj=io.BytesIO(pacco)) as t:
            dati = t.extractfile("package/bin/agent-browser.exe").read()
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(dati)
    if hashlib.sha256(exe.read_bytes()).hexdigest() != SHA256:
        raise Guasto("Il programma del browser è cambiato: non lo uso")
    return exe


class Browser:
    """Un Chrome vuoto, che può aprire solo il sito indicato e alla chiusura non lascia niente."""

    def __init__(self, sito=SITO, visibile=False):
        chrome = next((p for p in CHROME if p.is_file()), None)
        if not chrome:
            raise Guasto("Serve Google Chrome su questo PC")
        self.motivo = ""
        self.exe, self.lavoro = programma(), tempfile.TemporaryDirectory(prefix="myses-", ignore_cleanup_errors=True)
        regole = Path(self.lavoro.name) / "regole.json"
        regole.write_text(json.dumps({"default": "deny", "allow": ["navigate", "click", "fill", "wait", "get", "eval", "network"]}))
        (config := Path(self.lavoro.name) / "vuoto.json").write_text("{}")
        self.ambiente = {k: v for k, v in os.environ.items() if not k.upper().startswith(("AGENT_BROWSER", "AI_GATEWAY"))} | {
            "AGENT_BROWSER_SESSION": f"myses-{os.getpid()}", "AGENT_BROWSER_NAMESPACE": "portale-myses", "AGENT_BROWSER_CONFIG": str(config), "AGENT_BROWSER_EXECUTABLE_PATH": str(chrome),
            "AGENT_BROWSER_ALLOWED_DOMAINS": re.sub(r"^https?://|[:/].*$", "", sito.split("://")[1]), "AGENT_BROWSER_ACTION_POLICY": str(regole), "AGENT_BROWSER_NO_VERSION_CHECK": "1",
            "AGENT_BROWSER_IDLE_TIMEOUT_MS": "300000", "TEMP": self.lavoro.name, "TMP": self.lavoro.name} | ({"AGENT_BROWSER_HEADED": "true"} if visibile else {})

    def fai(self, *comandi, secondi=90):
        """Manda i comandi dallo standard input, così niente compare tra i processi. In caso di errore dice solo quale passo, mai con quali valori."""
        try:
            r = subprocess.run([str(self.exe), "batch", "--json", "--omit-command", "--bail"], input=json.dumps(comandi), capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=secondi, env=self.ambiente, cwd=self.lavoro.name, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            esiti = json.loads(r.stdout[r.stdout.index("["):])
        except (subprocess.TimeoutExpired, ValueError) as e:
            self.motivo = type(e).__name__
            raise Guasto(f"Il browser non risponde al passo «{comandi[0][0]}»") from None
        for comando, e in zip(comandi, esiti):
            if not e.get("success"):
                self.motivo = str(e.get("error") or "")[:200]
                raise Guasto(f"Il passo «{comando[0]}» non è riuscito")
        return [e.get("result") or {} for e in esiti]

    def js(self, codice, secondi=90):
        r = self.fai(["eval", codice], secondi=secondi)[0]
        return r.get("result") if isinstance(r, dict) else r

    def aspetta(self, codice, secondi=30):
        fine = time.monotonic() + secondi
        while time.monotonic() < fine:
            try:
                if x := self.js(codice):
                    return x
            except Guasto:  # la pagina sta cambiando
                pass
            time.sleep(1)
        return None

    def chiudi(self):
        try:
            subprocess.run([str(self.exe), "close"], capture_output=True, timeout=30, env=self.ambiente, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (subprocess.TimeoutExpired, OSError):
            pass
        corsa = Path.home() / ".agent-browser" / "namespaces" / "portale-myses" / "run"
        nome = self.ambiente["AGENT_BROWSER_SESSION"]
        if (f := corsa / f"{nome}.pid").is_file() and (pid := f.read_text().strip()).isdigit():  # se non si è chiuso da solo, chiude lui e il suo Chrome
            vivo = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            if self.exe.name.lower()[:20] in vivo.lower():
                subprocess.run(["taskkill", "/T", "/F", "/PID", pid], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for f in corsa.glob(f"{nome}.*"):
            f.unlink(missing_ok=True)
        for _ in range(20):  # Chrome lascia i file un momento dopo essersi chiuso; dentro c'è la sessione, quindi non devono restare
            self.lavoro.cleanup()
            if not Path(self.lavoro.name).exists():
                break
            time.sleep(.5)


# ---------- mySES ----------
DOVE = """(() => { const u = location.href, c = document.querySelector('#PASSWORD');
  if (document.readyState !== 'complete') return '';
  if (c && c.offsetParent) return 'ingresso';
  if (/:(HOME|1):/.test(u) || document.querySelector('a[href*=":120:"]')) return 'dentro';
  return 'altro'; })()"""


def entra(b, utente, password, sito=SITO):
    """Un solo tentativo. Restituisce il numero della sessione."""
    try:
        b.fai(["open", sito], ["wait", "#PASSWORD"])
    except Guasto:
        raise NonAperto(b.motivo) from None  # qui la password non è ancora stata scritta: il motivo si può mostrare
    try:
        b.fai(["fill", "#USERNAME", utente], ["fill", "#PASSWORD", password], ["click", "#ACCEDI"])
        time.sleep(3)
        dove = b.aspetta(f"(() => {{ const d = {DOVE}; return d === 'dentro' || d === 'altro' ? d : '' }})()", 25)
    except Guasto:
        raise Fermo("L'accesso a mySES si è interrotto dopo aver scritto la password. Mi fermo: prova tu sul sito, poi apri «Collega mySES»") from None
    if dove is None:
        raise Fermo("mySES non ha accettato e-mail e password. Mi fermo per non bloccare il conto: controllale sul sito, poi apri «Collega mySES»")
    if dove == "altro":
        raise Fermo("Dopo la password mySES mostra una pagina che non conosco, forse chiede un codice o una conferma. Mi fermo: entra tu una volta sul sito, poi apri «Collega mySES»")
    n = b.js("document.querySelector('#pInstance')?.value || (location.href.match(/f\\?p=\\d+:[^:]*:(\\d+)/) || [])[1] || ''")
    if not re.fullmatch(r"\d+", str(n or "")):
        raise Guasto("mySES non dice il numero della sessione")
    return str(n)


def pagina(b, sessione, numero):
    b.js(f"location.href = location.pathname + '?p=100:{numero}:{sessione}'; 1")
    time.sleep(1)
    if not b.aspetta(f"document.readyState === 'complete' && typeof apex === 'object' && document.querySelector('#pFlowStepId')?.value === '{numero}'", 40):
        raise Guasto(f"La pagina {numero} di mySES non si apre, o è cambiata")


# L'impianto scelto si legge da quello che il campo mostra: il suo valore interno è un codice contratto, diverso dal numero d'impianto.
SCELTO = r"""(() => { const c = document.querySelector('#P120_CONTRACT_NUM'); if (!c) return ''; const s = c.closest('[id$="_CONTAINER"]') || c.parentElement;
  const t = [c.value, c.selectedOptions?.[0]?.text, ...[...s.querySelectorAll('input:not([type=hidden])')].map(x => x.value), s.innerText];
  return document.readyState === 'complete' && t.map(x => (/\b\d{10}\b/.exec(x || '') || [])[0]).find(Boolean) || '' })()"""
# Le voci dell'elenco sono i testi con un numero d'impianto comparsi dopo l'apertura: così non serve sapere com'è fatto il riquadro.
VISIBILI = r"""const testi = () => [document, ...[...document.querySelectorAll('iframe')].map(f => { try { return f.contentDocument } catch { return null } })].filter(Boolean)
  .flatMap(d => [...d.querySelectorAll('body *')]).filter(e => !/^(SCRIPT|STYLE|OPTION)$/.test(e.tagName) && e.getClientRects().length && /\b\d{10}\b/.test(e.textContent) && ![...e.children].some(f => /\b\d{10}\b/.test(f.textContent)));"""
RICORDA = "(() => { " + VISIBILI + " window.portalePrima = new Set(testi()); return !!document.querySelector('#P120_CONTRACT_NUM_lov_btn') })()"
VOCI = "(() => { " + VISIBILI + r""" if (!window.portalePrima) return ''; const s = new Set(testi().filter(e => !window.portalePrima.has(e)).map(e => /\b\d{10}\b/.exec(e.textContent)[0])); return s.size ? JSON.stringify([...s]) : '' })()"""
SCEGLI = "(n => { " + VISIBILI + """ const e = testi().find(x => !window.portalePrima.has(x) && x.textContent.includes(n)); if (!e) return ''; if (e.ownerDocument !== document) { e.click(); return 'fatto' } e.id ||= 'portale-voce'; return e.id })"""
RIGHE = r"""JSON.stringify([...document.querySelectorAll('tr')].filter(r => !r.querySelector('tr')).map(r => ({testo: r.innerText.replace(/\s+/g, ' ').trim(), via: [...r.querySelectorAll('a[href]')].map(a => a.getAttribute('href')).find(h => h.startsWith('f?p')) || ''})).filter(r => r.via && /\d\d\.\d\d\.\d{4}/.test(r.testo)))"""
PRENDI = """(async via => { const r = await fetch(via, {credentials: 'same-origin'}); if (!r.ok) return ''; const d = new Uint8Array(await r.arrayBuffer()); if (d.length > 20e6) return '';
  let s = ''; for (let i = 0; i < d.length; i += 32768) s += String.fromCharCode(...d.subarray(i, i + 32768)); return btoa(s) })"""


def apri_elenco(b):
    """I numeri d'impianto dell'elenco della pagina delle fatture. Lascia l'elenco aperto."""
    if not b.js(RICORDA):
        raise Guasto("Nella pagina delle fatture non trovo il bottone degli impianti")
    for apre in (lambda: b.fai(["click", "#P120_CONTRACT_NUM_lov_btn"]), lambda: b.js("document.querySelector('#P120_CONTRACT_NUM_lov_btn').click(); 1")):
        try:
            apre()
        except Guasto:
            continue
        if voci := b.aspetta(VOCI, 10):
            time.sleep(1)  # le voci possono arrivare un po' alla volta
            return json.loads(b.js(VOCI) or voci)
    raise Guasto("Nella pagina delle fatture non trovo l'elenco degli impianti")


def scegli(b, impianto):
    id_ = b.js(f"{SCEGLI}({json.dumps(impianto)})")
    if not id_:
        raise Guasto("Non riesco a scegliere l'impianto")
    if id_ != "fatto":
        b.fai(["click", f'[id="{id_}"]'])
    # la scelta ricarica la pagina: si va avanti solo quando il campo mostra l'impianto nuovo e la pagina è un'altra
    if not b.aspetta(f"!window.portalePrima && {SCELTO} === {json.dumps(impianto)} && typeof apex === 'object'", 40):
        raise Guasto("mySES non ha cambiato impianto")


def fatture(b, sessione, viste, tieni):
    """Passa a `tieni` (impianto, testo della riga, impronta, PDF) delle righe mai viste, un impianto alla volta. `viste` sono le impronte già scaricate."""
    def leggi(impianto):
        nuove = []
        for r in json.loads(b.js(RIGHE) or "[]"):
            if (chi := riga(impianto, r["testo"])) in viste:
                continue
            pdf = base64.b64decode(b.js(f"{PRENDI}({json.dumps(r['via'])})", secondi=120) or "")
            if not pdf.startswith(b"%PDF"):
                raise Guasto("Una fattura di mySES non è un PDF")
            nuove.append((impianto, r["testo"], chi, pdf))
        tieni(nuove)

    pagina(b, sessione, 120)
    primo = b.aspetta(SCELTO, 20)  # la pagina si apre con un impianto già scelto
    if primo:
        leggi(primo)
    for i, impianto in enumerate(x for x in apri_elenco(b) if x != primo):
        if i:
            apri_elenco(b)
        scegli(b, impianto)
        leggi(impianto)


def riga(impianto, testo):
    """L'impronta di una riga dell'elenco: impianto, date e numeri lunghi. Lo stato del pagamento cambia e non conta."""
    return hashlib.sha256(" ".join([impianto, *re.findall(r"\d\d\.\d\d\.\d{4}|\b\d{8,}\b", testo)]).encode()).hexdigest()[:20]


# Il file può nascere nella pagina, arrivare inviando il modulo o da un indirizzo. Nei primi due casi lo prende la pagina; il modulo parte una volta sola, con gli stessi dati.
TIENI = """(() => { if (window.portaleFile !== undefined) return true; window.portaleFile = null; window.portaleAltro = '';
  const crea = URL.createObjectURL.bind(URL); URL.createObjectURL = x => { if (x instanceof Blob) window.portaleFile = x; return crea(x) };
  const manda = async (f, chi) => { try { const d = new FormData(f); if (chi?.name) d.append(chi.name, chi.value);
    const via = new URL(f.getAttribute('action') || location.href, location.href), post = (f.getAttribute('method') || 'get').toLowerCase() === 'post';
    if (!post) via.search = new URLSearchParams(d); const r = await fetch(via, {credentials: 'same-origin', ...(post ? {method: 'POST', body: f.enctype === 'multipart/form-data' ? d : new URLSearchParams(d)} : {})});
    const tipo = r.headers.get('content-type') || ''; if (r.ok && (/attachment/i.test(r.headers.get('content-disposition') || '') || /csv|octet/i.test(tipo))) window.portaleFile = await r.blob(); else window.portaleAltro = r.status + ' ' + tipo } catch (e) { window.portaleAltro = e.name } };
  HTMLFormElement.prototype.submit = function () { manda(this) };
  window.addEventListener('submit', e => { if (!e.defaultPrevented) { e.preventDefault(); manda(e.target, e.submitter) } }); return true })()"""
TENUTO = """(async () => { const x = window.portaleFile; if (!x) return window.portaleAltro ? '!' + window.portaleAltro : ''; const d = new Uint8Array(await x.arrayBuffer()); let s = ''; for (let i = 0; i < d.length; i += 32768) s += String.fromCharCode(...d.subarray(i, i + 32768)); return btoa(s) })()"""


def scarica(b, bottone):
    """Il file che un bottone fa scaricare. agent-browser 0.45.1 su Windows annulla gli scarichi: qui il file lo prende la pagina stessa, con la stessa richiesta."""
    b.js(TIENI)
    b.fai(["network", "requests", "--clear"])  # toglie dal registro del browser quello che c'era prima, ingresso compreso
    b.fai(["click", bottone])
    fine = time.monotonic() + 60
    while time.monotonic() < fine:
        time.sleep(1)
        if t := b.js(TENUTO):
            if t.startswith("!"):
                b.motivo = t[1:100]
                raise Guasto("mySES ha risposto con una pagina invece del file dei consumi")
            return base64.b64decode(t)
        for r in reversed(b.fai(["network", "requests"])[0].get("requests", [])):
            capi = {k.lower(): str(v).lower() for k, v in (r.get("responseHeaders") or {}).items()}
            if not r.get("postData") and ("attachment" in capi.get("content-disposition", "") or "csv" in capi.get("content-type", "")):
                if dati := base64.b64decode(b.js(f"{PRENDI}({json.dumps(r['url'])})", secondi=120) or ""):
                    return dati
                raise Guasto("mySES non ha dato il file dei consumi")
    raise Guasto("Il file dei consumi di mySES non è arrivato")


FORMA = r"""(() => { const n = s => String(s).replace(/\d{5,}/g, '#').slice(0, 90); return [location.pathname, document.title.length, document.querySelector('#pFlowStepId')?.value, ...[...document.querySelectorAll('button, input, select, iframe, form, [role=dialog], [class*=opup], [class*=ialog]')].slice(0, 250)
  .map(e => [e.tagName, n(e.id), e.type || '', n(e.getAttribute('class') || ''), e.getClientRects().length ? 'visibile' : ''].join(' '))].join('\n') })()"""


def annota(b, passo, errore):
    """Se un passo non riesce segna com'è fatta la pagina: nomi e tipi dei campi, mai testi, valori o numeri lunghi."""
    try:
        forma = b.js(FORMA)
    except Guasto:
        forma = "la pagina non risponde"
    with (DATI / "myses_pagina.txt").open("a", encoding="utf-8") as f:
        f.write(f"== {passo}: {errore} ({b.motivo})\n{forma}\n")


def consumi(b, sessione, numero, dal, al):
    """Il CSV di una pagina dei consumi, tra due date."""
    pagina(b, sessione, numero)
    for campo, giorno in (("FROM", dal), ("TO", al)):
        if not b.js(f"(() => {{ if (!document.getElementById('P{numero}_DATE_{campo}')) return false; const x = apex.item('P{numero}_DATE_{campo}'); x.setValue('{giorno:%d.%m.%Y}'); return true }})()"):
            raise Guasto("Nella pagina dei consumi non trovo le date")
    if not b.js("(() => { const x = [...document.querySelectorAll('button, a')].find(e => e.offsetParent && /scaricare dati/i.test(e.innerText)); if (!x) return false; x.id = 'portale-scarica'; return true })()"):
        raise Guasto("Nella pagina dei consumi non trovo «Scaricare dati»")
    dati = scarica(b, "#portale-scarica")
    if not dati.lstrip(b"\xef\xbb\xbf").lower().startswith(b"data;consumi"):
        raise Guasto("Il file dei consumi di mySES ha una forma nuova")
    return dati


# ---------- il lotto per lo scanner ----------
def _testo(pdf):
    import pymupdf
    with pymupdf.open(stream=pdf) as d:
        return " ".join(p.get_text() for p in d), len(d)


def gia_consegnate(posta):
    """I numeri delle fatture di SES già in un lotto."""
    numeri = set()
    for f in posta.glob("*ses*/elenco.json"):
        numeri |= set(re.findall(r"fattura (\d{8,})", f.read_text("utf-8")))
    return numeri


def consegna(nuove, posta=None):
    """Mette le fatture nuove in un lotto per lo scanner. Restituisce quante."""
    posta = posta or POSTA
    note, voci, file = gia_consegnate(posta), [], {}
    for impianto, testo_riga, _, pdf in nuove:
        testo, pagine = _testo(pdf)
        numero = next(iter(re.findall(r"[Ff]attura(?:\s+(?:n\.?|nr\.?|numero))?\s*:?\s*(\d{12})\b", testo) or re.findall(r"\b(\d{12})\b", testo)), "")
        if numero and numero in note:
            continue
        note.add(numero)
        date_ = re.findall(r"\d\d\.\d\d\.\d{4}", testo_riga)
        giorno = datetime.strptime(date_[0], "%d.%m.%Y").date() if date_ else date.today()
        sha = hashlib.sha256(pdf).hexdigest()
        genere = "Fattura produzione energia" if "produzione" in testo.lower() else "Fattura energia elettrica"
        file[f"POSTA-{sha[:12]}.pdf"] = pdf
        voci.append({"file": f"POSTA-{sha[:12]}.pdf", "sha256": sha, "originale": None, "nome_originale": f"mySES-{impianto}-{giorno}.pdf", "data_messaggio": f"{giorno}T00:00:00Z",
                     "mittente": "Società Elettrica Sopracenerina SES (portale mySES)", "oggetto": f"{genere}, impianto {impianto}" + (f", fattura {numero}" if numero else ""),
                     "possibile_doppione": None, "piu_documenti": False, "pagine": pagine})
    if not voci:
        return 0
    n = 1 + max([int(m[1]) for p in posta.iterdir() if (m := re.fullmatch(r"portale-ses-(\d+)", p.name))], default=0)
    prima, dopo = posta / f".portale-ses-{n}", posta / f"portale-ses-{n}"
    prima.mkdir()
    for nome, pdf in file.items():
        (prima / nome).write_bytes(pdf)
    (prima / "NOTE.md").write_text(f"# Lotto {dopo.name}: note per lo scanner\n\n{len(voci)} fatture nuove, scaricate da sole da mySES il {date.today():%d.%m.%Y}. Confrontare il numero di fattura con l'archivio prima di archiviare.\n", "utf-8")
    (prima / "elenco.json").write_text(json.dumps({"lotto": dopo.name, "creato_il": str(date.today()), "casella": "portale mySES (my.ses.ch)", "documenti": voci}, ensure_ascii=False, indent=1), "utf-8")
    prima.rename(dopo)  # lo scanner lo vede solo quando è completo
    return len(voci)


# ---------- il giro ----------
def stato(nuovo=None):
    f = DATI / "myses.json"
    s = json.loads(f.read_text("utf-8")) if f.is_file() else {}
    if nuovo is not None:
        s |= nuovo
        f.parent.mkdir(exist_ok=True)
        (t := f.with_suffix(".tmp")).write_text(json.dumps(s, ensure_ascii=False), "utf-8")
        t.replace(f)
    return s


def manda_consumi(dati, nome):
    import httpx
    chiave = (DATI.parent / "segreti" / "chiave_pc").read_text().strip()
    r = httpx.post(os.environ.get("PORTALE_INDIRIZZO", "http://127.0.0.1:8411") + "/api/pc/casa/file", files={"file": (nome, dati)}, headers={"Authorization": f"Bearer {chiave}"}, timeout=120)
    r.raise_for_status()
    if not (e := r.json().get("esito")):
        raise Guasto("Il portale non ha accettato i consumi")
    return e


def apri(utente, password, sito=SITO, visibile=False):
    """(browser, sessione). Se la pagina d'ingresso non si apre riprova con un Chrome nuovo; dopo aver scritto la password mai."""
    for volta in range(3):
        b = Browser(sito, visibile)
        try:
            return b, entra(b, utente, password, sito)
        except NonAperto as e:
            b.chiudi()
            print(f"La pagina d'ingresso non si è aperta, tentativo {volta + 1} di 3: {e}")
            if volta == 2:
                raise
            time.sleep(5)
        except BaseException:
            b.chiudi()
            raise


def controlla(sito=SITO):
    """Apre solo la pagina d'ingresso, senza credenziali: dice se il collegamento da questo PC funziona."""
    b = Browser(sito)
    try:
        b.fai(["open", sito], ["wait", "#PASSWORD"])
        return bool(b.js("!!document.querySelector('#USERNAME') && !!document.querySelector('#ACCEDI')"))
    except Guasto as e:
        print(e, b.motivo)
        return False
    finally:
        b.chiudi()


def giro(utente, password, sito=SITO, visibile=False, manda=manda_consumi, oggi=None, cosa=("fatture", "consumi")):
    """Fatture nuove e consumi dall'inizio del mese scorso. Restituisce la frase da mostrare."""
    oggi, s = oggi or date.today(), stato()
    b, sessione = apri(utente, password, sito, visibile)
    viste, nuove, consegnate, guasti = set(s.get("viste", [])), [], [], []

    def scarica_fatture():
        try:
            fatture(b, sessione, viste, nuove.extend)
        finally:  # quelle arrivate si consegnano anche se il resto non riesce
            consegnate.append(consegna(nuove))
            stato({"viste": sorted(viste | {x[2] for x in nuove})})

    dal = (oggi.replace(day=1) - timedelta(1)).replace(day=1)
    passi = [("fatture", scarica_fatture)] * ("fatture" in cosa) + [
        (nome, lambda numero=numero, nome=nome: manda(consumi(b, sessione, numero, dal, oggi), f"ses-{nome}-{dal}_{oggi}.csv")) for numero, nome in ((221, "consumo"), (230, "immissione")) if "consumi" in cosa]
    try:
        (DATI / "myses_pagina.txt").unlink(missing_ok=True)
        for passo, fai in passi:  # un passo che non riesce non ferma gli altri
            try:
                fai()
            except Guasto as e:
                guasti.append(str(e))
                annota(b, passo, e)
            except Exception as e:  # solo il tipo: il testo potrebbe contenere dati
                guasti.append(f"Il passo «{passo}» si è interrotto ({type(e).__name__})")
                annota(b, passo, type(e).__name__)
    finally:
        b.chiudi()
    n = sum(consegnate)
    if guasti:
        fatto = f"{n} fatture nuove per lo scanner. " if n else ""
        raise Guasto(fatto + ". ".join(dict.fromkeys(guasti)))
    trovate = f"{'Nessuna fattura nuova' if not n else '1 fattura nuova per lo scanner' if n == 1 else f'{n} fatture nuove per lo scanner'}."
    return " ".join([trovate] * ("fatture" in cosa) + ["Consumi aggiornati."] * ("consumi" in cosa))


def prova(forza=False, visibile=False):
    s, chiama, adesso = stato(), comune.portale(), datetime.now(timezone.utc)
    if s.get("fermo"):
        if forza:
            chiama("/api/pc/casa/giro", {"fonte": "myses", "errore": s["fermo"], "rinnova": True})
        return None
    if not (c := segreti_windows.leggi(CREDENZIALE)):
        if forza:
            chiama("/api/pc/casa/giro", {"fonte": "myses", "errore": "mySES non è collegato: sul PC apri «Collega mySES»"})
        return None
    try:
        x = casa_comune.scelte(chiama, "myses")
    except (OSError, ValueError, KeyError) as e:
        return print("Il portale non risponde:", type(e).__name__)
    if not casa_comune.tocca(x, forza, datetime.fromisoformat(s["ultimo"]).timestamp() if s.get("ultimo") else 0, adesso.timestamp()):
        return None
    stato({"ultimo": adesso.isoformat()})  # prima di provare: anche un giro interrotto conta
    try:
        esito = {"esito": giro(*c, visibile=visibile, cosa=x["cosa"])}
    except Fermo as e:
        stato({"fermo": str(e)})
        esito = {"errore": str(e), "rinnova": True}
    except NonAperto as e:
        stato({"ultimo": (adesso - timedelta(hours=x["ogni"] - 24)).isoformat()})
        esito = {"errore": f"La pagina d'ingresso di mySES non si è aperta in tre tentativi ({e}). Non ho scritto la password. Riprovo domani, oppure premi «Aggiorna ora»."}
    except Guasto as e:
        esito = {"errore": f"{e}. Ci riprovo da solo al prossimo giro, oppure premi «Aggiorna ora»."}
    except Exception as e:  # mai il testo dell'errore: potrebbe contenere dati della pagina
        esito = {"errore": f"Il giro su mySES si è interrotto ({type(e).__name__}). Ci riprovo da solo al prossimo giro, oppure premi «Aggiorna ora»."}
    print(esito.get("esito") or esito["errore"])
    chiama("/api/pc/casa/giro", {"fonte": "myses"} | esito)
    return esito


def collega():
    print("Collegamento a mySES, in sola lettura.\nE-mail e password restano in Gestione credenziali di Windows, solo per il tuo utente.\n")
    utente = input("E-mail di mySES: ").strip()
    password = getpass.getpass("Password (non si vede) e Invio: ")
    if not utente or not password:
        sys.exit("Non ho salvato niente.")
    segreti_windows.conserva(CREDENZIALE, utente, password)
    stato({"fermo": None, "ultimo": None})
    try:
        casa_comune.collegato("myses")
    except (OSError, ValueError):
        sys.exit("Ho salvato e-mail e password, ma il portale non risponde. Accendilo: poi parte da solo.")
    print("\nFaccio subito una prova: si apre un Chrome vuoto. Non toccarlo, si chiude da solo in un paio di minuti.\n")
    prova(True, visibile=True)


def main():
    cosa = sys.argv[1] if len(sys.argv) > 1 else ""
    if cosa == "collega":
        collega()
    elif cosa == "controlla":
        print("La pagina d'ingresso si apre." if controlla() else "La pagina d'ingresso non si apre.")
    elif cosa == "scollega":
        casa_comune.togli("myses", "mySES", [CREDENZIALE])
        stato({"fermo": None, "ultimo": None})  # le fatture già consegnate restano segnate: ricollegando non arrivano due volte
    else:
        prova(cosa == "ora")


if __name__ == "__main__":
    main()
