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


class Collegamento:
    """`fonte` è il nome per il portale; `leggi(voluto, stato, tutto, adesso)` dà le misure e che cosa ricordare per la prossima volta."""

    def __init__(self, fonte, nome, leggi):
        self.fonte, self.nome, self.leggi = fonte, nome, leggi
        self.app, self.permesso = f"Portale - {nome} app", f"Portale - {nome}"

    def stato(self, nuovo=None):
        f = DATI / f"{self.fonte}.json"
        if nuovo is not None:
            f.parent.mkdir(exist_ok=True)
            (t := f.with_suffix(".tmp")).write_text(json.dumps(nuovo, ensure_ascii=False), "utf-8")
            t.replace(f)
            return nuovo
        return json.loads(f.read_text("utf-8")) if f.is_file() else {}

    def solo(self):
        return autorizza.uno_alla_volta(DATI / f".{self.fonte}")

    def giro(self, chiama, subito=False, adesso=None):
        """La frase da dire, oppure None se non è il momento."""
        voluto, s, adesso = chiama("/api/pc/salute")["fonti"].get(self.fonte, {}), self.stato(), int(adesso or time.time())
        if not voluto.get("acceso"):
            return None
        # Con il permesso scaduto si prova una volta al giorno: può essere stato un guasto loro.
        if not (subito or voluto["chiesto"]) and adesso - s.get("provato", 0) < (GIORNO if s.get("fermo") else voluto["ogni"] * 3600 - 120):
            return None
        s |= {"provato": adesso, "fermo": False}
        self.stato(s)
        # Una volta alla settimana si rilegge tutto: così spariscono anche le misure cancellate o assegnate a un altro.
        tutto = not voluto["letto"] or s.get("gruppi") != voluto["gruppi"] or adesso - s.get("tutto", 0) >= SETTIMANA
        try:
            misure, ricorda = self.leggi(voluto["gruppi"], s, tutto, adesso)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise Guasto(f"{self.nome} ha risposto in un modo che non riconosco") from None
        except Fermo as e:
            self.stato(s | {"fermo": True})
            raise Fermo(f"{e}: sul PC apri «Collega {self.nome}»") from None
        chiama(f"/api/pc/salute/{self.fonte}/misure", {"misure": misure, "tutto": tutto})
        self.stato(s | ricorda | {"gruppi": voluto["gruppi"]} | ({"tutto": adesso} if tutto else {}))
        return "Lettura riuscita" if misure else "Lettura riuscita, nessuna misura nuova"

    def prova(self, subito=False):
        chiama = comune.portale()
        di = lambda **k: chiama(f"/api/pc/salute/{self.fonte}/giro", k)
        with self.solo() as libero:
            if not libero:
                return
            try:
                if detto := self.giro(chiama, subito):
                    print(detto)
                    di(esito=detto)
            except (Fermo, Guasto) as e:
                print(e)
                di(errore=str(e), rinnova=isinstance(e, Fermo))
            except Exception as e:  # mai il testo dell'errore: potrebbe contenere indirizzi o dati
                print(f"La lettura di {self.nome} si è interrotta ({type(e).__name__}).")
                di(errore=f"La lettura si è interrotta ({type(e).__name__})")

    def collega(self, spiega, passi, accesso, parametri, ritorno, scambia, avverti):
        """Chiede i codici dell'app dell'utente, apre la pagina del produttore e fa la prima lettura."""
        print(spiega + "\nI codici restano in Gestione credenziali di Windows, solo per il tuo utente.\n")
        try:
            persone = comune.portale()("/api/pc/salute")["persone"]
        except (OSError, ValueError, KeyError):
            sys.exit("Il portale non risponde. Accendilo e riapri questa finestra.")
        if not persone:
            sys.exit("Prima aggiungi una persona nel portale, in Impostazioni.")
        app = segreti_windows.leggi(self.app)
        if not app or input("I codici della tua app ci sono già. Premi Invio per usarli, oppure scrivi N per cambiarli: ").strip().lower() == "n":
            print(passi + "\nIn questa finestra si incolla con il tasto destro.\n")
            app = input("Client ID, poi Invio: ").strip(), getpass.getpass("Secret (non si vede), poi Invio: ").strip()
            if not all(app):
                sys.exit("Niente di collegato. Riapri quando vuoi.")
        persona = autorizza.scegli_persona(persone)
        print(f"\nSi apre la pagina di {self.nome}. {avverti.format(persona=persona)}")
        try:
            with self.solo() as libero:
                if not libero:
                    sys.exit("Una lettura è in corso: riprova tra un minuto.")
                scambia(app, autorizza.codice(accesso, parametri | {"client_id": app[0]}, ritorno))
                segreti_windows.conserva(self.app, *app)
                self.stato({})
        except Fermo:
            sys.exit(f"\n{self.nome} non ha accettato i codici. Controlla Client ID, Secret e l'indirizzo {ritorno}, poi riapri questa finestra.")
        except (autorizza.Negata, Guasto) as e:
            sys.exit(f"\n{e}. Riapri questa finestra per riprovare.")
        comune.portale()(f"/api/pc/salute/{self.fonte}/collegato", {"persona": persona})
        print("\nCollegato. Prima lettura in corso, può durare qualche minuto...")
        self.prova(True)
        print("Puoi chiudere questa finestra. Le misure sono in Salute, «Peso, sonno e attività», e si aggiornano da sole.")

    def scollega(self):
        with self.solo() as libero:
            if not libero:
                sys.exit("Una lettura è in corso: riprova tra un minuto.")
            segreti_windows.togli(self.permesso)
            segreti_windows.togli(self.app)
            (DATI / f"{self.fonte}.json").unlink(missing_ok=True)
        print(f"Tolto da questo PC. Puoi togliere il permesso anche nel tuo account {self.nome}.")

    def main(self, collega):
        {"collega": collega, "scollega": self.scollega}.get(" ".join(sys.argv[1:2]), lambda: self.prova(sys.argv[1:2] == ["ora"]))()
