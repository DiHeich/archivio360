"""Unico punto che parla con Paperless-ngx (API versione 10)."""
import json
import re
import time

import httpx

from . import config

CAMPI = {"ID archivio": "string", "Area": "string", "Categoria": "string", "Importo": "monetary", "Scadenza": "date",
         "Anno di riferimento": "integer", "IBAN": "string", "Riferimento": "string", "Riassunto": "longtext"}
# Etichette di servizio, da non confondere con le parole chiave.
VERIFICARE, ATTESA, CESTINO = "Da verificare", "In attesa di archiviazione", "Cestino"
SERVIZIO = {VERIFICARE, ATTESA, CESTINO}


class ErrorePaperless(RuntimeError):
    """Paperless non risponde o non è pronto: più tardi può riuscire."""


class RifiutoPaperless(ErrorePaperless):
    """Paperless ha detto no proprio a questo documento: ripetere la stessa richiesta non serve."""


def cent(testo):
    """'CHF-12.50' -> ('CHF', -1250)"""
    x = re.fullmatch(r"([A-Z]{3})?(-?)(\d+)(?:\.(\d{1,2}))?", (testo or "").strip())
    if not x:
        return None, None
    n = int(x[3]) * 100 + int((x[4] or "0").ljust(2, "0"))
    return x[1] or "CHF", -n if x[2] else n


def denaro(valuta, centesimi):
    if centesimi is None:
        return None
    a = abs(centesimi)
    return f"{valuta or 'CHF'}{'-' if centesimi < 0 else ''}{a // 100}.{a % 100:02d}"


