"""Quello che l'utente può accendere, spegnere o regolare. Ogni voce ha un effetto vero: chi la usa la legge da qui.

Le scelte che riducono la protezione, le copie o la qualità delle letture chiedono una conferma. Ogni cambio finisce nel registro.
"""
import re
from dataclasses import dataclass, field
from datetime import timedelta

from . import db
from .archivio import Rifiutato

SI, NO = "si", "no"


@dataclass(frozen=True)
class Voce:
    chiave: str
    nome: str
    spiega: str
    scelte: dict | None  # valore -> scritta, dalla più prudente. None: testo libero
    base: str
    avvisi: dict = field(default_factory=dict)  # valore -> che cosa comporta, da confermare
    percento: bool = False  # testo libero, ma deve essere una percentuale intera

    @property
    def interruttore(self):
        return self.scelte is not None and set(self.scelte) == {SI, NO}


ACCESO = {SI: "Acceso", NO: "Spento"}
QWEN = "La versione nuova di Qwen4 è ancora in misura e può sbagliare più di Claude: controlla con attenzione i primi documenti. Una lettura già iniziata finisce con chi l'ha cominciata."
AREE = {
    "Aspetto": [
        Voce("nome_archivio", "Nome dell'archivio", "Compare in alto a sinistra e nel titolo di ogni pagina.", None, "Archivio personale"),
        Voce("tema", "Colori", "Automatico segue Windows o il telefono.", {"automatico": "Automatico", "chiaro": "Chiaro", "scuro": "Scuro"}, "automatico")],
    "Scadenze e avvisi": [
        Voce("anticipo", "Quanto prima vedere le scadenze", "Vale per la Panoramica, per Persone e per le disdette da ricordare. La pagina Scadenze mostra sempre dodici mesi.",
             {"30": "30 giorni", "60": "60 giorni", "90": "90 giorni", "180": "6 mesi"}, "90"),
        Voce("anticipo_ipoteca", "Quanto prima vedere la fine di un'ipoteca", "Per rinnovarla servono mesi di trattative.", {"180": "6 mesi", "365": "Un anno", "540": "Un anno e mezzo"}, "365"),
        Voce("notifiche", "Notifiche di Windows", "Avvisano quando c'è qualcosa di nuovo da controllare. Dicono solo quante cose sono, mai che cosa contengono.", ACCESO, SI)],
    "Spese": [
        Voce("movimenti_spese", "Contare i movimenti di carte e conti", "Un acquisto senza fattura né scontrino conta dal movimento. Se c'è il documento, conta quello. Spento, contano solo i documenti.", ACCESO, SI)],
    "Casa": [
        Voce("casa_quota", "Proprietà dell'altro appartamento, in per cento", "L'energia solare venduta si divide così. Il resto è tuo.", None, "50", percento=True),
        Voce("casa_solare", "Chi compra la tua energia solare", "Il nome come compare nei movimenti del conto. Da lì il portale legge quanto ti paga.", None, ""),
        Voce("casa_menu", "«Spese della casa» nel menu", "Per chi divide le spese con un altro appartamento. Spenta, la sezione sparisce dal menu: dati, conti e collegamenti restano come sono.", ACCESO, SI)],
    "Lettura dei documenti": [
        Voce("lettore", "Chi legge le scansioni", "Claude usa il tuo abbonamento e riceve il testo dei documenti. Qwen4 lavora solo su questo PC.", {"claude": "Claude", "qwen": "Qwen4"}, "qwen", {"qwen": QWEN,
             "claude": "Il testo e le immagini dei documenti nuovi arrivano ad Anthropic, che gestisce Claude."}),
        Voce("leggi_fissi", "Trovare le spese fisse", "Dai documenti nuovi crea assicurazioni e altre spese ricorrenti, e legge gli estratti conto in PDF.", ACCESO, SI),
        Voce("leggi_esami", "Leggere i valori degli esami", "Dai referti di laboratorio nuovi propone i valori per i grafici. Li confermi tu.", ACCESO, SI),
        Voce("assistente", "Domande a Qwen4", "La pagina «Chiedi a Qwen4». Spenta, il modello non risponde e la scheda grafica resta libera.", ACCESO, SI)],
    "Accesso e agenti": [
        Voce("ingresso_ore", "Quanto dura il tuo accesso", "Poi serve di nuovo la chiave. Dopo 8 ore senza usare il portale serve comunque.", {"1": "Un'ora", "4": "4 ore", "8": "8 ore", "24": "Un giorno"}, "24",
             {"4": "Chi usa questo PC dopo di te resta dentro più a lungo, fino a 4 ore.", "8": "Chi usa questo PC dopo di te resta dentro più a lungo, fino a 8 ore.", "24": "Chi usa questo PC dopo di te resta dentro più a lungo, fino a un giorno."}),
        Voce("agenti", "Accesso degli agenti esterni", "Spento, nessun agente legge l'archivio, anche se gli avevi dato un permesso.", ACCESO, SI,
             {SI: "Potrai di nuovo dare agli agenti esterni il permesso di leggere i documenti, uno per uno."}),
        Voce("agenti_modifica", "Modifiche degli agenti", "Spento, gli agenti possono solo leggere.", ACCESO, SI, {SI: "Gli agenti a cui dai questo permesso potranno correggere titoli, mittenti e scadenze."}),
        Voce("agenti_durata", "Durata massima di un permesso", "Vale per i prossimi permessi. Con dati medici e imposte il massimo resta 8 ore.", {"1 ora": "Un'ora", "8 ore": "8 ore", "30 giorni": "30 giorni"}, "30 giorni",
             {"8 ore": "Un agente potrà restare acceso fino a 8 ore.", "30 giorni": "Un agente potrà restare acceso per un mese intero."})],
    "Copie e aggiornamento": [
        Voce("copie_ore", "Portare le copie di sicurezza su OneDrive", "Le copie sono cifrate. Il portale ne prepara comunque una al giorno su questo PC.", {"1": "Ogni ora", "6": "Ogni 6 ore", "24": "Una volta al giorno", NO: "Mai"}, "1",
             {"6": "Se il PC si rompe puoi perdere il lavoro delle ultime ore.", "24": "Se il PC si rompe puoi perdere il lavoro dell'ultimo giorno.", NO: "Se il PC si rompe perdi il portale: su OneDrive restano solo le copie vecchie."}),
        Voce("giro_minuti", "Ogni quanto cercare documenti nuovi", "Il programma sul PC porta nel portale i documenti archiviati e le modifiche.", {"5": "Ogni 5 minuti", "15": "Ogni 15 minuti", "60": "Ogni ora"}, "5")],
}
VOCI = {v.chiave: v for vv in AREE.values() for v in vv}


