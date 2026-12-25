"""Il sito delle spese della casa per chi abita nell'altro appartamento. Solo lettura.

È un programma a sé, con un contenitore suo: non ha chiavi, non raggiunge il portale né i documenti. Conosce due file che può solo leggere
(casa.json con i dati condivisi, accesso.json con chi può entrare) e tiene in una cartella sua password, sessioni e registro.
Chi non è entrato arriva solo alla pagina d'ingresso; ogni altro indirizzo è chiuso da una sola regola, in `custode`."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import struct
import threading
import time
import unicodedata
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import segno
from fastapi import FastAPI, Form, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.concurrency import run_in_threadpool

from .vista_casa import quadro, soldi

QUI = Path(__file__).parent
STATICI = {"stile.css", "pagine-soldi.css", "pagine-casa.css", "portale.js", "icona.svg", "dmsans.woff2", "youngserif.woff2"}
DURATA, FERMO = 12 * 3600, 30 * 60  # un ingresso vale al massimo 12 ore, e finisce dopo mezz'ora senza usarlo
MODULO = 10_000
SCHEMA = """
CREATE TABLE IF NOT EXISTS utente(uno INTEGER PRIMARY KEY CHECK(uno=1), giro TEXT NOT NULL, sale BLOB NOT NULL, password BLOB NOT NULL, totp TEXT NOT NULL, ultimo INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attesa(giro TEXT PRIMARY KEY, totp TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recupero(impronta TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sessione(impronta TEXT PRIMARY KEY, giro TEXT NOT NULL, inizio REAL NOT NULL, vista REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tentativo(ora REAL NOT NULL);
CREATE TABLE IF NOT EXISTS registro(id INTEGER PRIMARY KEY, ora TEXT NOT NULL, che TEXT NOT NULL, da TEXT NOT NULL);
"""


def impronta(t):
    return hashlib.sha256(t.encode()).hexdigest()


def cifra(password, sale):
    return hashlib.scrypt(unicodedata.normalize("NFC", password).encode(), salt=sale, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024)


def codice(segreto, passo):
    """Il codice a 6 cifre dell'app di autenticazione (RFC 6238)."""
    h = hmac.new(base64.b32decode(segreto), struct.pack(">Q", passo), "sha1").digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7fffffff) % 1_000_000:06d}"


def passo_valido(segreto, scritto, ultimo, ora):
    """Il passo a cui corrisponde il codice, con mezzo minuto di tolleranza. Un codice già usato non vale più."""
    p, buono = int(ora // 30), None
    for x in (p - 1, p, p + 1):
        if hmac.compare_digest(codice(segreto, x), scritto) and x > ultimo:
            buono = x
    return buono


def attesa_dopo(errori):
    return 0 if errori < 5 else 15 * 60 if errori < 10 else 3600 if errori < 15 else 24 * 3600


def crea(vetrina=None, dati=None, pubblico=None, adesso=time.time) -> FastAPI:
    vetrina, dati = Path(vetrina or os.environ.get("CASA_VETRINA", "/vetrina")), Path(dati or os.environ.get("CASA_OSPITE", "/ospite"))
    pubblico = (pubblico or os.environ.get("CASA_PUBBLICO", "http://casa.localhost:8413")).rstrip("/")
    sicuro, ospite = pubblico.startswith("https://"), urlsplit(pubblico).netloc.lower()
    biscotto = "__Host-casa" if sicuro else "casa"
    uno_alla_volta = threading.Lock()  # i tentativi si contano uno per uno, e una password alla volta non riempie la memoria
    modelli = Jinja2Templates(QUI / "modelli")
    modelli.env.filters |= {"soldi": soldi}

    def conn():
        c = sqlite3.connect(dati / "ospite.db", timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        return closing(c)

    with conn() as c:
        c.executescript(SCHEMA)

    def leggi(nome):
        try:
            x = json.loads((vetrina / nome).read_text("utf-8"))
            return x if isinstance(x, dict) else {}
        except (OSError, ValueError):
            return {}

    def accesso():
        """Chi può entrare adesso. Senza un file valido non entra nessuno: così una revoca vale dalla pagina dopo."""
        a = leggi("accesso.json")
        return a if a.get("attivo") is True and a.get("giro") and a.get("utente") else None

    def utente(c, a):
        return a and c.execute("SELECT * FROM utente WHERE giro=?", (a["giro"],)).fetchone()

    def blocco(c, a):
        r = c.execute("SELECT count(*), max(ora) FROM tentativo WHERE ora>?", ((a or {}).get("sblocco") or 0,)).fetchone()
        return (r[1] or 0) + attesa_dopo(r[0]) if attesa_dopo(r[0]) else 0

    def segna(c, request, che):
        """Ogni fatto finisce nel registro, e il portale ne riceve una copia da leggere."""
        if che:
            da = re.sub(r"[^\w ./;:,()+-]", "", request.headers.get("user-agent", ""))
            da = next((n for k, n in (("Edg", "Edge"), ("OPR", "Opera"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("CriOS", "Chrome"), ("Safari", "Safari")) if k in da), "altro programma") + \
                next((f", {n}" for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Mac OS", "Mac"), ("Linux", "Linux")) if k in da), "")
            c.execute("INSERT INTO registro(ora,che,da) VALUES(?,?,?)", (datetime.fromtimestamp(adesso(), timezone.utc).isoformat(timespec="seconds"), che, da))
            c.execute("DELETE FROM registro WHERE id<=(SELECT max(id) FROM registro)-500")
        a = accesso()
        t = dati / f".stato.{secrets.token_hex(4)}"
        t.write_text(json.dumps({"giro": a and a["giro"], "attivato": bool(utente(c, a)), "sblocco": a and a.get("sblocco"), "bloccato_fino": blocco(c, a),
                                 "eventi": [dict(r) for r in c.execute("SELECT ora,che,da FROM registro ORDER BY id DESC LIMIT 50")]}), "utf-8")
        os.replace(t, dati / "stato.json")

    def entrato(request):
        t, a = request.cookies.get(biscotto, ""), accesso()
        if not t or not a:
            return False
        with conn() as c:
            s = c.execute("SELECT * FROM sessione WHERE impronta=? AND giro=?", (impronta(t), a["giro"])).fetchone()
            ora = adesso()
            if not s or not utente(c, a) or ora - s["inizio"] > DURATA or ora - s["vista"] > FERMO:
                return False
            if ora - s["vista"] > 60:
                c.execute("UPDATE sessione SET vista=? WHERE impronta=?", (ora, s["impronta"]))
        return True

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def pagina(request, nome, codice_=200, /, **k):
        return modelli.TemplateResponse(request, f"ospite_{nome}.html", k, status_code=codice_)

    def rifiuta(request, codice_, testo):
        return pagina(request, "avviso", codice_, testo=testo)

    @app.middleware("http")
    async def custode(request: Request, avanti):
        """L'unica porta: prima di qualunque pagina decide se la richiesta può passare."""
        via, m = request.url.path, request.method
        aperta = via == "/entra" or re.fullmatch(r"/invito/[\w-]{43}", via)
        if request.headers.get("host", "").lower() != ospite and via != "/vivo":
            r = rifiuta(request, 421, "Questo indirizzo non è valido.")
        elif m not in ("GET", "HEAD", "POST") or m == "POST" and not (aperta or via == "/esci"):
            r = rifiuta(request, 405, "Qui si può solo leggere.")
        elif m == "POST" and (request.headers.get("origin", "").rstrip("/").lower() != pubblico.lower() or not request.headers.get("content-length", "").isdigit() or int(request.headers["content-length"]) > MODULO):
            r = rifiuta(request, 403, "La richiesta non è valida. Ricarica la pagina e riprova.")
        elif aperta or via == "/vivo" or via.startswith("/statici/") or await _dentro(request):
            r = await avanti(request)
        else:
            r = RedirectResponse("/entra", 303)
        r.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY", "X-Robots-Tag": "noindex, nofollow", "Cross-Origin-Opener-Policy": "same-origin",
                          "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
                          "Cache-Control": "no-cache" if via.startswith("/statici/") else "no-store"})
        if sicuro:
            r.headers["Strict-Transport-Security"] = "max-age=31536000"
        return r

    async def _dentro(request):
        return await run_in_threadpool(entrato, request)

    @app.exception_handler(404)
    async def non_esiste(request: Request, e):
        return pagina(request, "avviso", 404, testo="Questa pagina non esiste.")

    async def dati_sbagliati(request: Request, e):
        return pagina(request, "avviso", 422, testo="I dati inviati non sono validi.")

    app.add_exception_handler(RequestValidationError, dati_sbagliati)

    @app.get("/vivo")
    def vivo():
        return {"vivo": True}

    @app.get("/statici/{nome}")
    def statici(request: Request, nome: str):
        return FileResponse(QUI / "statici" / nome) if nome in STATICI else rifiuta(request, 404, "Questa pagina non esiste.")

    # ---------- ingresso ----------
    @app.get("/entra")
    def entra(request: Request):
        return RedirectResponse("/", 303) if entrato(request) else pagina(request, "entra", errore="")

    @app.post("/entra")
    def prova(request: Request, utente_: Annotated[str, Form(alias="utente", max_length=60)], password: Annotated[str, Form(max_length=200)], codice_: Annotated[str, Form(alias="codice", max_length=40)]):
        scritto = re.sub(r"[\s-]", "", codice_).upper()
        with uno_alla_volta, conn() as c:
            a, ora = accesso(), adesso()
            if (fino := blocco(c, a)) > ora:
                return pagina(request, "entra", 429, errore=f"Troppi tentativi. Riprova dopo le {datetime.fromtimestamp(fino + 59, ZoneInfo('Europe/Zurich')):%H:%M}.")
            u = utente(c, a)
            # Il conto si fa sempre, anche se il nome è sbagliato: il tempo di risposta non dice che cosa non va.
            giusta = hmac.compare_digest(cifra(password, u["sale"] if u else b"0" * 16), u["password"] if u else b"0" * 64)
            giusta &= hmac.compare_digest(utente_.strip().lower().encode(), (a["utente"] if a else "").encode())
            passo = u and re.fullmatch(r"[0-9]{6}", scritto) and passo_valido(u["totp"], scritto, u["ultimo"], ora)
            scorta = u and len(scritto) == 12 and c.execute("SELECT 1 FROM recupero WHERE impronta=?", (impronta(scritto),)).fetchone()
            if not (u and giusta and (passo or scorta)):
                c.execute("INSERT INTO tentativo VALUES(?)", (ora,))
                segna(c, request, "Ingresso rifiutato, ora è bloccato" if blocco(c, a) > ora else "Ingresso rifiutato")
                return pagina(request, "entra", 401, errore="Nome utente, password o codice non sono giusti. Ogni codice dell'app vale una volta sola.")
            if passo:
                c.execute("UPDATE utente SET ultimo=?", (passo,))
            else:
                c.execute("DELETE FROM recupero WHERE impronta=?", (impronta(scritto),))
            c.execute("DELETE FROM tentativo")
            c.execute("DELETE FROM sessione WHERE inizio<? OR giro<>?", (ora - DURATA, a["giro"]))
            t = secrets.token_urlsafe(32)
            c.execute("INSERT INTO sessione VALUES(?,?,?,?)", (impronta(t), a["giro"], ora, ora))
            segna(c, request, "Entrato" if passo else "Entrato con un codice di recupero")
        r = RedirectResponse("/", 303)
        r.set_cookie(biscotto, t, max_age=DURATA, path="/", secure=sicuro, httponly=True, samesite="lax")
        return r

    @app.post("/esci")
    def esci(request: Request):
        with conn() as c:
            c.execute("DELETE FROM sessione WHERE impronta=?", (impronta(request.cookies.get(biscotto, "")),))
            segna(c, request, "Uscito")
        r = RedirectResponse("/entra", 303)
        r.delete_cookie(biscotto, path="/", secure=sicuro, httponly=True, samesite="lax")
        return r

    # ---------- invito ----------
    def invito(c, gettone):
        """L'accesso a cui dà diritto il link, se non è scaduto e non è già servito."""
        a = accesso()
        buono = a and a.get("impronta") and hmac.compare_digest(impronta(gettone), a["impronta"]) and (a.get("fine") or 0) > adesso() and not utente(c, a)
        return a if buono else None

    def modulo(request, a, segreto, errore="", codice_=200):
        uri = f"otpauth://totp/{quote('Spese della casa')}:{quote(a['utente'])}?secret={segreto}&issuer={quote('Spese della casa')}"
        qr = segno.make(uri, error="m", micro=False).svg_inline(scale=5, dark="#000", light="#fff", svgclass="qr", lineclass=None)
        return pagina(request, "invito", codice_, utente=a["utente"], errore=errore, qr=Markup(qr), uri=uri, chiave=" ".join(re.findall(".{1,4}", segreto)))

    SCADUTO = "Questo invito è scaduto o è già stato usato. Chiedi un link nuovo."

    @app.get("/invito/{gettone}")
    def apri_invito(request: Request, gettone: str):
        with conn() as c:
            if not (a := invito(c, gettone)):
                return rifiuta(request, 404, SCADUTO)
            c.execute("INSERT OR IGNORE INTO attesa VALUES(?,?)", (a["giro"], base64.b32encode(secrets.token_bytes(20)).decode()))
            return modulo(request, a, c.execute("SELECT totp FROM attesa WHERE giro=?", (a["giro"],)).fetchone()[0])

    @app.post("/invito/{gettone}")
    def usa_invito(request: Request, gettone: str, password: Annotated[str, Form(max_length=200)], ancora: Annotated[str, Form(max_length=200)], codice_: Annotated[str, Form(alias="codice", max_length=40)]):
        with uno_alla_volta, conn() as c:
            a = invito(c, gettone)
            r = a and c.execute("SELECT totp FROM attesa WHERE giro=?", (a["giro"],)).fetchone()
            if not r:
                return rifiuta(request, 404, SCADUTO)
            passo = passo_valido(r[0], re.sub(r"\s", "", codice_), 0, adesso())
            errore = ("La password deve avere almeno 12 caratteri." if len(password) < 12 else "La password è troppo facile: usa parole o caratteri diversi." if len(set(password)) < 6 or a["utente"] in password.lower()
                      else "Le due password non sono uguali." if password != ancora else "" if passo else "Il codice dell'app non è giusto. Aspetta quello nuovo e riprova.")
            if errore:
                return modulo(request, a, r[0], errore, 422)
            sale, scorte = secrets.token_bytes(16), ["".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12)) for _ in range(8)]
            c.execute("BEGIN IMMEDIATE")
            for t in ("utente", "attesa", "recupero", "sessione", "tentativo"):
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO utente VALUES(1,?,?,?,?,?)", (a["giro"], sale, cifra(password, sale), r[0], passo))
            c.executemany("INSERT INTO recupero VALUES(?)", [(impronta(s),) for s in scorte])
            c.execute("COMMIT")
            segna(c, request, "Accesso attivato")
        return pagina(request, "scorte", scorte=[f"{s[:4]}-{s[4:8]}-{s[8:]}" for s in scorte])

    # ---------- quello che si vede ----------
    def sezione(nome):
        def mostra(request: Request, anno: int | None = None):
            v = quadro(leggi("casa.json"), nome, anno, date.today())
            return pagina(request, "casa", v=v)
        return mostra
    for n in ("", "energia", "spese", "regole"):
        app.add_api_route(f"/{n}", sezione(n), methods=["GET"], name=n or "riepilogo", response_class=HTMLResponse, response_model=None)
    return app
