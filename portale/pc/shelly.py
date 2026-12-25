"""Porta nel portale i consumi dei contatori Shelly Pro 3EM: dal cloud Shelly, e dai contatori nella rete di casa quando il cloud non c'è o ha un buco. Legge soltanto: non manda comandi e non cambia niente.

Uso:  python shelly.py             un giro, se è il momento scelto nelle impostazioni
      python shelly.py ora         subito, chiesto da «Aggiorna ora»
      python shelly.py collega     cerca i contatori, chiede la password e la mette in Gestione credenziali di Windows
      python shelly.py cloud       chiede indirizzo e chiave del cloud Shelly e li mette in Gestione credenziali di Windows
      python shelly.py scollega    toglie le password e la chiave

I contatori salvano da soli una misura al minuto. Qui si tengono le somme di ogni giorno, così lo storico resta anche quando il contatore cancella le misure vecchie.
"""
import csv
import getpass
import json
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from pathlib import Path

import httpx

import casa_comune
import comune
import segreti_windows

DATI = Path(__file__).resolve().parents[1] / "dati"
CREDENZIALE = "Portale Archivio360 - Shelly"
LETTURE = {"/shelly", "/rpc/EMData.GetRecords", "/emdata/0/data.csv"}  # gli unici indirizzi che questo programma può chiamare
GIORNO, TRATTO = 86400, 21600  # sei ore per richiesta: un giorno intero può superare il minuto di attesa
CLOUD = {"/device/all_status": "POST", "/v2/statistics/power-consumption/em-3p": "GET"}  # la chiave potrebbe anche comandare i dispositivi: qui si può solo leggere
CHIAVE = threading.RLock()  # i contatori si leggono insieme, lo stato si scrive uno alla volta


class Fermo(Exception):
    """La password non va bene: non si riprova finché l'utente non ricollega."""


class Guasto(Exception):
    """Il contatore non risponde come previsto: si riprova al prossimo giro."""


def chiedi(host, via, password=None, **parametri):
    if via not in LETTURE:
        raise ValueError("indirizzo non permesso")
    try:
        r = httpx.get(f"http://{host}{via}", params=parametri or None, auth=httpx.DigestAuth("admin", password) if password else None, timeout=60, follow_redirects=False, trust_env=False)
    except httpx.HTTPError as e:
        raise Guasto(f"non risponde ({type(e).__name__})") from None
    if r.status_code == 401:
        raise Fermo("non accetta la password")
    if r.status_code != 200:
        raise Guasto(f"risponde con l'errore {r.status_code}")
    return r


def _chi(host):
    """Il contatore che risponde a questo indirizzo, oppure None. Questa pagina si legge senza password."""
    try:
        socket.create_connection((host, 80), 1).close()
        d = chiedi(host, "/shelly").json()
        if d.get("app") == "Pro3EM" and d.get("profile") == "triphase":
            return {"id": str(d["mac"]).upper(), "host": host, "nome": d.get("name") or f"Shelly {str(d['mac'])[-4:].upper()}", "protetto": bool(d.get("auth_en"))}
    except (OSError, ValueError, KeyError, AttributeError, Guasto, Fermo):
        pass
    return None


def cerca():
    """I contatori Shelly Pro 3EM nella rete di questo PC."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:  # non manda niente: chiede solo a Windows quale indirizzo userebbe
        try:
            s.connect(("192.0.2.1", 9))
            rete = s.getsockname()[0].rsplit(".", 1)[0]
        except OSError:
            return []
    with ThreadPoolExecutor(64) as p:
        return [x for x in p.map(_chi, [f"{rete}.{n}" for n in range(1, 255)]) if x]


def password_di(id_):
    c = segreti_windows.leggi(f"{CREDENZIALE} {id_}")
    return c and c[1]


def stato(nuovo=None):
    f = DATI / "shelly.json"
    if nuovo is not None:
        f.parent.mkdir(exist_ok=True)
        (t := f.with_suffix(".tmp")).write_text(json.dumps(nuovo, ensure_ascii=False), "utf-8")
        t.replace(f)
        return nuovo
    return json.loads(f.read_text("utf-8")) if f.is_file() else {}


def solo_uno():
    """Il file che tiene fuori una seconda lettura: due insieme rallentano il contatore. None se ce n'è già una."""
    import msvcrt
    DATI.mkdir(exist_ok=True)
    f = open(DATI / ".shelly", "w")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except OSError:
        f.close()
        return None


