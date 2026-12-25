"""Quello che i collegamenti a bilance, sensori e orologi hanno in comune: quando leggere, che cosa mandare al portale e come dire un errore."""
import getpass
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import autorizza
import comune
import segreti_windows

DATI = Path(__file__).resolve().parents[1] / "dati"
GIORNO, SETTIMANA = 86400, 7 * 86400
SOMMA = {"sonno", "sonno_profondo", "sonno_rem", "russare", "risvegli"}


class Fermo(Exception):
    """Serve di nuovo l'autorizzazione dell'utente."""


class Guasto(Exception):
    """Si riprova da soli."""


def per_notte(sessioni):
    """[(giorno, inizio, fine, {tipo: valore})] in una riga per notte. Due apparecchi insieme misurano lo stesso sonno: vale il più lungo, e si aggiungono solo i sonnellini in altri momenti."""
    notti, esito = {}, []
    for s in sessioni:
        if s[3].get("sonno", 0) > 0:  # una notte senza dati non è una notte a zero
            notti.setdefault(s[0], []).append(s)
    for g, ss in notti.items():
        tenuti = []
        for s in sorted(ss, key=lambda s: s[3]["sonno"], reverse=True):
            if all(s[2] <= t[1] or s[1] >= t[2] for t in tenuti):
                tenuti.append(s)
        valori = dict(tenuti[0][3])
        for s in tenuti[1:]:
            for k in SOMMA & s[3].keys():
                valori[k] = valori.get(k, 0) + s[3][k]
        esito += [[k, mezzogiorno(g), g, round(v, 4), False] for k, v in valori.items()]
    return esito


def mezzogiorno(giorno):
    """Il momento di una misura che vale per tutto il giorno: sempre lo stesso, così una correzione prende il posto di quella di prima."""
    return int(datetime.fromisoformat(giorno + "T12:00:00+00:00").timestamp())


class Manca(Fermo):
    """Il permesso c'è ma non basta per tutto: `misure` e `ricorda` sono quello che si è potuto leggere."""

    def __init__(self, testo, misure, ricorda):
        super().__init__(testo)
        self.misure, self.ricorda = misure, ricorda


