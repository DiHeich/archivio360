import json
from datetime import timedelta
import re

import pytest
from conftest import pdf, scheda
from fastapi.testclient import TestClient

from portale import config, db, web
from portale.archivio import Archivio


@pytest.fixture
def app(tmp_path, pl, monkeypatch):
    monkeypatch.setattr(config, "SEGRETI", tmp_path)
    p = tmp_path / "w.db"
    c = db.prepara(p)
    for i, n in enumerate(("proprietari", "agenti", "agenti_medici"), 1):
        db.scrivi_impostazione(c, f"gruppo_{n}", str(i))
    pl.cerca = lambda t: [1]
    pl.file = lambda i, g="": (b"%PDF-1.7 a", "")
    pl.originale = lambda i: b"x"
    a = web.crea("s" * 40, "k" * 40, pl, sottofondo=False, percorso_db=p)
    a.state.c = c
    return a


@pytest.fixture
def fuori(app):
    with TestClient(app, base_url=config.PUBBLICO, follow_redirects=False) as t:
        yield t


@pytest.fixture
def dentro(app, fuori):
    app.dependency_overrides[app.state.utente] = lambda: "proprietario"
    return fuori


PC = {"Authorization": "Bearer " + "k" * 40}
PAGINE = ["/", "/documenti", "/scadenze", "/imposte", "/imposte/2025/documenti.zip", "/fissi", "/movimenti", "/costi", "/salute", "/agenti", "/registro", "/impostazioni", "/documento/DOC-000001", "/documento/DOC-000001/file"]


def manda(t, m, b=None):
    return t.post("/api/pc/documento", headers=PC, data={"scheda": json.dumps(m)}, files={"pdf": ("a.pdf", b)} if b else None)


def test_senza_sessione_nulla(fuori):
    for p in PAGINE:
        r = fuori.get(p)
        assert r.status_code == 303 and r.headers["location"] == "/entra", p
    for m, p in (("GET", "stato"), ("GET", "richieste"), ("GET", "ingresso"), ("GET", "ingresso/x"), ("GET", "esami"), ("POST", "documento"), ("POST", "presenti"), ("POST", "copia")):
        assert fuori.request(m, f"/api/pc/{p}").status_code == 401, p
        assert fuori.request(m, f"/api/pc/{p}", headers={"Authorization": "Bearer sbagliata"}).status_code == 401, p
    for p in ("/aggiungi", "/agenti", "/agenti/1/accendi", "/documento/DOC-000001/cestina", "/salute/1/conferma"):
        assert fuori.post(p).status_code in (303, 401) and fuori.post(p).headers.get("location") == "/entra", p


def test_modulo_senza_gettone_rifiutato(dentro):
    dentro.get("/")
    assert dentro.post("/agenti", data={"nome": "x"}).status_code == 403
    assert dentro.post("/agenti", data={"nome": "x", "csrf": "sbagliato"}).status_code == 403


def csrf(t):
    return re.search(r'name="csrf" value="([^"]+)"', t.get("/").text)[1]


def test_giro_completo(app, dentro, pl):
    assert manda(dentro, scheda(titolo="<script>alert(1)</script>"), pdf()).json() == {"esito": "nuovo"}
    assert manda(dentro, scheda(titolo="<script>alert(1)</script>")).json() == {"esito": "invariato"}
    for p in PAGINE:
        r = dentro.get(p)
        assert r.status_code == 200, p
        assert "<script>alert" not in r.text and "script-src 'self'" in r.headers["content-security-policy"]
    assert "487.35" in dentro.get("/costi").text
    t = csrf(dentro)
    r = dentro.post("/documento/DOC-000001/sposta", data={"csrf": t, "collocazione": "Finanze|Prestiti"})
    assert r.status_code == 303
    x = dentro.get("/api/pc/richieste", headers=PC).json()
    assert x[0]["area"] == "Finanze"
    assert dentro.post(f"/api/pc/richieste/{x[0]['id']}", headers=PC, json={"riuscita": True}).status_code == 200


def test_aggiunta_e_formati(app, dentro):
    t = csrf(dentro)
    dentro.post("/aggiungi", data={"csrf": t}, files=[("documenti", ("a.pdf", pdf("q"))), ("documenti", ("b.docx", b"PK"))])
    pagina = dentro.get("/documenti?solo=attesa").text
    assert "1 documento aggiunto" in pagina and "Formato non ammesso" in pagina
    assert len(dentro.get("/api/pc/ingresso", headers=PC).json()) == 1


