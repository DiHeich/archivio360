"""Peso, sonno, temperatura e pressione dal cloud Withings, in sola lettura.

Ogni utente usa la propria app gratuita di Withings: identificativo, segreto e permesso stanno in Gestione credenziali di Windows.
In dati/withings.json resta solo a che punto è la lettura, mai una misura.

Uso:  python withings.py            legge se è il momento
      python withings.py ora        legge adesso
      python withings.py collega    chiede i codici dell'app e apre la pagina di autorizzazione
      python withings.py scollega   toglie codici e permesso da questo PC
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

import segreti_windows
from letture_corpo import GIORNO, Collegamento, Fermo, Guasto, Manca, per_notte

ACCESSO = "https://account.withings.com/oauth2_user/authorize2"
GETTONE, MISURE, SONNO = "https://wbsapi.withings.net/v2/oauth2", "https://wbsapi.withings.net/measure", "https://wbsapi.withings.net/v2/sleep"
AMMESSE = {(GETTONE, "requesttoken"), (MISURE, "getmeas"), (SONNO, "getsummary")}  # nient'altro: nessuna di queste scrive
RITORNO = "http://localhost:8989/withings"
AMBITI = "user.metrics,user.activity"  # il riassunto delle notti sta in user.activity; user.sleepevents dà solo quando si entra e si esce dal letto
# codice Withings: (tipo del portale, gruppo)
TIPI = {1: ("peso", "Peso e corpo"), 6: ("grasso_percento", "Peso e corpo"), 76: ("muscoli", "Peso e corpo"), 77: ("acqua", "Peso e corpo"), 88: ("ossa", "Peso e corpo"),
        170: ("grasso_viscerale", "Peso e corpo"), 11: ("battito_bilancia", "Peso e corpo"), 91: ("onda_polso", "Peso e corpo"), 4: ("altezza", "Peso e corpo"),
        71: ("temperatura", "Temperatura"), 9: ("pressione_minima", "Pressione"), 10: ("pressione_massima", "Pressione")}
NOTTE = {"total_sleep_time": ("sonno", 3600), "deepsleepduration": ("sonno_profondo", 3600), "remsleepduration": ("sonno_rem", 3600), "wakeupcount": ("risvegli", 1),
         "hr_average": ("battito_sonno", 1), "rr_average": ("respiro_sonno", 1), "snoring": ("russare", 60), "apnea_hypopnea_index": ("apnee", 1)}
SENZA_ZERO = {"hr_average", "rr_average"}  # qui zero vuol dire che il sensore non ha sentito il battito o il respiro


def chiedi(via, azione, parametri, gettone=None):
    if (via, azione) not in AMMESSE:
        raise ValueError("richiesta non ammessa")
    try:
        r = httpx.post(via, data={"action": azione} | parametri, headers={"Authorization": f"Bearer {gettone}"} if gettone else {}, timeout=60, follow_redirects=False)
        d = r.json() if r.status_code == 200 else {}
        esito = d.get("status", r.status_code)
    except httpx.HTTPError:
        raise Guasto("Withings non risponde") from None
    except (ValueError, AttributeError):
        raise Guasto("Withings ha risposto in un modo che non riconosco") from None
    if esito == 0 and isinstance(d.get("body"), dict):
        return d["body"]
    if esito == 403:
        raise SenzaAmbito("Withings non dà il permesso per questi dati")
    if esito == 601 or esito == 429:
        raise Guasto("Withings chiede di aspettare: troppe richieste")
    # 503 con un gettone vuol dire «parametri non validi»: durante l'accesso è il permesso scaduto o ritirato.
    if esito in (100, 101, 102, 200, 214, 401) or via == GETTONE and esito == 503 and r.status_code == 200:
        raise Fermo("Withings non accetta più l'autorizzazione")
    raise Guasto(f"Withings ha risposto con l'errore {esito if isinstance(esito, int) else 'sconosciuto'}")


class SenzaAmbito(Fermo):
    pass


def _permesso(b):
    try:
        return str(b["userid"]), b["refresh_token"], b["access_token"]
    except (KeyError, TypeError):
        raise Guasto("Withings non ha dato il permesso di lettura") from None


def entra(permesso):
    """Il gettone di oggi. Ogni volta cambia anche il permesso lungo: si salva subito, prima di usarlo."""
    app, lungo = segreti_windows.leggi(QUI.app), segreti_windows.leggi(permesso)
    if not app or not lungo:
        raise Fermo("Withings non è collegato su questo PC")
    chi, nuovo, breve = _permesso(chiedi(GETTONE, "requesttoken", {"grant_type": "refresh_token", "client_id": app[0], "client_secret": app[1], "refresh_token": lungo[1]}))
    segreti_windows.conserva(permesso, chi, nuovo)
    return breve


def pagine(via, azione, parametri, elenco, gettone):
    """Tutte le pagine di una lettura, e la prima risposta per l'ora e il fuso."""
    prima, tutte, da = None, [], None
    for _ in range(500):
        b = chiedi(via, azione, parametri | ({"offset": da} if da is not None else {}), gettone)
        prima = prima or b
        if not isinstance(b.get(elenco), list):
            raise Guasto("Withings ha risposto in un modo che non riconosco")
        tutte += b[elenco]
        if not b.get("more"):
            return prima, tutte
        if b.get("offset") in (None, da):
            break
        da = b["offset"]
    raise Guasto("Withings non finisce mai l'elenco delle misure")