def misure(testo):
    """[(secondo, Wh)] da un file di misure al minuto: la somma delle tre fasi."""
    righe = csv.reader(testo.splitlines())
    capo = [x.strip() for x in next(righe, [])]
    fasi = [i for i, n in enumerate(capo) if n in ("a_total_act_energy", "b_total_act_energy", "c_total_act_energy")]
    esito = []
    if capo and len(fasi) != 3:
        raise Guasto("dà i dati in una forma nuova")
    for r in righe:
        try:
            ora, wh = int(float(r[0])), sum(float(r[i]) for i in fasi)
        except (ValueError, IndexError):
            continue
        if ora > 1_500_000_000:
            esito.append((ora, wh))
    return esito


def aggiorna(x, d, password, adesso, salva=lambda: None):
    """Aggiunge a `d` le misure nuove del contatore, un tratto alla volta: un giro interrotto riparte da dove era arrivato."""
    blocchi = chiedi(x["host"], "/rpc/EMData.GetRecords", password, id=0, ts=0).json().get("data_blocks") or []
    if not blocchi:
        raise Guasto("non ha misure salvate")
    primo = min(int(b["ts"]) for b in blocchi)
    d.setdefault("dal", primo)
    d.setdefault("giorni", {})
    inizio = max(d.get("fino", 0), primo)
    while inizio < adesso - 60:
        fine = min(inizio + TRATTO, adesso)
        righe = {t: wh for t, wh in misure(chiedi(x["host"], "/emdata/0/data.csv", password, ts=inizio, end_ts=fine, add_keys="true").text) if inizio <= t < fine}
        with CHIAVE:
            for t, wh in righe.items():
                g = d["giorni"].setdefault(f"{datetime.fromtimestamp(t):%Y-%m-%d}", [0, 0])
                g[0], g[1] = g[0] + wh, g[1] + 1
            d["fino"] = fine if fine < adesso - 3600 or (not righe and fine < adesso) else max(righe, default=inizio - 60) + 60
        # L'ultimo tratto può non essere ancora scritto nel contatore: si riparte dall'ultima misura vista.
        inizio = d["fino"]
        salva()
        if fine >= adesso:
            break


def mesi(d, adesso):
    """({mese: kWh}, {mese: quarti d'ora che mancano fino a oggi}). Il primo mese resta fuori se lo storico comincia a metà."""
    kwh, minuti = {}, {}
    for g, (wh, n) in d["giorni"].items():
        kwh[g[:7]] = kwh.get(g[:7], 0) + wh / 1000
        minuti[g[:7]] = minuti.get(g[:7], 0) + n
    dal, ora, mancano = datetime.fromtimestamp(d["dal"]), datetime.fromtimestamp(adesso), {}
    for m in list(kwh):
        inizio = datetime.strptime(m, "%Y-%m")
        fine = (inizio + timedelta(days=32)).replace(day=1)
        if dal - inizio > timedelta(days=1) and fine <= ora:
            del kwh[m]
            continue
        attesi = (min(fine, ora).timestamp() - max(inizio, dal).timestamp()) / 60
        mancano[m] = max(0, round((attesi - minuti[m]) / 15))
    return {m: round(v, 3) for m, v in kwh.items()}, mancano


