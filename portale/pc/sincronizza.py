"""Tiene allineati l'archivio sul PC e il portale. Un giro completo a ogni avvio.

Uso:  python sincronizza.py
Legge l'archivio descritto in scansione/FORMATO.md. Non cancella mai un file e non scrive mai le schede:
per quelle c'è archivia.py, a cui chiede di reindicizzare dopo ogni spostamento.
"""
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

QUI = Path(__file__).resolve().parent
sys.path.insert(0, str(QUI))
import famiglia  # noqa: E402
from comune import in_lavorazione, lettore, scheda  # noqa: E402

TIPI = ((b"%PDF-", ".pdf"), (b"\xff\xd8\xff", ".jpg"), (b"\x89PNG", ".png"), (b"II*\0", ".tif"), (b"MM\0*", ".tif"))
log = logging.getLogger("sincronizza")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def impronta(m):
    """Uguale a quella calcolata dal portale."""
    return sha(json.dumps(m, sort_keys=True, ensure_ascii=False).encode())


class Fermo(RuntimeError):
    """Il portale o Paperless non rispondono: inutile insistere con gli altri documenti."""


class Sincronia:
    PAUSE = (5, 20, 40)
    INSIEME = 4  # quanti documenti alla volta: quanti ne lavora Paperless

    def __init__(self, archivio: Path, lavoro: Path, http, memoria: Path, reindicizza):
        self.a, self.lavoro, self.http, self.memoria, self.reindicizza = archivio, lavoro, http, memoria, reindicizza
        try:
            self.ricordi = json.loads(memoria.read_text("utf-8")) if memoria.exists() else {}
        except ValueError:
            log.error("%s era rovinato: riparto senza", memoria.name)
            self.ricordi = {}
        self.rovinate = set()
        self.ricordi.setdefault("pdf", {})
        self.ricordi.setdefault("scaricati", [])
        self.ricordi.setdefault("mossi", {})  # spostati qui ma non ancora nelle schede

    def _salva(self):
        self.memoria.parent.mkdir(parents=True, exist_ok=True)
        t = self.memoria.with_suffix(".tmp")
        t.write_text(json.dumps(self.ricordi), "utf-8")
        t.replace(self.memoria)

    def _ok(self, r):
        if r.status_code >= 400:
            raise RuntimeError(f"il portale ha risposto {r.status_code}: {r.text[:200]}")
        return r

    def schede(self):
        """Una scheda rovinata non ferma le altre. Il suo documento resta com'è nel portale, che lo segnala."""
        buone, self.rovinate = {}, set()
        for p in sorted((self.a / "_metadati").glob("DOC-*.json")):
            if not re.fullmatch(r"DOC-\d{6}", p.stem):
                continue  # una copia in conflitto fatta da OneDrive
            try:
                buone[p.stem] = scheda(self.a, p.stem)
            except (OSError, ValueError) as e:
                self.rovinate.add(p.stem)
                log.error("Scheda %s illeggibile: %s", p.stem, e)
        return buone

    def giro(self):
        if not (self.a / "_metadati").is_dir():
            log.warning("Archivio non trovato in %s: non faccio nulla", self.a)
            return {}
        self.lettore()
        self._ok(self.http.post("/api/pc/lettore", json={"lettore": lettore(self.lavoro)}))
        self.famiglia()
        self.animali()
        fatto = {"spostati": self.richieste(), "scaricati": self.ingresso()}
        if self._pdf() != {m["percorso"] for m in self.schede().values()}:
            self._indice()
        self.cartelle()
        self.regole()
        fatto |= self.invia()
        for nome, fai in (("doppioni", self.doppioni), ("fallite", self.fallite)):
            try:
                n = fai()
                if n:
                    fatto[nome] = n
            except (OSError, ValueError, KeyError, RuntimeError) as e:
                log.error("%s: %s", nome, e)
        self._salva()
        return fatto

    def cartelle(self):
        """Aree e categorie valide, comprese quelle nate dopo. Se il file non c'è, il portale usa quelle di partenza."""
        f = self.a / "_metadati" / "cartelle.json"
        try:
            if f.exists():
                self._ok(self.http.post("/api/pc/cartelle", json=json.loads(f.read_text("utf-8"))))
        except (OSError, ValueError, RuntimeError) as e:
            log.error("Elenco delle cartelle non inviato: %s", e)

    def lettore(self):
        """Il cambio chiesto dal portale. Se una lettura è in corso aspetta il giro dopo."""
        try:
            chi = self._ok(self.http.post("/api/pc/impostazioni", json={})).json()["lettore"]
            if famiglia.cambia_lettore(self.lavoro, chi, in_lavorazione):
                log.info("Da adesso le scansioni le legge %s", chi)
        except (OSError, ValueError, KeyError, RuntimeError, httpx.HTTPError) as e:
            log.error("Chi legge le scansioni non aggiornato: %s", e)

    def famiglia(self):
        """Prima dei documenti nuovi, così vengono assegnati alle persone giuste."""
        try:
            fam = self._ok(self.http.get("/api/pc/famiglia")).json()
            if famiglia.aggiorna(self.lavoro / "famiglia.json", fam, self.memoria.with_name("famiglia-prima.json")):
                log.info("Famiglia aggiornata per le scansioni: %s persone", len(fam))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, httpx.HTTPError) as e:
            log.error("Famiglia non aggiornata per le scansioni: %s", e)

    def animali(self):
        f = self.lavoro / "animali.json"
        try:
            if f.exists():
                elenco = self._ok(self.http.post("/api/pc/animali", json=json.loads(f.read_text("utf-8")))).json()
                if famiglia.aggiorna_animali(f, elenco, self.memoria.with_name("animali-prima.json")):
                    log.info("Animali aggiornati per le scansioni")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, httpx.HTTPError) as e:
            log.error("Elenco degli animali non aggiornato: %s", e)

    def regole(self):
        """Le regole fiscali di ogni anno stanno con il programma di archiviazione: il portale ne tiene una copia."""
        for f in sorted((self.lavoro / "regole_fiscali").glob("*.json")):
            try:
                self._ok(self.http.post("/api/pc/regole", json=json.loads(f.read_text("utf-8"))))
            except (OSError, ValueError, RuntimeError) as e:
                log.error("Regole fiscali %s non inviate: %s", f.name, e)

    def _pdf(self):
        return {p.relative_to(self.a).as_posix() for p in self.a.rglob("*.pdf")}

    def _indice(self):
        """Un PDF rovinato può far fallire l'indice: gli altri documenti devono passare lo stesso."""
        try:
            self.reindicizza()
        except (subprocess.SubprocessError, OSError) as e:
            log.error("Indice dell'archivio non aggiornato: %s", e)

    # ---------- dal portale al PC ----------
    def _cartella(self, m, area, categoria):
        numero = next((d.name for d in self.a.iterdir() if d.is_dir() and d.name[:2].isdigit() and d.name[3:] == area), None)
        if not numero:
            sys.path.insert(0, str(self.lavoro))
            numero = {k[3:]: k for k in __import__("archivia").AREE}.get(area)
        if not numero:
            raise ValueError(f"area sconosciuta: {area}")
        dest = (self.a / numero / categoria / str(m.get("anno_riferimento") or (m.get("data") or "")[:4] or "Senza data")).resolve()
        if self.a.resolve() not in dest.parents:
            raise ValueError("cartella fuori dall'archivio")
        return dest

    def richieste(self):
        n = 0
        for r in self._ok(self.http.get("/api/pc/richieste")).json():
            try:
                m = self.schede()[r["documento"]]
                da = self.a / m["percorso"]
                if not da.is_file() and m["id"] in self.ricordi["mossi"]:
                    da = self.a / self.ricordi["mossi"][m["id"]]
                if not da.is_file():
                    raise FileNotFoundError("il PDF non è dove dice la scheda")
                dove = self.a / "_cestino" if r["azione"] == "cestina" else self._cartella(m, r["area"], r["categoria"])
                dove.mkdir(parents=True, exist_ok=True)
                a = dove / da.name
                if a != da:
                    if a.exists():
                        a = dove / f"{da.stem}_{m['id']}.pdf"
                    if a.exists():
                        raise FileExistsError("esiste già un file con quel nome")
                    shutil.move(da, a)
                    n += 1
                vero = a.relative_to(self.a).as_posix()
                if vero != m["percorso"]:
                    self.ricordi["mossi"][m["id"]] = vero
                    self._salva()
                    self._indice()
                    if self.schede()[m["id"]]["percorso"] != vero:
                        # Il programma delle scansioni è occupato: la richiesta si chiude quando la scheda è aggiornata.
                        continue
                self.ricordi["mossi"].pop(m["id"], None)
                esito = {"riuscita": True}
            except (OSError, KeyError, ValueError) as e:
                log.error("%s non spostato: %s", r["documento"], e)
                esito = {"riuscita": False, "messaggio": str(e)[:200]}
            self._ok(self.http.post(f"/api/pc/richieste/{r['id']}", json=esito))
        return n

    def ingresso(self):
        """I file aggiunti dal portale passano dallo stesso programma delle scansioni."""
        n, errori = 0, self.lavoro / "errori"
        for x in self._ok(self.http.get("/api/pc/ingresso")).json():
            if list(errori.glob(f"{x['id']}*")):
                self._ok(self.http.post(f"/api/pc/ingresso/{x['id']}/errore", json={"messaggio": "Il PC non è riuscito a leggere il file"}))
                continue
            if x["id"] in self.ricordi["scaricati"]:
                continue
            b = self._ok(self.http.get(f"/api/pc/ingresso/{x['id']}")).content
            est = next((e for inizio, e in TIPI if b.startswith(inizio)), None)
            if sha(b) != x["sha256"] or not est:
                log.error("%s: file scaricato non integro", x["id"])
                continue
            (self.lavoro / "ingresso").mkdir(parents=True, exist_ok=True)
            tmp = self.lavoro / "ingresso" / f"{x['id']}.parziale"
            tmp.write_bytes(b)
            tmp.replace(tmp.with_suffix(est))
            self.ricordi["scaricati"].append(x["id"])
            self._salva()  # subito: se il giro si ferma più avanti, il file non si scarica due volte
            n += 1
        return n

    # ---------- dal PC al portale ----------
    def doppioni(self):
        """I documenti che c'erano già: il portale li mostra, e quelli che il proprietario dice diversi tornano in ingresso."""
        qui, n = self.lavoro / "doppioni", 0
        if not qui.is_dir():
            return 0
        x = self._ok(self.http.get("/api/pc/doppioni")).json()
        for nome in x["riprendi"]:
            da, a = qui / Path(nome).name, self.lavoro / "ingresso" / f"NUOVO-{Path(nome).name}"
            if da.is_file():
                a.parent.mkdir(parents=True, exist_ok=True)
                if a.exists():
                    continue
                shutil.move(da, a)
            # Senza più il file qui, lo spostamento era già riuscito al giro prima.
            self._ok(self.http.post("/api/pc/doppioni/ripreso", json={"nome": nome, "riuscita": True}))
        for f in sorted(qui.glob("*.json")):
            try:
                m = json.loads(f.read_text("utf-8"))
                p = qui / Path(m["file"]).name
                if m["file"] in x["noti"] or not p.is_file():
                    continue
                self._ok(self.http.post("/api/pc/doppioni", data={"scheda": json.dumps(m, ensure_ascii=False)}, files={"pdf": (p.name, p.read_bytes(), "application/octet-stream")}))
                n += 1
            except (OSError, ValueError, KeyError, RuntimeError) as e:
                log.error("Doppione %s non segnalato: %s", f.name, e)
        return n

    def fallite(self):
        """Le scansioni rimaste in errore. Quelle caricate dal portale (ATT-…) hanno già il loro avviso."""
        ff = [p for p in (self.lavoro / "errori").glob("*") if p.is_file() and p.suffix.lower() != ".txt" and not p.name.startswith("ATT-")]
        motivo = lambda p: p.with_suffix(".txt").read_text("utf-8").strip() if p.with_suffix(".txt").is_file() else ""
        elenco = [{"nome": p.name, "motivo": motivo(p), "quando": time.strftime("%Y-%m-%d", time.localtime(p.stat().st_mtime))} for p in sorted(ff)]
        self._ok(self.http.post("/api/pc/fallite", json={"file": elenco}))
        return len(elenco)

    def _sha_pdf(self, p):
        s = p.stat()
        chiave, segno = p.relative_to(self.a).as_posix(), [s.st_size, s.st_mtime_ns]
        r = self.ricordi["pdf"].get(chiave)
        if not r or r[:2] != segno:
            r = self.ricordi["pdf"][chiave] = [*segno, sha(p.read_bytes())]
        return r[2]

    def _manda(self, dati, pdf):
        for pausa in (*self.PAUSE, None):
            try:
                r = self.http.post("/api/pc/documento", data=dati, files=pdf)
                if r.status_code not in (502, 503, 504):
                    return self._ok(r).json()
                motivo = r.text[:200]
            except httpx.TransportError as e:
                motivo = str(e)
            if pausa is None:
                raise Fermo(motivo)
            time.sleep(pausa)

    def invia(self):
        la = self._ok(self.http.get("/api/pc/stato")).json()
        conti, presenti, schede, fermo = {"nuovi": 0, "aggiornati": 0, "errori": 0}, [], self.schede(), threading.Event()

        def uno(id_, m, p):
            if fermo.is_set():
                return None
            try:
                x = la.get(id_)
                pdf = None if x and x["sha256"] == m["sha256"] else {"pdf": (p.name, p.read_bytes(), "application/pdf")}
                r = self._manda({"scheda": json.dumps(m, ensure_ascii=False)}, pdf)
                for genere, perche in (("corretti_a_mano", "corretti nel portale"), ("dubbi", "da controllare")):
                    if r.get(genere):
                        log.info("%s: campi non applicati, %s: %s", id_, perche, ", ".join(r[genere]))
                return "nuovi" if r["esito"] == "nuovo" else "aggiornati"
            except Fermo as e:
                if not fermo.is_set():
                    log.error("Mi fermo a %s e riprendo al prossimo giro: %s", id_, e)
                fermo.set()
            except (OSError, RuntimeError) as e:
                log.error("%s non inviato: %s", id_, e)
            return "errori"

        da_mandare, senza = [], []
        for id_, m in schede.items():
            p = self.a / m["percorso"]
            if not p.is_file():
                senza.append(id_)
                continue
            presenti.append(id_)
            try:
                m = m | {"sha256": self._sha_pdf(p)}
            except OSError as e:
                log.error("%s non leggibile: %s", id_, e)
                conti["errori"] += 1
                continue
            x = la.get(id_)
            if not x or x["impronta"] != impronta(m) or x["stato"] == "mancante":
                da_mandare.append((id_, m, p))
        with ThreadPoolExecutor(self.INSIEME) as gruppo:
            for esito in gruppo.map(lambda x: uno(*x), da_mandare):
                if esito:
                    conti[esito] += 1
        if fermo.is_set():
            return conti
        if senza:
            # Un PDF che l'indice non ha ancora visto può essere proprio quello che manca, solo spostato.
            sciolti = self._pdf() - {m["percorso"] for m in schede.values()}
            impronte = set()
            for x in sciolti:
                try:
                    impronte.add(self._sha_pdf(self.a / x))
                except OSError as e:
                    log.error("%s non leggibile: %s", x, e)
            presenti += [i for i in senza if self.ricordi["mossi"].get(i) in sciolti or impronte & {schede[i]["sha256"], la.get(i, {}).get("sha256")}]
        # Se manca più di metà archivio è più probabile un OneDrive scollegato che una perdita vera.
        presenti += sorted(self.rovinate & set(la))
        if presenti and len(presenti) * 2 >= len(schede) + len(self.rovinate):
            conti["mancanti"] = len(self._ok(self.http.post("/api/pc/presenti", json={"id": presenti, "rovinate": sorted(self.rovinate)})).json()["mancanti"])
        return conti