class Collegamento:
    """Una fonte, con un collegamento per ogni persona: permessi separati, e la stessa app oppure una per ciascuno.
    `leggi(permesso, voluti, stato, tutto, adesso)` dà le misure e che cosa ricordare per la prossima volta."""

    def __init__(self, fonte, nome, leggi):
        self.fonte, self.nome, self.leggi = fonte, nome, leggi
        self.app = f"Portale - {nome} app"

    def permesso(self, chiave):
        """Dove Windows conserva il permesso di una persona. Il primo collegamento non ha numero."""
        n = chiave.partition("-")[2]
        return f"Portale - {self.nome}" + (f" ({n})" if n else "")

    def codici(self, permesso):
        """L'app con cui è stato dato un permesso: quella della persona, se ne ha una sua, altrimenti quella comune."""
        return segreti_windows.leggi(f"{permesso} app") or segreti_windows.leggi(self.app)

    def _conserva(self, chiave, app, chi, permesso, altri):
        """Un permesso vale solo con la sua app: chi usava quella comune la tiene, anche se qui cambia."""
        sua, comune_ = f"{self.permesso(chiave)} app", segreti_windows.leggi(self.app)
        if comune_ != app:
            for k in altri if sua == self.app and comune_ else ():
                if k != chiave and segreti_windows.leggi(self.permesso(k)) and not segreti_windows.leggi(f"{self.permesso(k)} app"):
                    segreti_windows.conserva(f"{self.permesso(k)} app", *comune_)
            segreti_windows.conserva(sua, *app)
        elif sua != self.app:
            segreti_windows.togli(sua)
        segreti_windows.conserva(self.permesso(chiave), chi, permesso)

    def stato(self, chiave, nuovo=None):
        f = DATI / f"{chiave}.json"
        if nuovo is not None:
            f.parent.mkdir(exist_ok=True)
            (t := f.with_suffix(".tmp")).write_text(json.dumps(nuovo, ensure_ascii=False), "utf-8")
            t.replace(f)
            return nuovo
        return json.loads(f.read_text("utf-8")) if f.is_file() else {}

    def solo(self):
        return autorizza.uno_alla_volta(DATI / f".{self.fonte}")

    def collegati(self, chiama):
        """{chiave: che cosa vuole il portale} per le persone di questa fonte."""
        return {k: x for k, x in chiama("/api/pc/salute")["fonti"].items() if k.partition("-")[0] == self.fonte}

    def giro(self, chiama, chiave, voluto, subito=False, adesso=None):
        """La frase da dire, oppure None se non è il momento."""
        s, adesso = self.stato(chiave), int(adesso or time.time())
        if not voluto.get("acceso"):
            return None
        # Con il permesso scaduto si prova una volta al giorno: può essere stato un guasto loro.
        if not (subito or voluto["chiesto"]) and adesso - s.get("provato", 0) < (GIORNO if s.get("fermo") else voluto["ogni"] * 3600 - 120):
            return None
        s |= {"provato": adesso, "fermo": False}
        self.stato(chiave, s)
        # Una volta alla settimana si rilegge tutto: così spariscono anche le misure cancellate o assegnate a un altro.
        tutto = not voluto["letto"] or s.get("gruppi") != voluto["gruppi"] or adesso - s.get("tutto", 0) >= SETTIMANA
        manca = None
        try:
            misure, ricorda = self.leggi(self.permesso(chiave), voluto["gruppi"], s, tutto, adesso)
        except Manca as e:
            misure, ricorda, manca = e.misure, e.ricorda, e
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise Guasto(f"{self.nome} ha risposto in un modo che non riconosco") from None
        except Fermo as e:
            self.stato(chiave, s | {"fermo": True})
            raise Fermo(f"{e}: sul PC apri «Collega {self.nome}»") from None
        chiama(f"/api/pc/salute/{chiave}/misure", {"misure": misure, "tutto": tutto})
        self.stato(chiave, s | ricorda | {"gruppi": voluto["gruppi"]} | ({"tutto": adesso} if tutto else {}))
        if manca:
            raise Fermo(f"{manca}: sul PC apri «Collega {self.nome}»")
        return "Lettura riuscita" if misure else "Lettura riuscita, nessuna misura nuova"

    def prova(self, subito=False, solo=None):
        chiama = comune.portale()
        with self.solo() as libero:
            if not libero:
                return
            for chiave, voluto in self.collegati(chiama).items():
                if "persona" in voluto and not voluto["persona"]:
                    self.dimentica(chiave)  # nel portale è stato scollegato, o non c'è mai stato
                elif solo in (None, chiave):
                    self._una(chiama, chiave, voluto, subito)
            self._tolti(chiama)

    def _tolti(self, chiama):
        """Chi è stato scollegato nel portale non deve lasciare un permesso su questo PC."""
        restano = self.collegati(chiama)
        for f in DATI.glob(f"{self.fonte}*.json"):
            if f.stem.partition("-")[0] == self.fonte and f.stem not in restano:
                self.dimentica(f.stem)

    def dimentica(self, chiave):
        segreti_windows.togli(self.permesso(chiave))
        if (sua := f"{self.permesso(chiave)} app") != self.app:
            segreti_windows.togli(sua)
        (DATI / f"{chiave}.json").unlink(missing_ok=True)

    def _una(self, chiama, chiave, voluto, subito):
        di = lambda **k: chiama(f"/api/pc/salute/{chiave}/giro", k | {"scade": self.stato(chiave).get("scade")})
        try:
            if detto := self.giro(chiama, chiave, voluto, subito):
                print(detto)
                di(esito=detto)
        except (Fermo, Guasto) as e:
            print(e)
            di(errore=str(e), rinnova=isinstance(e, Fermo))
        except Exception as e:  # mai il testo dell'errore: potrebbe contenere indirizzi o dati
            print(f"La lettura di {self.nome} si è interrotta ({type(e).__name__}).")
            di(errore=f"La lettura si è interrotta ({type(e).__name__})")

    def collega(self, spiega, passi, accesso, parametri, ritorno, scambia, avverti, altra=""):
        """Chiede i codici dell'app dell'utente, apre la pagina del produttore e fa la prima lettura. Un'altra persona si aggiunge con gli stessi codici o con i suoi: `altra` spiega quali servono.
        `scambia(app, codice)` dà (chi è per il produttore, permesso, fra quanti secondi il permesso scade oppure None)."""
        print(spiega + "\nI codici restano in Gestione credenziali di Windows, solo per il tuo utente.\n")
        try:
            chiama = comune.portale()
            persone, sue = chiama("/api/pc/salute")["persone"], self.collegati(chiama)
            gia = {x.get("persona"): k for k, x in sue.items()}
        except (OSError, ValueError, KeyError):
            sys.exit("Il portale non risponde. Accendilo e riapri questa finestra.")
        if not persone:
            sys.exit("Prima aggiungi una persona nel portale, in Impostazioni.")
        di = lambda p: self.codici(self.permesso(gia[p])) if p in gia else segreti_windows.leggi(self.app)
        persona = next((p for p, k in gia.items() if p in persone and sue[k].get("rinnova") and di(p)), None)
        if persona and input(f"L'autorizzazione di {persona} va rinnovata. Premi Invio per farlo adesso, oppure scrivi N per altro: ").strip():
            persona = None
        rinnovo = bool(persona)  # i codici ci sono e la persona si sa: resta solo il browser
        persona = persona or autorizza.scegli_persona(persone, {p: "già collegata, si autorizza di nuovo" for p in persone if p in gia})
        app = di(persona)
        if app and not rinnovo and altra and persona not in gia:
            print("\n" + altra.format(persona=persona))
        if not app or not rinnovo and input((f"I codici per {persona} ci sono già. Premi Invio per usarli" if persona in gia else "Ci sono già dei codici. Premi Invio per usare gli stessi") + ", oppure scrivi N per metterne altri: ").strip().lower() == "n":
            print(passi + "\nIn questa finestra si incolla con il tasto destro.\n")
            app = input("Client ID, poi Invio: ").strip(), getpass.getpass("Secret (non si vede), poi Invio: ").strip()
            if not all(app):
                sys.exit("Niente di collegato. Riapri quando vuoi.")
        print(f"\nSi apre la pagina di {self.nome}. {avverti.format(persona=persona)}")
        try:
            with self.solo() as libero:
                if not libero:
                    sys.exit("Una lettura è in corso: riprova tra un minuto.")
                chi, permesso, dura = scambia(app, autorizza.codice(accesso, parametri | {"client_id": app[0]}, ritorno))
                di_chi = {k: segreti_windows.leggi(self.permesso(k)) for k in gia.values()}
                for p, k in gia.items():
                    if p and p != persona and di_chi[k] and di_chi[k][0] == chi:
                        self._conserva(k, app, chi, permesso, gia.values())  # il permesso appena dato è il suo, e il più nuovo
                        sys.exit(f"\nHai autorizzato il profilo di {p}, che è già collegato: non ho aggiunto {persona} e per {p} non cambia niente.\nRiapri questa finestra e scegli l'altro profilo, oppure entra con l'altro account.")
                prima = di_chi.get(gia.get(persona))
                if prima and prima[0] not in (chi, self.fonte) and input(f"\nPrima per {persona} era collegato un altro profilo. Se cambi, le misure di prima si sostituiscono. Scrivi SI per cambiare: ").strip().lower() not in ("si", "sì"):
                    sys.exit("Non ho cambiato niente.")
                chiave = chiama(f"/api/pc/salute/{self.fonte}/collegato", {"persona": persona}).get("chiave", self.fonte)
                self._conserva(chiave, app, chi, permesso, gia.values())
                self.stato(chiave, {"scade": int(time.time()) + dura} if dura else {})
        except Fermo:
            sys.exit(f"\n{self.nome} non ha accettato i codici. Controlla Client ID, Secret e l'indirizzo {ritorno}, poi riapri questa finestra.")
        except (autorizza.Negata, Guasto) as e:
            sys.exit(f"\n{e}. Riapri questa finestra per riprovare.")
        print("\nCollegato. Prima lettura in corso, può durare qualche minuto...")
        self.prova(True, chiave)
        print("Puoi chiudere questa finestra. Le misure sono in Salute, nella pagina di quella persona, e si aggiornano da sole.\nPer aggiungere un'altra persona riapri lo stesso programma.")

    def scollega(self):
        with self.solo() as libero:
            if not libero:
                sys.exit("Una lettura è in corso: riprova tra un minuto.")
            for f in [*DATI.glob(f"{self.fonte}*.json"), DATI / f"{self.fonte}.json"]:
                self.dimentica(f.stem)
            segreti_windows.togli(self.app)
        print(f"Tolto da questo PC. Puoi togliere il permesso anche nel tuo account {self.nome}.")

    def main(self, collega):
        {"collega": collega, "scollega": self.scollega}.get(" ".join(sys.argv[1:2]), lambda: self.prova(sys.argv[1:2] == ["ora"]))()
