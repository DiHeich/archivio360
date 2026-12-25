"""Porta le scelte del portale nei file che usa il programma delle scansioni: famiglia, animali e chi legge.

Il file ha più di quello che sa il portale (ruolo, modi in cui il nome compare): per chi c'è già non si perde nulla.
Senza un file valido il programma delle scansioni non parte, quindi si scrive accanto, si rilegge, si controlla e solo dopo si sostituisce.
"""
import json
import os
import re
from pathlib import Path

RISERVATI = {"famiglia", "altra persona"}
CAMPI = ("nome", "completo", "ruolo", "riconosci")


def _parole(nome):
    return set(re.findall(r"[^\W\d_]+", nome.casefold()))


def _compare(modi, nome):
    """Stessa regola del programma delle scansioni."""
    return any(re.search(rf"\b{re.escape(v.casefold())}\b", nome.casefold()) for v in modi)


def _modi(nome):
    """Nome e cognome nei due ordini. Il solo nome non basta: può essere anche una parola comune."""
    p = nome.split()
    return list(dict.fromkeys([nome, " ".join([*p[1:], p[0]]), " ".join([p[-1], *p[:-1]])]))


def unisci(vecchi, fam):
    """Membri del file aggiornati secondo il portale. Una persona rinominata si riconosce dalle parole in comune o dal nome breve."""
    liberi, scelti = list(vecchi), {}
    for uguale in (lambda f, m: _parole(f["nome"]) == _parole(m["completo"]),
                   lambda f, m: _parole(f["nome"]) <= _parole(m["completo"]) or _parole(m["completo"]) <= _parole(f["nome"]),
                   lambda f, m: f["breve"].casefold() == m["nome"].casefold()):
        for i, f in enumerate(fam):
            if i not in scelti and len(trovati := [m for m in liberi if uguale(f, m)]) == 1:
                scelti[i] = trovati[0]
                liberi.remove(trovati[0])
    usati, esito = RISERVATI | {m["nome"].casefold() for m in scelti.values()}, []
    for i, f in enumerate(fam):
        if m := scelti.get(i):
            nuovi = [] if _compare(m["riconosci"], f["nome"]) else _modi(f["nome"])
            esito.append(m | {"completo": f["nome"], "riconosci": [*m["riconosci"], *nuovi]})
            continue
        nome = f["breve"] if f["breve"].casefold() not in usati else f["nome"]
        usati.add(nome.casefold())
        esito.append({"nome": nome, "completo": f["nome"], "ruolo": "figlio o figlia" if f["figlio"] else "adulto della famiglia", "riconosci": _modi(f["nome"])})
    return esito


def controlla(dati):
    membri = dati["membri"]
    if not isinstance(membri, list) or not membri:
        raise ValueError("elenco vuoto")
    for m in membri:
        if not all(m.get(k) for k in CAMPI) or not all(isinstance(m[k], str) and m[k].strip() for k in CAMPI[:3]) \
                or not isinstance(m["riconosci"], list) or not all(isinstance(v, str) and v.strip() for v in m["riconosci"]):
            raise ValueError("campi mancanti")
    nomi = [m["nome"].casefold() for m in membri]
    if len(set(nomi)) != len(nomi) or RISERVATI & set(nomi):
        raise ValueError("nome ripetuto o riservato")
    return membri


def _sostituisci(file: Path, originale: bytes, dati, controlla, copia: Path):
    """Scrive accanto, rilegge, controlla, tiene da parte il file di prima e solo dopo sostituisce."""
    accanto = file.with_name(file.name + ".nuovo")
    try:
        with open(accanto, "w", encoding="utf-8", newline="\n") as f:
            json.dump(dati, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        controlla(json.loads(accanto.read_text("utf-8")))
        copia.write_bytes(originale)
        accanto.replace(file)
    finally:
        accanto.unlink(missing_ok=True)


def _con_archiviati(dati, chiave, attivi, archiviati):
    """Chi è archiviato resta nel file, in un elenco che le scansioni non guardano: se torna, ritrova ruolo e modi di essere riconosciuto."""
    return {k: v for k, v in dati.items() if k != "archiviati"} | {chiave: attivi} | ({"archiviati": archiviati} if archiviati else {})


def aggiorna(file: Path, fam, copia: Path):
    """Vero se il file è cambiato. Con un elenco vuoto o un file che non si legge non tocca nulla."""
    if not any(not f.get("archiviato") for f in fam):
        return False
    originale = file.read_bytes()
    dati = json.loads(originale)
    tutti = unisci([*controlla(dati), *dati.get("archiviati", [])], fam)
    divisi = [[m for m, f in zip(tutti, fam) if bool(f.get("archiviato")) is si] for si in (False, True)]
    nuovi = _con_archiviati(dati, "membri", *divisi)
    if nuovi == dati:
        return False
    controlla(nuovi)
    _sostituisci(file, originale, nuovi, controlla, copia)
    return True


def controlla_animali(dati):
    aa = dati["animali"]
    if not isinstance(aa, list) or not all(isinstance(a.get("nome"), str) and a["nome"].strip() and isinstance(a.get("specie"), str) and isinstance(a.get("riconosci"), list)
                                           and all(isinstance(v, str) and v.strip() for v in a["riconosci"]) for a in aa):
        raise ValueError("elenco degli animali non valido")
    return aa


def aggiorna_animali(file: Path, elenco, copia: Path):
    """Come per la famiglia: nome, specie, razza e sesso vengono dal portale, il resto (per esempio il microchip in «riconosci») resta."""
    if not elenco:
        return False
    originale = file.read_bytes()
    dati = json.loads(originale)
    liberi, attivi, archiviati = [*controlla_animali(dati), *dati.get("archiviati", [])], [], []
    for x in elenco:
        nomi = {n.casefold() for n in (x["nome"], *x.get("noti", []))}
        era = next((a for a in liberi if a["nome"].casefold() == x["nome"].casefold()), None) or next((a for a in liberi if a["nome"].casefold() in nomi), None)
        if era:
            liberi.remove(era)
        if x.get("eliminato"):
            continue
        era = era or {"riconosci": []}
        modi = era["riconosci"] if _compare(era["riconosci"], x["nome"]) else [*era["riconosci"], x["nome"]]
        (archiviati if x.get("archiviato") else attivi).append(era | {"nome": x["nome"], "specie": x["specie"], "razza": x["razza"] or None, "sesso": x["sesso"], "riconosci": modi})
    nuovi = _con_archiviati(dati, "animali", attivi + liberi, archiviati)
    if nuovi == dati:
        return False
    controlla_animali(nuovi)
    _sostituisci(file, originale, nuovi, controlla_animali, copia)
    return True


def cambia_lettore(lavoro: Path, chi, in_lavorazione):
    """Scrive chi legge le scansioni, solo quando nessuna è a metà: né in ingresso, né tra i lotti preparati per Claude."""
    file = lavoro / "lettore.txt"
    if chi not in ("claude", "qwen") or (file.exists() and file.read_text("utf-8").strip().lower() == chi):
        return False
    lotti = lavoro / "da_leggere"
    if in_lavorazione(lavoro / "ingresso") or lotti.is_dir() and any(lotti.iterdir()):
        return False
    accanto = file.with_name(file.name + ".nuovo")
    accanto.write_text(chi + "\n", "utf-8", newline="\n")
    accanto.replace(file)
    return True
