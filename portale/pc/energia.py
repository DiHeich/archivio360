"""Porta nel portale i consumi mensili dei contatori, letti dalle statistiche di Home Assistant. Legge soltanto: non manda comandi e non cambia niente.

Uso:  python energia.py              un giro
      python energia.py ora          lo stesso, chiesto da «Aggiorna ora»
      python energia.py collega      chiede indirizzo e token e li conserva cifrati per questo utente di Windows
      python energia.py scollega     toglie il token
      python energia.py file CARTELLA_O_FILE...   manda al portale fogli e consumi già sul PC, senza toccarli
"""
import ctypes
import getpass
import json
import socket
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from websockets.sync.client import connect

import casa_comune
import comune

SEGRETO = Path(__file__).resolve().parents[1] / "segreti" / "home_assistant"
STATO = SEGRETO.parents[1] / "dati" / "home_assistant.json"  # quando si è letto l'ultima volta, e se il token è stato rifiutato
LETTURA = {"recorder/list_statistic_ids", "recorder/statistics_during_period"}  # gli unici comandi permessi


class Fermo(PermissionError):
    """Il token non va bene: serve l'utente."""


class _Blob(ctypes.Structure):
    _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]


def _dpapi(funzione, dati):
    """Cifratura di Windows legata all'utente: il file copiato altrove non si apre."""
    dentro, fuori = _Blob(len(dati), ctypes.create_string_buffer(dati, len(dati))), _Blob()
    if not getattr(ctypes.windll.crypt32, funzione)(ctypes.byref(dentro), None, None, None, None, 1, ctypes.byref(fuori)):
        raise Fermo("Windows non riesce a leggere il token: sul PC apri «Collega Home Assistant»")
    try:
        return ctypes.string_at(fuori.p, fuori.n)
    finally:
        ctypes.windll.kernel32.LocalFree(fuori.p)


def conserva(indirizzo, token, dove=SEGRETO):
    dove.write_bytes(_dpapi("CryptProtectData", json.dumps({"indirizzo": indirizzo, "token": token}).encode()))


def apri(dove=SEGRETO):
    return json.loads(_dpapi("CryptUnprotectData", dove.read_bytes()))


class Casa:
    """La parte di Home Assistant che serve: accesso con il token e due letture."""

    def __init__(self, indirizzo, token):
        self.ws = connect(indirizzo.rstrip("/").replace("http", "ws", 1) + "/api/websocket", open_timeout=15, close_timeout=5, max_size=20_000_000, legacy=True)
        self.n = 0
        self._ricevi()
        self.ws.send(json.dumps({"type": "auth", "access_token": token}))
        if self._ricevi().get("type") != "auth_ok":
            self.ws.close()
            raise Fermo("Home Assistant non accetta il token: creane uno nuovo e sul PC apri «Collega Home Assistant»")

    def _ricevi(self):
        return json.loads(self.ws.recv(timeout=60))

    def chiedi(self, tipo, **k):
        if tipo not in LETTURA:
            raise ValueError("comando non permesso")
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "type": tipo, **k}))
        while (r := self._ricevi()).get("id") != self.n:
            pass
        if not r.get("success"):
            raise RuntimeError(f"Home Assistant non risponde a {tipo}")
        return r["result"]

    def contatori(self):
        return [{"id": x["statistic_id"], "nome": x.get("name") or x["statistic_id"]} for x in self.chiedi("recorder/list_statistic_ids", statistic_type="sum")
                if x.get("unit_class") == "energy" or (x.get("statistics_unit_of_measurement") or "").lower() in ("kwh", "wh", "mwh")]

    def mesi(self, ids, dal):
        inizio = datetime.strptime(dal, "%Y-%m").astimezone().isoformat()
        r = {}
        for i in ids:  # uno alla volta: tutti insieme possono superare il tempo di attesa
            r |= self.chiedi("recorder/statistics_during_period", start_time=inizio, statistic_ids=[i], period="month", types=["change"], units={"energy": "kWh"})
        return {i: {f"{datetime.fromtimestamp(x['start'] / 1000):%Y-%m}": max(0, x["change"]) for x in righe if x.get("change") is not None} for i, righe in r.items()}

    def chiudi(self):
        self.ws.close()