def leggi(c, chiave):
    v, k = VOCI[chiave], db.leggi_impostazione(c, chiave)
    return k if k is not None and (v.scelte is None or k in v.scelte) else v.base


def acceso(c, chiave):
    return leggi(c, chiave) == SI


def scelto(c, chiave):
    """Il valore da mostrare: chi legge le scansioni cambia davvero solo quando il PC lo ha scritto."""
    return (chiave == "lettore" and db.leggi_impostazione(c, "lettore_scelto")) or leggi(c, chiave)


def da_confermare(c, chiave, valore):
    """Che cosa comporta questa scelta, oppure None se si può salvare subito."""
    v, prima = VOCI[chiave], scelto(c, chiave)
    # Tornare a una scelta più prudente non chiede niente: le scelte sono in ordine di prudenza.
    if valore == prima or chiave != "lettore" and not v.interruttore and v.scelte and list(v.scelte).index(valore) < list(v.scelte).index(prima):
        return None
    return v.avvisi.get(valore)


def controlla(chiave, valore):
    v = VOCI.get(chiave)
    if not v:
        raise Rifiutato("Questa impostazione non esiste")
    if v.scelte is None:
        valore = " ".join((valore or "").split())
        if not 0 < len(valore) <= 40:
            raise Rifiutato("Scrivi un nome, al massimo 40 caratteri")
        if v.percento:
            if not re.fullmatch(r"[1-9]\d?", valore, re.A):
                raise Rifiutato("Scrivi un numero intero da 1 a 99")
    elif valore not in v.scelte:
        raise Rifiutato("Scegli un valore dall'elenco")
    return valore


def cambia(c, chiave, valore):
    valore, prima = controlla(chiave, valore), scelto(c, chiave)
    if valore == prima:
        return False
    v, detto = VOCI[chiave], lambda x: (VOCI[chiave].scelte or {}).get(x, x)
    with db.transazione(c):
        # Il file dello scanner sta sul PC: qui resta la richiesta, il programma del PC la applica.
        db.scrivi_impostazione(c, "lettore_scelto" if chiave == "lettore" else chiave, valore)
        if chiave == "ingresso_ore":  # vale anche per chi è già dentro, ma non allunga mai
            c.execute("UPDATE sessione SET fine=min(fine,?)", (db.iso(db.adesso() + timedelta(hours=int(valore))),))
        if (chiave, valore) == ("agenti", NO):
            c.execute("UPDATE permesso SET spento=? WHERE spento IS NULL", (db.iso(),))
        if (chiave, valore) == ("assistente", NO):
            c.execute("UPDATE messaggio SET stato='fermato', passo='' WHERE stato IN ('attesa','in_corso')")
        db.annota(c, db.TU, f"impostazione «{v.nome}»: da «{detto(prima)}» a «{detto(valore)}»")
    return True


def per_il_pc(c):
    return {"lettore": db.leggi_impostazione(c, "lettore_scelto"), "copie_ore": None if (n := leggi(c, "copie_ore")) == NO else int(n), "giro_minuti": int(leggi(c, "giro_minuti"))}
