"""Da dove si è partiti: chi apre una voce da un elenco ci torna con un gesto, anche dopo più passaggi.

L'indirizzo di ritorno viaggia nel parametro «ritorno», così vale per ogni scheda del browser e regge un ricaricamento."""
import re
from html import escape
from urllib.parse import parse_qsl, urlencode, urlsplit

NOMI = {"/": "Panoramica", "/controllare": "Da controllare", "/documenti": "Documenti", "/scadenze": "Scadenze", "/costi": "Spese", "/fissi": "Spese fisse", "/pilastro": "Terzo pilastro",
        "/movimenti": "Movimenti", "/casa": "Spese della casa", "/casa/energia": "Energia della casa", "/casa/spese": "Spese divise", "/persone": "Persone", "/animali": "Animali", "/salute": "Salute", "/imposte": "Imposte", "/registro": "Registro"}
CONTROLLO = "/controllare"
DETTAGLIO = re.compile(r"/casa/voce/\d+")  # non è un elenco, ma da qui si aprono i documenti
# Che cosa chiude una voce, secondo l'elenco da cui si è partiti. «Da controllare» guarda invece se la voce aspetta ancora.
CHIUDE = {"/": {"pagato"}, "/scadenze": {"pagato"}, "/costi": {"costo", "quota"}, "/imposte": {"fiscale"}}
VOCE = re.compile(r'href="(/(?:documento/[\w-]+|fissi/\d+|movimento/\d+|casa/voce/\d+))((?:\?[^"#]*)?)((?:#[^"]*)?)"')
ELENCO = re.compile(rf'href="((?:{"|".join(p for p in NOMI if p not in ("/", CONTROLLO))}))((?:\?[^"#]*)?)((?:#[^"]*)?)"')
GETTONE = re.compile(r'<input type="hidden" name="csrf" value="[^"]*">')


def valido(dove, qui=""):
    """L'indirizzo ripulito se è un elenco del portale, altrimenti una stringa vuota."""
    try:
        u = urlsplit(str(dove or "")[:600])
    except ValueError:
        return ""
    if u.scheme or u.netloc or not (u.path in NOMI or DETTAGLIO.fullmatch(u.path)) or u.path == qui:
        return ""
    # Un elenco aperto da un altro elenco ricorda anche quello: dal documento al mese, dal mese alla Panoramica.
    campi = [(k, valido(v, u.path) if k == "ritorno" else v) for k, v in parse_qsl(u.query)]
    q = urlencode([(k, v) for k, v in campi if v])
    return u.path + (f"?{q}" if q else "")


def nome(dove):
    u = urlsplit(dove)
    if u.path == "/salute":
        from .vista_salute import SEZIONI
        return SEZIONI.get(dict(parse_qsl(u.query)).get("sezione"), "Salute")
    return NOMI.get(u.path, "Dettaglio della spesa")


def aggiungi(dove, ritorno):
    u = urlsplit(dove)
    if not ritorno or u.path == urlsplit(ritorno).path or any(k == "ritorno" for k, _ in parse_qsl(u.query)):
        return dove
    prima, cancelletto, punto = dove.partition("#")
    return prima + ("&" if "?" in prima else "?") + urlencode({"ritorno": ritorno}) + cancelletto + punto


def collega(testo, qui, ritorno):
    """Mette il ritorno nei collegamenti e nei moduli della parte centrale di una pagina."""
    mio = valido(qui)
    parte = ritorno if ritorno == CONTROLLO else mio or ritorno
    if not parte:
        return testo
    capo, segno, corpo = testo.partition('<main id="corpo">')
    def metti(r):
        gia = lambda m: "ritorno=" in m[2] or urlsplit(r).path == m[1]
        return lambda m: m[0] if gia(m) else f'href="{m[1]}{m[2]}{"&amp;" if m[2] else "?"}{escape(urlencode({"ritorno": r}))}{m[3]}"'
    corpo = VOCE.sub(metti(parte), corpo)
    if r := ritorno or (parte == CONTROLLO and parte):
        corpo = ELENCO.sub(metti(r), corpo)
    if ritorno:
        corpo = GETTONE.sub(lambda m: f'{m[0]}<input type="hidden" name="ritorno" value="{escape(ritorno)}">', corpo)
    return capo + segno + corpo
