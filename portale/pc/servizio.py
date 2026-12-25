"""Il compagno del portale su questo PC: risponde alle domande, tiene allineato l'archivio, legge esami e spese fisse e controlla le copie.

Uso:  python servizio.py            resta acceso
      python servizio.py --prova    un giro di tutto e poi si chiude
"""
import logging
import os
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx

import comune

QUI = Path(__file__).resolve().parent
PORTALE, SCANSIONE = QUI.parent, QUI.parents[1] / "scansione"
log = logging.getLogger("servizio")


def lancia(nome, *argomenti, minuti=60):
    """Ogni lavoro è un programma a parte: se si blocca o si rompe non ferma gli altri."""
    try:
        r = subprocess.run([sys.executable, str(QUI / nome), *map(str, argomenti)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=minuti * 60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=os.environ | {"PYTHONUTF8": "1"})
        for riga in (r.stdout + r.stderr).strip().splitlines()[-15:]:
            log.info("%s | %s", nome, riga)
        return r.returncode == 0
    except subprocess.TimeoutExpired:
        log.error("%s fermato dopo %s minuti", nome, minuti)
        return False
    except OSError as e:  # per esempio memoria finita: si riprova al prossimo giro
        log.error("%s non è partito: %s", nome, e)
        return False


def stato():
    """Quello che si cambia solo qui: il portale lo mostra. Mai chiavi o password."""
    env = PORTALE / "deploy" / ".env"
    return {"avvio": (Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Portale Archivio360.lnk").is_file(),
            "archivio": os.environ.get("ARCHIVIO_CARTELLA") or str(Path(os.environ["OneDrive"]) / "Archivio360"), "copie": str(cartella_copie()),
            "paperless_aperto": env.is_file() and "PAPERLESS_PRIMO_INGRESSO=true" in env.read_text("utf-8")}


def cartella_copie():
    return Path(os.environ.get("COPIE_ONEDRIVE") or Path(os.environ["OneDrive"]) / "Portale Archivio360")


def scelte(prima):
    """Le impostazioni scelte nel portale. Se non risponde valgono le ultime."""
    try:
        return prima | comune.portale()("/api/pc/impostazioni", stato())
    except (OSError, ValueError) as e:
        log.warning("Impostazioni non lette, uso le ultime: %s", e)
        return prima


def chieste():
    """Le fonti per cui nel portale è stato premuto «Aggiorna ora»."""
    try:
        return comune.portale()("/api/pc/casa/da_fare", {})["fonti"]
    except (OSError, ValueError, KeyError):
        return []


CASA = {"myses": "myses.py", "wallbox": "wallbox.py", "home_assistant": "energia.py", "shelly": "shelly.py"}  # anche qui ogni programma decide da sé se è il momento


def da_scollegare():
    """I programmi che devono togliere la loro credenziale: nel portale è stato premuto «Scollega». Resta chiesto finché il programma non dice com'è andata."""
    try:
        return [CASA[k] for k, x in comune.portale()("/api/pc/casa/collegamenti", {})["fonti"].items() if x["scollega"] and k in CASA]
    except (OSError, ValueError, KeyError):
        return []


CORPO = {"withings": "withings.py", "google": "google_salute.py"}  # bilance, sensori e orologi: ogni programma decide da sé se è il momento


def corpo_chiesto():
    """I programmi da lanciare subito: nel portale è stato premuto «Aggiorna ora» o è cambiata una scelta."""
    try:
        return sorted({CORPO[b] for k, x in comune.portale()("/api/pc/salute")["fonti"].items() if x["acceso"] and x["chiesto"] and (b := k.partition("-")[0]) in CORPO})
    except (OSError, ValueError, KeyError):
        return []


def shelly(*argomenti, _corso=[None]):
    """La prima lettura dello storico può durare più di un'ora: va per conto suo, una alla volta, e non ferma il resto."""
    if not (_corso[0] and _corso[0].is_alive()):
        _corso[0] = threading.Thread(target=lancia, args=("shelly.py", *argomenti), kwargs={"minuti": 240}, daemon=True)
        _corso[0].start()
    return _corso[0]


def in_sottofondo(fine, una_volta=False):
    copiato, s = 0.0, {"copie_ore": 1, "giro_minuti": 5}
    while True:
        inizio, s = time.monotonic(), scelte(s)
        lancia("sincronizza.py", minuti=240)
        lancia("esami.py")
        lancia("fissi.py")
        lancia("avvisi.py", minuti=5)
        if (PORTALE / "segreti" / "home_assistant").is_file():
            lancia("energia.py", minuti=5)
        if (PORTALE / "dati" / "shelly.json").is_file():
            shelly()
        lancia("myses.py", minuti=20)
        lancia("wallbox.py", minuti=20)
        for programma in CORPO.values():
            lancia(programma, minuti=20)
        if s["copie_ore"] and (not copiato or time.monotonic() - copiato > s["copie_ore"] * 3600):
            lancia("copie.py", PORTALE / "dati" / "copie", cartella_copie())
            copiato = time.monotonic()
        if una_volta:
            return
        while True:  # chi accorcia l'attesa nelle impostazioni non deve aspettare quella vecchia
            if fine.wait(60):
                return
            s = scelte(s)
            for programma in da_scollegare():
                lancia(programma, "scollega", minuti=5)
            for fonte in chieste():
                shelly("ora") if fonte == "shelly" else lancia(CASA.get(fonte, "energia.py"), "ora", minuti=20)
            for programma in corpo_chiesto():
                lancia(programma, minuti=20)
            if time.monotonic() - inizio >= s["giro_minuti"] * 60:
                break


def main():
    (PORTALE / "dati").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%d.%m %H:%M:%S",
                        handlers=[RotatingFileHandler(PORTALE / "dati" / "servizio.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
                        + ([logging.StreamHandler()] if sys.stderr else []))
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if "--prova" in sys.argv:
        return in_sottofondo(threading.Event(), True)
    import msvcrt
    blocco = open(PORTALE / "dati" / ".servizio", "w")
    try:
        msvcrt.locking(blocco.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return log.info("È già acceso")
    ingresso = Path(os.environ.get("SCANSIONI_CARTELLA") or SCANSIONE) / "ingresso"
    sys.path[:0] = [str(QUI), str(SCANSIONE)]
    import archivia
    from assistente import Assistente
    fine = threading.Event()
    threading.Thread(target=in_sottofondo, args=(fine,), daemon=True).start()
    chiave = (PORTALE / "segreti" / "chiave_pc").read_text().strip()
    log.info("Acceso")
    with httpx.Client(base_url=os.environ.get("PORTALE_INDIRIZZO", "http://127.0.0.1:8411"), timeout=60, headers={"Authorization": f"Bearer {chiave}"}) as h:
        a, muto = Assistente(h, archivia.avvia_motore, ingresso), False
        try:
            while True:
                try:
                    a.giro()
                    muto = False
                except httpx.HTTPError as e:
                    if not muto:
                        log.warning("Il portale non risponde (%s), riprovo", type(e).__name__)
                    muto = True
                    time.sleep(5)
        except KeyboardInterrupt:
            pass
        finally:
            fine.set()


if __name__ == "__main__":
    main()
