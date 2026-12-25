"""Porta nel portale le ricariche dell'auto registrate nel cloud Wallbox. Legge soltanto: non avvia, non ferma e non cambia niente.

Uso:  python wallbox.py             un giro, se è il momento scelto nelle impostazioni
      python wallbox.py ora         subito, chiesto da «Aggiorna ora»
      python wallbox.py collega     chiede e-mail e password e le mette in Gestione credenziali di Windows
      python wallbox.py scollega    le toglie

Wallbox non documenta questi indirizzi: sono quelli che usa anche Home Assistant. Se cambiano, `dati/wallbox_forma.txt` dice com'è fatta la risposta, senza valori.
Si usa un utente invitato da chi ha la colonnina, mai la sua password. Anche se quell'utente può comandarla, da qui no.
"""
import getpass
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

import casa_comune
import comune
import segreti_windows

DATI = Path(__file__).resolve().parents[1] / "dati"
CREDENZIALE = "Portale Archivio360 - Wallbox"
ACCESSO, COLONNINE, RICARICHE = "https://user-api.wall-box.com/users/signin", "https://api.wall-box.com/v3/chargers/groups", "https://api.wall-box.com/v4/sessions/stats"
LETTURE = {ACCESSO, COLONNINE, RICARICHE}  # gli unici indirizzi che questo programma può chiamare, e solo per leggere
GIORNO, OGNI, PAUSA = 86400, 12 * 3600, 5


class Fermo(Exception):
    """L'accesso non va bene: non si riprova finché l'utente non ricollega."""


class Guasto(Exception):
    """Il cloud non risponde come previsto: si riprova al prossimo giro."""


def forma(x, dove="", fondo=0):
    """I nomi e i tipi di una risposta, mai i valori."""
    if isinstance(x, dict) and fondo < 7:
        return [r for k, v in x.items() for r in forma(v, f"{dove}.{'<numero>' if str(k).isdigit() else k}", fondo + 1)]
    if isinstance(x, list) and x and fondo < 7:
        return forma(x[0], f"{dove}[]", fondo + 1)
    return [f"{dove}: {type(x).__name__}"]


def strana(x, perche=None):
    """Salva com'è fatta la risposta e quale campo non torna, mai un valore."""
    DATI.mkdir(exist_ok=True)
    campo = f"manca: {perche.args[0]}" if isinstance(perche, KeyError) else type(perche).__name__
    (DATI / "wallbox_forma.txt").write_text("\n".join([campo, *forma(x)]), "utf-8")
    return Guasto("Wallbox dà i dati in una forma nuova")


def leggi(via, **k):
    """Una lettura. Negli errori mai indirizzi, parametri o testo della risposta."""
    if via not in LETTURE:
        raise ValueError("indirizzo non permesso")
    try:
        r = httpx.get(via, timeout=30, follow_redirects=False, trust_env=False, **k)
    except httpx.HTTPError as e:
        raise Guasto(f"Wallbox non risponde ({type(e).__name__})") from None
    if r.status_code == 429:
        raise Guasto("Wallbox chiede di aspettare: riprovo più tardi")
    if r.status_code in (401, 403):
        raise Fermo("Wallbox non accetta e-mail o password") if via == ACCESSO else Guasto("Questo utente non può vedere le ricariche")
    if r.status_code != 200:
        raise Guasto(f"Wallbox risponde con un errore ({r.status_code})")
    try:
        return r.json()
    except ValueError:
        raise Guasto("Wallbox dà i dati in una forma nuova") from None


def entra(utente, password):
    d = leggi(ACCESSO, auth=httpx.BasicAuth(utente, password), headers={"Partner": "wallbox"})
    try:
        return {"Authorization": f"Bearer {d['data']['attributes']['token']}"}
    except (KeyError, TypeError):
        raise strana(d) from None


def colonnine(pass_):
    d = leggi(COLONNINE, headers=pass_)
    try:
        return [{"id": int(x["id"]), "nome": str(x.get("name") or "Wallbox")[:80]} for g in d["result"]["groups"] for x in g["chargers"]]
    except (KeyError, TypeError, ValueError, AttributeError):
        raise strana(d) from None


