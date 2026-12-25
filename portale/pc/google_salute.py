"""Sonno, passi e battito di Fitbit e orologi Google dalla Google Health API, in sola lettura.

Ogni utente usa il proprio progetto Google Cloud: identificativo, segreto e permesso stanno in Gestione credenziali di Windows.
Si leggono solo i dati misurati da tracker e orologi Google: ciò che altre app copiano in Google Health resta fuori, così niente entra due volte.
In dati/google.json resta solo a che punto è la lettura, mai una misura.

Uso:  python google_salute.py            legge se è il momento
      python google_salute.py ora        legge adesso
      python google_salute.py collega    chiede i codici del progetto e apre la pagina di autorizzazione
      python google_salute.py scollega   toglie codici e permesso da questo PC
"""
import time
from datetime import date, datetime, timedelta

import httpx

import segreti_windows
from letture_corpo import Collegamento, Fermo, Guasto, mezzogiorno, per_notte

ACCESSO, GETTONE = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
DATI_ = "https://health.googleapis.com/v4/users/me/dataTypes/"
APPARECCHI = "users/me/dataSourceFamilies/google-wearables"
RITORNO = "http://localhost:8990/google"
IDENTITA = "https://health.googleapis.com/v4/users/me/identity"  # solo un numero, per non collegare due volte lo stesso account
AMBITI = [f"https://www.googleapis.com/auth/googlehealth.{x}.readonly" for x in ("sleep", "activity_and_fitness", "health_metrics_and_measurements")]
PAUSA = .25  # il limite è 300 richieste al minuto
# un valore al giorno: tipo Google -> (campo della risposta, valore, tipo del portale, gruppo)
AL_GIORNO = {"daily-resting-heart-rate": ("dailyRestingHeartRate", "beatsPerMinute", "battito_riposo", "Cuore"),
             "daily-heart-rate-variability": ("dailyHeartRateVariability", "averageHeartRateVariabilityMilliseconds", "variabilita_battito", "Cuore"),
             "daily-oxygen-saturation": ("dailyOxygenSaturation", "averagePercentage", "ossigeno", "Cuore"),
             "daily-respiratory-rate": ("dailyRespiratoryRate", "breathsPerMinute", "respiro_sonno", "Sonno")}
SOMME = {"steps": ("steps", "countSum", "passi", 1), "distance": ("distance", "millimetersSum", "distanza", 1_000_000)}


def _manda(metodo, via, **k):
    try:
        r = httpx.request(metodo, via, timeout=60, follow_redirects=False, **k)
        d = r.json()
        return r.status_code, d if isinstance(d, dict) else {}
    except httpx.HTTPError:
        raise Guasto("Google non risponde") from None
    except ValueError:
        raise Guasto("Google ha risposto in un modo che non riconosco") from None


def _gettone(dati):
    codice, d = _manda("POST", GETTONE, data=dati)
    if codice == 200 and d.get("access_token"):
        return d
    if d.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client"):
        raise Fermo("Google non accetta più l'autorizzazione")
    raise Guasto(f"Google ha risposto con l'errore {codice}")


def entra(permesso):
    app, lungo = QUI.codici(permesso), segreti_windows.leggi(permesso)
    if not app or not lungo:
        raise Fermo("Google Health non è collegato su questo PC")
    d = _gettone({"grant_type": "refresh_token", "client_id": app[0], "client_secret": app[1], "refresh_token": lungo[1]})
    breve, dura = d["access_token"], d.get("refresh_token_expires_in")
    if lungo[0] == QUI.fonte:  # permesso dato con la prima versione: di chi è si chiede adesso
        try:
            segreti_windows.conserva(permesso, _chi(breve), lungo[1])
        except Guasto:
            pass  # si legge lo stesso, e si riprova al giro dopo
    return breve, dura


def _chi(gettone):
    chi = str(_leggi("GET", IDENTITA, gettone).get("healthUserId") or "")
    if not chi:
        raise Guasto("Google ha risposto in un modo che non riconosco")
    return chi


def chiedi(gettone, tipo, azione, **k):
    """Le due sole letture possibili delle misure: `reconcile` e `dailyRollUp`."""
    if azione not in ("reconcile", "dailyRollUp") or tipo not in ("sleep", *AL_GIORNO, *SOMME):
        raise ValueError("richiesta non ammessa")
    time.sleep(PAUSA)
    return _leggi("GET" if azione == "reconcile" else "POST", f"{DATI_}{tipo}/dataPoints:{azione}", gettone, **k)