def stato(nuovo=None):
    if nuovo is not None:
        STATO.parent.mkdir(exist_ok=True)
        STATO.write_text(json.dumps(nuovo), "utf-8")
        return nuovo
    try:
        return json.loads(STATO.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def giro(chiama, casa):
    r = chiama("/api/pc/casa/statistiche", {"elenco": casa.contatori()})
    if not r["scelte"]:
        return "Collegato: nel portale manca la scelta dei contatori"
    mesi = casa.mesi(sorted(set(r["scelte"].values())), r["dal"])
    n = chiama("/api/pc/casa/letture", {"letture": {k: mesi.get(i, {}) for k, i in r["scelte"].items()}})["salvate"]
    return f"{n} letture mensili aggiornate"


def _risponde(host):
    try:
        with urllib.request.urlopen(f"http://{host}:8123/manifest.json", timeout=2) as r:
            return "home assistant" in str(json.loads(r.read(200_000)).get("name", "")).lower()
    except (OSError, ValueError, AttributeError):
        return False


def _aperta(host):
    try:
        socket.create_connection((host, 8123), .6).close()
        return True
    except OSError:
        return False


def cerca():
    """L'indirizzo di Home Assistant: una prova della porta 8123 sulla rete di questo PC, e se non basta il nome solito, che però non risponde sempre."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:  # non manda niente: chiede solo a Windows quale indirizzo userebbe
        try:
            s.connect(("192.0.2.1", 9))
            rete = s.getsockname()[0].rsplit(".", 1)[0]
        except OSError:
            return "http://homeassistant.local:8123"
    with ThreadPoolExecutor(64) as p:
        vicini = [f"{rete}.{n}" for n in range(1, 255)]
        aperti = [h for h, si in zip(vicini, p.map(_aperta, vicini)) if si]
    return f"http://{next((h for h in aperti if _risponde(h)), 'homeassistant.local')}:8123"


def collega():
    print("Collegamento a Home Assistant, in sola lettura.\n")
    print("Lo cerco nella rete di casa...")
    trovato = cerca()
    indirizzo = input(f"Indirizzo, Invio per usare [{trovato}]: ").strip() or trovato
    if not indirizzo.startswith(("http://", "https://")):
        indirizzo = "http://" + indirizzo
    print("\nSi apre la pagina Sicurezza del tuo profilo in Home Assistant. In fondo trovi «Token di accesso a lunga durata»: creane uno, chiamalo Portale e copialo.\n")
    webbrowser.open(indirizzo.rstrip("/") + "/profile/security")
    token = getpass.getpass("Incolla il token (non si vede) e premi Invio: ").strip()
    try:
        casa = Casa(indirizzo, token)
        quanti = len(casa.contatori())
        casa.chiudi()
    except Exception as e:
        sys.exit(f"Non riuscito: {e}")
    conserva(indirizzo, token)
    stato({"provato": int(time.time())})
    print(f"\nFatto: trovati {quanti} contatori di energia. Il token è cifrato in {SEGRETO}.")
    try:
        casa_comune.collegato("home_assistant")
        casa = Casa(indirizzo, token)
        print(giro(comune.portale(), casa))
        casa.chiudi()
    except (OSError, ValueError) as e:
        print(f"Il portale non risponde ancora ({e}): ci riprova da solo.")


def scollega():
    casa_comune.togli("home_assistant", "Home Assistant", file=[SEGRETO, STATO])
    print("Cancella il token anche in Home Assistant, in fondo alla pagina Sicurezza del tuo profilo.")


def manda(percorsi):
    import httpx
    chiave = (SEGRETO.parent / "chiave_pc").read_text().strip()
    import os
    with httpx.Client(base_url=os.environ.get("PORTALE_INDIRIZZO", "http://127.0.0.1:8411"), timeout=120, headers={"Authorization": f"Bearer {chiave}"}) as h:
        for p in map(Path, percorsi):
            for f in sorted(p.rglob("*.xlsx")) if p.is_dir() else [p]:
                if not f.name.startswith("~$"):
                    r = h.post("/api/pc/casa/file", files={"file": (f.name, f.read_bytes())})
                    print(f"{f.name}: {r.json().get('esito') or r.json().get('errore')}")


def main():
    if sys.argv[1:2] == ["collega"]:
        return collega()
    if sys.argv[1:2] == ["scollega"]:
        return scollega()
    if sys.argv[1:2] == ["file"]:
        return manda(sys.argv[2:])
    prova(sys.argv[1:2] == ["ora"])


def prova(subito=False):
    chiama = comune.portale()
    if not SEGRETO.is_file():
        return chiama("/api/pc/casa/errore", {"errore": "Home Assistant non è collegato: sul PC apri «Collega Home Assistant»"}) if subito else None
    try:
        s, adesso = stato(), int(time.time())
        # Un token rifiutato si riprova una volta al giorno: ogni tentativo fa comparire un avviso in Home Assistant.
        if not casa_comune.tocca(casa_comune.scelte(chiama, "home_assistant"), subito, s.get("provato", 0), adesso, 24 if s.get("fermo") else 0):
            return
        stato({"provato": adesso})
    except (OSError, ValueError, KeyError) as e:
        return print("Il portale non risponde:", type(e).__name__)
    try:
        s = apri()
        casa = Casa(s["indirizzo"], s["token"])
        try:
            print(giro(chiama, casa))
        finally:
            casa.chiudi()
    except urllib.error.URLError as e:
        print("Il portale non risponde:", type(e).__name__)
    except Exception as e:  # il token non compare mai nei messaggi
        testo = str(e) if isinstance(e, (Fermo, RuntimeError)) else f"Home Assistant non si raggiunge ({type(e).__name__}). Ci riprovo da solo."
        print(testo)
        if isinstance(e, Fermo):
            stato({"provato": adesso, "fermo": True})
        chiama("/api/pc/casa/errore", {"errore": testo, "rinnova": isinstance(e, Fermo)})


if __name__ == "__main__":
    main()