@pytest.mark.parametrize("q", ["l'energia", "è più", '"', "a AND (", "*:*", "<b>", "%", " "])
def test_ricerche_strane(dentro, q):
    manda(dentro, scheda(), pdf())
    assert dentro.get("/documenti", params={"q": q}).status_code == 200


def test_senza_dati_facoltativi(dentro):
    manda(dentro, scheda(data=None, importo=5, valuta=None, mittente=None, tipo="Fattura", scadenza=None), pdf())
    assert "Senza data" in dentro.get("/documenti").text and "Senza mittente" in dentro.get("/costi?anno=senza").text


def test_la_chiave_si_vede_una_volta(app, dentro):
    r = dentro.post("/agenti", data={"nome": "Claude", "csrf": csrf(dentro)})
    chiave = re.search(r"pd_[\w-]+", r.text)[0]
    assert chiave not in dentro.get("/agenti").text and chiave not in str(dentro.cookies)


def test_paperless_fermo(dentro, pl):
    from portale.paperless import ErrorePaperless

    def rotto(*a):
        raise ErrorePaperless("Paperless non risponde")
    pl.cerca = rotto
    r = dentro.get("/documenti?q=luce")
    assert r.status_code == 502 and "non risponde" in r.text


def test_valori_dal_pc(app, dentro):
    manda(dentro, scheda(area="Salute", categoria="Esami di laboratorio", sensibile=True, tipo="Referto", importo=None), pdf())
    assert dentro.get("/api/pc/esami", headers=PC).json() == ["DOC-000001"]
    v = {"data": "2025-01-02", "nome": "Glucosio", "valore": 9, "unita": "mmol/L", "minimo": 3.9, "massimo": 5.6}
    r = dentro.post("/api/pc/esami/DOC-000001", headers=PC, json={"valori": [v, {**v, "valore": "boh"}]})
    assert r.json() == {"proposti": 1, "scartati": 1} and dentro.get("/api/pc/esami", headers=PC).json() == []
    assert "Ancora nessun valore" in dentro.get("/salute").text
    t = dentro.get("/salute?sezione=valori").text
    assert 'class="punto attesa"' in t and 'class="punto fuori"' not in t
    r = dentro.post("/salute/1/conferma", data={**v, "csrf": csrf(dentro)})
    assert r.status_code == 303 and "sezione=confermare" in r.headers["location"]
    assert "fuori intervallo" in dentro.get("/salute").text


def test_importa_archivio_usa_la_stessa_connessione(app):
    assert Archivio(app.state.c, None).prendi("DOC-000009") is None


def test_uscire_chiude_anche_il_cookie_copiato(app, fuori):
    """Una sessione firmata vale solo finché è nell'elenco degli ingressi."""
    import base64

    from itsdangerous import TimestampSigner
    from portale import db as d
    cookie = TimestampSigner("s" * 40).sign(base64.b64encode(json.dumps({"utente": "proprietario", "ingresso": "i1", "csrf": "x"}).encode())).decode()
    vai = lambda: fuori.get("/documenti", headers={"Cookie": f"portale_sessione={cookie}"}).status_code
    assert vai() == 303
    app.state.c.execute("INSERT INTO sessione VALUES('i1',?)", (d.iso(d.adesso() + timedelta(hours=1)),))
    assert vai() == 200
    fuori.post("/esci", data={"csrf": "x"}, headers={"Cookie": f"portale_sessione={cookie}"})
    assert vai() == 303


def test_rientro_dopo_la_chiave(app, fuori, monkeypatch):
    from authlib.integrations.starlette_client import StarletteOAuth2App

    async def gettone(self, request, **k):
        return {"userinfo": {"preferred_username": chi}}
    monkeypatch.setattr(StarletteOAuth2App, "authorize_access_token", gettone)
    chi = "un altro"
    assert fuori.get("/rientro").status_code == 403 and fuori.get("/documenti").status_code == 303
    chi = config.SOGGETTO
    assert fuori.get("/rientro").headers["location"] == "/" and fuori.get("/documenti").status_code == 200
    assert fuori.post("/esci", data={"csrf": csrf(fuori)}).status_code == 303 and fuori.get("/documenti").status_code == 303