def cloud(host, chiave, via, **parametri):
    """Una lettura dal cloud Shelly, al massimo una al secondo. Negli errori mai l'indirizzo completo, che contiene la chiave."""
    if not re.fullmatch(r"[a-z0-9-]+\.shelly\.cloud", host):
        raise ValueError("indirizzo non permesso")
    metodo, chiave = CLOUD[via], {"auth_key": chiave}
    time.sleep(1.1)
    try:
        r = httpx.request(metodo, f"https://{host}{via}", params=parametri | chiave if metodo == "GET" else None, data=parametri | chiave if metodo == "POST" else None, timeout=30, follow_redirects=False, trust_env=False)
        d = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError) as e:
        raise Guasto(f"Il cloud Shelly non risponde ({type(e).__name__})") from None
    if r.status_code in (401, 403) or isinstance(d, dict) and d.get("isok") is False and re.search("token|auth|key", str(d.get("errors")), re.I):
        raise Fermo("Il cloud Shelly non accetta la chiave")
    if r.status_code != 200 or not isinstance(d, dict) or d.get("isok") is False:
        raise Guasto(f"Il cloud Shelly risponde con un errore ({r.status_code})")
    return d["data"] if isinstance(d.get("data"), dict) else d


def mese_cloud(d, mese, adesso):
    """(kWh, quarti d'ora che mancano) dalle misure di un mese. None se in quel mese non c'è niente. Le ultime tre ore possono non essere ancora arrivate."""
    serie = [d["sum"]] if d.get("sum") else d.get("history") or []
    if not isinstance(serie, list) or not all(isinstance(x, list) for x in serie):
        raise Guasto("Il cloud Shelly dà i dati in una forma nuova")
    somme = {}
    for x in (x for fase in serie for x in fase):
        if str(x.get("datetime", "")).startswith(mese):
            quando = datetime.fromisoformat(x["datetime"][:19]).timestamp()
            v = None if x.get("missing") or x.get("consumption") is None else float(x["consumption"])
            somme[quando] = v if somme.get(quando) is None else somme[quando] + (v or 0)
    ore = sorted(somme)
    passo = min((b - a for a, b in zip(ore, ore[1:])), default=GIORNO)
    if not any(v for v in somme.values()):
        return None
    vuoti = sum(1 for t, v in somme.items() if v is None and t + passo <= adesso - 10800)
    return round(sum(v or 0 for v in somme.values()) / 1000, 3), round(vuoti * passo / 900)


def leggi_cloud(s, host, chiave, adesso, salva=lambda: None):
    """I mesi di ogni contatore a tre fasi, dal più nuovo indietro. Un mese chiuso si legge una volta sola."""
    tutti = cloud(host, chiave, "/device/all_status").get("devices_status") or {}
    visti = s.setdefault("cloud", {})
    for id_ in {str(k).upper() for k, x in tutti.items() if isinstance(x, dict) and "emdata:0" in x} | set(s.get("contatori", {})):
        x = visti.setdefault(id_, {"mesi": {}, "chiusi": [], "fondo": False})
        x["nome"] = s.get("contatori", {}).get(id_, {}).get("nome") or f"Shelly {id_[-4:]}"
        giorno, vuoti = datetime.fromtimestamp(adesso).replace(day=1), 0
        for _ in range(60):
            m = f"{giorno:%Y-%m}"
            if m not in x["chiusi"]:
                if x["fondo"] and m < min(x["mesi"], default=m):
                    break
                letto = mese_cloud(cloud(host, chiave, "/v2/statistics/power-consumption/em-3p", id=id_.lower(), channel=0, date_range="month", date_from=f"{m}-01 00:00:00"), m, adesso)
                vuoti = 0 if letto else vuoti + 1
                if letto:
                    x["mesi"][m] = letto
                    if (giorno + timedelta(days=35)).timestamp() < adesso:
                        x["chiusi"].append(m)
                salva()
                if vuoti == 4:  # quattro mesi senza niente: prima il contatore non c'era
                    break
            giorno = (giorno - timedelta(days=1)).replace(day=1)
        x["fondo"] = True
    s["cloud_visto"] = adesso


def unisci(diretti, dal_cloud):
    """Un mese ha una fonte sola: il cloud, o la lettura diretta quando al cloud manca più di qualche ora in più."""
    kwh, mancano = diretti
    esito = {m: (v, mancano[m]) for m, v in kwh.items()}
    for m, (v, n) in dal_cloud.items():
        if m not in esito or n <= esito[m][1] + 8:
            esito[m] = (v, n)
    return {m: v for m, (v, _) in esito.items()}, {m: n for m, (_, n) in esito.items()}


