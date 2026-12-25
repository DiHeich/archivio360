"""Porta su OneDrive le copie cifrate del portale e il programma.

Uso:  python copie.py <cartella delle copie> <destinazione>
Aggiunge soltanto: un file già copiato non si sovrascrive e non si cancella, qualunque cosa accada a quello di partenza.
"""
import ctypes
import hashlib
import io
import os
import random
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import date
from pathlib import Path

import httpx

PORTALE = Path(__file__).resolve().parents[1]
ESCLUSI = {"locks", ".ultima"}
NON_SALVARE = {"segreti", "dati", "dati-prove", ".venv", "__pycache__", ".git", ".pytest_cache"}


def intero(p: Path) -> bool:
    """Restic chiama ogni file con l'impronta del suo contenuto: così si scopre un file rovinato anche se la grandezza è giusta."""
    if len(p.name) != 64:
        return True
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == p.name


def scrivi(q: Path, contenuto):
    """Il file compare con il suo nome solo quando è tutto sul disco."""
    t = q.with_name(q.name + ".parziale")
    with t.open("wb") as f:
        contenuto(f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(t, q)


def copia(p: Path, q: Path):
    with p.open("rb") as da:
        scrivi(q, lambda f: shutil.copyfileobj(da, f, 1 << 20))


def preleva(da: Path, a: Path):
    """Restituisce (copiati, diversi). Prima i dati, poi le istantanee: una copia interrotta non è mai incoerente."""
    if not (da / "config").is_file():
        raise SystemExit(f"{da} non contiene copie")
    ordine = {"config": -1, "keys": 0, "data": 1, "index": 2, "snapshots": 3}
    file = sorted((p for p in da.rglob("*") if p.is_file() and p.relative_to(da).parts[0] not in ESCLUSI),
                  key=lambda p: ordine.get(p.relative_to(da).parts[0], 0))
    copiati, diversi, gia = 0, [], []
    for p in file:
        q = a / p.relative_to(da)
        if q.exists():
            gia.append((p, q))
            if q.stat().st_size != p.stat().st_size:
                diversi.append(str(p.relative_to(da)))
            continue
        q.parent.mkdir(parents=True, exist_ok=True)
        copia(p, q)
        copiati += 1
    # Qualche file a caso a ogni giro: uno rovinato si rifà solo se quello di partenza è sano.
    for p, q in random.sample(gia, min(len(gia), 5)):
        if q.stat().st_size == p.stat().st_size and not intero(q):
            if intero(p):
                copia(p, q)
                copiati += 1
            else:
                diversi.append(str(p.relative_to(da)))
    return copiati, diversi


def cartella(da: Path, a: Path) -> Path:
    """Ogni archivio di copie ha la sua cartella: due archivi mescolati non si aprirebbero più."""
    mio = (da / "config").read_bytes()
    base = a / "copie"
    if not (base / "config").is_file():
        return base if not base.exists() or not any(base.iterdir()) else a / f"copie-{hashlib.sha256(mio).hexdigest()[:8]}"
    return base if (base / "config").read_bytes() == mio else a / f"copie-{hashlib.sha256(mio).hexdigest()[:8]}"


def recente(a: Path, giorni=2):
    return any(time.time() - p.stat().st_mtime < giorni * 86400 for p in (a / "snapshots").glob("*") if p.is_file())


def sorgenti(portale: Path):
    """I file del portale. Su un PC ricostruito dallo zip git non c'è: si prende tutto tranne chiavi, dati e modelli."""
    try:
        elenco = subprocess.run(["git", "-C", str(portale), "ls-files", "-z", "--cached", "--others", "--exclude-standard"], capture_output=True, check=True)
        return [portale / n for n in elenco.stdout.decode().split("\0") if n and (portale / n).is_file()]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in portale.rglob("*") if p.is_file() and not NON_SALVARE & set(p.relative_to(portale).parts) and ".db" not in p.suffix and p.name != ".env"]