def _leggi(metodo, via, gettone, **k):
    codice, d = _manda(metodo, via, headers={"Authorization": f"Bearer {gettone}"}, **k)
    if codice == 200:
        return d
    motivi = {x.get("reason") for x in (d.get("error") or {}).get("details") or [] if isinstance(x, dict)}
    if "ACCOUNT_NOT_LINKED" in motivi:
        raise Guasto("Questo account Google non ha ancora Google Health: entra nell'app Google Health con lo stesso account")
    if "SERVICE_DISABLED" in motivi:
        raise Guasto("Nel tuo progetto Google manca la «Google Health API»: attivala e riprova")
    if codice == 401 or "MISSING_OAUTH_SCOPE" in motivi or "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in motivi:
        raise Fermo("Google non dà più il permesso di leggere")
    raise Guasto("Google chiede di aspettare: troppe richieste" if codice == 429 else f"Google ha risposto con l'errore {codice}")


def punti(gettone, tipo, filtro):
    tutti, p = [], {"dataSourceFamily": APPARECCHI, "pageSize": 25 if tipo == "sleep" else 1000} | ({"filter": filtro} if filtro else {})
    for _ in range(1000):
        d = chiedi(gettone, tipo, "reconcile", params=p)
        tutti += d.get("dataPoints") or []
        if not d.get("nextPageToken"):
            return tutti
        if d["nextPageToken"] == p.get("pageToken"):
            break
        p["pageToken"] = d["nextPageToken"]
    raise Guasto("Google non finisce mai l'elenco delle misure")


def giorno(d):
    return date(d["year"], d["month"], d["day"]).isoformat()


def dal_sonno(trovati):
    sessioni = []
    for x in trovati:
        s = x["sleep"]
        i, somma = s["interval"], s.get("summary") or {}
        inizio, fine = (datetime.fromisoformat(i[k].replace("Z", "+00:00")).timestamp() for k in ("startTime", "endTime"))
        # Il giorno è quello del risveglio, nel posto dove si dormiva.
        sveglia = datetime(1970, 1, 1) + timedelta(seconds=fine + float(str(i.get("endUtcOffset") or "0s").rstrip("s")))
        fasi = {f["type"]: f for f in somma.get("stagesSummary") or []}
        valori = {"sonno": float(somma.get("minutesAsleep") or 0) / 60}
        for k, nome in (("DEEP", "sonno_profondo"), ("REM", "sonno_rem")):
            if k in fasi:
                valori[nome] = float(fasi[k].get("minutes") or 0) / 60
        if "count" in fasi.get("AWAKE", {}):
            valori["risvegli"] = float(fasi["AWAKE"]["count"])
        sessioni.append((f"{sveglia:%Y-%m-%d}", inizio, fine, valori))
    return per_notte(sessioni)


def al_giorno(tipo, trovati):
    campo, valore, nome, _ = AL_GIORNO[tipo]
    return [[nome, mezzogiorno(g := giorno(x[campo]["date"])), g, float(x[campo][valore]), False] for x in trovati if x[campo].get(valore) is not None]


def somme(gettone, tipo, da, a):
    """Passi o distanza, un totale al giorno, fino a 90 giorni per volta. Zero vuol dire che l'orologio non era al polso: il giorno resta vuoto."""
    campo, valore, nome, diviso = SOMME[tipo]
    d = lambda g: {"date": {"year": g.year, "month": g.month, "day": g.day}}
    esito, corpo = [], {"range": {"start": d(da), "end": d(a)}, "windowSizeDays": 1, "pageSize": 90, "dataSourceFamily": APPARECCHI}
    for x in chiedi(gettone, tipo, "dailyRollUp", json=corpo).get("rollupDataPoints") or []:
        v = float((x.get(campo) or {}).get(valore) or 0) / diviso
        if v > 0:
            g = giorno(x["civilStartTime"]["date"])
            esito.append([nome, mezzogiorno(g), g, round(v, 3), False])
    return esito


