"""L'autorizzazione di un servizio esterno, senza password: il sito del produttore rimanda il browser a questo PC con un codice che vale pochi secondi.

L'indirizzo di ritorno risponde solo da questo computer e solo finché la finestra è aperta. Il portale resta chiuso verso internet.
"""
import hmac
import msvcrt
import secrets
import time
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

PAGINA = '<!doctype html><html lang="it"><meta charset="utf-8"><title>{0}</title><body style="font:18px system-ui;max-width:34rem;margin:15vh auto;padding:0 1rem"><h1>{0}</h1><p>{1}</p>'


class Negata(Exception):
    pass


def codice(accesso, parametri, ritorno, attesa=300, apri=webbrowser.open):
    """Apre la pagina di accesso del produttore e aspetta il codice. `ritorno` è l'indirizzo di questo PC registrato nell'app dell'utente."""
    atteso, giusto, esito = secrets.token_urlsafe(32), urlsplit(ritorno), {}

    class Risposta(BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            buona = u.path == giusto.path and hmac.compare_digest(q.get("state", "").encode(), atteso.encode()) and ("code" in q or "error" in q)
            if buona:
                esito.update(q)
            testo = PAGINA.format(*(("Autorizzazione non data", "Puoi chiudere questa pagina.") if "error" in q else ("Fatto", "Puoi chiudere questa pagina e tornare alla finestra del programma.")) if buona else ("Pagina non trovata", "Torna alla finestra del programma.")).encode()
            self.send_response(200 if buona else 404)
            for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(testo))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(testo)

        def log_message(self, *_):  # l'indirizzo contiene il codice: non si scrive da nessuna parte
            pass

    try:
        server = HTTPServer(("127.0.0.1", giusto.port), Risposta)
    except OSError:
        raise Negata(f"Un altro programma usa la porta {giusto.port}: chiudilo e riprova") from None
    with server:
        server.timeout, fine = 1, time.monotonic() + attesa
        indirizzo = accesso + "?" + urlencode(parametri | {"response_type": "code", "redirect_uri": ritorno, "state": atteso})
        print(f"\nSe il browser entra da solo con l'account di un'altra persona, copia questo indirizzo in una finestra in incognito:\n{indirizzo}\n")
        apri(indirizzo)
        while not esito and time.monotonic() < fine:
            server.handle_request()
    if "code" not in esito:
        raise Negata("Non hai dato l'autorizzazione" if esito else "Il tempo è scaduto")
    return esito["code"]


@contextmanager
def uno_alla_volta(file: Path):
    """Due programmi insieme userebbero lo stesso permesso, che vale una volta sola. Dà False se un altro è già al lavoro."""
    file.parent.mkdir(exist_ok=True)
    with open(file, "w") as f:
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def scegli_persona(nomi, note={}):
    """Di chi sono le misure, tra le persone scritte nelle impostazioni del portale."""
    if len(nomi) == 1:
        return nomi[0]
    print("\nDi chi sono le misure?\n" + "\n".join(f"{i}. {n}" + (f" ({note[n]})" if n in note else "") for i, n in enumerate(nomi, 1)))
    while not (x := input("Numero, poi Invio: ").strip()).isdigit() or not 1 <= int(x) <= len(nomi):
        pass
    return nomi[int(x) - 1]