def giro(chiama, adesso=None):
    """Tutti i contatori insieme. Mentre legge uno storico lungo manda al portale quello che ha già, ogni cinque minuti."""
    s, adesso, guasti = stato(), int(adesso or time.time()), {}
    noti = s.setdefault("contatori", {})
    chiave = segreti_windows.leggi(f"{CREDENZIALE} cloud")
    if not noti and not chiave:
        return None

    def salva():
        with CHIAVE:
            stato(s)

    if chiave:
        try:
            if s.get("cloud_fermo"):
                raise Fermo("Il cloud Shelly non accetta la chiave")
            leggi_cloud(s, *chiave, adesso, salva)
        except Fermo as e:
            s["cloud_fermo"], guasti["cloud"] = True, f"{e}: sul PC apri «Collega Shelly cloud»"
        except Guasto as e:
            guasti["cloud"] = str(e)
        salva()
    nuvola = s.get("cloud", {})
    limite = f"{datetime.fromtimestamp(adesso - 50 * GIORNO):%Y-%m}"
    a_posto = lambda id_: adesso - s.get("cloud_visto", 0) < 2 * GIORNO and nuvola.get(id_, {}).get("mesi") and all(n <= 8 for m, (_, n) in nuvola[id_]["mesi"].items() if m >= limite)
    da_leggere = {id_: x for id_, x in noti.items() if not a_posto(id_)}  # il contatore tiene due mesi: si legge solo se al cloud manca qualcosa
    serve = bool(da_leggere)
    if s.get("fermo") and da_leggere:
        if not nuvola:
            raise Fermo(s["fermo"])
        guasti["diretta"], da_leggere = s["fermo"], {}
    altri = cerca() if any((_chi(x["host"]) or {}).get("id") != id_ for id_, x in da_leggere.items()) else []  # il router può aver cambiato gli indirizzi
    for id_, x in da_leggere.items():
        x["host"] = next((y["host"] for y in altri if y["id"] == id_), x["host"])

    def leggi(id_, x):
        try:
            if (_chi(x["host"]) or {}).get("id") != id_:
                raise Guasto("non risponde, forse è spento")
            aggiorna(x, x.setdefault("dati", {}), password_di(id_), adesso, salva)
        except Fermo as e:
            s["fermo"] = f"{x['nome']} {e}: sul PC apri «Collega Shelly»"
        except Guasto as e:
            guasti[id_] = f"{x['nome']} {e}"
        except Exception as e:  # mai il testo: potrebbe contenere indirizzi o dati
            guasti[id_] = f"{x['nome']}: lettura interrotta ({type(e).__name__})"

    def manda(finito):
        with CHIAVE:  # anche se un contatore adesso non risponde, quello già letto resta valido
            pronti = {id_: x for id_, x in noti.items() if x.get("dati", {}).get("fino")}
            invio = []
            for id_ in sorted(set(pronti) | {k for k, x in nuvola.items() if x["mesi"]}):
                diretti = mesi(pronti[id_]["dati"], adesso) if id_ in pronti else ({}, {})
                suoi = nuvola.get(id_, {}).get("mesi", {})
                kwh, mancano = unisci(diretti, suoi)
                dal = [f"{datetime.fromtimestamp(pronti[id_]['dati']['dal']):%Y-%m-%d}"] if id_ in pronti else []
                invio.append({"id": id_, "nome": (pronti.get(id_) or nuvola[id_])["nome"], "dal": min(dal + [f"{m}-01" for m in suoi]), "mesi": kwh, "mancano": mancano})
            indietro = min((x["dati"]["fino"] for id_, x in pronti.items() if id_ in da_leggere), default=adesso)
        if invio:
            chiama("/api/pc/casa/shelly", {"dispositivi": invio, "errore": ". ".join(guasti.values()), "rinnova": bool(chiave and s.get("cloud_fermo") or serve and s.get("fermo")), "esito": "" if finito else f"Sto leggendo lo storico, arrivato al {datetime.fromtimestamp(indietro):%d.%m.%Y}."})
        return len(invio)

    if nuvola and da_leggere:  # il cloud è già pronto: non aspetta la lettura lenta
        manda(False)

    with ThreadPoolExecutor(max(1, len(da_leggere))) as p:
        lavori = [p.submit(leggi, id_, x) for id_, x in da_leggere.items()]
        while wait(lavori, timeout=300)[1]:
            manda(False)
    salva()
    if s.get("fermo") and not nuvola:
        raise Fermo(s["fermo"])
    n = manda(True)
    if not n:
        raise Guasto(". ".join(guasti.values()))
    letti = len(set(noti) | {k for k, x in nuvola.items() if x["mesi"]}) - len(set(guasti) - {"cloud", "diretta"})
    return ". ".join(([f"{letti} contatori aggiornati" if letti != 1 else "1 contatore aggiornato"] if letti and "cloud" not in guasti or letti and da_leggere else []) + list(guasti.values()))