def uno_alla_volta(file: Path, secondi=900):
    """Il giro automatico e quello chiesto da letture.py non devono mandare lo stesso documento due volte."""
    import msvcrt
    f, fine = open(file, "w"), time.monotonic() + secondi
    while True:
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f
        except OSError:
            if time.monotonic() > fine:
                raise SystemExit("Un'altra sincronizzazione è ancora in corso") from None
            time.sleep(1)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    blocco = uno_alla_volta(QUI.parent / "dati" / ".sincronizza")  # noqa: F841  si libera alla chiusura del programma
    lavoro = Path(os.environ.get("SCANSIONI_CARTELLA") or QUI.parents[1] / "scansione")
    archivio = Path(os.environ.get("ARCHIVIO_CARTELLA") or Path(os.environ["OneDrive"]) / "Archivio360")
    chiave = (QUI.parent / "segreti" / "chiave_pc").read_text().strip()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%d.%m %H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    python = lavoro / ".venv" / "Scripts" / "python.exe"

    def reindicizza():
        subprocess.run([str(python), str(QUI.parents[1] / "scansione" / "archivia.py"), "reindicizza"], check=True, timeout=900)

    with httpx.Client(base_url=os.environ.get("PORTALE_INDIRIZZO", "http://127.0.0.1:8411"), timeout=180, headers={"Authorization": f"Bearer {chiave}"}) as h:
        log.info("%s", Sincronia(archivio, lavoro, h, QUI.parent / "dati" / "sincronizza.json", reindicizza).giro())


if __name__ == "__main__":
    main()
