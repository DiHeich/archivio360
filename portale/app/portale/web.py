"""Pagine del portale, accesso con Pocket ID e API per il programma sul PC."""
import asyncio
import hmac
import json
import logging
import re
import secrets
import threading
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as ErroreHttp
from starlette.middleware.sessions import SessionMiddleware

from . import acquisti, carte, casa, casa_accesso, casa_esporta, chat, config, corpo, costi, db, fissi, grafici, imposte, impostazioni, modifiche, movimenti, panoramica, permessi, persone as famiglia, pilastro, resoconto, resoconto_file, rimborsi, ritorno, salute, scelti as insieme_, solleciti, strumenti, vista_salute
from .archivio import AREE, Archivio, Rifiutato, anni_fiscali, confronta, da_scheda, medico, ricevi_cartelle, tipo_file, trova, usa_cartelle
from .costi import MESI
from .paperless import ErrorePaperless, Paperless, RifiutoPaperless
from .vista_casa import quadro, soldi

log = logging.getLogger("portale")
QUI = Path(__file__).parent
ZONA = ZoneInfo("Europe/Zurich")
REGISTRATE = {"sposta": "spostato in un'altra cartella", "cestina": "spostato nel cestino", "stesso": "doppione spostato nel cestino", "diverso": "confermato che non è un doppione", "ripristina": "ripristinato dal cestino"}
VISIBILI = "('archiviato','attesa','mancante','errore')"


def giorno(t):
    if not t:
        return "Senza data"
    d = date.fromisoformat(t[:10])
    return f"{d.day} {MESI[d.month - 1]} {d.year}"


def ora(t):
    return datetime.fromisoformat(t).astimezone(ZONA).strftime("%d.%m.%Y, %H:%M") if t else ""


def numero(v):
    return "" if v is None else f"{v:.10g}"


modelli = Jinja2Templates(QUI / "modelli")
modelli.env.filters |= {"corta": lambda g: f"{g[8:10]}.{g[5:7]}.{g[:4]}", "migliaia": lambda n: f"{n:,}".replace(",", "’"), "quarti": casa.quanto_manca, "soldi": soldi, "giorno": giorno, "ora": ora, "numero": numero, "elenco": json.loads, "piene": lambda d: {k: v for k, v in d.items() if v},
                          "ancora": lambda t: "voce-" + re.sub(r"\W+", "-", t.lower()).strip("-")}
modelli.env.globals |= {"AREE": AREE, "medico": medico, "conta": costi.conta, "STATI": acquisti.STATI, "paperless": config.PAPERLESS_PUBBLICO}