def ricariche(pass_, colonnina, da, a):
    """{ricarica: [inizio, kWh]}. Se la risposta è tagliata si divide il periodo, senza contare sul modo in cui Wallbox numera le pagine."""
    time.sleep(PAUSA)
    d = leggi(RICARICHE, headers=pass_, params={"charger": colonnina, "start_date": da, "end_date": a})
    try:
        esito, tutte = {}, (d.get("meta") or {}).get("count")
        for x in d["data"]:
            v = x["attributes"]
            t, unita = v["start"] if "start" in v else v["start_time"], str(v.get("energy_unit") or "kWh").lower()
            t = float(t) if not isinstance(t, str) or t.replace(".", "").isdigit() else datetime.fromisoformat(t).timestamp()
            kwh = float(v["energy"]) / {"kwh": 1, "wh": 1000}[unita]
            if not 0 <= kwh < 200 or not 1_400_000_000 < t < 4_000_000_000:
                raise ValueError
            esito[str(x["id"])] = [int(t), round(kwh, 3)]
        n = len(d["data"])
        mancano = tutte is not None and int(tutte) > n
        tagliata = mancano or n > 0 and (n % 10 == 0 or n % 25 == 0)  # il totale potrebbe essere solo quello della pagina: con un numero tondo si ricontrolla
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise strana(d, e) from None
    if tagliata and a - da > 2 * GIORNO:
        meta = (da + a) // 2
        return ricariche(pass_, colonnina, da, meta) | ricariche(pass_, colonnina, meta, a)
    if mancano:
        raise Guasto("Wallbox non dà tutte le ricariche")
    return esito


def stato(nuovo=None):
    f = DATI / "wallbox.json"
    if nuovo is not None:
        f.parent.mkdir(exist_ok=True)
        (t := f.with_suffix(".tmp")).write_text(json.dumps(nuovo, ensure_ascii=False), "utf-8")
        t.replace(f)
        return nuovo
    return json.loads(f.read_text("utf-8")) if f.is_file() else {}


def aggiorna(s, pass_, adesso):
    """Un anno alla volta, dal più nuovo indietro finché ce ne sono. Gli anni chiusi si leggono una volta sola."""
    quest, viste, chiusi = datetime.fromtimestamp(adesso).year, s.setdefault("ricariche", {}), s.setdefault("chiusi", [])
    for anno in range(quest, 2017, -1):
        if anno in chiusi:
            continue
        da, a = int(datetime(anno, 1, 1).timestamp()), min(int(datetime(anno + 1, 1, 1).timestamp()), adesso)
        lette = ricariche(pass_, s["colonnina"]["id"], da, a)
        viste |= {k: x for k, x in lette.items() if da <= x[0] < a}
        if adesso - a > 30 * GIORNO:
            chiusi.append(anno)
        if finita := not lette and anno < quest:  # prima di un anno vuoto la colonnina non c'era
            chiusi[:] = sorted({*chiusi, *range(2018, anno + 1)})
        stato(s)
        if finita:
            break


def mesi(viste):
    """{mese: kWh}. Un mese senza ricariche non c'è: può voler dire auto ferma oppure dati persi, e non si inventa uno zero. Una ricarica conta nel mese in cui comincia."""
    esito = {}
    for t, kwh in viste.values():
        m = f"{datetime.fromtimestamp(t):%Y-%m}"
        esito[m] = esito.get(m, 0) + kwh
    return {k: round(v, 3) for k, v in sorted(esito.items())}


