import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))
from portale import db  # noqa: E402
from portale.archivio import DESCRITTIVI, Archivio  # noqa: E402


class FintoPaperless:
    """Conserva le schede in memoria con la stessa interfaccia usata da Archivio."""

    def __init__(self):
        self.orfani, self.elenchi = {}, {}
        self.doc, self.permesso, self.caricati, self.versioni, self.tempo = {}, {}, 0, 0, 0

    def carica(self, nome, contenuto, titolo, data=None):
        self.caricati += 1
        self.tempo += 1
        n = len(self.doc) + 1
        self.doc[n] = {"id": n, "modified": f"{self.tempo:06d}", "s": {**dict.fromkeys(DESCRITTIVI), "titolo": titolo, "data": data or "2026-12-22",
                                                                  "parole": "[]"}, "custom_fields": []}
        return n

    def rimasto(self, nome, contenuto):
        return self.orfani.pop(nome, None)

    def nuova_versione(self, id_, nome, contenuto):
        self.versioni += 1

    def permessi(self, id_, vedono, modificano):
        self.permesso[id_] = vedono

    def corpo(self, d, etichette=()):
        return {"d": dict(d), "etichette": list(etichette)}

    def modifica(self, id_, corpo):
        self.tempo += 1
        d = corpo["d"]
        s = {k: d[k] for k in DESCRITTIVI} | {"data": d["data"] or self.doc[id_]["s"]["data"]}  # come quello vero: una data c'è sempre
        self.doc[id_] |= {"modified": f"{self.tempo:06d}", "s": s, "created": s["data"], "etichette": corpo["etichette"],
                          "custom_fields": [{"field": k, "value": d[v]} for k, v in (("Area", "area"), ("Categoria", "categoria"), ("ID archivio", "id"))]}
        return self.doc[id_]

    def nomi(self, genere):
        return dict(self.elenchi.get(genere, {}))

    def correggi(self, id_, **k):
        self.tempo += 1
        self.doc[id_]["s"] |= k
        self.doc[id_]["modified"] = f"{self.tempo:06d}"

    def documento(self, id_):
        return self.doc[id_]

    def modificati(self, da=None):
        return sorted((d for d in self.doc.values() if d["modified"] >= (da or "")), key=lambda d: d["modified"])

    def leggi(self, d):
        return dict(d["s"])

    def nome_di(self, genere, id_):
        return id_


@pytest.fixture
def c(tmp_path):
    x = db.prepara(tmp_path / "p.db")
    for i, n in enumerate(("proprietari", "agenti", "agenti_medici"), 1):
        db.scrivi_impostazione(x, f"gruppo_{n}", str(i))
    yield x
    x.close()


@pytest.fixture
def pl():
    return FintoPaperless()


@pytest.fixture
def arc(c, pl):
    return Archivio(c, pl)


def pdf(testo="a"):
    return b"%PDF-1.7 " + testo.encode()


def scheda(n=1, testo="a", **k):
    b = pdf(testo)
    return {"schema": 1, "id": f"DOC-{n:06d}", "percorso": "02 Casa/Energia e acqua/2025/x.pdf", "sha256": hashlib.sha256(b).hexdigest(),
            "titolo": "Conguaglio energia", "riassunto": "Bolletta", "data": "2025-02-14", "anno_riferimento": None, "scadenza": "2025-03-16",
            "mittente": "Azienda Elettrica Prova", "persone": [], "tipo": "Fattura", "area": "Casa", "categoria": "Energia e acqua", "lingua": "it",
            "importo": 487.35, "valuta": "CHF", "iban": None, "riferimento": None, "parole_chiave": ["luce"], "sensibile": False, "pagine": 1,
            "da_verificare": False, "motivi_verifica": [], "origine": {"file": "s.pdf", "sha256": f"orig{n}", "pagine": [1], "separazione": "unico"},
            **k}


@pytest.fixture
def metti(arc):
    def f(n=1, **k):
        arc.importa(scheda(n, testo=str(n), **k), pdf(str(n)))
        return arc.prendi(f"DOC-{n:06d}")
    return f


__all__ = ["json", "pdf", "scheda"]