def prova(forza=False):
    chiama = comune.portale()
    if not (blocco := solo_uno()):
        return print("Sto già leggendo gli Shelly.")
    try:
        s, adesso = stato(), int(time.time())
        try:
            if not casa_comune.tocca(casa_comune.scelte(chiama, "shelly"), forza, s.get("provato", 0), adesso):
                return
        except (OSError, ValueError, KeyError) as e:
            return print("Il portale non risponde:", type(e).__name__)
        if (DATI / "shelly.json").is_file():
            stato(s | {"provato": adesso})
        detto = giro(chiama)
        if detto is None and forza:
            raise Guasto("Gli Shelly non sono collegati: sul PC apri «Collega Shelly»")
        if detto:
            print(detto)
    except (Fermo, Guasto) as e:
        print(e)
        chiama("/api/pc/casa/giro", {"fonte": "shelly", "errore": str(e), "rinnova": isinstance(e, Fermo)})
    except Exception as e:  # mai il testo dell'errore: potrebbe contenere indirizzi o dati
        print(f"Il giro sugli Shelly si è interrotto ({type(e).__name__}). Ci riprovo da solo.")
        chiama("/api/pc/casa/giro", {"fonte": "shelly", "errore": f"Il giro sugli Shelly si è interrotto ({type(e).__name__}). Ci riprovo da solo."})
    finally:
        blocco.close()


def collega():
    print("Collegamento ai contatori Shelly, in sola lettura.\nLa password resta in Gestione credenziali di Windows, solo per il tuo utente.\n\nLi cerco nella rete di casa...")
    trovati = cerca()
    if not trovati:
        sys.exit("Non trovo contatori Shelly Pro 3EM. Controlla che siano accesi e che questo PC sia nella stessa rete.")
    print("Trovati: " + ", ".join(f"{x['nome']} ({x['host']})" for x in trovati) + ".\n")
    s, comune_ = stato(), ""
    prima, buoni = s.get("contatori", {}), {}
    for x in trovati:
        for domanda in ([None] if comune_ or not x["protetto"] else []) + [f"Password di {x['nome']} (non si vede) e Invio, vuoto per saltarlo: "]:
            password = comune_ if domanda is None else getpass.getpass(domanda)
            if x["protetto"] and not password:
                break
            try:
                chiedi(x["host"], "/rpc/EMData.GetRecords", password if x["protetto"] else None, id=0, ts=0)
            except Fermo:
                print(f"{x['nome']}: " + ("ha una password diversa." if domanda is None else "password non accettata."))
                continue
            except Guasto as e:
                print(f"{x['nome']}: {e}")
                break
            if x["protetto"]:
                segreti_windows.conserva(f"{CREDENZIALE} {x['id']}", "admin", password)
                comune_ = password
            buoni[x["id"]] = {"host": x["host"], "nome": x["nome"], "dati": prima.get(x["id"], {}).get("dati", {})}
            print(f"{x['nome']}: collegato.")
            break
    if not buoni:
        sys.exit("\nNessun contatore collegato. Riapri «Collega Shelly» per riprovare.")
    if not (blocco := solo_uno()):
        sys.exit("\nIn questo momento il portale sta leggendo gli Shelly. Riapri «Collega Shelly» tra un'ora.")
    adesso_ = stato().get("contatori", {})  # quello che c'è sul disco può essere più avanti di quando si è aperta la finestra
    stato({k: v for k, v in stato().items() if k not in ("fermo", "provato")} | {"contatori": adesso_ | {k: x | {"dati": adesso_.get(k, {}).get("dati", {})} for k, x in buoni.items()}})
    blocco.close()
    try:
        casa_comune.collegato("shelly")
        comune.portale()("/api/pc/casa/giro", {"fonte": "shelly", "errore": "Collegati. Lo storico si legge da solo, la prima volta può durare più di un'ora."})
    except (OSError, ValueError):
        pass
    print("\nFatto, puoi chiudere questa finestra. Il portale legge lo storico da solo, la prima volta può durare più di un'ora.\nPoi, in Spese della casa, Dati, scegli quale contatore è quale.")


