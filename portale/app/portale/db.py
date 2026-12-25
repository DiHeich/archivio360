"""Dati propri del portale. I documenti restano in Paperless: qui c'è una copia ricostruibile delle schede."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS documento(
  id TEXT PRIMARY KEY, paperless_id INTEGER UNIQUE,
  stato TEXT NOT NULL CHECK(stato IN ('archiviato','attesa','mancante','cestino','errore')),
  titolo TEXT NOT NULL, data TEXT, anno_riferimento INTEGER, scadenza TEXT, mittente TEXT, tipo TEXT,
  area TEXT, categoria TEXT, lingua TEXT, importo_cent INTEGER, valuta TEXT, iban TEXT, riferimento TEXT, riassunto TEXT,
  parole TEXT NOT NULL DEFAULT '[]', sensibile INTEGER NOT NULL DEFAULT 1, da_verificare INTEGER NOT NULL DEFAULT 1,
  motivi TEXT NOT NULL DEFAULT '[]', sha256 TEXT, sha_origine TEXT, impronta TEXT, caricato TEXT,
  costo TEXT CHECK(costo IN ('si','no')), messaggio TEXT, aggiunto TEXT NOT NULL, modificato TEXT NOT NULL,
  da_inviare INTEGER NOT NULL DEFAULT 1,  -- sale a ogni modifica locale, torna a 0 quando Paperless ha ricevuto tutto
  data_finta TEXT,  -- la data che Paperless mette da sé a un documento senza data
  persone TEXT NOT NULL DEFAULT '[]', animali TEXT NOT NULL DEFAULT '[]',
  pagato TEXT, pagato_si INTEGER NOT NULL DEFAULT 0, pagato_mano INTEGER NOT NULL DEFAULT 0,  -- pagato: la data, se si conosce; pagato_si: pagata anche senza data. Con la data e pagato_si=0 il pagamento è programmato
  fiscale INTEGER, anno_fiscale INTEGER, altri_anni_fiscali TEXT NOT NULL DEFAULT '[]', voce_fiscale TEXT, fiscale_mano INTEGER NOT NULL DEFAULT 0,
  motivo_fiscale TEXT, regole_fiscali TEXT, fiscale_da_confermare INTEGER NOT NULL DEFAULT 0,
  doppione_di TEXT, doppione_scelto INTEGER NOT NULL DEFAULT 0);  -- fiscale NULL: non ancora valutato
CREATE INDEX IF NOT EXISTS doc_data ON documento(data);
CREATE INDEX IF NOT EXISTS doc_uguali ON documento(mittente COLLATE NOCASE, importo_cent);
CREATE TABLE IF NOT EXISTS sessione(id TEXT PRIMARY KEY, fine TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS promemoria(id INTEGER PRIMARY KEY, data TEXT NOT NULL, testo TEXT NOT NULL, fatto TEXT);
CREATE TABLE IF NOT EXISTS richiesta(
  id INTEGER PRIMARY KEY, documento TEXT NOT NULL, azione TEXT NOT NULL CHECK(azione IN ('sposta','cestina','ripristina')),
  area TEXT, categoria TEXT, stato TEXT NOT NULL DEFAULT 'aperta' CHECK(stato IN ('aperta','fatta','errore')),
  messaggio TEXT, creata TEXT NOT NULL, chiusa TEXT);
CREATE TABLE IF NOT EXISTS agente(
  id INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE, impronta TEXT NOT NULL UNIQUE, creato TEXT NOT NULL, revocato TEXT);
CREATE TABLE IF NOT EXISTS permesso(
  id INTEGER PRIMARY KEY, agente INTEGER NOT NULL REFERENCES agente(id), aree TEXT NOT NULL, medici INTEGER NOT NULL,
  modifica INTEGER NOT NULL, inizio TEXT NOT NULL, fine TEXT NOT NULL, spento TEXT,
  imposte INTEGER);
CREATE TABLE IF NOT EXISTS conversazione(id INTEGER PRIMARY KEY, titolo TEXT NOT NULL, creata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messaggio(
  id INTEGER PRIMARY KEY, conversazione INTEGER NOT NULL REFERENCES conversazione(id) ON DELETE CASCADE, domanda TEXT NOT NULL,
  risposta TEXT NOT NULL DEFAULT '', passo TEXT NOT NULL DEFAULT '', letti TEXT NOT NULL DEFAULT '[]', creato TEXT NOT NULL, visto TEXT,
  stato TEXT NOT NULL DEFAULT 'attesa' CHECK(stato IN ('attesa','in_corso','fatto','errore','fermato')));
CREATE TABLE IF NOT EXISTS registro(
  id INTEGER PRIMARY KEY, ora TEXT NOT NULL, chi TEXT NOT NULL, azione TEXT NOT NULL, documento TEXT, esito TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS modifica(
  id INTEGER PRIMARY KEY, permesso INTEGER NOT NULL REFERENCES permesso(id), documento TEXT NOT NULL, campi TEXT NOT NULL,
  stato TEXT NOT NULL DEFAULT 'aperta', messaggio TEXT, creata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS valore(
  id INTEGER PRIMARY KEY, documento TEXT NOT NULL REFERENCES documento(id), data TEXT NOT NULL, nome TEXT NOT NULL,
  valore REAL NOT NULL, unita TEXT NOT NULL, minimo REAL, massimo REAL, pagina INTEGER,
  stato TEXT NOT NULL DEFAULT 'proposto' CHECK(stato IN ('proposto','confermato','scartato')),
  UNIQUE(documento, data, nome, unita));
CREATE TABLE IF NOT EXISTS fisso(
  id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, nome TEXT NOT NULL, fornitore TEXT NOT NULL DEFAULT '', persona TEXT NOT NULL DEFAULT '',
  importo_cent INTEGER, valuta TEXT NOT NULL DEFAULT 'CHF', ogni INTEGER NOT NULL DEFAULT 12, rinnovo TEXT, preavviso INTEGER, polizza TEXT, copertura TEXT,
  franchigia_cent INTEGER, inizio TEXT,  -- se è nel futuro la spesa si vede ma non conta ancora
  fine TEXT,  -- disdetta già fatta: l'ultimo giorno in cui vale
  stato TEXT NOT NULL DEFAULT 'attivo' CHECK(stato IN ('attivo','finito','eliminato')),
  origine TEXT NOT NULL CHECK(origine IN ('documento','movimenti','mano')), controllato INTEGER NOT NULL DEFAULT 0,
  toccati TEXT NOT NULL DEFAULT '[]',  -- campi corretti dal proprietario: Qwen4 non li cambia più
  esercente TEXT, capito INTEGER NOT NULL DEFAULT 0, creato TEXT NOT NULL, modificato TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fisso_documento(
  fisso INTEGER NOT NULL REFERENCES fisso(id) ON DELETE CASCADE, documento TEXT NOT NULL, data TEXT, importo_cent INTEGER, ogni INTEGER, PRIMARY KEY(fisso, documento));
CREATE TABLE IF NOT EXISTS conto(id INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE, persona TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS movimento(
  id INTEGER PRIMARY KEY, conto INTEGER NOT NULL REFERENCES conto(id) ON DELETE CASCADE, data TEXT NOT NULL, descrizione TEXT NOT NULL,
  esercente TEXT NOT NULL, importo_cent INTEGER NOT NULL,  -- positivo se è un'uscita
  valuta TEXT NOT NULL, impronta TEXT NOT NULL UNIQUE, documento TEXT, fisso INTEGER REFERENCES fisso(id) ON DELETE SET NULL);
CREATE INDEX IF NOT EXISTS mov_data ON movimento(data);
CREATE TABLE IF NOT EXISTS doppione(  -- documenti che il PC non ha archiviato perché c'erano già
  id INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE, documento TEXT NOT NULL, titolo TEXT NOT NULL, data TEXT, mittente TEXT, motivo TEXT,
  pdf BLOB, trovato TEXT NOT NULL, stato TEXT NOT NULL DEFAULT 'nuovo' CHECK(stato IN ('nuovo','visto','riprendi','ripreso')));
CREATE TABLE IF NOT EXISTS casa_energia(periodo TEXT PRIMARY KEY, anno INTEGER NOT NULL, dati TEXT NOT NULL, file TEXT, caricato TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS casa_voce(
  id INTEGER PRIMARY KEY, anno INTEGER, gruppo TEXT NOT NULL DEFAULT '', rif TEXT, data TEXT, nome TEXT NOT NULL, genere TEXT NOT NULL, importo INTEGER NOT NULL,
  pago_io INTEGER NOT NULL, pago_altro INTEGER NOT NULL, mia INTEGER NOT NULL, sua INTEGER NOT NULL, nota TEXT NOT NULL DEFAULT '');  -- importi in centesimi
CREATE TABLE IF NOT EXISTS casa_lettura(  -- fonte: «foglio <periodo>», «file», «casa» (Home Assistant), «shelly» oppure «wallbox»
  contatore TEXT NOT NULL, mese TEXT NOT NULL, kwh REAL NOT NULL, fonte TEXT NOT NULL, aggiornato TEXT NOT NULL, PRIMARY KEY(contatore, mese, fonte));
CREATE TABLE IF NOT EXISTS casa_foglio(id INTEGER PRIMARY KEY CHECK(id=1), nome TEXT NOT NULL, dati BLOB NOT NULL, caricato TEXT NOT NULL);  -- l'ultimo foglio delle spese, com'è: serve per esportarlo aggiornato
CREATE TABLE IF NOT EXISTS casa_modifica(  -- le correzioni a mano nel resoconto, in ordine: un passo si annulla tutto insieme
  id INTEGER PRIMARY KEY, passo INTEGER NOT NULL, chiave TEXT NOT NULL, prima TEXT NOT NULL, dopo TEXT NOT NULL, quando TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS corpo_misura(  -- bilance, sensori e orologi: stime, mai insieme agli esami. «dubbia»: l'apparecchio non sa di chi è
  fonte TEXT NOT NULL, tipo TEXT NOT NULL, quando INTEGER NOT NULL, giorno TEXT NOT NULL, valore REAL NOT NULL, dubbia INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(fonte, tipo, quando));
CREATE TABLE IF NOT EXISTS impostazione(chiave TEXT PRIMARY KEY, valore TEXT NOT NULL);
"""