def leggi(permesso, voluti, s, tutto, adesso):
    (gettone, dura), misure = entra(permesso), []
    fine = date.fromtimestamp(adesso) + timedelta(1)
    da = None if tutto else fine - timedelta(15)
    if "Sonno" in voluti:
        misure += dal_sonno(punti(gettone, "sleep", da and f'sleep.interval.civil_end_time >= "{da}"'))
    for tipo, (_, _, _, gruppo) in AL_GIORNO.items():
        if gruppo in voluti:
            misure += al_giorno(tipo, punti(gettone, tipo, da and f'{tipo.replace("-", "_")}.date >= "{da}"'))
    if "Attività" in voluti:
        # Indietro di 90 giorni per volta, finché per un anno e mezzo non c'è niente: un orologio può restare a lungo nel cassetto.
        a, vuoti, primo = fine, 0, min((date.fromisoformat(m[2]) for m in misure), default=fine)
        while vuoti < 6 or a > primo:
            inizio = max(a - timedelta(90), da) if da else a - timedelta(90)
            passi = somme(gettone, "steps", inizio, a)
            misure += passi + (somme(gettone, "distance", inizio, a) if passi else [])
            vuoti, a = 0 if passi else vuoti + 1, inizio
            if da or a.year < 2009:
                break
    return misure, {"scade": adesso + int(dura)} if dura and not s.get("scade") else {}


QUI = Collegamento("google", "Google Health", leggi)


def scambia(app, codice):
    d = _gettone({"grant_type": "authorization_code", "client_id": app[0], "client_secret": app[1], "code": codice, "redirect_uri": RITORNO})
    if set(AMBITI) - set(str(d.get("scope", "")).split()):
        raise Guasto("Nella pagina di Google vanno spuntate tutte le caselle, sono tutte di sola lettura")
    if not d.get("refresh_token"):
        raise Guasto("Google non ha dato il permesso per gli aggiornamenti automatici")
    chi, dura = _chi(d["access_token"]), int(d.get("refresh_token_expires_in") or 0)
    if dura:
        print(f"\nIl tuo progetto Google è in prova, quindi l'autorizzazione dura {round(dura / 86400)} giorni. Il portale avvisa un giorno prima: basta riaprire questo programma e premere Invio, senza riscrivere i codici.\nPer non doverlo rifare, crea un progetto «Personale» in https://console.cloud.google.com/auth/overview/personal, poi riapri questo programma e scrivi N per mettere i nuovi codici.")
    return chi, d["refresh_token"], dura or None


def collega():
    QUI.collega("""Collegamento a Google Health, in sola lettura: Fitbit e orologi Google.

Il programma legge sonno, passi, distanza e battito. Non può cambiare o cancellare niente nel tuo account.""", f"""Serve un tuo progetto Google gratuito, da creare una volta sola:
1. Entra in Google con l'account dell'orologio della persona da collegare: un progetto «Personale» vale solo per l'account che lo crea, quindi ogni persona ha il suo.
2. Apri https://console.cloud.google.com/auth/overview/personal e crea il progetto in modalità «Personale» («Personal»).
3. Come tipo di client scegli «Applicazione web» («Web application») e in «URI di reindirizzamento autorizzati» («Authorized redirect URIs») metti: {RITORNO}
4. Compaiono Client ID e Client secret: tieni aperta quella finestra finché non li hai copiati qui.
5. Con il nuovo progetto selezionato in alto, apri https://console.cloud.google.com/apis/library/health.googleapis.com e premi «Abilita» («Enable»).
In alternativa va bene un progetto «Esterno» («External»), uno solo per più persone. Finché è in prova, però, l'autorizzazione va rinnovata ogni sette giorni. I passi sono in docs/INSTALLAZIONE.md.""", ACCESSO,
                {"scope": " ".join(AMBITI), "access_type": "offline", "prompt": "select_account consent"}, RITORNO, scambia,
                "Entra con l'account Google di {persona}. Google avvisa che l'app non è verificata: è il tuo progetto, quindi scegli «Advanced» o «Avanzate» e continua. Poi spunta tutte le caselle.",
                "Se il progetto Google dei codici già salvati è «Personale» vale solo per chi lo ha creato: scrivi N e metti i codici del progetto di {persona}.\nSe è «Esterno» e {persona} è tra gli utenti ammessi, premi Invio.")


if __name__ == "__main__":
    QUI.main(collega)