def pulisci_server(testo):
    """L'indirizzo del cloud Shelly dentro quello che è stato incollato, anche con «Server:», https:// o altro intorno. None se non c'è."""
    r = re.search(r"(?<![\w.@-])[a-z0-9-]+\.shelly\.cloud(?![\w.@-])", testo.lower())
    return r and r[0]


def pulisci_chiave(testo):
    """La chiave senza parole davanti, come «Key:», né virgolette."""
    return testo.split(":")[-1].strip().strip("\"'«»").strip()


def collega_cloud():
    print("""Collegamento al cloud Shelly, in sola lettura. Non serve la password del tuo account.

1. Apri l'app Shelly, oppure control.shelly.cloud, ed entra.
2. Vai in Impostazioni utente, poi «Authorization cloud key» (chiave di autorizzazione cloud), e premi per ottenere la chiave.
3. Ti mostra due cose: l'indirizzo del server, che finisce con shelly.cloud, e la chiave.
""")
    while not (host := pulisci_server(scritto := input("Indirizzo del server, poi Invio: "))):
        if not scritto.strip():
            sys.exit("Niente di collegato. Riapri quando vuoi.")
        print("Non trovo l'indirizzo: è quello che finisce con .shelly.cloud. Riprova, oppure premi solo Invio per uscire.")
    while True:
        chiave = pulisci_chiave(getpass.getpass("Incolla la chiave (non si vede) e premi Invio: "))
        if not chiave:
            sys.exit("Niente di collegato. Riapri quando vuoi.")
        try:
            tutti = cloud(host, chiave, "/device/all_status").get("devices_status") or {}
            break
        except (Fermo, Guasto) as e:
            print(f"{e}. Riprova, oppure premi solo Invio per uscire.")
    segreti_windows.conserva(f"{CREDENZIALE} cloud", host, chiave)
    print(f"\nCollegato: {sum('emdata:0' in x for x in tutti.values() if isinstance(x, dict))} contatori Shelly nel cloud. La chiave è in Gestione credenziali di Windows, solo per il tuo utente.")
    if blocco := solo_uno():
        stato({k: v for k, v in stato().items() if k != "cloud_fermo"})
        blocco.close()
    try:
        casa_comune.collegato("shelly", True)
        print("Puoi chiudere questa finestra: tra qualche minuto i consumi compaiono in Spese della casa, Dati.")
    except (OSError, ValueError):
        print("Puoi chiudere questa finestra: il portale li legge da solo.")


def scollega():
    if not (blocco := solo_uno()):  # chi sta leggendo riscriverebbe lo stato: si riprova quando ha finito
        sys.exit("In questo momento il portale sta leggendo gli Shelly. Riprovo tra poco.")
    try:
        casa_comune.togli("shelly", "Shelly", [f"{CREDENZIALE} {x}" for x in ("cloud", *stato().get("contatori", {}))], [DATI / "shelly.json"])
    finally:
        blocco.close()


if __name__ == "__main__":
    {"collega": collega, "cloud": collega_cloud, "scollega": scollega}.get(" ".join(sys.argv[1:2]), lambda: prova(sys.argv[1:2] == ["ora"]))()