class Paperless:
    def __init__(self, gettone, indirizzo=None, trasporto=None):
        self.http = httpx.Client(base_url=(indirizzo or config.PAPERLESS) + "/api/", timeout=60, transport=trasporto,
                                 headers={"Authorization": f"Token {gettone}", "Accept": "application/json; version=10"})
        self._nomi = {}

    def _chiama(self, metodo, via, **k):
        try:
            r = self.http.request(metodo, via, **k)
        except httpx.HTTPError as e:
            raise ErrorePaperless("Paperless non risponde") from e
        if r.status_code >= 400:
            genere = RifiutoPaperless if r.status_code in (400, 404, 409, 413, 415, 422) else ErrorePaperless
            raise genere(f"Paperless ha risposto {r.status_code} a {metodo} {via.split('?')[0]}")
        return r

    def _tutti(self, via, **parametri):
        pagina, esito = 1, []
        while True:
            d = self._chiama("GET", via, params={**parametri, "page": pagina, "page_size": 250}).json()
            esito += d["results"]
            if not d["next"]:
                return esito
            pagina += 1

    # ---------- nomi: mittenti, tipi, etichette, campi ----------
    def _mappa(self, genere, rinfresca=False):
        if rinfresca or genere not in self._nomi:
            self._nomi[genere] = {x["name"].casefold(): x for x in self._tutti(f"{genere}/")}
        return self._nomi[genere]

    def nomi(self, genere):
        """{id: nome} riletto adesso."""
        return {str(x["id"]): x["name"] for x in self._mappa(genere, True).values()}

    def id_di(self, genere, nome, **altro):
        if not nome:
            return None
        nome = nome.strip()[:128]
        m = self._mappa(genere)
        if nome.casefold() not in m:
            m = self._mappa(genere, True)
        if nome.casefold() not in m:
            m[nome.casefold()] = self._chiama("POST", f"{genere}/", json={"name": nome, **({} if genere == "custom_fields" else {"matching_algorithm": 0}), **altro}).json()
        return m[nome.casefold()]["id"]

    def nome_di(self, genere, id_):
        if id_ is None:
            return None
        for giro in (False, True):
            for x in self._mappa(genere, giro).values():
                if x["id"] == id_:
                    return x["name"]
        return None

    def campo(self, nome):
        extra = {"extra_data": {"default_currency": "CHF"}} if CAMPI[nome] == "monetary" else {}
        return self.id_di("custom_fields", nome, data_type=CAMPI[nome], **extra)

    # ---------- documenti ----------
    def corpo(self, s, etichette=()):
        """Scheda del portale -> campi di Paperless."""
        valori = {"ID archivio": s["id"], "Area": s["area"], "Categoria": s["categoria"], "Importo": denaro(s["valuta"], s["importo_cent"]),
                  "Scadenza": s["scadenza"], "Anno di riferimento": s["anno_riferimento"], "IBAN": s["iban"],
                  "Riferimento": s["riferimento"], "Riassunto": s["riassunto"]}
        return {"title": (s["titolo"] or "Senza titolo")[:128], **({"created": s["data"]} if s["data"] else {}),  # una data vuota non è ammessa
                "correspondent": self.id_di("correspondents", s["mittente"]), "document_type": self.id_di("document_types", s["tipo"]),
                "tags": sorted({self.id_di("tags", t) for t in [*json.loads(s["parole"]), *etichette] if t and t.strip()}),
                "custom_fields": [{"field": self.campo(k), "value": v if not isinstance(v, str) or CAMPI[k] != "string" else v[:128]}
                                  for k, v in valori.items() if v is not None]}

    def carica(self, nome, contenuto, titolo, data=None, attesa=120):
        dati = {"title": titolo[:128], **({"created": data} if data else {})}
        compito = self._chiama("POST", "documents/post_document/", data=dati, files={"document": (nome, contenuto)}).json()
        return self._attendi(compito, attesa)

    def rimasto(self, nome, contenuto):
        """Un caricamento interrotto a metà lascia il documento in Paperless ma non nel portale: si riprende quello."""
        r = self._chiama("GET", "documents/", params={"original_filename__iexact": nome}).json()["results"]
        if not r:
            return None
        if self.originale(r[0]["id"]) != contenuto:
            self.nuova_versione(r[0]["id"], nome, contenuto)
        return r[0]["id"]

    def nuova_versione(self, id_, nome, contenuto, attesa=120):
        r = self._chiama("POST", f"documents/{id_}/update_version/", files={"document": (nome, contenuto)}).json()
        self._attendi(r if isinstance(r, str) else r.get("task_id"), attesa)

    def _attendi(self, compito, attesa):
        fine = time.monotonic() + attesa
        while time.monotonic() < fine:
            r = self._chiama("GET", "tasks/", params={"task_id": compito}).json()["results"]
            if r and r[0]["status"] == "success":
                d = r[0].get("result_data") or {}
                if d.get("document_id"):
                    return d["document_id"]
                raise RifiutoPaperless("Paperless non ha creato il documento, forse è un doppione")
            if r and r[0]["status"] in ("failure", "revoked"):
                raise RifiutoPaperless("Paperless non è riuscito a leggere il file")
            time.sleep(0.4)
        raise ErrorePaperless("Paperless sta impiegando troppo tempo")

    def modifica(self, id_, corpo):
        return self._chiama("PATCH", f"documents/{id_}/", json=corpo).json()

    def permessi(self, id_, vedono, modificano):
        self.modifica(id_, {"set_permissions": {"view": {"users": [], "groups": vedono}, "change": {"users": [], "groups": modificano}}})

    def nota(self, id_, testo):
        self._chiama("POST", f"documents/{id_}/notes/", json={"note": testo})

    def documento(self, id_):
        return self._chiama("GET", f"documents/{id_}/").json()

    def cerca(self, testo, massimo=200):
        """ID dei documenti in ordine di rilevanza. Il testo dell'utente è trattato come parole, mai come sintassi."""
        parole = re.findall(r"\w+", testo, re.UNICODE)[:12]
        if not parole:
            return []
        d = self._chiama("GET", "documents/", params={"text": " ".join(parole), "page_size": massimo, "fields": "id"}).json()
        return [x["id"] for x in d["results"]]

    def modificati(self, da=None):
        return self._tutti("documents/", ordering="modified", truncate_content="true", **({"modified__gte": da} if da else {}))

    def testo(self, id_):
        return self.documento(id_).get("content") or ""

    def file(self, id_, genere="preview"):
        r = self._chiama("GET", f"documents/{id_}/{genere}/")
        return r.content, r.headers.get("content-type", "application/octet-stream")

    def originale(self, id_):
        return self._chiama("GET", f"documents/{id_}/download/", params={"original": "true"}).content

    def leggi(self, d):
        """Campi descrittivi di Paperless -> colonne del portale."""
        v = {self.nome_di("custom_fields", x["field"]): x["value"] for x in d["custom_fields"]}
        valuta, importo = cent(v.get("Importo"))
        return {"titolo": d["title"], "data": (d["created"] or "")[:10] or None, "mittente": self.nome_di("correspondents", d["correspondent"]),
                "tipo": self.nome_di("document_types", d["document_type"]), "importo_cent": importo, "valuta": valuta, "scadenza": v.get("Scadenza"),
                "anno_riferimento": v.get("Anno di riferimento"), "iban": v.get("IBAN"), "riferimento": v.get("Riferimento"),
                "riassunto": v.get("Riassunto"),
                "parole": json.dumps(sorted(t for t in (self.nome_di("tags", i) for i in d["tags"]) if t and t not in SERVIZIO), ensure_ascii=False)}