def giorno(quando, fuso):
    try:
        return f"{datetime.fromtimestamp(quando, ZoneInfo(fuso)):%Y-%m-%d}"
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return f"{datetime.fromtimestamp(quando):%Y-%m-%d}"


def dal_corpo(gruppi, fuso, voluti):
    esito = []
    for g in gruppi:
        # 4: scritto quando l'account è nato, può essere sbagliato. 1: la bilancia non sa chi è salito.
        if g.get("category", 1) != 1 or g.get("attrib") == 4:
            continue
        for m in g["measures"]:
            tipo, gruppo = TIPI.get(m["type"], ("", ""))
            if gruppo in voluti:
                esito.append([tipo, int(g["date"]), giorno(g["date"], g.get("timezone") or fuso), round(m["value"] * 10 ** m["unit"], 4), g.get("attrib") == 1])
    return sorted(esito, key=lambda x: not x[4])  # a parità di momento vince la misura sicura


def dal_sonno(serie):
    sessioni = []
    for s in serie:
        d, valori = s.get("data") or {}, {}
        d["total_sleep_time"] = d.get("total_sleep_time") or d.get("asleepduration") or 0
        for campo, (tipo, diviso) in NOTTE.items():
            if isinstance(v := d.get(campo), (int, float)) and (v > 0 or v == 0 and campo not in SENZA_ZERO):
                valori[tipo] = v / diviso
        sessioni.append((s["date"], s["startdate"], s["enddate"], valori))
    return per_notte(sessioni)


def leggi(permesso, voluti, s, tutto, adesso):
    gettone, misure, visto = entra(permesso), [], s.get("fino", 0)
    if {g for _, g in TIPI.values()} & set(voluti):
        b, gruppi = pagine(MISURE, "getmeas", {"category": 1, "meastypes": ",".join(map(str, TIPI))} | ({} if tutto else {"lastupdate": max(1, visto - GIORNO)}), "measuregrps", gettone)
        misure += dal_corpo(gruppi, b.get("timezone"), voluti)
        visto = int(b.get("updatetime") or adesso)
    if "Sonno" in voluti:
        oggi = datetime.fromtimestamp(adesso)
        quando = {"lastupdate": 1} if tutto else {"startdateymd": f"{oggi - timedelta(14):%Y-%m-%d}", "enddateymd": f"{oggi + timedelta(1):%Y-%m-%d}"}
        try:
            misure += dal_sonno(pagine(SONNO, "getsummary", quando | {"data_fields": ",".join([*NOTTE, "asleepduration"])}, "series", gettone)[1])
        except SenzaAmbito:
            raise Manca("Manca il permesso di leggere il sonno, le altre misure sono aggiornate", misure, {"fino": visto}) from None
    return misure, {"fino": visto}


QUI = Collegamento("withings", "Withings", leggi)


def scambia(app, codice):
    return _permesso(chiedi(GETTONE, "requesttoken", {"grant_type": "authorization_code", "client_id": app[0], "client_secret": app[1], "code": codice, "redirect_uri": RITORNO}))[:2] + (None,)


def collega():
    QUI.collega("""Collegamento a Withings, in sola lettura.

Il programma legge peso, sonno, temperatura e pressione. Non può cambiare o cancellare niente nel tuo account.""", f"""Serve una tua app gratuita di Withings, da creare una volta sola:
1. Apri https://developer.withings.com/dashboard/ e accedi con il tuo account Withings.
2. Crea un'applicazione, tipo «Public API integration». Nome e descrizione sono liberi.
3. Come Callback URL scrivi: {RITORNO}
4. Salva. Compaiono Client ID e Secret: copiali qui.""", ACCESSO, {"scope": AMBITI}, RITORNO, scambia, "Autorizza il profilo di {persona}: se l'account ha più profili, controlla che sia scelto il suo. Se {persona} ha un account suo, entra con quello.")


if __name__ == "__main__":
    QUI.main(collega)
