"""Quello che i collegamenti della casa hanno in comune: le scelte fatte nel portale e il modo di togliere una credenziale."""
import sys

import comune
import segreti_windows


def scelte(chiama, fonte):
    """{acceso, ogni, cosa, scollega}: come l'utente ha regolato questo collegamento."""
    return chiama("/api/pc/casa/collegamenti", {})["fonti"][fonte]


def tocca(x, subito, provato, adesso, almeno=0):
    """Vero se è il momento di leggere. In pausa non lo è mai, nemmeno con «Aggiorna ora». I due minuti evitano di slittare di un giro ogni volta."""
    return x["acceso"] and (subito or adesso - provato >= max(x["ogni"], almeno) * 3600 - 120)


def collegato(fonte, chiedi=False):
    """Dice al portale che c'è una credenziale nuova: il collegamento torna acceso. Con `chiedi` la lettura parte tra un minuto."""
    comune.portale()("/api/pc/casa/collegato", {"fonte": fonte, "chiedi": chiedi})


def togli(fonte, nome, credenziali=(), file=()):
    """Toglie le credenziali e controlla che non ci siano più."""
    for n in credenziali:
        segreti_windows.togli(n)
    for f in file:
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass  # si vede dal controllo qui sotto
    rimasta = any(segreti_windows.leggi(n) for n in credenziali) or any(f.exists() for f in file)
    errore = f"La credenziale di {nome} è ancora su questo PC: Windows non l'ha tolta. Riprova, oppure toglila da Gestione credenziali"
    try:
        comune.portale()("/api/pc/casa/scollegato", {"fonte": fonte} | ({"errore": errore} if rimasta else {}))
    except (OSError, ValueError):
        print("Il portale non risponde: nelle impostazioni il collegamento può sembrare ancora acceso.")
    if rimasta:
        sys.exit(errore)
    print(f"{nome}: credenziale tolta, ho controllato che non ci sia più. I dati già letti restano nel portale.")