NUOVE = {"documento": {"data_finta": "TEXT", "persone": "TEXT NOT NULL DEFAULT '[]'", "pagato": "TEXT", "fiscale": "INTEGER", "anno_fiscale": "INTEGER", "altri_anni_fiscali": "TEXT NOT NULL DEFAULT '[]'",
                       "voce_fiscale": "TEXT", "voci_fiscali": "TEXT NOT NULL DEFAULT '[]'", "fiscale_mano": "INTEGER NOT NULL DEFAULT 0", "motivo_fiscale": "TEXT", "regole_fiscali": "TEXT",
                       "fiscale_da_confermare": "INTEGER NOT NULL DEFAULT 0", "doppione_di": "TEXT", "doppione_scelto": "INTEGER NOT NULL DEFAULT 0", "persone_mano": "INTEGER NOT NULL DEFAULT 0",
                       "animali": "TEXT NOT NULL DEFAULT '[]'", "pagato_si": "INTEGER NOT NULL DEFAULT 0", "pagato_mano": "INTEGER NOT NULL DEFAULT 0",
                       "quota_cent": "INTEGER", "altro_cent": "INTEGER", "paga_altro": "INTEGER NOT NULL DEFAULT 0", "quota_mano": "INTEGER NOT NULL DEFAULT 0", "divisa": "INTEGER NOT NULL DEFAULT 0", "paga_nome": "TEXT NOT NULL DEFAULT ''",
                       "fattura": "TEXT", "fattura_forse": "TEXT", "fattura_mano": "INTEGER NOT NULL DEFAULT 0", "spese_cent": "INTEGER NOT NULL DEFAULT 0", "pagato_cent": "INTEGER", "a_se": "TEXT", "acquisti_cent": "INTEGER",
                       "genere_fiscale": "TEXT",  # «entrata» o «prova» di un pagamento: nelle imposte non si sommano alle spese
                       "rimborsi": "TEXT NOT NULL DEFAULT '[]'",  # quanto ha rimborsato questo conteggio, e di quali fatture
                       "saldato": "INTEGER NOT NULL DEFAULT 0",  # un movimento del conto o della carta la paga per intero
                       "immagini_mediche": "TEXT NOT NULL DEFAULT '[]'", "clinica": "TEXT NOT NULL DEFAULT '{}'",  # dati di salute: si vedono solo nella pagina Salute
                       "scheda": "TEXT"},  # i dati descrittivi dell'ultima scheda ricevuta: se il portale ne ha altri, li ha corretti l'utente,
         "movimento": {"esito": "TEXT", "documenti": "TEXT NOT NULL DEFAULT '[]'", "scelta": "TEXT", "mittente": "TEXT NOT NULL DEFAULT ''", "area": "TEXT NOT NULL DEFAULT ''", "categoria": "TEXT NOT NULL DEFAULT ''",
                       "conta_cent": "INTEGER"},  # di una rata del mutuo conta solo la parte di interessi
         "fisso": {"fine": "TEXT", "inizio": "TEXT", "sussidio_cent": "INTEGER"},
         "valore": {"verificato": "TEXT NOT NULL DEFAULT ''",  # «Claude» se l'ha riletto lui sul foglio e non l'utente
                    "unita_dedotta": "TEXT NOT NULL DEFAULT ''"},  # il foglio non la scrive: l'ha capita chi ha riletto
         "casa_lettura": {"mancano": "INTEGER"},  # quarti d'ora senza misura nel mese, dove il file li dice
         "permesso": {"imposte": "INTEGER"}}


