"""Notifica di Windows quando arriva qualcosa di nuovo da controllare. Dice solo quante cose sono, mai che cosa contengono.

Uso:  python avvisi.py            controlla e, se serve, avvisa
      python avvisi.py --prova    mostra una notifica di prova
"""
import json
import os
import subprocess
import sys
import time
import winreg
from pathlib import Path

import httpx
from comune import in_lavorazione

QUI = Path(__file__).resolve().parent
NOME = "Portale.Archivio360"
ATTESA = 3 * 3600
SCRIPT = """$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml('<toast activationType="protocol" launch="' + $env:AVVISO_DOVE + '"><visual><binding template="ToastGeneric"><text/><text/></binding></visual></toast>')
$t = $x.GetElementsByTagName('text')
$t.Item(0).InnerText = $env:AVVISO_TITOLO
$t.Item(1).InnerText = $env:AVVISO_TESTO
$n = New-Object Windows.UI.Notifications.ToastNotification $x
$n.Tag = 'controllare'; $n.Group = 'portale'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Portale.Archivio360').Show($n)"""


def testo(prima: dict, ora: dict):
    """Titolo e testo della notifica, oppure None se non c'è niente di nuovo."""
    nuove, gia = set(ora["chiavi"]) - set(prima.get("chiavi", [])), set(ora["gia"]) - set(prima.get("gia", []))
    if not nuove and not gia:
        return None
    righe = []
    if nuove:
        n, tutte = len(nuove), len(ora["chiavi"])
        righe.append(("C'è una cosa nuova da controllare" if n == 1 else f"Ci sono {n} cose nuove da controllare") + (f", {tutte} in tutto." if tutte > n else "."))
    if gia:
        righe.append("Un documento era già in archivio e non è stato aggiunto." if len(gia) == 1 else f"{len(gia)} documenti erano già in archivio e non sono stati aggiunti.")
    return ("Da controllare" if nuove else "Già in archivio"), " ".join(righe)


def mostra(titolo, corpo, dove):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{NOME}") as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "Portale Archivio360")
        winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, str(QUI / "portale.png"))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", SCRIPT], check=True, timeout=60, capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW, env=os.environ | {"AVVISO_TITOLO": titolo, "AVVISO_TESTO": corpo, "AVVISO_DOVE": dove})


def giro(http, memoria: Path, ingresso: Path, mostra=mostra, dove="http://portale.localhost:8411/controllare"):
    if in_lavorazione(ingresso) and max((f.stat().st_mtime for f in ingresso.iterdir() if f.is_file()), default=0) > time.time() - ATTESA:
        return False  # un avviso solo, quando le scansioni sono finite. Se da ore non ne arrivano e una è rimasta ferma, si avvisa lo stesso
    r = http.get("/api/pc/avvisi")
    r.raise_for_status()
    ora = r.json()
    if ora.get("spente"):
        return False  # notifiche spente nelle impostazioni: quello che arriva adesso si vede alla riaccensione
    prima = json.loads(memoria.read_text("utf-8")) if memoria.exists() else {}
    t = testo(prima, ora)
    if t:
        mostra(*t, dove)
    if ora != prima:
        tmp = memoria.with_suffix(".tmp")
        tmp.write_text(json.dumps(ora), "utf-8")
        tmp.replace(memoria)
    return bool(t)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if "--prova" in sys.argv:
        return mostra("Portale Archivio360", "Le notifiche funzionano. Fai clic per aprire «Da controllare».", "http://portale.localhost:8411/controllare")
    ingresso = Path(os.environ.get("SCANSIONI_CARTELLA") or QUI.parents[1] / "scansione") / "ingresso"
    chiave = (QUI.parent / "segreti" / "chiave_pc").read_text().strip()
    with httpx.Client(base_url=os.environ.get("PORTALE_INDIRIZZO", "http://127.0.0.1:8411"), timeout=60, headers={"Authorization": f"Bearer {chiave}"}) as h:
        if giro(h, QUI.parent / "dati" / "avvisi.json", ingresso):
            print("Notifica mostrata")


if __name__ == "__main__":
    main()