def programma(a: Path, portale=PORTALE):
    """Uno zip con i sorgenti di portale e scansione, solo quando sono cambiati. Mai chiavi, dati o modelli."""
    file = sorgenti(portale)
    scansione = portale.parent / "scansione"
    if scansione.is_dir():
        file += [p for g in ("*.py", "*.md", "*.cmd", "*.pdf", "test/*.py", "regole_fiscali/*") for p in scansione.glob(g) if p.is_file()]
        # Per nome: senza questi la lettura non riparte, mentre «*.json» prenderebbe anche la chiave del motore.
        file += [p for p in (scansione / n for n in ("famiglia.json", "animali.json", "lettore.txt", "motore/scarica.sh")) if p.is_file()]
    file.sort()
    assert not any("segreti" in p.relative_to(portale.parent).parts for p in file)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for p in file:
            # Data fissa: lo stesso contenuto dà sempre lo stesso zip.
            z.writestr(zipfile.ZipInfo(p.relative_to(portale.parent).as_posix(), (2020, 1, 1, 0, 0, 0)), p.read_bytes(), zipfile.ZIP_DEFLATED)
    segno = hashlib.sha256(b.getvalue()).hexdigest()[:12]
    a.mkdir(parents=True, exist_ok=True)
    if any(a.glob(f"*-{segno}.zip")):
        return False
    scrivi(a / f"programma-{date.today()}-{segno}.zip", lambda f: f.write(b.getvalue()))
    return True


def da_caricare(cartella_: Path):
    """Quanti file OneDrive deve ancora caricare, o None se non si può sapere. Lo dice Windows, con le API dei file nel cloud."""
    try:
        from ctypes import wintypes as w
        # Senza questo Windows nasconde ai programmi che un file appartiene a OneDrive.
        ctypes.WinDLL("ntdll").RtlSetProcessPlaceholderCompatibilityMode(ctypes.c_byte(2))
        k, nuvola = ctypes.WinDLL("kernel32"), ctypes.WinDLL("cldapi")
        k.FindFirstFileW.argtypes, k.FindFirstFileW.restype = [w.LPCWSTR, ctypes.POINTER(w.WIN32_FIND_DATAW)], w.HANDLE
        k.FindClose.argtypes = [w.HANDLE]
        nuvola.CfGetPlaceholderStateFromFindData.argtypes, nuvola.CfGetPlaceholderStateFromFindData.restype = [ctypes.POINTER(w.WIN32_FIND_DATAW)], ctypes.c_uint32
    except (AttributeError, OSError, ImportError):
        return None
    stati = []
    for p in cartella_.rglob("*"):
        d = w.WIN32_FIND_DATAW()
        h = k.FindFirstFileW(str(p), ctypes.byref(d))
        if h in (None, ctypes.c_void_p(-1).value):
            return None
        k.FindClose(h)
        if p.is_file():
            stati.append(nuvola.CfGetPlaceholderStateFromFindData(ctypes.byref(d)))
    if 0xFFFFFFFF in stati or not any(s & 1 for s in stati):  # 1: il file è di un cloud, 8: è allineato
        return None
    return sum(not s & 8 for s in stati)


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    da, a = Path(sys.argv[1]), Path(sys.argv[2])
    a.mkdir(parents=True, exist_ok=True)
    guida = PORTALE / "RIPRISTINO.md"
    if guida.exists():
        shutil.copyfile(guida, a / guida.name)
    if not (da / "config").is_file():
        raise SystemExit(f"{da} non contiene ancora copie")
    dove = cartella(da, a)
    n, diversi = preleva(da, dove)
    print(f"copie: {n} file nuovi")
    if diversi:
        raise SystemExit(f"ATTENZIONE: {len(diversi)} file delle copie sono cambiati, su OneDrive restano quelli di prima: {diversi[:5]}")
    if not recente(dove):
        raise SystemExit("Nessuna copia nuova negli ultimi 2 giorni")
    # L'istantanea nasce prima dei controlli: solo «.ultima» dice che la copia è riuscita fino in fondo.
    ultima = da / ".ultima"
    if not ultima.is_file() or time.time() - ultima.stat().st_mtime > 2 * 86400:
        raise SystemExit("Le copie partono ma non superano i controlli: guarda i messaggi del contenitore «copie»")
    if programma(a / "programma"):
        print("programma salvato")
    for _ in range(12):  # i file piccoli salgono in pochi secondi
        if not (attesa := da_caricare(a)):
            break
        time.sleep(10)
    print({None: "caricamento su OneDrive non verificabile", 0: "tutto caricato su OneDrive"}.get(attesa, f"OneDrive deve ancora caricare {attesa} file"))
    chiave = (Path(__file__).resolve().parents[1] / "segreti" / "chiave_pc").read_text().strip()
    httpx.post(os.environ.get("PORTALE_INDIRIZZO", "http://127.0.0.1:8411") + "/api/pc/copia", headers={"Authorization": f"Bearer {chiave}"}, json={"attesa": attesa}, timeout=30).raise_for_status()


if __name__ == "__main__":
    main()
