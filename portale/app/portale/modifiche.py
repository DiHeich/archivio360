"""Modifiche chieste dagli agenti. L'MCP le deposita, il portale le ricontrolla e le applica."""
import json
from datetime import date

from . import db, permessi
from .archivio import Archivio, Rifiutato
from .paperless import ErrorePaperless

CAMPI = {"titolo", "mittente", "scadenza", "parole_chiave", "nota"}


def valida(campi: dict) -> dict:
    if not campi or set(campi) - CAMPI:
        raise Rifiutato(f"Si possono modificare solo: {', '.join(sorted(CAMPI))}")
    for k, v in campi.items():
        if k == "parole_chiave":
            if not isinstance(v, list) or len(v) > 20 or any(not isinstance(x, str) or not 0 < len(x) <= 60 for x in v):
                raise Rifiutato("parole_chiave è una lista di al massimo 20 parole")
        elif k == "scadenza" and v is None:
            continue
        elif not isinstance(v, str) or not v.strip() or len(v) > (4000 if k == "nota" else 128):
            raise Rifiutato(f"{k} non è valido")
    if campi.get("scadenza"):
        try:
            if date.fromisoformat(campi["scadenza"]).isoformat() != campi["scadenza"]:
                raise ValueError
        except ValueError:
            raise Rifiutato("scadenza deve essere AAAA-MM-GG") from None
    return campi


def applica(c, pl):
    for r in c.execute("SELECT * FROM modifica WHERE stato='aperta' ORDER BY id").fetchall():
        p = c.execute("""SELECT p.*, a.nome FROM permesso p JOIN agente a ON a.id=p.agente WHERE p.id=? AND p.spento IS NULL
                         AND p.fine>? AND p.modifica=1 AND a.revocato IS NULL""", (r["permesso"], db.iso())).fetchone()
        a = Archivio(c, pl)
        d = a.prendi(r["documento"])
        chi = p["nome"] if p else "agente"
        try:
            if not p or not permessi.puo_vedere(permessi.Permesso(p["id"], p["nome"], frozenset(json.loads(p["aree"])), bool(p["medici"]), True), d):
                raise Rifiutato("Permesso non più valido")
            campi = valida(json.loads(r["campi"]))
            nota = campi.pop("nota", None)
            if nota:
                pl.nota(d["paperless_id"], f"[{chi}] {nota}")
            if campi:
                if "parole_chiave" in campi:
                    campi["parole"] = json.dumps(sorted(set(campi.pop("parole_chiave"))), ensure_ascii=False)
                a.cambia(d["id"], **campi)
            stato, testo = "fatta", None
        except (Rifiutato, ErrorePaperless) as e:
            stato, testo = "errore", str(e)
        c.execute("UPDATE modifica SET stato=?, messaggio=? WHERE id=?", (stato, testo, r["id"]))
        # Il valore di prima resta nel registro, così una modifica sbagliata si può rimettere a posto.
        prima = lambda k: "" if k == "nota" or not d else f" (prima: {(d['parole' if k == 'parole_chiave' else k] or 'vuoto')[:200]})"
        db.annota(c, chi, "modificati " + ", ".join(k + prima(k) for k in sorted(json.loads(r["campi"]))), r["documento"], "ok" if stato == "fatta" else testo)
