"""Cose usate da più programmi del PC."""
import json
import os
import urllib.request
from pathlib import Path, PurePosixPath

SCANSIONI = {".pdf", ".tif", ".tiff", ".jpg", ".jpeg", ".png"}  # gli stessi formati di archivia.py: il resto lì viene ignorato


def nel_posto(percorso) -> bool:
    """Il percorso scritto in una scheda deve restare dentro l'archivio."""
    p = PurePosixPath(str(percorso))
    return p.suffix.lower() == ".pdf" and not p.is_absolute() and ".." not in p.parts and not set(':\\') & set(str(percorso))


def scheda(archivio: Path, id_: str) -> dict:
    m = json.loads((archivio / "_metadati" / f"{id_}.json").read_text("utf-8"))
    if not isinstance(m, dict) or not nel_posto(m.get("percorso")):
        raise ValueError(f"la scheda {id_} non è valida")
    return m


def portale():
    """La funzione con cui un programma del PC parla al portale."""
    base = os.environ.get("PORTALE_INDIRIZZO", "http://127.0.0.1:8411")
    chiave = (Path(__file__).resolve().parents[1] / "segreti" / "chiave_pc").read_text().strip()

    def chiama(via, dati=None):
        r = urllib.request.Request(base + via, None if dati is None else json.dumps(dati).encode(), {"Authorization": f"Bearer {chiave}", "Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=60) as x:
            return json.load(x)
    return chiama


def in_lavorazione(ingresso: Path) -> bool:
    return ingresso.is_dir() and any(p.is_file() and p.suffix.lower() in SCANSIONI for p in ingresso.iterdir())


def lettore(scansione: Path) -> str:
    """Chi legge i documenti, lo stesso interruttore delle scansioni. Se non è chiaro, il modello locale non parte."""
    f = scansione / "lettore.txt"
    return "qwen" if not f.exists() or f.read_text("utf-8").strip().lower() == "qwen" else "claude"


def letto_da_claude(archivio: Path, id_: str) -> bool:
    """I documenti archiviati da Claude restano suoi anche quando si torna a Qwen4."""
    f = archivio / "_metadati" / f"{id_}.json"
    return f.exists() and json.loads(f.read_text("utf-8")).get("modello") == "Claude"