def giro(chiama, subito=False, adesso=None, ogni=OGNI):
    """La frase da dire, oppure None se non è ancora il momento."""
    s, adesso, chi = stato(), int(adesso or time.time()), segreti_windows.leggi(CREDENZIALE)
    if not chi or not s.get("colonnina"):
        if subito:
            raise Guasto("La Wallbox non è collegata: sul PC apri «Collega Wallbox»")
        return None
    if s.get("fermo"):
        if subito:
            raise Fermo(s["fermo"])
        return None
    if not subito and adesso - s.get("provato", 0) < ogni - 120:
        return None
    s["provato"] = adesso
    stato(s)
    try:
        aggiorna(s, entra(*chi), adesso)
    except Fermo as e:
        s["fermo"] = f"{e}: sul PC apri «Collega Wallbox»"
        stato(s)
        raise Fermo(s["fermo"]) from None
    if not s["ricariche"]:
        raise Guasto("Vedo la colonnina ma nessuna ricarica: forse questo utente vede solo le proprie")
    chiama("/api/pc/casa/wallbox", {"nome": s["colonnina"]["nome"], "mesi": mesi(s["ricariche"])})
    return f"{len(s['ricariche'])} ricariche lette"


def prova(subito=False):
    if not subito and not (segreti_windows.leggi(CREDENZIALE) and stato().get("colonnina")):
        return
    chiama = comune.portale()
    try:
        x = casa_comune.scelte(chiama, "wallbox")
    except (OSError, ValueError, KeyError) as e:
        return print("Il portale non risponde:", type(e).__name__)
    if not x["acceso"]:
        return
    try:
        if detto := giro(chiama, subito, ogni=x["ogni"] * 3600):
            print(detto)
    except (Fermo, Guasto) as e:
        print(e)
        chiama("/api/pc/casa/giro", {"fonte": "wallbox", "errore": str(e), "rinnova": isinstance(e, Fermo)})
    except Exception as e:  # mai il testo dell'errore: potrebbe contenere indirizzi o dati
        print(f"Il giro sulla Wallbox si è interrotto ({type(e).__name__}).")
        chiama("/api/pc/casa/giro", {"fonte": "wallbox", "errore": f"Il giro sulla Wallbox si è interrotto ({type(e).__name__})."})


def collega():
    print("""Collegamento alla Wallbox, in sola lettura.

Usa il tuo utente Wallbox, quello con cui vedi la colonnina. Questo programma legge le ricariche e basta: non può avviarla, fermarla o aggiornarla.
La password resta in Gestione credenziali di Windows, solo per il tuo utente.
""")
    while True:
        utente = input("E-mail dell'utente Wallbox, poi Invio: ").strip()
        password = utente and getpass.getpass("Password (non si vede) e Invio: ")
        if not password:
            sys.exit("Niente di collegato. Riapri quando vuoi.")
        try:
            trovate = colonnine(entra(utente, password))
            break
        except (Fermo, Guasto) as e:
            print(f"{e}. Riprova, oppure premi solo Invio per uscire.\n")
    if not trovate:
        sys.exit("\nL'accesso funziona, ma questo utente non vede nessuna colonnina: va assegnata a lui nel portale Wallbox.")
    n = 1
    if len(trovate) > 1:
        print("\n" + "\n".join(f"{i}. {x['nome']}" for i, x in enumerate(trovate, 1)))
        while not (scritto := input("Numero della colonnina, poi Invio: ").strip()).isdigit() or not 1 <= int(scritto) <= len(trovate):
            pass
        n = int(scritto)
    scelta, prima = trovate[n - 1], stato()
    segreti_windows.conserva(CREDENZIALE, utente, password)
    stato({"colonnina": scelta} | ({k: prima[k] for k in ("ricariche", "chiusi") if k in prima} if prima.get("colonnina", {}).get("id") == scelta["id"] else {}))
    print(f"\nCollegata: {scelta['nome']}.")
    try:
        casa_comune.collegato("wallbox", True)
        print("Puoi chiudere questa finestra: tra qualche minuto il confronto compare in Spese della casa, Dati.")
    except (OSError, ValueError):
        print("Puoi chiudere questa finestra: il portale la legge da solo.")


def scollega():
    casa_comune.togli("wallbox", "Wallbox", [CREDENZIALE], [DATI / "wallbox.json"])


if __name__ == "__main__":
    {"collega": collega, "scollega": scollega}.get(" ".join(sys.argv[1:2]), lambda: prova(sys.argv[1:2] == ["ora"]))()