def crea(sessione=None, chiave_pc=None, paperless=None, sottofondo=True, percorso_db=None) -> FastAPI:
    pl = paperless or Paperless(config.segreto("gettone_portale"))
    chiave_pc = chiave_pc or config.segreto("chiave_pc")
    fermo = threading.Event()

    def lavori():
        """Applica le modifiche degli agenti e riporta quelle fatte in Paperless."""
        c, giri = db.apri(percorso_db), 0
        while not fermo.wait(1):
            try:
                if giri % 30 == 0:
                    casa_accesso.pubblica(c)
            except Exception:
                log.exception("le spese della casa non sono arrivate al sito per l'altro appartamento")
            try:
                modifiche.applica(c, pl)
                if giri % 30 == 0:
                    Archivio(c, pl).rinfresca()
            except ErrorePaperless as e:
                log.warning("%s", e)
            except Exception:
                log.exception("lavoro in sottofondo non riuscito")
            giri += 1
        c.close()

    @asynccontextmanager
    async def vita(app):
        c = db.prepara(percorso_db)
        usa_cartelle(c)
        solleciti.collega(c)
        acquisti.collega(c)
        c.close()
        t = threading.Thread(target=lavori, daemon=True)
        if sottofondo:
            t.start()
        yield
        fermo.set()
        if sottofondo:
            await asyncio.to_thread(t.join, 5)

    app = FastAPI(lifespan=vita, docs_url=None, redoc_url=None, openapi_url=None)

    def entrato(request: Request):
        """L'ingresso vale finché è nell'elenco: uscire lo toglie, anche a chi avesse copiato il cookie."""
        s = request.session
        if not s.get("utente") or not s.get("ingresso"):
            return None
        c = db.apri(percorso_db)
        try:
            return s["utente"] if c.execute("SELECT 1 FROM sessione WHERE id=? AND fine>?", (s["ingresso"], db.iso())).fetchone() else None
        finally:
            c.close()

    def dal_pc(request: Request):
        if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {chiave_pc}".encode()):
            raise HTTPException(401)

    @app.middleware("http")
    async def prima_del_corpo(request: Request, avanti):
        """Chi non è entrato si ferma qui, prima che il portale legga i file che manda."""
        if request.method not in ("GET", "HEAD"):
            if request.url.path.startswith("/api/pc/"):
                try:
                    dal_pc(request)
                except HTTPException:
                    return JSONResponse({"errore": "Unauthorized"}, 401)
            elif utente not in app.dependency_overrides and not entrato(request):
                return RedirectResponse("/entra", 303)
        return await avanti(request)

    sicuro = config.PUBBLICO.startswith("https://")
    app.add_middleware(SessionMiddleware, secret_key=sessione or config.segreto("sessione"), session_cookie="portale_sessione",
                       max_age=8 * 3600, same_site="lax", https_only=sicuro)
    app.mount("/statici", StaticFiles(directory=QUI / "statici"), name="statici")

    oauth = OAuth()
    try:
        cliente = (config.segreto("oidc_portale_id"), config.segreto("oidc_portale_segreto"))
    except FileNotFoundError:
        cliente = ("", "")
    oauth.register("chiave", client_id=cliente[0], client_secret=cliente[1], authorize_url=f"{config.OIDC}/authorize",
                   access_token_url=f"{config.OIDC_INTERNO}/api/oidc/token", jwks_uri=f"{config.OIDC_INTERNO}/.well-known/jwks.json",
                   issuer=config.OIDC, client_kwargs={"scope": "openid profile", "code_challenge_method": "S256"})

    @app.middleware("http")
    async def difese(request: Request, avanti):
        r = await avanti(request)
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "same-origin"
        r.headers["X-Frame-Options"] = "SAMEORIGIN"
        r.headers["Content-Security-Policy"] = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; frame-src 'self'; "
                                                f"connect-src 'self'; form-action 'self' {config.OIDC}; frame-ancestors 'self'; base-uri 'none'")
        # Stile e script si richiedono sempre se sono cambiati, altrimenti dopo un aggiornamento restano quelli vecchi.
        r.headers["Cache-Control"] = "no-cache" if request.url.path.startswith("/statici") else "no-store"
        return r

    # ---------- chi entra ----------
    def conn():
        c = db.apri(percorso_db)
        try:
            panoramica.segna_arrivate(c)
            yield c
        finally:
            c.close()

    def utente(request: Request):
        if not (u := entrato(request)):
            raise HTTPException(401)
        return u

    async def scrive(request: Request, u: Annotated[str, Depends(utente)]):
        f = await request.form()
        if not hmac.compare_digest(str(f.get("csrf") or ""), request.session.get("csrf") or secrets.token_hex()):
            raise HTTPException(403, "La pagina è scaduta: ricaricala e riprova")
        request.state.ritorno = ritorno.valido(f.get("ritorno"))
        return u

    app.state.utente = utente
    C = Annotated[object, Depends(conn)]
    pagina_ = [Depends(utente)]
    modulo = [Depends(scrive)]
    pc = [Depends(dal_pc)]

    def aspetto():
        c = db.apri(percorso_db)
        try:
            return {"archivio": impostazioni.leggi(c, "nome_archivio"), "tema": impostazioni.leggi(c, "tema"), "senza_casa": not impostazioni.acceso(c, "casa_menu")}
        finally:
            c.close()

    def pagina(request, nome, /, **k):
        s = request.session
        s.setdefault("csrf", secrets.token_urlsafe(24))
        c = db.apri(percorso_db)
        try:
            aspettano = sum(x[0] for x in panoramica.da_sistemare(c))
            fam = famiglia.elenco(c)
            k |= {"claude": db.leggi_impostazione(c, "lettore") == "claude", "schede": famiglia.schede(c, fam), "brevi": lambda nomi: famiglia.brevi(nomi, fam), "anticipo": impostazioni.leggi(c, "anticipo"), "anni_fiscali": anni_fiscali, "di_chi_e": lambda d: famiglia.brevi(famiglia.di(d), fam),
                  "di_sollecito": solleciti.stati(c, costi.conta).get, "esterni": famiglia.esterni(c)}
        finally:
            c.close()
        k |= {"csrf": s["csrf"], "avviso": s.pop("avviso", None), "qui": nome, "aspettano": aspettano, "persona": k.get("persona", ""), "prossima": s.pop("prossima", None)}
        indietro = ritorno.valido(request.query_params.get("ritorno"), request.url.path)
        k |= {"ritorno": indietro, "ritorno_nome": indietro and ritorno.nome(indietro)}
        r = modelli.TemplateResponse(request, f"{nome}.html", k | aspetto())
        testo = ritorno.collega(r.body.decode(), f"{request.url.path}?{request.url.query}", indietro)
        return HTMLResponse(testo, r.status_code)

    def torna(request, dove, avviso=None):
        if avviso:
            request.session["avviso"] = avviso
        da = urlsplit(request.headers.get("referer", ""))
        if (p := parse_qs(da.query).get("persona")) and da.path == urlsplit(dove).path and "persona=" not in dove and "#" not in dove:
            dove += ("&" if "?" in dove else "?") + urlencode({"persona": p[0]})  # si resta sulla persona che si stava guardando
        return RedirectResponse(ritorno.aggiungi(dove, getattr(request.state, "ritorno", "")), 303)

    def concludi(request, c, dove, avviso, voce=None, azione="", prima=()):
        """Dopo una scelta: si torna all'elenco di partenza quando lì non aspetta più niente, altrimenti si resta dove si è."""
        r = getattr(request.state, "ritorno", "")
        da = urlsplit(r).path
        if not r:
            return torna(request, dove, avviso)
        if voce is None:  # la scelta è fatta in un elenco intermedio: si lascia quando è vuoto
            fine = da == ritorno.CONTROLLO and not any(k and urlsplit(d).path == urlsplit(dove).path for k, _, _, d in panoramica.da_controllare(c))
        elif da == ritorno.CONTROLLO:
            fine = azione in ("cestina", "elimina", "stesso") or not panoramica.in_attesa(c, voce) & {"verifica", "costo", "movimento"}  # il resto non si sistema dalla pagina del documento
            if not fine:
                avviso += " Qui c'è ancora qualcosa da controllare."
        else:
            fine = azione in ("cestina", "elimina", "stesso", "verificato") or azione in ritorno.CHIUDE.get(da, ()) and not (azione in ("costo", "quota") and "costo" in panoramica.in_attesa(c, voce))
        if fine and da == ritorno.CONTROLLO and prima and (p := panoramica.prossima(c, prima)):
            request.session["prossima"] = p
        return torna(request, r if fine else dove, avviso)

    def pagina_errore(request, testo, codice):
        # A chi è entrato resta il menu, così non deve ricominciare.
        csrf = request.session.get("csrf", "") if entrato(request) else ""
        return modelli.TemplateResponse(request, "errore.html", {"testo": testo, "qui": "", "csrf": csrf} | aspetto(), status_code=codice)

    @app.exception_handler(RequestValidationError)
    async def dati_sbagliati(request: Request, e: RequestValidationError):
        if request.url.path.startswith("/api/"):
            return await request_validation_exception_handler(request, e)
        return pagina_errore(request, "L'indirizzo o i dati inviati non sono validi.", 422)

    @app.exception_handler(ErroreHttp)
    async def errore_http(request: Request, e: ErroreHttp):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"errore": e.detail}, e.status_code)
        if e.status_code == 401:
            return RedirectResponse("/entra", 303)
        return pagina_errore(request, {404: "Questa pagina non esiste.", 405: "Questa pagina non esiste."}.get(e.status_code, e.detail), e.status_code)

    @app.exception_handler(Rifiutato)
    async def rifiutato(request: Request, e: Rifiutato):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"errore": str(e)}, 422)
        prima = request.headers.get("referer", "")
        return torna(request, prima if prima.startswith(config.PUBBLICO + "/") else "/", str(e))

    @app.exception_handler(ErrorePaperless)
    async def paperless_fermo(request: Request, e: ErrorePaperless):
        log.warning("%s", e)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"errore": str(e)}, 422 if isinstance(e, RifiutoPaperless) else 502)
        return modelli.TemplateResponse(request, "errore.html", {"testo": f"{e}. Riprova tra un minuto.", "qui": "", "csrf": ""} | aspetto(), status_code=502)

    @app.get("/entra")
    async def entra(request: Request):
        return await oauth.chiave.authorize_redirect(request, f"{config.PUBBLICO}/rientro")

    @app.get("/rientro")
    async def rientro(request: Request, c: C):
        try:
            g = await oauth.chiave.authorize_access_token(request, claims_options={"iss": {"essential": True, "value": config.OIDC}})
        except OAuthError:
            raise HTTPException(403, "Accesso non riuscito. Torna alla pagina iniziale e riprova con la chiave.") from None
        nome = (g.get("userinfo") or {}).get("preferred_username")
        if nome != config.SOGGETTO:
            raise HTTPException(403, "Questo utente non può entrare nel portale.")
        request.session.clear()
        request.session.update(utente=nome, ingresso=secrets.token_urlsafe(24))
        c.execute("DELETE FROM sessione WHERE fine<?", (db.iso(),))
        c.execute("INSERT INTO sessione VALUES(?,?)", (request.session["ingresso"], db.iso(db.adesso() + timedelta(hours=int(impostazioni.leggi(c, "ingresso_ore"))))))
        return RedirectResponse("/", 303)

    @app.post("/esci", dependencies=modulo)
    def esci(request: Request, c: C):
        c.execute("DELETE FROM sessione WHERE id=?", (request.session.get("ingresso"),))
        request.session.clear()
        return RedirectResponse(f"{config.OIDC}/api/oidc/end-session", 303)

    @app.get("/vivo")
    def vivo():
        return {"vivo": True}

    # ---------- documenti ----------
    def filtra(c, q, area, categoria, anno, solo):
        dove, val = [f"stato IN {VISIBILI}" if solo != "cestino" else "stato='cestino'"], []
        for col, v in (("area", area), ("categoria", categoria)):
            if v:
                dove.append(f"{col}=?")
                val.append(v)
        if anno == "senza":
            dove.append("data IS NULL")
        elif anno:
            dove.append("substr(data,1,4)=?")
            val.append(anno)
        if solo == "verificare":
            dove.append("(da_verificare=1 AND stato='archiviato')")
        elif solo == "attesa":
            dove.append("stato IN ('attesa','errore')")
        elif solo == "mancanti":
            dove.append("stato='mancante'")
        righe = c.execute(f"SELECT * FROM documento WHERE {' AND '.join(dove)} ORDER BY data IS NULL, data DESC, aggiunto DESC", val).fetchall()
        if not q.strip():
            return righe
        return trova(pl, q, righe)

    @app.get("/", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_panoramica(request: Request, c: C):
        oggi, s, voci = date.today(), panoramica.soldi(c), panoramica.agenda(c, indietro=365)
        anno_fiscale = oggi.year - 1
        return pagina(request, "panoramica", vuoto=not c.execute("SELECT 1 FROM documento LIMIT 1").fetchone(), oggi=oggi.isoformat(), sistemare=panoramica.da_sistemare(c),
                      agenda=voci, ritardo=panoramica.in_ritardo(voci), soldi_=s, grafico=grafici.colonne(s["mesi"], "CHF", s["mesi_prima"], oggi.year, oggi.month, lambda n: ritorno.aggiungi(f"/costi?anno={oggi.year}&mese={n}", "/"), coperti=s["coperti"]), con_ritorno=ritorno.aggiungi, salute=panoramica.persone_salute(c), cartella=salute.cartella(c), pratiche=panoramica.pratiche(c),
                      imposte=imposte.dossier(c, anno_fiscale), altri_anni=[(a, n) for a, n in sorted(imposte.segnati(c).items(), reverse=True) if a != anno_fiscale], copie=copie_ferme(c), copia=stato_copia(c), giro_fermo=giro_fermo(c), rovinate=json.loads(db.leggi_impostazione(c, "schede_rovinate", "[]")),
                      assicurazioni=sorted(((r[0], r[1] if r[2] == 1 else None) for r in c.execute("SELECT tipo, min(id), count(*) FROM fisso WHERE stato='attivo' AND (inizio IS NULL OR inizio<=?) GROUP BY tipo", (oggi.isoformat(),)) if r[0] in fissi.ASSICURAZIONI), key=lambda x: fissi.ASSICURAZIONI.index(x[0])),
                      ultimi=c.execute(f"SELECT * FROM documento WHERE stato IN {VISIBILI} ORDER BY aggiunto DESC, id DESC LIMIT 5").fetchall())

    @app.get("/scadenze", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_scadenze(request: Request, c: C, persona: str = ""):
        fam, mesi, viste = famiglia.elenco(c), {}, []
        persona = famiglia.scelta(persona, fam)
        for x in panoramica.agenda(c, giorni=365, indietro=365):
            if not famiglia.riguarda(x["persone"], persona, fam):
                continue
            viste.append(x)
            mesi.setdefault("In ritardo" if x["mancano"] < 0 else f"{MESI[int(x['data'][5:7]) - 1].capitalize()} {x['data'][:4]}", []).append(x)
        return pagina(request, "scadenze", mesi=mesi, persona=persona, ritardo=panoramica.in_ritardo(viste))

    @app.post("/scadenze", dependencies=modulo)
    def nuovo_promemoria(request: Request, c: C, data: Annotated[str, Form()] = "", testo: Annotated[str, Form()] = ""):
        panoramica.ricorda(c, data, testo)
        return torna(request, "/scadenze", "Promemoria aggiunto.")

    @app.post("/scadenze/{n}/fatto", dependencies=modulo)
    def promemoria_fatto(request: Request, n: int, c: C):
        c.execute("UPDATE promemoria SET fatto=? WHERE id=? AND fatto IS NULL", (db.iso(), n))
        return torna(request, "/scadenze", "Promemoria fatto.")

    @app.get("/controllare", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_controllare(request: Request, c: C):
        doppi = c.execute(panoramica.DOPPI).fetchall()
        q = lambda dove: c.execute(f"SELECT * FROM documento WHERE {dove} ORDER BY aggiunto DESC, id DESC").fetchall()
        importi = sorted((d for d in costi.righe(c, famiglia.nostro(c)) if costi.conta(d) == "da_confermare"), key=lambda d: (d["data"] or "", d["id"]), reverse=True)
        return pagina(request, "controllare", annulla=insieme_.annullabile(c), importi=importi, senza_parte=costi.senza_parte, ogni=fissi.OGNI,
                      fisse=c.execute("SELECT * FROM fisso WHERE stato='attivo' AND controllato=0 ORDER BY persona, tipo, id").fetchall(), gruppi=acquisti.gruppi(c), titoli=lambda ids: [x for i in ids if (x := c.execute("SELECT * FROM documento WHERE id=?", (i,)).fetchone())], doppi=doppi, fallite=panoramica.fallite(c), errori=q("stato='errore'"),
                      verificare=[d for d in q("stato='archiviato' AND da_verificare=1") if d["id"] not in {x["id"] for x in doppi}],
                      altro=[x for x in panoramica.da_sistemare(c) if not x[2].startswith("/controllare") and x[2] not in ("/costi#confermare", "/fissi")],
                      gia=c.execute("""SELECT g.id, g.titolo, g.data, g.mittente, g.motivo, g.trovato, g.documento, d.titolo AS presente FROM doppione g
                                       LEFT JOIN documento d ON d.id=g.documento WHERE g.stato='nuovo' ORDER BY g.id DESC""").fetchall())

    @app.post("/controllare/movimenti", dependencies=modulo)
    def scegli_gruppo(request: Request, c: C, gruppo: Annotated[str, Form()], scelta: Annotated[str, Form()]):
        n = acquisti.scegli_gruppo(c, gruppo, scelta)
        db.annota(c, db.TU, f"risposta data per {n} movimenti", None)
        return torna(request, "/controllare#movimenti", f"Risposta salvata per {n} movimenti." if n > 1 else "Risposta salvata.")

    # ---------- più voci insieme ----------
    def partenza(request):
        """La pagina da cui si sono scelte le voci, per tornarci dopo."""
        u = urlsplit(request.headers.get("referer", ""))
        return ritorno.valido(f"{u.path}?{u.query}") or (u.path if re.fullmatch(r"/movimento/\d+", u.path) else "/controllare")

    @app.post("/scelti", dependencies=modulo)
    def rispondi_insieme(request: Request, c: C, azione: Annotated[str, Form()], scelti: Annotated[list[str], Form()] = []):
        da = partenza(request)
        s = insieme_.leggi(c, scelti)
        if azione in ("abbina", "modifica"):
            voci = [f"m:{m['id']}" for m in s.movimenti] if azione == "abbina" else [f"d:{d['id']}" for d in s.documenti]
            if not voci:
                raise Rifiutato("Scegli almeno un movimento" if azione == "abbina" else "Scegli almeno un documento")
            return RedirectResponse(f"/scelti/{azione}?" + urlencode({"scelti": voci, "ritorno": da}, doseq=True), 303)
        if azione in insieme_.RISPOSTE:
            detto = insieme_.rispondi(c, s, azione)
        elif azione in ("giuste", "finite"):
            detto = insieme_.spese_fisse(c, s, azione == "giuste")
        elif azione in insieme_.AZIONI:
            detto = insieme_.archivia(c, pl, s, azione)
        else:
            raise HTTPException(404)
        return torna(request, da, detto)

    @app.post("/scelti/annulla", dependencies=modulo)
    def annulla_insieme(request: Request, c: C):
        return torna(request, partenza(request), insieme_.annulla(c))

    @app.get("/scelti/abbina", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_abbina(request: Request, c: C, scelti: Annotated[list[str], Query()] = [], q: str = ""):
        s = insieme_.leggi(c, scelti)
        if not s.movimenti:
            raise Rifiutato("Scegli almeno un movimento")
        trovati = [d for d in filtra(c, q[:200], "", "", "", "") if d["stato"] in ("archiviato", "mancante")]
        mm = {m["id"]: m for m in s.movimenti}
        righe = acquisti.righe(c, dove=f"m.id IN ({','.join('?' * len(mm))})", val=tuple(mm))
        return pagina(request, "abbina", righe=righe, q=q[:200], proposti=trovati[:50] if q.strip() else insieme_.vicini(c, s.movimenti, trovati), da_movimento=f"/movimento/{s.movimenti[0]['id']}" if len(mm) == 1 else "")

    @app.post("/scelti/abbina", dependencies=modulo)
    def abbina_insieme(request: Request, c: C, documento: Annotated[str, Form()], scelti: Annotated[list[str], Form()] = []):
        s = insieme_.leggi(c, scelti)
        detto = insieme_.abbina(c, s, documento)
        dove = request.state.ritorno or (f"/movimento/{s.movimenti[0]['id']}" if len(s.movimenti) == 1 else "/controllare")
        request.state.ritorno = ""
        return torna(request, dove, detto)

    @app.get("/scelti/modifica", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_modifica(request: Request, c: C, scelti: Annotated[list[str], Query()] = []):
        dd = insieme_.leggi(c, scelti).documenti
        if not dd:
            raise Rifiutato("Scegli almeno un documento")
        anno = insieme_.anno_di_molti(dd)
        return pagina(request, "modifica", documenti=dd, anno=anno, voci=imposte.regole(c, anno)["voci"], componenti=famiglia.attivi(famiglia.famiglia(c)), bestie=famiglia.attivi(famiglia.animali(c)),
                      mittenti=[r[0] for r in c.execute("SELECT mittente FROM documento WHERE mittente IS NOT NULL GROUP BY mittente ORDER BY count(*) DESC LIMIT 200")])

    @app.post("/scelti/modifica", dependencies=modulo)
    async def modifica_insieme(request: Request):
        f, c = await request.form(), db.apri(percorso_db)

        def fai():
            s = insieme_.leggi(c, f.getlist("scelti"))
            if f.get("azione") == "cestino":
                if f.get("sicuro") != "si":
                    raise Rifiutato("Per spostarli nel cestino metti la spunta di conferma. Non ho toccato niente")
                return insieme_.archivia(c, pl, s, "cestino") + " Da lì si possono ripristinare."
            return insieme_.modifica(c, pl, s, {k: v for k, v in f.items() if isinstance(v, str)}, f.getlist("nome"), f.getlist("animale"))
        try:
            detto = await run_in_threadpool(fai)
        except Rifiutato as e:  # niente rinvio: con «Indietro» si ritrova il modulo com'era compilato
            return pagina_errore(request, f"{e}. Torna indietro: quello che hai scritto è ancora lì.", 422)
        finally:
            c.close()
        dove, request.state.ritorno = request.state.ritorno or "/documenti", ""
        return torna(request, dove, detto)

    @app.get("/controllare/gia/{n}", dependencies=pagina_)
    def file_doppione(n: int, c: C):
        r = c.execute("SELECT pdf FROM doppione WHERE id=? AND pdf IS NOT NULL", (n,)).fetchone()
        if not r:
            raise HTTPException(404)
        return Response(r[0], media_type=tipo_file(r[0]), headers={"Content-Disposition": "inline"})

    @app.post("/controllare/gia", dependencies=modulo)
    def visti(request: Request, c: C, fino: Annotated[int, Form()]):
        c.execute("UPDATE doppione SET stato='visto', pdf=NULL WHERE stato='nuovo' AND id<=?", (fino,))
        return torna(request, "/controllare", "Fatto.")

    @app.post("/controllare/gia/{n}/diverso", dependencies=modulo)
    def doppione_diverso(request: Request, n: int, c: C):
        Archivio(c, pl).scegli_doppione(n, True)
        return torna(request, "/controllare", "Il PC lo archivia come documento nuovo entro qualche minuto.")

    @app.post("/controllare/fallita", dependencies=modulo)
    def fallita_vista(request: Request, c: C, nome: Annotated[str, Form()]):
        restano = {f["nome"] for f in json.loads(db.leggi_impostazione(c, "fallite", "[]"))}
        db.scrivi_impostazione(c, "fallite_viste", json.dumps(sorted((set(json.loads(db.leggi_impostazione(c, "fallite_viste", "[]"))) | {nome}) & restano)))
        return torna(request, "/controllare", "Tolta dall'elenco. Il file resta sul PC.")

    @app.get("/documenti", response_class=HTMLResponse, dependencies=pagina_)
    def documenti(request: Request, c: C, q: str = "", area: str = "", categoria: str = "", anno: str = "", solo: str = "", persona: str = "", animale: str = "", scegli: bool = False, da: Annotated[int, Query(le=10**9)] = 0):
        trovati = filtra(c, q[:200], area, categoria, anno, solo)
        fam = famiglia.elenco(c)
        persona = famiglia.scelta(persona, fam, {e["nome"] for e in famiglia.esterni(c)})
        trovati = [d for d in trovati if famiglia.riguarda(famiglia.di(d), persona, fam)]
        if animale := famiglia.quale_animale(c, animale):
            persona, trovati = famiglia.ANIMALI, [d for d in trovati if famiglia.BESTIA + animale in famiglia.di(d)]
        da = max(0, da)
        conti = Counter(d["area"] for d in c.execute(f"SELECT area, categoria, persone, persone_mano, animali FROM documento WHERE stato IN {VISIBILI}") if famiglia.riguarda(famiglia.di(d), persona, fam))
        n = lambda dove: c.execute(f"SELECT count(*) FROM documento WHERE {dove}").fetchone()[0]
        filtri = {k: v for k, v in {"q": q, "area": area, "categoria": categoria, "anno": anno, "solo": solo, "persona": persona, "animale": animale}.items() if v}
        return pagina(request, "documenti", trovati=trovati[da:da + 50], totale=len(trovati), da=da, filtri=filtri, conti=conti,
                      persona=persona, bestie=famiglia.animali(c), animale=animale, scegli=scegli, annulla=insieme_.annullabile(c) if scegli else None,
                      collega=lambda **k: "/documenti?" + urlencode({x: y for x, y in {**filtri, "scegli": "1" if scegli else "", **k}.items() if y}),
                      anni=[r[0] for r in c.execute("SELECT DISTINCT substr(data,1,4) a FROM documento WHERE data IS NOT NULL ORDER BY a DESC")],
                      verificare=n("da_verificare=1 AND stato='archiviato'"), attesa=n("stato IN ('attesa','errore')"), mancanti=n("stato='mancante'"),
                      )

    def copie_ferme(c):
        u = db.leggi_impostazione(c, "ultima_copia")
        return not u or db.adesso() - datetime.fromisoformat(u) > timedelta(days=3)

    def stato_copia(c):
        fatta, caricata = db.leggi_impostazione(c, "ultima_copia"), db.leggi_impostazione(c, "copia_caricata")
        attesa = json.loads(db.leggi_impostazione(c, "copia_attesa", "null"))
        return fatta and {"quando": fatta, "attesa": attesa, "ferma": bool(attesa and caricata and db.adesso() - datetime.fromisoformat(caricata) > timedelta(days=3))}

    def giro_fermo(c):
        u = db.leggi_impostazione(c, "ultimo_giro")
        return bool(u) and db.adesso() - datetime.fromisoformat(u) > timedelta(days=1)

    def preso(c, id_):
        d = c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()
        if not d:
            raise HTTPException(404)
        return d

    @app.get("/documento/{id_}", response_class=HTMLResponse, dependencies=pagina_)
    def documento(request: Request, id_: str, c: C):
        d = preso(c, id_)
        anno_f = d["anno_fiscale"] or d["anno_riferimento"] or (int(d["data"][:4]) if d["data"] else date.today().year - 1)
        return pagina(request, "documento", d=d, oggi=date.today().isoformat(), programmata=panoramica.programmata(c, d), bolletta_intera=casa.ancora_intere(c).get(id_), componenti=[f for f in famiglia.famiglia(c) if not f.get("archiviato") or f["nome"] in json.loads(d["persone"])], nomi=json.loads(d["persone"]), bestie=[a for a in famiglia.animali(c) if not a.get("archiviato") or a["nome"] in json.loads(d["animali"])], sue=json.loads(d["animali"]), manca_parte=costi.senza_parte(d), solleciti=solleciti.di_fattura(c, d), gemello=c.execute("SELECT id, titolo FROM documento WHERE id=? AND stato IN ('archiviato','mancante')", (d["doppione_di"],)).fetchone() if not d["doppione_scelto"] else None, anno_f=anno_f, voci=imposte.regole(c, anno_f)["voci"], da_pagare=d["tipo"] in panoramica.DA_PAGARE and d["importo_cent"] is not None,
                      movimenti_suoi=acquisti.di(c, id_), rimborsi=rimborsi.di(c, id_), movimento=panoramica.pagamento(c, d) if d["tipo"] in panoramica.DA_PAGARE else None,
                      fisse=c.execute("SELECT x.* FROM fisso x JOIN fisso_documento f ON f.fisso=x.id WHERE f.documento=? AND x.stato<>'eliminato'", (id_,)).fetchall(), valori=c.execute("SELECT * FROM valore WHERE documento=? AND stato<>'scartato' ORDER BY nome", (id_,)).fetchall(),
                      richiesta=c.execute("SELECT * FROM richiesta WHERE documento=? AND stato='aperta'", (id_,)).fetchone())

    @app.get("/documento/{id_}/file", dependencies=pagina_)
    def file(id_: str, c: C, scarica: bool = False):
        d = preso(c, id_)
        dati, _ = pl.file(d["paperless_id"], "download")
        genere = tipo_file(dati) or "application/octet-stream"
        nome = quote(f"{d['titolo']}.{genere.rsplit('/', 1)[-1]}")
        return Response(dati, media_type=genere, headers={"Content-Disposition": f"{'attachment' if scarica or genere.endswith('stream') else 'inline'}; filename*=UTF-8''{nome}"})

    @app.post("/aggiungi", dependencies=modulo)
    def aggiungi(request: Request, c: C, documenti: Annotated[list[UploadFile], File()]):
        a, bene, male = Archivio(c, pl), 0, []
        for f in documenti[:50]:
            dati = f.file.read(config.MAX_FILE + 1)
            try:
                if len(dati) > config.MAX_FILE:
                    raise Rifiutato("Il file supera 100 MB")
                a.aggiungi(f.filename or "documento", dati)
                bene += 1
            except (Rifiutato, ErrorePaperless) as e:
                male.append(f"{f.filename}: {e}")
        testo = f"{bene} {'documento aggiunto' if bene == 1 else 'documenti aggiunti'}. Ora aspettano di essere letti e archiviati." if bene else ""
        return torna(request, "/documenti?solo=attesa" if bene else "/documenti", " ".join([testo, *male]).strip())

    @app.post("/documento/{id_}/{azione}", dependencies=modulo)
    def agisci(request: Request, id_: str, azione: str, c: C, collocazione: Annotated[str, Form()] = "", scelta: Annotated[str, Form()] = "",
               anno: Annotated[str, Form()] = "", altri_anni: Annotated[str | None, Form()] = None, voce: Annotated[str, Form()] = "", quando: Annotated[str, Form()] = "", parte: Annotated[str, Form()] = "", altro: Annotated[str, Form()] = "", nuovo: Annotated[str, Form()] = "", chi_paga: Annotated[str, Form()] = "", cifra: Annotated[str, Form()] = "", nome: Annotated[list[str], Form()] = [], animale: Annotated[list[str], Form()] = []):
        preso(c, id_)
        a, qui = Archivio(c, pl), f"/documento/{id_}"
        aspettava = panoramica.in_attesa(c, id_) if request.state.ritorno else ()
        prima = request.headers.get("referer", "")
        if azione in ("costo", "fiscale", "pagato", "sollecito") and prima.startswith(config.PUBBLICO + "/"):
            qui = prima
        if azione == "sposta":
            a.sposta(id_, *(collocazione.split("|", 1) + [""])[:2])
            detto = "Spostato. Il PC sposta anche il file alla prossima sincronizzazione."
        elif azione == "verificato":
            a.verificato(id_)
            detto = "Segnato come verificato."
            if not request.state.ritorno and c.execute("SELECT 1 FROM documento WHERE stato='archiviato' AND da_verificare=1").fetchone():
                qui = "/controllare"
        elif azione == "stesso":
            a.cestina(id_)
            qui, detto = "/controllare", "Doppione spostato nel cestino. L'altro documento resta."
        elif azione == "diverso":
            a.diverso(id_)
            qui, detto = "/controllare", "Tengo tutti e due i documenti."
        elif azione == "cestina":
            a.cestina(id_)
            qui, detto = "/documenti", "Spostato nel cestino. Da lì puoi ripristinarlo."
        elif azione == "ripristina":
            a.ripristina(id_)
            detto = "Ripristinato."
        elif azione == "persone":
            ora_ = famiglia.correggi(c, id_, nome, animale, nuovo)
            detto = ("Salvato. Adesso scrivi la tua parte qui sotto, in «Spese»: finché manca, questa spesa non conta." if costi.senza_parte(ora_) and ora_["importo_cent"] is not None
                     else "Persone salvate. Non conta nelle spese e nelle imposte della famiglia." if not famiglia.nostro(c)(ora_) else "Persone salvate. Restano come le hai scelte.")
        elif azione == "sollecito":
            detto = solleciti.rispondi(c, preso(c, id_), scelta, quando, cifra)
        elif azione == "quota":
            costi.spartisci(c, preso(c, id_), fissi.centesimi(parte), altro == "si", famiglia.quale_esterno(c, chi_paga))
            ora_ = preso(c, id_)
            detto = ("Salvato. Scrivi anche la tua parte, altrimenti la spesa non è contata." if costi.senza_parte(ora_) else "Salvato." if not parte.strip()
                     else "Salvato. La tua parte è aggiornata." if costi.conta(ora_) == "no" else "Salvato. Nelle spese conta solo la tua parte.")
        elif azione == "costo":
            costi.scegli(c, id_, scelta or None)
            detto = "Salvato. Resta contata come spesa a sé." if scelta == "a_se" else "Scelta salvata."
        elif azione == "fiscale":
            imposte.scegli(c, id_, scelta == "si", anno, voce, altri_anni)
            detto = f"Segnato per le imposte {anno}." if scelta == "si" else "Segnato come non fiscale."
        elif azione == "pagato":
            d = preso(c, id_)
            if scelta not in ("no", "senza", "oggi") and not quando:  # mai la data di oggi da sola: decide l'anno delle imposte
                partenza = urlsplit(prima)
                request.state.ritorno = request.state.ritorno or (ritorno.valido(f"{partenza.path}?{partenza.query}") if qui == prima else "")
                return torna(request, f"/documento/{id_}#pagamento", "Scrivi quando l'hai pagata, o quando sarà pagata. Se non lo sai, scegli «Non ricordo la data».")
            giorno_ = date.today().isoformat() if scelta == "oggi" or not quando else panoramica.giorno_pagamento(quando)
            dopo = scelta not in ("no", "senza") and giorno_ > date.today().isoformat()  # programmata: fino a quel giorno resta da pagare
            altri = panoramica.segna_pagato(c, d, scelta if scelta in ("no", "senza") else "si", giorno_)
            insieme = ", insieme alla fattura e ai solleciti collegati" if altri else ""
            detto = f"Segnata come da pagare{insieme}." if scelta == "no" else f"Segnata come pagata{insieme}, senza data." if scelta == "senza" else f"Pagamento programmato per il {giorno(giorno_)}{insieme}. Quel giorno passa da sola a pagata." if dopo else f"Segnata come pagata il {giorno(giorno_)}{insieme}."
        else:
            raise HTTPException(404)
        if azione in REGISTRATE:
            db.annota(c, db.TU, REGISTRATE[azione], id_)
        in_elenco = qui == prima and not urlsplit(prima).path.startswith("/documento/")
        return concludi(request, c, qui, detto, None if in_elenco else id_, azione, aspettava)

    # ---------- domande a Qwen4 ----------
    def vivo_qwen(c):
        t = db.leggi_impostazione(c, "assistente_visto")
        return bool(t) and datetime.now(timezone.utc) - datetime.fromisoformat(t) < timedelta(minutes=2)

    @app.get("/chiedi", response_class=HTMLResponse, dependencies=pagina_)
    @app.get("/chiedi/{n}", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_chiedi(request: Request, c: C, n: int | None = None):
        if n and not c.execute("SELECT 1 FROM conversazione WHERE id=?", (n,)).fetchone():
            raise HTTPException(404)
        return pagina(request, "chiedi", n=n, spento=not impostazioni.acceso(c, "assistente"), conversazioni=c.execute("SELECT * FROM conversazione ORDER BY id DESC LIMIT 50").fetchall(), acceso=vivo_qwen(c),
                      messaggi=c.execute("SELECT * FROM messaggio WHERE conversazione=? ORDER BY id", (n,)).fetchall(), mostra=lambda t: chat.mostra(c, t),
                      titoli=lambda x: [r for i in json.loads(x) if (r := c.execute("SELECT id,titolo,da_verificare FROM documento WHERE id=?", (i,)).fetchone())])

    @app.get("/chiedi/{n}/parte", response_class=HTMLResponse, dependencies=pagina_)
    def parte_chiedi(request: Request, c: C, n: int):
        """L'ultimo scambio, che la pagina rilegge mentre Qwen4 scrive."""
        m = c.execute("SELECT * FROM messaggio WHERE conversazione=? ORDER BY id DESC LIMIT 1", (n,)).fetchone()
        if not m:
            raise HTTPException(404)
        return modelli.TemplateResponse(request, "risposta.html", {
            "x": m, "acceso": vivo_qwen(c), "mostra": lambda t: chat.mostra(c, t),
            "titoli": lambda x: [r for i in json.loads(x) if (r := c.execute("SELECT id,titolo,da_verificare FROM documento WHERE id=?", (i,)).fetchone())]})

    @app.post("/chiedi", dependencies=modulo)
    def fai_domanda(request: Request, c: C, testo: Annotated[str, Form()] = "", conversazione: Annotated[int | None, Form()] = None):
        return torna(request, f"/chiedi/{chat.chiedi(c, testo, conversazione)}")

    @app.post("/chiedi/{n}/ferma", dependencies=modulo)
    def ferma_domanda(request: Request, c: C, n: int):
        chat.ferma(c, n)
        return torna(request, f"/chiedi/{n}")

    @app.post("/chiedi/{n}/elimina", dependencies=modulo)
    def elimina_conversazione(request: Request, c: C, n: int):
        c.execute("DELETE FROM conversazione WHERE id=?", (n,))
        return torna(request, "/chiedi", "Conversazione eliminata.")

    # ---------- costi ----------
    @app.get("/costi", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_costi(request: Request, c: C, anno: str = "", rif: bool = False, persona: str = "", mese: str = "", categoria: str = "", mittente: str = "", elenco: str = ""):
        fam, fuori = famiglia.elenco(c), [e["nome"] for e in famiglia.esterni(c)]
        persona = famiglia.scelta(persona, fam, fuori)
        nostro, di_fuori = famiglia.nostro(c), persona == famiglia.ALTRI or persona in fuori
        qui = lambda d: famiglia.solo(famiglia.di(d), persona, fam) and (di_fuori or nostro(d))
        tutte_, attivi = acquisti.spese(c, qui), acquisti.attivi(c)
        docs = [d for d in tutte_ if d["tipo"] not in ("Movimento", "Rimborso", "Interessi")]  # elenchi e domande riguardano i documenti, i totali anche i movimenti
        mov = acquisti.righe(c, qui) if attivi else []
        con_spese = {n for d in costi.righe(c, lambda d: not nostro(d)) for n in famiglia.di(d)} if di_fuori else ()
        esclusi = 0 if persona else sum(costi.conta(d) == "si" for d in costi.righe(c, lambda d: not nostro(d)))
        anni = costi.anni(tutte_, rif)
        quale = int(anno) if anno.isdecimal() and len(anno) == 4 else anni[0] if anni else date.today().year
        if categoria or mittente:
            tutte_ = costi.di_voce(tutte_, categoria, mittente)
        t = dict(sorted(costi.totali(tutte_, None if anno == "senza" else quale, rif).items(), key=lambda x: x[0] != "CHF"))
        n_mese = int(mese) if mese.isdecimal() and len(mese) < 3 and 1 <= int(mese) <= 12 and anno != "senza" else None
        fisso = {k: v for k, v in {"rif": "true" if rif else "", "persona": persona, "categoria": categoria, "mittente": mittente}.items() if v}
        verso_mese = lambda n, a=quale: "/costi?" + urlencode({"anno": a, "mese": n, **fisso})
        mostrati, scelti = t, {"anno": "senza" if anno == "senza" else quale, **({"mese": n_mese} if n_mese else {}), **fisso, **({"elenco": elenco} if elenco in ("categoria", "mittente") else {})}
        verso_voce = lambda **k: "/costi?" + urlencode({**scelti, **k})
        tutte = "/costi?" + urlencode({k: v for k, v in scelti.items() if k not in ("categoria", "mittente")})
        if n_mese:
            nel_mese = costi.totali(costi.del_mese(tutte_, n_mese, rif), quale, rif)
            mostrati = {v: nel_mese.get(v) or costi.vuoto() for v in t or {"CHF": 0}}
        vicino = lambda passo: (lambda k: {"dove": verso_mese(k % 12 + 1, k // 12), "nome": f"{MESI[k % 12].capitalize()} {k // 12}"})(quale * 12 + n_mese - 1 + passo)
        nel_periodo = [m for m in mov if m["data"][:4] == str(quale) and anno != "senza"]
        periodi, prima_ = acquisti.periodi(nel_periodo), acquisti.periodi([m for m in mov if m["data"][:4] == str(quale - 1)])
        intere = casa.ancora_intere(c)
        return pagina(request, "costi", bollette_intere=[d for d in docs if d["id"] in intere and anno != "senza" and costi.anno(d, rif) == quale and (not n_mese or d in costi.del_mese([d], n_mese, rif))], periodi=periodi, periodi_prima=prima_, senza_elenco=[] if n_mese or categoria or mittente else acquisti.senza_elenco(nel_periodo), senza_dettaglio=acquisti.senza_dettaglio([m for m in nel_periodo if not n_mese or int(m["data"][5:7]) == n_mese]),
                      movimenti_dubbi=[m for m in mov if m["esito"] == "forse"], risparmio=costi.risparmio, persona=persona, di_fuori=di_fuori, fuori=[n for n in fuori if n in con_spese or n == persona], elenco=elenco, scelti=scelti,
                      solleciti=[d for d in reversed(docs) if d["tipo"] == "Richiamo" and costi.conta(d) == "da_confermare" and not costi.senza_parte(d)], due_volte=solleciti.contati_due_volte(docs, costi.conta), esclusi=esclusi, oggi_anno=date.today().year, anni=anni, quale="senza" if anno == "senza" else quale, rif=rif, totali=mostrati, mesi=MESI, mese=n_mese, categoria=categoria, mittente=mittente, verso_voce=verso_voce, tutte=tutte, verso_mese=verso_mese, vicino=vicino, tutto_anno="/costi?" + urlencode({"anno": quale, **fisso}), mesi_anno={v: x["mesi"] for v, x in t.items()}, mesi_anno_prima={v: x["mesi_prima"] for v, x in t.items()},
                      grafico=lambda v: v in t and grafici.colonne(t[v]["mesi"], v, t[v]["mesi_prima"], None if anno == "senza" else quale, date.today().month if quale == date.today().year else 12, verso_mese, n_mese, acquisti.mesi(nel_periodo, quale)), barra=grafici.barra,
                      confermare=[(t, [d for d in reversed(docs) if d["tipo"] == t and costi.conta(d) == "da_confermare" and not costi.senza_parte(d)]) for t in sorted(costi.DA_CONFERMARE - {"Richiamo"})], senza_parte=[d for d in reversed(docs) if costi.senza_parte(d) and costi.conta(d) == "da_confermare"], doppioni=costi.doppioni(docs), carte=carte.usate(c, quale, lambda d: famiglia.solo(famiglia.di(d), persona, fam) and nostro(d)) if not di_fuori and anno != "senza" else (False, []))

    @app.post("/costi/tipo", dependencies=modulo)
    def costo_tipo(request: Request, c: C, tipo: Annotated[str, Form()], scelta: Annotated[str, Form()], persona: Annotated[str, Form()] = ""):
        fam = famiglia.elenco(c)
        fuori, nostro = {e["nome"] for e in famiglia.esterni(c)}, famiglia.nostro(c)
        persona = famiglia.scelta(persona, fam, fuori)
        n = costi.scegli_tipo(c, tipo, scelta, lambda d: famiglia.solo(famiglia.di(d), persona, fam) and (persona == famiglia.ALTRI or persona in fuori or nostro(d)))
        return concludi(request, c, "/costi", f"{n} documenti {'contati' if scelta == 'si' else 'esclusi'}.")

    # ---------- terzo pilastro ----------
    @app.get("/pilastro", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_pilastro(request: Request, c: C, fondi: str = ""):
        q = pilastro.quadro(c, famiglia.nostro(c), int(fondi) if fondi in map(str, pilastro.RENDIMENTI) else 2)
        righe = [r for r in q["righe"] if r["valore"] is not None]
        parte = lambda k: [(r[k] or 0) / 100 for r in righe]
        serie = [("Valore raggiunto", "segno", [0 if r["futuro"] else r["valore"] / 100 for r in righe]), ("Parte garantita", "garantita", parte("garantita")), ("Fondi ed eccedenze, stima", "stima", parte("stima"))]
        return pagina(request, "pilastro", q=q, rendimenti=pilastro.RENDIMENTI, ogni=fissi.OGNI, grafico=righe and grafici.pile([str(r["anno"]) for r in righe], [s for s in serie if any(s[2])], "CHF", "Valore del terzo pilastro a fine anno", colonne_larghe=22, ogni=max(1, -(-len(righe) // 7)), riga=("Versato in tutto", parte("versato"))) or "")

    @app.post("/pilastro/{n}", dependencies=modulo)
    def salva_pilastro(request: Request, c: C, n: int, inizio: Annotated[str, Form()] = "", garantito: Annotated[str, Form()] = "", decesso: Annotated[str, Form()] = "", tasso: Annotated[str, Form()] = "",
                       nei_fondi: Annotated[str, Form()] = "", parte: Annotated[str, Form()] = "", parte_data: Annotated[str, Form()] = ""):
        pilastro.salva(c, n, dict(inizio=inizio, garantito=garantito, decesso=decesso, tasso=tasso, nei_fondi=nei_fondi, parte=parte, parte_data=parte_data))
        return torna(request, "/pilastro", "Condizioni salvate.")

    # ---------- spese fisse ----------
    @app.get("/fissi", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_fissi(request: Request, c: C, persona: str = ""):
        fam = famiglia.elenco(c)
        persona = famiglia.scelta(persona, fam)
        gruppi, totali, disdette = fissi.elenco(c, lambda r: famiglia.solo(famiglia.di_fisso(r), persona, fam))
        return pagina(request, "fissi", da_leggere=sum(map(len, fissi.da_leggere(c).values())) if impostazioni.acceso(c, "leggi_fissi") else 0, persona=persona, gruppi=gruppi, totali=totali, disdette=disdette, ogni=fissi.OGNI, assicurazioni=fissi.ASSICURAZIONI, costi=fissi.COSTI,
                      persone=persone(c), finite=c.execute("SELECT * FROM fisso WHERE stato='finito' ORDER BY nome").fetchall(),
                      eliminate=c.execute("SELECT * FROM fisso WHERE stato='eliminato' ORDER BY nome").fetchall(),
                      conti=conti(c),
                      illeggibili=c.execute("SELECT d.id, d.titolo FROM impostazione i JOIN documento d ON i.chiave='fissi:'||d.id WHERE i.valore='errore'").fetchall())

    def persone(c):
        noti = [f["nome"] for f in famiglia.attivi(famiglia.famiglia(c))]
        return noti + [r[0] for r in c.execute("SELECT persona FROM fisso WHERE persona<>'' UNION SELECT persona FROM conto WHERE persona<>'' ORDER BY 1") if r[0] not in noti]

    @app.get("/fissi/{n}", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_fisso(request: Request, c: C, n: int):
        v = c.execute("SELECT * FROM fisso WHERE id=?", (n,)).fetchone()
        if not v:
            raise HTTPException(404)
        quote = fissi.parti(c)
        return pagina(request, "fisso", v=v, futura=fissi.futura(v), annuo=fissi.annuo_mio(v, quote), intero=fissi.annuo(v), parte=quote.get(n), netto=fissi.netto(v), continua=fissi.continua(c, v), prossimo=fissi.prossimo(v), ogni=fissi.OGNI, assicurazioni=fissi.ASSICURAZIONI, costi=fissi.COSTI,
                      persone=persone(c), offerte=fissi.testo_offerte(v),
                      documenti=fissi.storia(c.execute("SELECT f.*, d.titolo FROM fisso_documento f LEFT JOIN documento d ON d.id=f.documento WHERE f.fisso=? ORDER BY f.data DESC", (n,)).fetchall()),
                      movimenti=c.execute("SELECT * FROM movimento WHERE fisso=? ORDER BY data DESC LIMIT 24", (n,)).fetchall())

    @app.post("/fissi", dependencies=modulo)
    async def nuovo_fisso(request: Request):
        f, c = dict(await request.form()), db.apri(percorso_db)
        try:
            fissi.aggiungi(c, f)
        finally:
            c.close()
        return torna(request, "/fissi", "Voce aggiunta.")

    @app.post("/fissi/controllate", dependencies=modulo)
    def fissi_controllate(request: Request, c: C, persona: Annotated[str, Form()] = ""):
        n = c.execute("UPDATE fisso SET controllato=1 WHERE stato='attivo' AND persona=? AND importo_cent IS NOT NULL", (persona,)).rowcount
        return concludi(request, c, "/fissi", f"{n} voci segnate come controllate. Quelle senza importo restano da completare.")

    def torna_da_fisso(request, c, dove, detto):
        """Una spesa fissa si sistema con un salvataggio solo: poi si torna all'elenco di partenza."""
        r = request.state.ritorno
        if not r or urlsplit(request.headers.get("referer", "")).path == "/fissi":
            return concludi(request, c, dove, detto)
        if r == ritorno.CONTROLLO and (p := panoramica.prossima(c, {"fisso"})):
            request.session["prossima"] = p
        return torna(request, r, detto)

    @app.post("/fissi/{n}/{azione}", dependencies=modulo)
    async def agisci_fisso(request: Request, n: int, azione: str):
        f, c = dict(await request.form()), db.apri(percorso_db)
        try:
            if azione == "salva":
                fissi.modifica(c, n, f)
                return torna_da_fisso(request, c, f"/fissi/{n}", "Salvata. I campi che hai corretto restano così.")
            stati = {"finita": ("finito", "Segnata come non più attiva."), "elimina": ("eliminato", "Eliminata. Non verrà creata di nuovo."), "riattiva": ("attivo", "Di nuovo attiva.")}
            if azione not in stati:
                raise HTTPException(404)
            fissi.stato(c, n, stati[azione][0])
            return torna_da_fisso(request, c, "/fissi", stati[azione][1])
        finally:
            c.close()

    def conti(c):
        return c.execute("SELECT k.*, count(m.id) quanti, max(m.data) ultimo FROM conto k LEFT JOIN movimento m ON m.conto=k.id GROUP BY k.id ORDER BY k.nome").fetchall()

    @app.get("/movimento/{n}", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_movimento(request: Request, c: C, n: int):
        x = next(iter(acquisti.righe(c, dove="m.id=?", val=(n,))), None)
        if not x:
            raise HTTPException(404)
        preso_ = lambda i: c.execute("SELECT * FROM documento WHERE id=?", (i,)).fetchone()
        return pagina(request, "movimento", x=x, titoli=lambda ids: [d for i in ids if (d := preso_(i))], origine=preso_(x["origine"]) if x["origine"] else None, attivi=acquisti.attivi(c), rimborsi=rimborsi.di(c, x["id"]))

    @app.post("/movimento/{n}/costo", dependencies=modulo)
    def scegli_movimento(request: Request, c: C, n: int, scelta: Annotated[str, Form()] = ""):
        aspettava = panoramica.in_attesa(c, n)
        acquisti.scegli(c, n, scelta)
        db.annota(c, db.TU, {"conta": "movimento contato nelle spese", "no": "movimento tolto dalle spese", "": "movimento di nuovo deciso dal portale"}.get(scelta, "movimento abbinato al documento"), scelta if scelta not in ("conta", "no", "") else None)
        prima = request.headers.get("referer", "")
        in_elenco = prima.startswith((config.PUBBLICO + "/costi", config.PUBBLICO + "/controllare"))
        return concludi(request, c, prima if in_elenco else f"/movimento/{n}", "Scelta salvata.", None if in_elenco else n, "costo", aspettava)

    @app.get("/movimenti", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_movimenti(request: Request, c: C, anno: str = "", chi: str = "", solo: str = "", scegli: bool = False, conto: Annotated[int, Query(ge=0, le=10**9)] = 0):
        uno = c.execute("SELECT * FROM conto WHERE id=?", (conto,)).fetchone()
        conto = uno["id"] if uno else 0
        anni = [r[0] for r in c.execute("SELECT DISTINCT substr(data,1,4) FROM movimento WHERE ? IN (0,conto) ORDER BY 1 DESC", (conto,))]
        quale = anno if anno in anni else anni[0] if anni else ""
        return pagina(request, "movimenti", scegli=scegli, annulla=insieme_.annullabile(c) if scegli else None, da_segnare=len(acquisti.da_segnare(c)), conto=uno, conti=conti(c), persone=[f["nome"] for f in famiglia.attivi(famiglia.elenco(c))], anni=anni, quale=quale, chi=chi, esercenti=movimenti.per_esercente(c, quale),
                      solo=solo if solo == "senza" else "", attivi=acquisti.attivi(c), righe=[m for m in c.execute("""SELECT m.*, k.nome conto_nome FROM movimento m JOIN conto k ON k.id=m.conto WHERE substr(m.data,1,4)=? AND (?='' OR m.esercente=?)
                                         AND (?<>'senza' OR m.esito IN ('giro','contanti') AND m.importo_cent>0) AND ? IN (0,m.conto) ORDER BY m.data DESC LIMIT 500""", (quale, chi, chi, solo, conto)) if solo != "senza" or acquisti.nascosto(m)])

    @app.get("/movimenti/pagate", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_pagate(request: Request, c: C):
        tutte = acquisti.da_segnare(c)
        return pagina(request, "pagate", nuove=[x for x in tutte if not x[0]["pagato"]], diverse=[x for x in tutte if x[0]["pagato"]])

    @app.post("/movimenti/pagate", dependencies=modulo)
    def segna_pagate(request: Request, c: C, scelte: Annotated[list[str], Form()] = []):
        n = acquisti.segna_pagate(c, set(scelte))
        return torna(request, "/movimenti/pagate", "Non hai scelto nessuna fattura." if not n else "Data salvata per una fattura." if n == 1 else f"Data salvata per {n} fatture.")

    @app.post("/movimenti", dependencies=modulo)
    def carica_movimenti(request: Request, c: C, file: Annotated[UploadFile, File()], conto: Annotated[str, Form()] = "", persona: Annotated[str, Form()] = ""):
        dati = file.file.read(10_000_001)
        if len(dati) > 10_000_000:
            raise Rifiutato("Il file supera 10 MB")
        if dati.startswith(b"%PDF"):
            raise Rifiutato("Gli estratti conto in PDF si aggiungono dalla pagina Documenti: i movimenti si leggono da lì")
        righe, chiaro = movimenti.esamina(dati)
        if not chiaro:
            movimenti.metti_in_attesa(c, conto, persona, righe)
            return torna(request, "/movimenti/verso")
        return caricati(request, c, movimenti.importa(c, conto, persona, righe))

    @app.get("/movimenti/verso", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_verso(request: Request, c: C):
        x = movimenti.in_attesa(c)
        if not x:
            return RedirectResponse("/movimenti", 303)
        gruppi = [(nome, [r for r in x["righe"] if (r[2] > 0) == uscita and r[2]]) for nome, uscita in (("Uscite", True), ("Entrate", False))]
        return pagina(request, "verso", conto=x["conto"], gruppi=[(nome, rr, sum(abs(r[2]) for r in rr), rr[0][3] if len({r[3] for r in rr}) == 1 else None) for nome, rr in gruppi])

    @app.post("/movimenti/verso", dependencies=modulo)
    def decidi_verso(request: Request, c: C, scelta: Annotated[str, Form()]):
        n = movimenti.decidi(c, scelta)
        return torna(request, "/movimenti", "File scartato: nessun movimento aggiunto.") if scelta == "annulla" else caricati(request, c, n)

    def caricati(request, c, n):
        nuove = movimenti.ricorrenti(c)
        return torna(request, "/fissi" if nuove else "/movimenti", f"{n} movimenti nuovi, {nuove} spese ricorrenti trovate.")

    @app.post("/conti/{n}/elimina", dependencies=modulo)
    def elimina_conto(request: Request, c: C, n: int):
        c.execute("DELETE FROM conto WHERE id=?", (n,))
        acquisti.collega(c)
        return torna(request, "/movimenti", "Movimenti tolti dal portale. Le voci già create restano.")

    # ---------- salute ----------
    @app.get("/salute", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_salute(request: Request, c: C, persona: str | None = None, sezione: str = ""):
        return pagina(request, "salute", **vista_salute.cartella(c, persona, sezione, request.query_params))

    def da_confermare(c, documento):
        d = c.execute("SELECT persone FROM documento WHERE id=?", (documento,)).fetchone()
        p = salute.persona(d) if d else ""
        return "/salute?" + urlencode({"persona": p or famiglia.COMUNE, "sezione": "confermare"})

    @app.post("/salute/corpo/fonte", dependencies=modulo)
    def fonte_corpo(request: Request, c: C, gruppo: Annotated[str, Form()] = "", fonte: Annotated[str, Form()] = "", persona: Annotated[str, Form()] = ""):
        corpo.scegli_fonte(c, next((f["nome"] for f in famiglia.elenco(c) if f["breve"] == persona), persona), gruppo, fonte)
        return torna(request, "/salute?" + urlencode({"persona": persona, "sezione": "corpo"}), "Fonte cambiata.")

    @app.get("/salute/misure/{id_}", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_misure(request: Request, id_: str, c: C):
        trovate = salute.scritte(c, id_)
        if not trovate:
            return RedirectResponse(da_confermare(c, id_), 303)
        d, numeri, parole = trovate[0]
        giorni = {}
        for m in sorted(numeri, key=lambda m: m["data"] or "", reverse=True):
            giorni.setdefault(m["data"], []).append(m)
        return pagina(request, "salute_misure", indietro=da_confermare(c, id_), d=d, giorni=giorni, quante=len(numeri), parole=parole, dubbi=json.loads(d["clinica"]).get("dubbi", []))

    @app.post("/salute/verifica/{id_}/annulla", dependencies=modulo)
    def annulla_verifica(request: Request, id_: str, c: C):
        n = salute.annulla_verifica(c, id_)
        return torna(request, da_confermare(c, id_), f"{n} {'valore torna' if n == 1 else 'valori tornano'} da confermare.")

    @app.post("/salute/misure/{id_}", dependencies=modulo)
    async def conferma_misure(request: Request, id_: str):
        f = await request.form()
        scarta = f.get("scarta")
        scelte = []
        for x in [scarta] if scarta else f.getlist("scelta"):
            n, _, nome = str(x).partition("|")
            scelte.append({"n": int(n) if n.isdigit() else -1, "nome": nome, "data": f.get("data"), "valore": f.get(f"valore-{n}"), "unita": f.get(f"unita-{n}")})
        c = db.apri(percorso_db)
        try:
            with db.transazione(c):
                quanti = salute.conferma_scritte(c, id_, scelte, "scartato" if scarta else "confermato")
            restano = any(numeri for _, numeri, _ in salute.scritte(c, id_))
            avviso = "Valore scartato." if scarta else "Scegli almeno un valore." if not quanti else "Un valore confermato." if quanti == 1 else f"{quanti} valori confermati."
            return torna(request, f"/salute/misure/{id_}" if restano else da_confermare(c, id_), avviso)
        finally:
            c.close()

    # ---------- persone ----------
    @app.get("/persone", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_persone(request: Request, c: C):
        fam, oggi = famiglia.elenco(c), date.today()
        docs = c.execute(f"SELECT * FROM documento WHERE stato IN {VISIBILI}").fetchall()
        spese, agenda, serie = acquisti.spese(c), panoramica.agenda(c, indietro=365), salute.serie(c)
        x = imposte.dossier(c, oggi.year - 1)
        fiscali = [d for v in x["voci"] for d in v["documenti"]] + x["sciolti"]
        gruppi = []
        for k, nome in [s for s in famiglia.schede(c, fam)[1:] if s[0] != famiglia.ANIMALI] or [(f["breve"], f["breve"]) for f in fam]:
            di = lambda d: famiglia.riguarda(famiglia.di(d), k, fam)
            suoi = lambda d: famiglia.solo(famiglia.di(d), k, fam)
            t = costi.totali([d for d in spese if suoi(d)], oggi.year).get("CHF")
            _, fisse, _ = fissi.elenco(c, lambda r: famiglia.solo(famiglia.di_fisso(r), k, fam))
            sue = [s for s in serie if famiglia.gruppo([s[0]] if s[0] else [], fam) == k]
            gruppi.append({"chiave": k, "nome": next((f["nome"] for f in fam if f["breve"] == k), nome), "documenti": sum(map(di, docs)), "speso": t["totale"] if t else 0, "fisse": fisse.get("CHF", 0),
                           "scadenze": [a for a in agenda if a["mancano"] >= 0 and famiglia.riguarda(a["persone"], k, fam)], "ritardo": sum(a["mancano"] < 0 and famiglia.riguarda(a["persone"], k, fam) for a in agenda), "esami": len(sue), "fuori": sum(salute.fuori(salute.ultimo(s[3])) for s in sue), "fiscali": sum(map(di, fiscali))})
        return pagina(request, "persone", gruppi=gruppi, anno=oggi.year)

    # ---------- impostazioni ----------
    def collegamenti_della_casa(c):
        parti = json.loads(db.leggi_impostazione(c, "casa_parti", "{}"))
        nomi = casa.nomi_contatori(parti["io"], parti.get("altro", "")) if parti.get("io") else {"auto_mio": "La mia auto", "auto_altro": "L'auto dell'altro appartamento"}
        return {"giri": casa.giri(c), "ogni_casa": casa.OGNI, "quando": casa.QUANDO, "cosa": casa.COSA, "auto": {k: nomi[k] for k in casa.AUTO}}

    @app.get("/impostazioni", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_impostazioni(request: Request, c: C, conferma: str = "", valore: str = ""):
        chiedi = impostazioni.da_confermare(c, conferma, valore) if conferma in impostazioni.VOCI and valore in (impostazioni.VOCI[conferma].scelte or ()) else None
        chi = {g: [x | {"documenti": (n := famiglia.quanti(c, g, x["nome"]))[0], "altro": n[1]} for x in elenco] for g, elenco in (("persone", famiglia.famiglia(c)), ("esterni", famiglia.esterni(c)), ("animali", famiglia.animali(c)))}
        return pagina(request, "impostazioni", corpo=corpo.collegamenti(c), ogni=corpo.OGNI, di_casa=famiglia.elenco(c), aree=impostazioni.AREE, scelto=lambda k: impostazioni.scelto(c, k), conferma=conferma if chiedi else "", valore=valore, comporta=chiedi, chi=chi,
                      attesa_lettore=bool(db.leggi_impostazione(c, "lettore_scelto")), giro=db.leggi_impostazione(c, "ultimo_giro"), copia=stato_copia(c), pc=json.loads(db.leggi_impostazione(c, "stato_pc", "{}")),
                      regole=[imposte.regole(c, a) for a in sorted(imposte.anni_con_regole(c), reverse=True)], indirizzi=[("Portale", config.PUBBLICO), ("Paperless", config.PAPERLESS_PUBBLICO), ("Chiavi di accesso", config.OIDC)], **collegamenti_della_casa(c))

    @app.post("/impostazioni/persone", dependencies=modulo)
    def salva_persona(request: Request, c: C, nome: Annotated[str, Form()] = "", prima: Annotated[str, Form()] = "", breve: Annotated[str, Form()] = "", figlio: Annotated[bool, Form()] = False, nascita: Annotated[str, Form(max_length=10)] = "", sesso: Annotated[str, Form(max_length=1)] = ""):
        famiglia.salva_persona(c, prima, nome, breve, figlio, nascita, sesso)
        db.annota(c, db.TU, f"{'cambiata' if prima else 'aggiunta'} una persona della famiglia")
        return torna(request, "/impostazioni#persone", "Salvato. Il nome è aggiornato in tutti i documenti." if prima else "Persona aggiunta. Vale anche per le prossime scansioni.")

    @app.post("/impostazioni/esterni", dependencies=modulo)
    def salva_esterno(request: Request, c: C, nome: Annotated[str, Form()] = "", prima: Annotated[str, Form()] = ""):
        famiglia.salva_esterno(c, prima, nome)
        db.annota(c, db.TU, f"{'cambiata' if prima else 'aggiunta'} una persona fuori dalla famiglia")
        return torna(request, "/impostazioni#esterni", "Salvato. Il nome è aggiornato in tutti i documenti." if prima else "Persona aggiunta. La trovi in «Di chi è», nella pagina di ogni documento.")

    @app.post("/impostazioni/animali", dependencies=modulo)
    def salva_animale(request: Request, c: C, nome: Annotated[str, Form()] = "", prima: Annotated[str, Form()] = "", specie: Annotated[str, Form()] = "", razza: Annotated[str, Form()] = "", sesso: Annotated[str, Form()] = ""):
        famiglia.salva_animale(c, prima, nome, specie.lower(), razza, sesso)
        db.annota(c, db.TU, f"{'cambiato' if prima else 'aggiunto'} un animale")
        return torna(request, "/impostazioni#animali", "Salvato. Il nome è aggiornato in tutti i documenti." if prima else "Animale aggiunto. Vale anche per le prossime scansioni.")

    @app.post("/impostazioni/salute/{fonte}", dependencies=modulo)
    def regola_corpo(request: Request, c: C, fonte: str, azione: Annotated[str, Form()] = "salva", acceso: Annotated[bool, Form()] = False, persona: Annotated[str, Form()] = "", gruppi: Annotated[list[str], Form()] = [], ogni: Annotated[int, Form()] = 0):
        if azione == "aggiorna":
            corpo.chiedi(c, fonte)
            detto = "Richiesta partita: il PC legge tra un minuto."
        elif azione == "cancella":
            detto = f"{corpo.togli(c, fonte)} misure cancellate, collegamento tolto."
        else:
            corpo.regola(c, fonte, acceso, persona, gruppi, ogni)
            detto = "Salvato."
        return torna(request, "/impostazioni#salute", detto)

    @app.post("/impostazioni/casa/{fonte}", dependencies=modulo)
    def regola_casa(request: Request, c: C, fonte: str, azione: Annotated[str, Form()] = "salva", acceso: Annotated[bool, Form()] = False, ogni: Annotated[int, Form()] = 0, cosa: Annotated[list[str], Form()] = [], contatore: Annotated[str, Form()] = ""):
        if azione == "aggiorna":
            casa.chiedi_giro(c, fonte)
            detto = "Richiesta partita: il PC legge tra un minuto."
        elif azione == "scollega":
            casa.chiedi_scollega(c, fonte)
            detto = "Richiesta partita: il PC toglie la credenziale tra un minuto e controlla che non ci sia più."
        else:
            prima = casa.giri(c)["wallbox"]["contatore"]
            casa.regola_giro(c, fonte, acceso, ogni, cosa, contatore)
            detto = "Salvato. Le ricariche già lette sono passate all'altra auto: controlla i mesi scelti in Spese della casa, Dati." if casa.giri(c)["wallbox"]["contatore"] != prima else "Salvato."
        return torna(request, "/impostazioni#collegamenti-casa", detto)

    @app.post("/impostazioni/{genere}/{azione}", dependencies=modulo)
    def archivia_nome(request: Request, c: C, genere: str, azione: str, nome: Annotated[str, Form()] = ""):
        if genere not in ("persone", "esterni", "animali") or azione not in ("archivia", "ripristina", "elimina"):
            raise HTTPException(404)
        if azione == "elimina":
            famiglia.elimina(c, genere, nome)
        else:
            famiglia.archivia(c, genere, nome, azione == "archivia")
        fatto = {"archivia": ("archiviat", "I suoi documenti restano dove sono."), "ripristina": ("ripristinat", "Torna tra le scelte."), "elimina": ("eliminat", "")}[azione]
        parola = fatto[0] + ("o" if genere == "animali" else "a")
        db.annota(c, db.TU, f"{parola} { {'persone': 'una persona della famiglia', 'esterni': 'una persona fuori dalla famiglia'}.get(genere, 'un animale')}")
        return torna(request, f"/impostazioni#{genere}", f"{nome} {'è stato' if genere == 'animali' else 'è stata'} {parola}. {fatto[1]}".strip())

    @app.post("/impostazioni/{chiave}", dependencies=modulo)
    def cambia_impostazione(request: Request, c: C, chiave: str, valore: Annotated[str, Form()] = "", conferma: Annotated[bool, Form()] = False):
        valore = impostazioni.controlla(chiave, valore)
        if not conferma and impostazioni.da_confermare(c, chiave, valore):
            return RedirectResponse(f"/impostazioni?{urlencode({'conferma': chiave, 'valore': valore})}#{chiave}", 303)
        cambiata = impostazioni.cambia(c, chiave, valore)
        if cambiata and chiave == "movimenti_spese":
            acquisti.collega(c)
        return torna(request, f"/impostazioni#{chiave}", "Salvato." if cambiata else None)

    # ---------- animali ----------
    @app.get("/animali", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_animali(request: Request, c: C, animale: str = "", spese: str = "", anno: Annotated[int | None, Query(ge=1900, le=2100)] = None):
        bestie, scelto = famiglia.animali(c), famiglia.quale_animale(c, animale)
        docs = [d for d in c.execute(f"SELECT * FROM documento WHERE stato IN {VISIBILI} ORDER BY data IS NULL, data DESC, id DESC") if famiglia.gruppo(famiglia.di(d), []) == famiglia.ANIMALI]
        di_bestie = lambda d: famiglia.gruppo(famiglia.di(d), []) == famiglia.ANIMALI
        tutte = costi.righe(c, di_bestie) + rimborsi.righe(c, di_bestie)
        anni = costi.anni(tutte) or [date.today().year]
        anno = anno if anno in anni else anni[0]
        gruppi, contate = [], []
        spese = "insieme" if spese == "insieme" else famiglia.quale_animale(c, spese)
        for a in [*bestie, {"nome": ""}]:
            sue = [d for d in tutte if famiglia.di_animale(famiglia.di(d), a["nome"])]
            if spese and spese == (a["nome"] or "insieme"):
                contate = [d for t in costi.totali(sue, anno).values() for d in t["documenti"]]
            suoi = [d for d in docs if (famiglia.BESTIA + a["nome"] in famiglia.di(d) if a["nome"] else famiglia.di_animale(famiglia.di(d), ""))]
            if suoi or a["nome"] and not a.get("archiviato"):
                gruppi.append(a | {"documenti": len(suoi), "speso": {v: t["totale"] for v, t in costi.totali(sue, anno).items() if t["totale"]}, "ultimo": next((d for d in suoi if d["categoria"] == "Veterinario"), None)})
        return pagina(request, "animali", gruppi=gruppi, bestie=[g for g in gruppi if g["nome"]], animale=scelto, spese=spese, anni=anni, anno=anno,
                      docs=contate if spese else [d for d in docs if not scelto or famiglia.BESTIA + scelto in famiglia.di(d)],
                      totale={v: t["totale"] for v, t in costi.totali(tutte, anno).items() if t["totale"]},
                      fisse=[r for r in c.execute("SELECT * FROM fisso WHERE stato='attivo' AND tipo='Animali' ORDER BY nome") if not scelto or scelto.casefold() in r["persona"].casefold()], annuo=fissi.annuo, oggi=date.today().isoformat())

    # ---------- imposte ----------
    @app.get("/imposte", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_imposte(request: Request, c: C, anno: Annotated[int | None, Query(ge=1990, le=2100)] = None, persona: str = ""):
        anni, fam = imposte.anni(c), famiglia.elenco(c)
        persona = famiglia.scelta(persona, fam)
        anno = anno or date.today().year - 1
        tutto = imposte.dossier(c, anno)
        return pagina(request, "imposte", anni=sorted({*anni, anno}, reverse=True), segnati=imposte.segnati(c), chiuso=anno < date.today().year, x=tutto, persona=persona,
                      y=tutto if not persona else imposte.dossier(c, anno, lambda d: famiglia.riguarda(famiglia.di(d), persona, fam), altri=persona == famiglia.ALTRI))

    @app.post("/imposte/{anno}/conferma", dependencies=modulo)
    def conferma_imposte(request: Request, c: C, anno: int, persona: Annotated[str, Form()] = ""):
        fam, nostro = famiglia.elenco(c), famiglia.nostro(c)
        ids = [d["id"] for d in c.execute("SELECT id, persone, persone_mano, animali, area, categoria FROM documento WHERE fiscale=1 AND (anno_fiscale=?1 OR EXISTS(SELECT 1 FROM json_each(altri_anni_fiscali) WHERE value=?1)) AND fiscale_da_confermare=1 AND stato='archiviato'", (anno,))
               if nostro(d) and famiglia.riguarda(famiglia.di(d), famiglia.scelta(persona, fam), fam)]
        c.executemany("UPDATE documento SET fiscale_mano=1, fiscale_da_confermare=0 WHERE id=?", [(i,) for i in ids])
        n = len(ids)
        return torna(request, f"/imposte?anno={anno}", f"{n} proposte confermate.")

    @app.post("/imposte/{anno}/voce", dependencies=modulo)
    def voce_imposte(request: Request, c: C, anno: int, voce: Annotated[str, Form()], riguarda: Annotated[str, Form()] = "no"):
        imposte.riguarda(c, anno, voce, riguarda == "si")
        return torna(request, f"/imposte?anno={anno}", f"«{voce}» è di nuovo tra le voci attese." if riguarda == "si" else f"«{voce}» non viene più segnalata per il {anno}.")

    @app.post("/imposte/{anno}/completa", dependencies=modulo)
    def voce_completa(request: Request, c: C, anno: int, voce: Annotated[str, Form()], completa: Annotated[str, Form()] = "si"):
        imposte.completa(c, anno, voce, completa == "si")
        return torna(request, f"/imposte?anno={anno}", f"«{voce}» è completa." if completa == "si" else f"«{voce}» è di nuovo da completare.")

    @app.get("/imposte/{anno}/documenti.zip", dependencies=pagina_)
    def zip_imposte(c: C, anno: int):
        return Response(imposte.pacchetto(c, pl, anno), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="Imposte {anno}.zip"'})

    @app.post("/salute/referto/{id_}", dependencies=modulo)
    def referto(request: Request, id_: str, c: C):
        n = salute.conferma_referto(c, id_)
        return concludi(request, c, da_confermare(c, id_), f"{n} valori confermati.")

    @app.post("/salute/{id_}/{azione}", dependencies=modulo)
    async def valore(request: Request, id_: int, azione: str):
        f = dict(await request.form())
        c = db.apri(percorso_db)
        try:
            if azione == "conferma":
                salute.conferma(c, id_, f)
            elif azione == "scarta":
                salute.scarta(c, id_)
            else:
                raise HTTPException(404)
            d = c.execute("SELECT documento FROM valore WHERE id=?", (id_,)).fetchone()
            return concludi(request, c, da_confermare(c, d[0] if d else None), "Valore confermato." if azione == "conferma" else "Valore scartato.")
        finally:
            c.close()

    # ---------- agenti ----------
    @app.get("/agenti", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_agenti(request: Request, c: C):
        a = c.execute("""SELECT a.*, p.aree, p.medici, p.modifica, p.fine, p.imposte FROM agente a LEFT JOIN permesso p
                         ON p.agente=a.id AND p.spento IS NULL AND p.fine>? WHERE a.revocato IS NULL ORDER BY a.nome""", (db.iso(),)).fetchall()
        return pagina(request, "agenti", agenti=a, durate=permessi.durate(c), accesi_agenti=impostazioni.acceso(c, "agenti"), modificabile=impostazioni.acceso(c, "agenti_modifica"), anni=imposte.anni(c))

    @app.post("/agenti", dependencies=modulo)
    def nuovo_agente(request: Request, c: C, nome: Annotated[str, Form()] = ""):
        # La chiave si mostra una volta sola, nella risposta: mai in un cookie.
        chiave = permessi.crea_agente(c, nome)
        return pagina(request, "chiave", nome=nome.strip(), chiave=chiave, indirizzo=config.PUBBLICO)

    @app.post("/agenti/{id_}/{azione}", dependencies=modulo)
    def agente(request: Request, id_: int, azione: str, c: C, aree: Annotated[list[str], Form()] = [], durata: Annotated[str, Form()] = "",
               medici: Annotated[bool, Form()] = False, modifica: Annotated[bool, Form()] = False,
               imposte_anno: Annotated[str, Form()] = ""):
        if azione == "accendi":
            permessi.attiva(c, id_, aree, durata, medici, modifica, imposte=int(imposte_anno) if imposte_anno.isdigit() else None)
            detto = f"Accesso acceso per {durata}."
        elif azione == "spegni":
            permessi.spegni(c, id_)
            detto = "Accesso spento."
        elif azione == "revoca":
            permessi.revoca_agente(c, id_)
            detto = "Agente eliminato. La sua chiave non vale più."
        else:
            raise HTTPException(404)
        return torna(request, "/agenti", detto)

    @app.get("/registro", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_registro(request: Request, c: C, da: Annotated[int, Query(le=10**9)] = 0):
        return pagina(request, "registro", da=max(0, da), righe=c.execute("""SELECT r.*, d.titolo FROM registro r LEFT JOIN documento d ON d.id=r.documento
                                                            ORDER BY r.id DESC LIMIT 101 OFFSET ?""", (max(0, da),)).fetchall())

    # ---------- casa divisa ----------
    A = Annotated[int | None, Query(ge=1990, le=2100)]

    def comune(c, sezione, anno=None):
        """Le parti comuni sono le stesse che vede l'altro appartamento; il resto si aggiunge solo qui."""
        return quadro(casa.condivisi(c), sezione, anno, date.today(), "/casa")

    def vai_alla_voce(c, tutte, anno):
        """Dove porta ogni riga del riepilogo: alla spesa se è una sola, altrimenti all'elenco di quel tipo."""
        quale, esito = comune(c, "", anno)["quale"], {}
        for v in tutte:
            if v["anno"] == quale and casa.in_comune(v) and (v["mia"] or v["sua"]):
                esito[v["genere"]] = f"/casa/spese?{urlencode({'anno': quale, 'tipo': v['genere']})}" if v["genere"] in esito else f"/casa/voce/{v['id']}"
        return esito

    @app.get("/casa", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_casa(request: Request, c: C, anno: A = None):
        tutte, registro = casa.registro(c)
        guai = [(a, "energia", 0 if e["foglio"] else len(e["avvisi"]) + bool(casa.altra_divisione([v for v in tutte if v["anno"] == a], e))) for a, e in casa.energia(c).items()]
        guai += [(a, "spese", n) for a, n in (Counter(v["anno"] for v in tutte if v["dubbi"]) + Counter(v["anno"] for v in casa.scostamenti(c, tutte).values())).items()]
        return pagina(request, "casa", v=comune(c, "", anno), sezione="", saldo=sum(x["pago_altro"] - x["sua"] for x in tutte), vai=vai_alla_voce(c, tutte, anno), da_dividere=sum(not d["paga"] for d in casa.da_dividere(c)), registro=registro, guai=sorted(x for x in guai if x[2]))

    def confronto_anni(c, parti, quale, scelti):
        """Un grafico per anno scelto, tutti nella stessa scala. Senza una scelta ci sono tutti gli anni."""
        tutti = casa.confronto(c)
        visti = [a for a in tutti if a in (scelti or tutti)] or list(tutti)
        nomi = [(k, n.format(io=parti.get("io", ""), altro=parti.get("altro", ""))) for k, n in casa.MISURE if not k.startswith("auto") or any(any(x[k]) for x in tutti.values())]
        massimo = max((v + (y or 0) for a in visti for k, x in tutti[a].items() for v, y in zip(x, tutti[a].get("auto-" + k, [0] * 12)) if v), default=0)
        via = lambda anni: "/casa/energia?" + urlencode([("anno", quale)] + ([] if len(anni) in (0, len(tutti)) else [("confronto", a) for a in anni])) + "#confronto"
        return {"misure": nomi, "confronto": [{"anno": a, "dati": tutti[a], "grafico": grafici.gruppi(casa.M3, [(n, k, tutti[a][k]) for k, n in nomi], "kWh", str(a), massimo),
                                               "doppi": (casa.stabile(c, a) or {"avvisi": []})["avvisi"]} for a in visti],
                "anni_confronto": [(a, a in visti, via([y for y in tutti if (y in visti) != (y == a)] if len(visti) < len(tutti) else [a])) for a in tutti], "tutti": (len(visti) == len(tutti), via([]))}

    @app.get("/casa/energia", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_casa_energia(request: Request, c: C, anno: A = None, confronto: Annotated[list[int] | None, Query(max_length=30)] = None):
        v = comune(c, "energia", anno)
        quale = v["quale"]
        e, letture = casa.energia(c).get(quale), casa.letture(c, quale)
        parti = json.loads(db.leggi_impostazione(c, "casa_parti", "{}"))
        nomi = casa.nomi_contatori(parti.get("io", ""), parti.get("altro", ""))
        return pagina(request, "casa", v=v, sezione="energia", intere=casa.ancora_intere(c), foglio=e, stabile=(st := casa.stabile(c, quale)), g_rete=st and grafici.pile(casa.M3, [("Comprata", "segno", [m["rete"] for m in st["mesi"]])], "kWh", "Energia comprata per mese"), diverso=e and casa.altra_divisione([x for x in casa.registro(c)[0] if x["anno"] == quale], e),
                     fatture=[] if e else casa.bollette(c, quale), contatori={nomi[k]: x for k, x in letture.items() if any(x)}, **confronto_anni(c, parti, quale, confronto))

    @app.get("/casa/spese", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_casa_spese(request: Request, c: C, anno: A = None, tipo: str = ""):
        tutte = casa.registro(c)[0]
        anni = sorted({date.today().year, *(x["anno"] for x in tutte if x["anno"])}, reverse=True)
        quale = anno if anno in anni else max((x["anno"] for x in tutte if x["anno"]), default=anni[0])
        sue = [v | {"comune": casa.in_comune(v)} for v in tutte if v["anno"] == quale]
        tipo = tipo if any(v["genere"] == tipo for v in sue) else ""
        sue = [v for v in sue if not tipo or v["genere"] == tipo and v["comune"]]
        return pagina(request, "casa", v=comune(c, "spese", quale), sezione="spese", anni_spese=anni, quale=quale, voci=sue, tipo=tipo, documenti=casa.documenti_di(c, sue), divise=casa.divise(c, quale),
                      scostamenti=[x for x in casa.scostamenti(c, tutte).values() if x["anno"] == quale], da_dividere=casa.da_dividere(c))

    def dati_resoconto(c, anno):
        r = resoconto.leggi(c, anno)
        scelto = anno if any(x["anno"] == anno for x in r["anni"]) else None
        if anno and not scelto:
            r = resoconto.leggi(c)
        massimo = max((max(abs(x["effetto"]), abs(x["effetto"] + x["aperto"]), abs(x["aperto"])) for x in r["anni"]), default=0)
        tetto = max((sum(x) for _, x in r["generi"]), default=0)
        return {"r": r, "scelto": scelto, "tipi": [g for g, _ in casa.GENERI], "coppie": [(g, g) for g, _ in casa.GENERI], "scelte_regole": [(k, r["regole"][k][0]) for k in r["usate"]], "v": comune(c, "resoconto"), "g": {"anticipi": {x["anno"]: grafici.anticipo(x["effetto"], x["aperto"], massimo) for x in r["anni"]}, "tipi": {g: grafici.parti(x, tetto) for g, x in r["generi"]}}}

    @app.get("/casa/resoconto", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_resoconto(request: Request, c: C, anno: A = None):
        return pagina(request, "casa", sezione="resoconto", **dati_resoconto(c, anno))

    @app.get("/casa/resoconto/excel", dependencies=pagina_)
    def resoconto_excel(c: C):
        return Response(resoconto_file.excel(c), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="Spese della casa {date.today()}.xlsx"'})

    @app.get("/casa/resoconto/pdf", dependencies=pagina_)
    def resoconto_pdf(c: C, anno: A = None):
        return Response(resoconto_file.pdf(c, anno), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="Spese della casa {anno or date.today()}.pdf"'})

    @app.post("/casa/resoconto/pdf", dependencies=modulo)
    def resoconto_pdf_scelte(c: C, chiavi: Annotated[str, Form(max_length=2_000_000)], anno: Annotated[str, Form(pattern=r"^(\d{4})?$")] = ""):
        """Solo le righe che si stanno guardando, nell'ordine in cui sono."""
        try:
            scelte = json.loads(chiavi)
            if not isinstance(scelte, list) or not all(isinstance(k, str) for k in scelte):
                raise ValueError
            return Response(resoconto_file.pdf(c, int(anno) if anno else None, scelte), media_type="application/pdf")
        except Rifiutato as e:
            return JSONResponse({"errore": str(e)}, 422)
        except ValueError:
            return JSONResponse({"errore": "Righe non valide"}, 422)

    @app.post("/casa/resoconto", dependencies=modulo)
    def correggi_resoconto(request: Request, c: C, azione: Annotated[str, Form()], chiave: Annotated[str, Form(max_length=600)] = "", campo: Annotated[str, Form(max_length=20)] = "", valore: Annotated[str, Form(max_length=400)] = "", quanto: Annotated[str, Form(max_length=40)] = "", anno: Annotated[str, Form(pattern=r"^(\d{4})?$")] = ""):
        """Una correzione. Risponde con il resoconto già ricalcolato, da mettere al posto di quello di prima."""
        try:
            detto = resoconto.annulla(c) if azione == "annulla" else resoconto.ripristina(c, chiave) if azione == "ripristina" else resoconto.togli(c, chiave, azione == "togli") if azione in ("togli", "rimetti") else resoconto.aggiungi(c, chiave, azione == "aggiungi") if azione in ("aggiungi", "leva") else resoconto.cambia(c, chiave, campo, valore, quanto)
        except Rifiutato as e:
            return JSONResponse({"errore": str(e)}, 422)
        return JSONResponse({"detto": detto or "Era già così", "pagina": modelli.get_template("casa_resoconto.html").render(dati_resoconto(c, int(anno) if anno else None))}, headers={"Cache-Control": "no-store"})

    @app.get("/casa/voce/{n}", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_casa_voce(request: Request, c: C, n: int):
        tutte = casa.registro(c)[0]
        if not (x := next((v for v in tutte if v["id"] == n), None)):
            raise HTTPException(404)
        simili = [v for v in tutte if v["genere"] == x["genere"] and v["genere"] != "Altro" and v["anno"] and casa.in_comune(v) and (v["mia"] or v["sua"])] if casa.in_comune(x) else []
        documenti = casa.documenti_di(c, [x])[n]
        return pagina(request, "casa_voce", v=comune(c, "spese", x["anno"]), x=x, comune=casa.in_comune(x), pagamenti=casa.pagamenti(c, x, json.loads(db.leggi_impostazione(c, "casa_parti", "{}")).get("altro", "")), simili=simili if len(simili) > 1 else [], documenti=documenti,
                      scostamenti=[s for k, s in casa.scostamenti(c, tutte).items() if s["id"] == n], energia=casa.energia(c).get(x["anno"]) if x["genere"] == "Energia elettrica" else None)

    @app.post("/casa/energia/valori", dependencies=modulo)
    def valori_casa(request: Request, c: C, anno: Annotated[int, Form(ge=1990, le=2100)], valori: Annotated[str, Form()]):
        casa.usa_corretti(c, anno, valori == "corretti")
        return torna(request, f"/casa/energia?anno={anno}", "Adesso valgono i valori corretti." if valori == "corretti" else "Adesso valgono di nuovo i valori del foglio.")

    @app.post("/casa/parte", dependencies=modulo)
    def parte_casa(request: Request, c: C, documento: Annotated[str, Form()], parte: Annotated[int, Form(ge=0)]):
        casa.metti_parte(c, documento, parte)
        return torna(request, "/casa/spese#dividere", "Salvato. Nelle spese conta solo la tua parte.")

    @app.get("/casa/regole", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_casa_regole(request: Request, c: C):
        return pagina(request, "casa", v=comune(c, "regole"), sezione="regole")

    @app.get("/casa/dati", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_casa_dati(request: Request, c: C):
        parti = json.loads(db.leggi_impostazione(c, "casa_parti", "{}"))
        return pagina(request, "casa", v=comune(c, "dati"), sezione="dati", nomi=casa.nomi_contatori(parti.get("io", ""), parti.get("altro", "")), fonti=(f := casa.fonti(c)), shelly=casa.shelly(c), wallbox=casa.confronta_wallbox(c), mesi_wallbox=casa.mesi_wallbox(c), giri=casa.giri(c), proposte={k: x for k, x in casa.proposte(c)["home_assistant"].items() if k.endswith("+")} | f["scelte"] if f.get("scelte") else casa.proponi(f.get("elenco", [])) | casa.proposte(c)["home_assistant"], proposte_shelly=casa.proposte(c)["shelly"], sostituiti=any(k.endswith("+") for k in {**f.get("scelte", {}), **casa.proposte(c)["home_assistant"]}))

    @app.post("/casa/aggiorna", dependencies=modulo)
    def aggiorna_casa(request: Request, c: C, fonte: Annotated[str, Form()]):
        casa.chiedi_giro(c, fonte)
        return torna(request, "/casa/dati#fonti", "Richiesta mandata al PC. Parte entro un paio di minuti.")

    @app.post("/casa", dependencies=modulo)
    def carica_casa(request: Request, c: C, file: Annotated[list[UploadFile], File()], contatore: Annotated[str, Form()] = ""):
        fatti = []
        for f in file[:30]:
            try:
                fatti.append(casa.importa(c, f.file.read(casa.MASSIMO + 1), f.filename or "", contatore))
            except Rifiutato as e:
                fatti.append(f"{f.filename}: {e}.")
        return torna(request, "/casa/dati", " ".join(fatti))

    @app.post("/casa/shelly", dependencies=modulo)
    async def shelly_casa(request: Request):
        scelte = {k: str(v) for k, v in (await request.form()).items()}
        c = db.apri(percorso_db)
        try:
            casa.scegli_shelly(c, scelte)
        finally:
            c.close()
        return torna(request, "/casa/dati#shelly", "Contatori salvati. I consumi già letti sono nei conti.")

    @app.post("/casa/wallbox", dependencies=modulo)
    def wallbox_casa(request: Request, c: C, mesi: Annotated[list[str], Form()] = []):
        casa.scegli_wallbox(c, mesi)
        return torna(request, "/casa/dati#wallbox", "Scelta salvata, i conti dell'energia sono aggiornati.")

    @app.post("/casa/fonti", dependencies=modulo)
    async def fonti_casa(request: Request):
        scelte = {k: str(v) for k, v in (await request.form()).items()}
        c = db.apri(percorso_db)
        try:
            casa.scegli_fonti(c, scelte)
        finally:
            c.close()
        return torna(request, "/casa/dati#fonti", "Contatori salvati. I consumi arrivano con la prossima lettura.")

    # ---------- l'accesso dell'altro appartamento ----------
    @app.get("/casa/accesso", response_class=HTMLResponse, dependencies=pagina_)
    def pagina_casa_accesso(request: Request, c: C):
        return pagina(request, "casa", v=comune(c, "accesso"), sezione="accesso", stato=casa_accesso.stato(c), link=request.session.pop("invito_casa", None))

    @app.get("/casa/esporta", dependencies=pagina_)
    def esporta_casa(request: Request, c: C):
        html = casa_esporta.pagina(modelli, casa.condivisi(c))
        if not html:
            return torna(request, "/casa/accesso", "Non c'è ancora niente da dividere.")
        return Response(html, media_type="text/html; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="spese-casa-{date.today()}.html"'})

    @app.post("/casa/accesso/invita", dependencies=modulo)
    def invita_casa(request: Request, c: C, nome_utente: Annotated[str, Form()]):
        request.session["invito_casa"] = casa_accesso.invita(c, nome_utente)
        return torna(request, "/casa/accesso")

    @app.post("/casa/accesso/revoca", dependencies=modulo)
    def revoca_casa(request: Request, c: C):
        casa_accesso.revoca(c)
        return torna(request, "/casa/accesso", "Accesso tolto. Vale da subito.")

    @app.post("/casa/accesso/sblocca", dependencies=modulo)
    def sblocca_casa(request: Request, c: C):
        casa_accesso.sblocca(c)
        return torna(request, "/casa/accesso", "Sbloccato: può riprovare a entrare.")

    # ---------- programma sul PC ----------
    @app.post("/api/pc/casa/statistiche", dependencies=pc)
    def statistiche_casa(c: C, dati: dict):
        r = casa.ricevi_statistiche(c, dati)
        prima = f"{date.today().year - 1}-01"
        completi = all(c.execute("SELECT 1 FROM casa_lettura WHERE contatore=? AND fonte='casa'", (k.removesuffix("+"),)).fetchone() for k in r["scelte"])
        mese_scorso = (date.today().replace(day=1) - timedelta(1)).isoformat()[:7]
        return r | {"dal": mese_scorso if completi else prima}

    @app.post("/api/pc/casa/letture", dependencies=pc)
    def letture_casa(c: C, dati: dict):
        with db.transazione(c):
            return {"salvate": casa.salva_di_casa(c, dati["letture"])}

    @app.post("/api/pc/casa/proposte", dependencies=pc)
    def casa_proposte(c: C, dati: dict):
        casa.ricevi_proposte(c, dati)
        return {"ok": True}

    @app.post("/api/pc/casa/chiedi", dependencies=pc)
    def casa_chiedi(c: C, dati: dict):
        casa.chiedi_giro(c, str(dati.get("fonte")))
        return {"ok": True}

    @app.post("/api/pc/casa/shelly", dependencies=pc)
    def ricevi_shelly_casa(c: C, dati: dict):
        return casa.ricevi_shelly(c, dati)

    @app.post("/api/pc/casa/wallbox", dependencies=pc)
    def ricevi_wallbox_casa(c: C, dati: dict):
        return casa.ricevi_wallbox(c, dati)

    @app.post("/api/pc/casa/giro", dependencies=pc)
    def giro_casa(c: C, dati: dict):
        casa.esito_giro(c, str(dati.get("fonte", "")), dati.get("esito", ""), dati.get("errore", ""), dati.get("rinnova", False))
        return {}

    @app.post("/api/pc/casa/collegamenti", dependencies=pc)
    def collegamenti_casa(c: C):
        return {"fonti": casa.per_il_pc(c)}

    @app.post("/api/pc/casa/collegato", dependencies=pc)
    def collegato_casa(c: C, dati: dict):
        casa.collegato(c, str(dati.get("fonte", "")), bool(dati.get("chiedi")))
        return {}

    @app.post("/api/pc/casa/scollegato", dependencies=pc)
    def scollegato_casa(c: C, dati: dict):
        casa.scollegato(c, str(dati.get("fonte", "")), str(dati.get("errore") or ""))
        return {}

    @app.post("/api/pc/casa/da_fare", dependencies=pc)
    def da_fare_casa(c: C):
        return {"fonti": casa.da_fare(c)}

    @app.post("/api/pc/casa/errore", dependencies=pc)
    def errore_casa(c: C, dati: dict):
        casa.segna_errore(c, dati.get("errore", ""), dati.get("rinnova", False))
        return {}

    @app.post("/api/pc/casa/file", dependencies=pc)
    def file_casa(c: C, file: Annotated[UploadFile, File()], contatore: Annotated[str, Form()] = ""):
        return {"esito": casa.importa(c, file.file.read(casa.MASSIMO + 1), file.filename or "", contatore)}

    @app.get("/api/pc/salute", dependencies=pc)
    def corpo_da_leggere(c: C):
        return {"fonti": corpo.per_il_pc(c), "persone": [f["nome"] for f in famiglia.attivi(famiglia.elenco(c))]}

    @app.post("/api/pc/salute/{fonte}/collegato", dependencies=pc)
    def corpo_collegato(c: C, fonte: str, dati: dict):
        return {"chiave": corpo.collegato(c, fonte, str(dati.get("persona", "")))}

    @app.post("/api/pc/salute/{fonte}/misure", dependencies=pc)
    def corpo_misure(c: C, fonte: str, dati: dict):
        return {"salvate": corpo.ricevi(c, fonte, dati.get("misure") or [], bool(dati.get("tutto")))}

    @app.post("/api/pc/salute/{fonte}/giro", dependencies=pc)
    def corpo_giro(c: C, fonte: str, dati: dict):
        corpo.esito_giro(c, fonte, dati.get("esito", ""), dati.get("errore", ""), dati.get("rinnova", False), dati.get("scade"))
        return {}

    @app.get("/api/pc/stato", dependencies=pc)
    def stato(c: C):
        return {r["id"]: {"impronta": r["impronta"], "sha256": r["sha256"], "stato": r["stato"]}
                for r in c.execute("SELECT * FROM documento WHERE id LIKE 'DOC-%'")}

    @app.post("/api/pc/documento", dependencies=pc)
    def ricevi(c: C, scheda: Annotated[str, Form()], pdf: Annotated[UploadFile | None, File()] = None):
        try:
            a = Archivio(c, pl)
            return {"esito": a.importa(json.loads(scheda), pdf.file.read() if pdf else None)} | a.resoconto
        except (KeyError, json.JSONDecodeError) as e:
            log.exception("scheda non importata")  # un KeyError può venire anche da un difetto del portale
            raise Rifiutato(f"scheda incompleta: {e}") from None

    @app.post("/api/pc/confronto", dependencies=pc)
    def confronto(c: C, dati: dict):
        """Le differenze tra le schede e il portale, senza cambiare niente."""
        a, diversi = Archivio(c, pl), {}
        for m in dati["schede"]:
            if (d := a.prendi(m["id"])) is None:
                diversi[m["id"]] = {"manca": True}
                continue
            s = da_scheda(m)
            for genere, campi in zip(("da_applicare", "corretti_a_mano", "dubbi"), confronta(d, s), strict=True):
                if campi:
                    diversi.setdefault(m["id"], {})[genere] = {k: {"portale": d[k], "scheda": s[k]} for k in campi}
        return diversi

    @app.post("/api/pc/regole", dependencies=pc)
    def regole_fiscali(c: C, dati: dict):
        imposte.ricevi_regole(c, dati)
        return {}

    @app.post("/api/pc/lettore", dependencies=pc)
    def chi_legge(c: C, dati: dict):
        ora = "claude" if dati["lettore"] == "claude" else "qwen"
        db.scrivi_impostazione(c, "lettore", ora)
        if db.leggi_impostazione(c, "lettore_scelto") == ora:  # richiesta eseguita: da qui in poi vale quello che dice il PC
            c.execute("DELETE FROM impostazione WHERE chiave='lettore_scelto'")
        return {}

    @app.post("/api/pc/impostazioni", dependencies=pc)
    def scelte_per_il_pc(c: C, dati: dict):
        """Il PC dice come è configurato e riceve le scelte da applicare."""
        if stato := {k: (v if isinstance(v, bool) else str(v)[:300]) for k in ("avvio", "archivio", "copie", "paperless_aperto") if (v := dati.get(k)) is not None}:
            db.scrivi_impostazione(c, "stato_pc", json.dumps(stato, ensure_ascii=False))
        return impostazioni.per_il_pc(c)

    @app.get("/api/pc/famiglia", dependencies=pc)
    def chi_in_famiglia(c: C):
        return famiglia.famiglia(c)

    @app.post("/api/pc/animali", dependencies=pc)
    def animali_di_casa(c: C, dati: dict):
        famiglia.ricevi_animali(c, dati)
        return famiglia.tutti_gli_animali(c)

    @app.post("/api/pc/cartelle", dependencies=pc)
    def cartelle(c: C, dati: dict):
        ricevi_cartelle(c, dati)
        return {}

    @app.post("/api/pc/presenti", dependencies=pc)
    def presenti(c: C, dati: dict):
        mancanti = Archivio(c, pl).mancanti(dati["id"])
        db.scrivi_impostazione(c, "ultimo_giro", db.iso())
        db.scrivi_impostazione(c, "schede_rovinate", json.dumps([str(x)[:20] for x in dati.get("rovinate", [])[:100]]))
        return {"mancanti": mancanti}

    @app.get("/api/pc/richieste", dependencies=pc)
    def richieste(c: C):
        return [dict(r) for r in c.execute("SELECT id,documento,azione,area,categoria FROM richiesta WHERE stato='aperta' ORDER BY id")]

    @app.post("/api/pc/richieste/{n}", dependencies=pc)
    def chiusa(n: int, c: C, dati: dict):
        Archivio(c, pl).chiudi_richiesta(n, bool(dati["riuscita"]), dati.get("messaggio"))
        return {}

    @app.get("/api/pc/ingresso", dependencies=pc)
    def ingresso(c: C):
        return [{"id": r["id"], "sha256": r["sha_origine"]} for r in c.execute("SELECT * FROM documento WHERE stato='attesa'")]

    @app.get("/api/pc/ingresso/{id_}", dependencies=pc)
    def scarica(id_: str, c: C):
        d = preso(c, id_)
        if d["stato"] != "attesa":
            raise HTTPException(404)
        return Response(pl.originale(d["paperless_id"]), media_type="application/octet-stream")

    @app.post("/api/pc/ingresso/{id_}/errore", dependencies=pc)
    def non_archiviato(id_: str, c: C, dati: dict):
        Archivio(c, pl).esito_ingresso(id_, str(dati.get("messaggio") or "archiviazione non riuscita")[:300])
        return {}

    @app.get("/api/pc/doppioni", dependencies=pc)
    def doppioni_noti(c: C):
        r = c.execute("SELECT nome, stato FROM doppione").fetchall()
        return {"noti": [x["nome"] for x in r], "riprendi": [x["nome"] for x in r if x["stato"] == "riprendi"]}

    @app.post("/api/pc/doppioni", dependencies=pc)
    def doppione_trovato(c: C, scheda: Annotated[str, Form()], pdf: Annotated[UploadFile, File()]):
        try:
            Archivio(c, pl).ricevi_doppione(json.loads(scheda), pdf.file.read())
        except (KeyError, json.JSONDecodeError) as e:
            raise Rifiutato(f"doppione incompleto: {e}") from None
        return {}

    @app.post("/api/pc/doppioni/ripreso", dependencies=pc)
    def doppione_ripreso(c: C, dati: dict):
        c.execute("UPDATE doppione SET stato=?, pdf=CASE WHEN ? THEN NULL ELSE pdf END WHERE nome=? AND stato='riprendi'", ("ripreso" if dati["riuscita"] else "nuovo", bool(dati["riuscita"]), dati["nome"]))
        return {}

    @app.post("/api/pc/fallite", dependencies=pc)
    def scansioni_fallite(c: C, dati: dict):
        db.scrivi_impostazione(c, "fallite", json.dumps([{"nome": str(f["nome"])[:200], "motivo": str(f.get("motivo") or "")[:300], "quando": str(f["quando"])[:25]} for f in dati["file"][:500]], ensure_ascii=False))
        return {}

    @app.get("/api/pc/avvisi", dependencies=pc)
    def avvisi(c: C):
        """Solo codici e numeri: la notifica di Windows non deve mostrare il contenuto dei documenti."""
        if not impostazioni.acceso(c, "notifiche"):
            return {"spente": True, "chiavi": [], "gia": []}
        return {"chiavi": [k for kk, *_ in panoramica.da_controllare(c) for k in kk], "gia": [r[0] for r in c.execute("SELECT nome FROM doppione WHERE stato='nuovo'")]}

    @app.get("/api/pc/esami", dependencies=pc)
    def esami(c: C):
        return salute.da_leggere(c) if impostazioni.acceso(c, "leggi_esami") else []

    @app.post("/api/pc/esami/{id_}", dependencies=pc)
    def esami_letti(id_: str, c: C, dati: dict):
        preso(c, id_)
        n, male = 0, 0
        for v in dati["valori"][:500]:
            try:
                n += salute.proponi(c, id_, [v])
            except Rifiutato:
                male += 1
        db.scrivi_impostazione(c, f"esami:{id_}", db.iso())
        return {"proposti": n, "scartati": male}

    @app.get("/api/pc/fissi", dependencies=pc)
    def fissi_da_leggere(c: C):
        """Dai più vecchi ai più recenti: così l'ultimo prezzo è quello che resta."""
        return {**(fissi.da_leggere(c) if impostazioni.acceso(c, "leggi_fissi") else {"documenti": [], "estratti": []}), "esercenti": movimenti.da_capire(c), "tipi": fissi.TIPI}

    @app.post("/api/pc/fissi/{id_}", dependencies=pc)
    def fissi_letti(id_: str, c: C, dati: dict):
        d = preso(c, id_)
        if dati.get("errore"):
            db.scrivi_impostazione(c, f"fissi:{id_}", "errore")
            return {}
        esito = fissi.dal_documento(c, d, dati["voci"][:20])
        db.scrivi_impostazione(c, f"fissi:{id_}", db.iso())
        return esito

    @app.post("/api/pc/estratto/{id_}", dependencies=pc)
    def estratto_letto(id_: str, c: C, dati: dict):
        d = preso(c, id_)
        righe = [(m["data"], str(m["descrizione"]), (-1 if m["entrata"] else 1) * fissi.centesimi(m["importo"]), m.get("valuta") or "CHF") for m in dati["movimenti"][:3000]]
        suo = max((k["nome"] for k in conti(c) if k["nome"].casefold() in (d["titolo"] or "").casefold()), key=len, default="")  # chi emette più carte le manda tutte con lo stesso nome: quale sia lo dice il titolo
        n = movimenti.importa(c, suo or d["mittente"] or "Estratto conto", dati.get("persona"), righe, id_) if righe else 0
        db.scrivi_impostazione(c, f"fissi:{id_}", db.iso())
        return {"movimenti": n, "ricorrenti": movimenti.ricorrenti(c)}

    @app.post("/api/pc/esercente/{n}", dependencies=pc)
    def esercente_capito(n: int, c: C, dati: dict):
        movimenti.capito(c, n, dati.get("tipo"), dati.get("nome"))
        return {}

    @app.get("/api/pc/domanda", dependencies=pc)
    async def domanda(request: Request):
        """Risponde appena c'è una domanda, al più tardi dopo 20 secondi."""
        c = db.apri(percorso_db)
        try:
            db.scrivi_impostazione(c, "assistente_visto", db.iso())
            for _ in range(40):
                m = chat.prossima(c)
                if m or await request.is_disconnected():
                    return m and m | {"aree": list(AREE)}
                await asyncio.sleep(0.5)
        finally:
            c.close()

    @app.post("/api/pc/domanda/{n}", dependencies=pc)
    def risposta(n: int, c: C, dati: dict):
        db.scrivi_impostazione(c, "assistente_visto", db.iso())
        return {"continua": chat.aggiorna(c, n, dati.get("risposta"), dati.get("passo") or "", dati.get("stato", "in_corso"))}

    @app.post("/api/pc/domanda/{n}/strumento", dependencies=pc)
    def strumento(n: int, c: C, dati: dict):
        """Legge l'archivio solo mentre una domanda del proprietario è aperta."""
        m = chat.in_corso(c, n)
        if not m:
            raise HTTPException(409, "domanda chiusa")
        try:
            r = strumenti.usa_locale(c, pl, dati["nome"], dict(dati.get("argomenti") or {}))
        except (ValueError, ErrorePaperless) as e:
            return {"errore": str(e)}
        if dati["nome"] == "leggi_documento":
            chat.segna_letto(c, m, r["scheda"]["id"])
        return {"risultato": r}

    @app.post("/api/pc/copia", dependencies=pc)
    def copia_fatta(c: C, dati: dict | None = None):
        """«attesa» sono i file che OneDrive deve ancora caricare; se manca, il PC non è riuscito a saperlo."""
        attesa = (dati or {}).get("attesa")
        db.scrivi_impostazione(c, "ultima_copia", db.iso())
        db.scrivi_impostazione(c, "copia_attesa", json.dumps(attesa if type(attesa) is int else None))
        if attesa == 0:
            db.scrivi_impostazione(c, "copia_caricata", db.iso())
        return {}

    return app
