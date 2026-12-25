"""Domande a Qwen4. Il modello gira fuori dal portale, sul PC: il suo programma viene a prendere le domande e riporta le risposte."""
import json
import re
from datetime import datetime, timedelta, timezone

from markupsafe import Markup, escape

from . import db, impostazioni
from .archivio import Rifiutato

APERTI = "('attesa','in_corso')"


def chiedi(c, testo, conversazione=None):
    testo = testo.strip()[:4000]
    if not testo:
        raise Rifiutato("Scrivi una domanda")
    if not impostazioni.acceso(c, "assistente"):
        raise Rifiutato("Le domande a Qwen4 sono spente nelle Impostazioni")
    with db.transazione(c):
        if conversazione is None:
            conversazione = c.execute("INSERT INTO conversazione(titolo,creata) VALUES(?,?)", (testo.splitlines()[0][:80], db.iso())).lastrowid
        elif not c.execute("SELECT 1 FROM conversazione WHERE id=?", (conversazione,)).fetchone():
            raise Rifiutato("Questa conversazione non esiste più")
        if c.execute(f"SELECT 1 FROM messaggio WHERE conversazione=? AND stato IN {APERTI}", (conversazione,)).fetchone():
            raise Rifiutato("Aspetta la risposta alla domanda precedente, oppure fermala")
        c.execute("INSERT INTO messaggio(conversazione,domanda,creato) VALUES(?,?,?)", (conversazione, testo, db.iso()))
    return conversazione


def ferma(c, conversazione):
    c.execute(f"UPDATE messaggio SET stato='fermato', passo='' WHERE conversazione=? AND stato IN {APERTI}", (conversazione,))


def prossima(c):
    """La domanda più vecchia in attesa, con gli scambi precedenti. Una rimasta a metà per 3 minuti riparte."""
    c.execute("UPDATE messaggio SET stato='attesa', risposta='', letti='[]' WHERE stato='in_corso' AND visto<?",
              ((datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat(timespec="seconds"),))
    m = c.execute("SELECT * FROM messaggio WHERE stato='attesa' ORDER BY id LIMIT 1").fetchone()
    if not m or not c.execute("UPDATE messaggio SET stato='in_corso', visto=? WHERE id=? AND stato='attesa'", (db.iso(), m["id"])).rowcount:
        return None
    prima = c.execute("SELECT domanda, risposta FROM messaggio WHERE conversazione=? AND id<? AND stato='fatto' ORDER BY id DESC LIMIT 4",
                      (m["conversazione"], m["id"])).fetchall()
    return {"id": m["id"], "domanda": m["domanda"], "prima": [dict(x) for x in reversed(prima)]}


def in_corso(c, id_):
    return c.execute("SELECT * FROM messaggio WHERE id=? AND stato='in_corso'", (id_,)).fetchone()


def aggiorna(c, id_, risposta=None, passo="", stato="in_corso"):
    """Restituisce False se il proprietario ha fermato la domanda: il programma smette subito."""
    if stato not in ("in_corso", "fatto", "errore"):
        raise Rifiutato("stato non valido")
    return bool(c.execute("UPDATE messaggio SET risposta=coalesce(?,risposta), passo=?, stato=?, visto=? WHERE id=? AND stato='in_corso'",
                          (risposta, passo[:200], stato, db.iso(), id_)).rowcount)


def segna_letto(c, m, id_):
    letti = json.loads(m["letti"])
    if id_ not in letti:
        c.execute("UPDATE messaggio SET letti=? WHERE id=?", (json.dumps([*letti, id_]), m["id"]))


def mostra(c, testo):
    """Testo del modello in HTML. Tutto è neutralizzato; diventano link solo gli ID di documenti che esistono davvero."""
    noti = {}

    def link(m):
        id_ = m.group(0)
        if id_ not in noti:
            noti[id_] = c.execute("SELECT titolo FROM documento WHERE id=?", (id_,)).fetchone()
        d = noti[id_]
        return f'<a href="/documento/{id_}">{escape(d["titolo"])}</a>' if d else id_

    def riga(t):
        t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", str(escape(t)))
        return re.sub(r"DOC-\d{6}", link, t)

    fuori, elenco = [], None
    for t in testo.strip().splitlines():
        v = re.match(r"\s*(?:([-*•])|(\d+)[.)])\s+(.*)", t)
        tipo = v and ("ul" if v.group(1) else "ol")
        if tipo != elenco:
            fuori += ([f"</{elenco}>"] if elenco else []) + ([f"<{tipo}>"] if tipo else [])
            elenco = tipo
        if v:
            fuori.append(f"<li>{riga(v.group(3))}</li>")
        elif t.strip():
            fuori.append(f"<p>{riga(t.strip().lstrip('#').strip())}</p>")
    return Markup("".join(fuori) + (f"</{elenco}>" if elenco else ""))