TU = "Tu"  # come compare nel registro chi usa il portale


def adesso() -> datetime:
    return datetime.now(timezone.utc)


def iso(d: datetime | None = None) -> str:
    return (d or adesso()).astimezone(timezone.utc).isoformat(timespec="seconds")


def apri(percorso=None) -> sqlite3.Connection:
    c = sqlite3.connect(str(percorso or config.DATI / "portale.db"), timeout=30, isolation_level=None, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def prepara(percorso=None) -> sqlite3.Connection:
    c = apri(percorso)
    c.executescript(SCHEMA)
    for tabella, nuove in NUOVE.items():
        ci_sono = {r["name"] for r in c.execute(f"PRAGMA table_info({tabella})")}
        for nome, tipo in nuove.items():
            if nome not in ci_sono:
                c.execute(f"ALTER TABLE {tabella} ADD COLUMN {nome} {tipo}")
                if nome == "pagato_mano":  # finora le date di pagamento le scriveva solo il proprietario
                    c.execute("UPDATE documento SET pagato_si=1, pagato_mano=1 WHERE pagato IS NOT NULL")
                if nome == "verificato":  # il PC rimanda le schede con le riletture
                    c.execute("UPDATE documento SET impronta=NULL WHERE clinica<>'{}'")
                if nome == "clinica":  # il PC rimanda queste schede, che finora arrivavano senza i dati medici
                    c.execute("UPDATE documento SET impronta=NULL WHERE area IN ('Salute','Altre persone')")
    return c


@contextmanager
def transazione(c):
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


@contextmanager
def insieme(c):
    """Come una transazione, ma vale anche dentro una già aperta."""
    if c.in_transaction:
        yield c
    else:
        with transazione(c):
            yield c


def annota(c, chi, azione, documento=None, esito="ok"):
    c.execute("INSERT INTO registro(ora,chi,azione,documento,esito) VALUES(?,?,?,?,?)", (iso(), chi, azione, documento, esito))


def leggi_impostazione(c, chiave, altrimenti=None):
    r = c.execute("SELECT valore FROM impostazione WHERE chiave=?", (chiave,)).fetchone()
    return r[0] if r else altrimenti


def scrivi_impostazione(c, chiave, valore):
    c.execute("INSERT INTO impostazione VALUES(?,?) ON CONFLICT(chiave) DO UPDATE SET valore=excluded.valore", (chiave, valore))
