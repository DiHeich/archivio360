"""L'accesso di chi abita nell'altro appartamento, visto da qui.

Il suo sito è un programma separato (ospite.py) che non raggiunge il portale. Il portale scrive in una cartella che il sito può solo leggere
i dati condivisi e chi può entrare; il sito scrive in un'altra, che il portale può solo leggere, che cosa è successo."""
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from stat import S_ISREG

from . import casa, config, db
from .archivio import Rifiutato

DURATA_INVITO = 3 * 24 * 3600


def acceso():
    return bool(config.CASA_VETRINA and config.CASA_OSPITE)


def _scrivi(nome, dati):
    """Il sito non deve mai trovare un file a metà."""
    f, testo = Path(config.CASA_VETRINA) / nome, json.dumps(dati, ensure_ascii=False)
    try:
        if f.read_text("utf-8") == testo:
            return
    except OSError:
        pass
    t = f.with_name(f".{nome}.{secrets.token_hex(4)}")
    t.write_text(testo, "utf-8")
    os.replace(t, f)


def leggi(c):
    return json.loads(db.leggi_impostazione(c, "casa_accesso", "{}"))


def pubblica(c):
    """Porta al sito i dati di adesso. Se nessuno ha accesso, i dati si tolgono."""
    if not acceso():
        return
    a = leggi(c)
    _scrivi("accesso.json", a)
    if a.get("attivo"):
        _scrivi("casa.json", casa.condivisi(c))
    else:
        (Path(config.CASA_VETRINA) / "casa.json").unlink(missing_ok=True)


def _salva(c, a, azione):
    db.scrivi_impostazione(c, "casa_accesso", json.dumps(a))
    db.annota(c, db.TU, azione)
    pubblica(c)


def invita(c, utente):
    """Un invito nuovo: chi aveva già accesso lo perde subito. Il segreto sta solo nel link, qui resta la sua impronta."""
    if not acceso():
        raise Rifiutato("Il sito per l'altro appartamento non è acceso")
    utente = str(utente).strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9._-]{2,29}", utente):
        raise Rifiutato("Il nome utente ha da 3 a 30 lettere minuscole, numeri, punti o trattini, e comincia con una lettera")
    if not casa.condivisi(c):
        raise Rifiutato("Prima serve almeno un foglio delle spese della casa")
    segreto = secrets.token_urlsafe(32)
    _salva(c, {"giro": secrets.token_hex(8), "utente": utente, "impronta": hashlib.sha256(segreto.encode()).hexdigest(), "fine": int(time.time()) + DURATA_INVITO, "attivo": True, "sblocco": 0}, "invito alle spese della casa")
    return f"{config.CASA_PUBBLICO}/invito/{segreto}"


def revoca(c):
    if (a := leggi(c)).get("attivo"):
        _salva(c, a | {"attivo": False, "impronta": ""}, "tolto l'accesso alle spese della casa")


def sblocca(c):
    if (a := leggi(c)).get("attivo"):
        _salva(c, a | {"sblocco": time.time()}, "sbloccato l'accesso alle spese della casa")


def stato(c):
    """Che cosa mostrare all'utente. Quello che scrive il sito si prende con le molle: solo i campi attesi, corti."""
    a, visto = leggi(c), {}
    if acceso():
        try:
            f = Path(config.CASA_OSPITE) / "stato.json"
            m = f.lstat()  # un collegamento o una coda al posto del file non si seguono
            if S_ISREG(m.st_mode) and m.st_size < 200_000 and isinstance(x := json.loads(f.read_text("utf-8")), dict):
                visto = x
        except (OSError, ValueError, RecursionError):
            pass
    suo = bool(a.get("attivo")) and visto.get("giro") == a.get("giro")
    eventi = visto.get("eventi") if isinstance(visto.get("eventi"), list) else []
    fino = visto.get("bloccato_fino") if suo and isinstance(visto.get("bloccato_fino"), (int, float)) else 0
    return {"acceso": acceso(), "attivo": bool(a.get("attivo")), "utente": a.get("utente", ""), "attivato": suo and visto.get("attivato") is True, "scaduto": a.get("fine", 0) < time.time(),
            "bloccato": fino > time.time() and fino > a.get("sblocco", 0) and visto.get("sblocco") == a.get("sblocco"), "indirizzo": config.CASA_PUBBLICO,
            "eventi": [{k: str(e.get(k, ""))[:120] for k in ("ora", "che", "da")} for e in eventi[:50] if isinstance(e, dict) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", str(e.get("ora", "")))]}
