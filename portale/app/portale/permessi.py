"""Agenti e permessi a tempo. La chiave dice chi è l'agente, il permesso dice cosa può fare e fino a quando."""
import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import timedelta

from . import db, impostazioni
from .archivio import AREE, Rifiutato, anni_fiscali, medico

DURATE = {"1 ora": timedelta(hours=1), "8 ore": timedelta(hours=8), "30 giorni": timedelta(days=30)}
MASSIMO_MEDICI = timedelta(hours=8)


@dataclass(frozen=True)
class Permesso:
    id: int
    agente: str
    aree: frozenset
    medici: bool
    modifica: bool
    imposte: int | None = None  # anno fiscale: vede i documenti segnati per quella dichiarazione, di qualunque area
    ereditati: frozenset = frozenset()  # stime di anni prima che valgono ancora per quella dichiarazione


def _impronta(chiave):
    return hashlib.sha256(chiave.encode()).hexdigest()


def crea_agente(c, nome: str) -> str:
    """Restituisce la chiave, che non si potrà più rileggere."""
    nome = nome.strip()[:60]
    if not nome:
        raise Rifiutato("Dai un nome all'agente")
    if c.execute("SELECT 1 FROM agente WHERE nome=?", (nome,)).fetchone():
        raise Rifiutato("Esiste già un agente con questo nome")
    chiave = "pd_" + secrets.token_urlsafe(32)
    c.execute("INSERT INTO agente(nome,impronta,creato) VALUES(?,?,?)", (nome, _impronta(chiave), db.iso()))
    db.annota(c, db.TU, f"creato agente {nome}")
    return chiave


def revoca_agente(c, id_):
    spegni(c, id_)
    c.execute("UPDATE agente SET revocato=? WHERE id=?", (db.iso(), id_))
    db.annota(c, db.TU, f"revocato agente {id_}")


def attiva(c, agente: int, aree: list[str], durata: str, medici=False, modifica=False, adesso=None, imposte=None):
    aree = [a for a in aree if a != "Salute"]
    if durata not in DURATE or any(a not in AREE for a in aree) or not (aree or medici or imposte):
        raise Rifiutato("Scegli almeno un'area, o l'anno delle imposte, e una durata")
    if imposte and DURATE[durata] > MASSIMO_MEDICI:
        raise Rifiutato("Per le imposte la durata massima è 8 ore, perché ci sono anche spese mediche")
    if medici and DURATE[durata] > MASSIMO_MEDICI:
        raise Rifiutato("Con i dati medici la durata massima è 8 ore")
    if not c.execute("SELECT 1 FROM agente WHERE id=? AND revocato IS NULL", (agente,)).fetchone():
        raise Rifiutato("Agente inesistente o revocato")
    if not impostazioni.acceso(c, "agenti"):
        raise Rifiutato("L'accesso degli agenti esterni è spento nelle Impostazioni")
    if modifica and not impostazioni.acceso(c, "agenti_modifica"):
        raise Rifiutato("Le modifiche degli agenti sono spente nelle Impostazioni")
    if durata not in durate(c):
        raise Rifiutato("Questa durata supera il massimo scelto nelle Impostazioni")
    ora = adesso or db.adesso()
    with db.transazione(c):
        c.execute("UPDATE permesso SET spento=? WHERE agente=? AND spento IS NULL", (db.iso(ora), agente))
        c.execute("INSERT INTO permesso(agente,aree,medici,modifica,inizio,fine,imposte) VALUES(?,?,?,?,?,?,?)",
                  (agente, json.dumps(aree, ensure_ascii=False), int(medici), int(modifica), db.iso(ora), db.iso(ora + DURATE[durata]), imposte))
        db.annota(c, db.TU, f"acceso agente {agente} per {durata}{', dati medici' if medici else ''}{', modifica' if modifica else ''}{f', imposte {imposte}' if imposte else ''}")


def spegni(c, agente: int):
    c.execute("UPDATE permesso SET spento=? WHERE agente=? AND spento IS NULL", (db.iso(), agente))
    db.annota(c, db.TU, f"spento agente {agente}")


def durate(c):
    """Quelle che si possono dare, dalla più breve al massimo scelto nelle impostazioni."""
    return {k: v for k, v in DURATE.items() if v <= DURATE[impostazioni.leggi(c, "agenti_durata")]}


def accesso(c, chiave: str, adesso=None) -> Permesso | None:
    if not impostazioni.acceso(c, "agenti"):
        return None
    from . import imposte  # qui dentro: serve solo a chi prepara la dichiarazione
    r = c.execute("""SELECT p.*, a.nome FROM permesso p JOIN agente a ON a.id=p.agente
                     WHERE a.impronta=? AND a.revocato IS NULL AND p.spento IS NULL AND p.fine>? ORDER BY p.id DESC LIMIT 1""",
                  (_impronta(chiave or ""), db.iso(adesso))).fetchone()
    return Permesso(r["id"], r["nome"], frozenset(json.loads(r["aree"])), bool(r["medici"]), bool(r["modifica"]) and impostazioni.acceso(c, "agenti_modifica"), r["imposte"],
                    frozenset(imposte.ereditati(c, r["imposte"])) if r["imposte"] else frozenset()) if r else None


def puo_vedere(p: Permesso, d) -> bool:
    if d is None or d["stato"] != "archiviato" or d["da_verificare"]:
        return False
    if p.imposte and d["fiscale"] and (p.imposte in anni_fiscali(d) or d["id"] in p.ereditati):
        return True
    return p.medici if medico(d) else d["area"] in p.aree
