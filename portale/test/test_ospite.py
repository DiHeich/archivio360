"""Il sito per l'altro appartamento: chi entra, che cosa vede, e tutto quello che deve restare chiuso."""
import ast
import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fogli_finti import consumi, spese
from test_web import app, csrf, dentro, fuori  # noqa: F401

from portale import casa, casa_accesso, config, db, ospite, persone

QUI = Path(__file__).parents[1]
URL, PAROLA = "http://casa.localhost:8413", "cavallo batteria graffetta"


class Orologio:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def ora(monkeypatch):
    o = Orologio()
    monkeypatch.setattr(time, "time", o)
    return o


@pytest.fixture
def cartelle(tmp_path, monkeypatch):
    v, o = tmp_path / "vetrina", tmp_path / "ospite"
    v.mkdir(), o.mkdir()
    monkeypatch.setattr(config, "CASA_VETRINA", str(v))
    monkeypatch.setattr(config, "CASA_OSPITE", str(o))
    monkeypatch.setattr(config, "CASA_PUBBLICO", URL)
    return v, o


@pytest.fixture
def k(tmp_path):
    c = db.prepara(tmp_path / "p.db")
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, consumi(mano=True), "Segreto-consumi.xlsx")
    casa.importa(c, spese(), "Segreto-prestito.xlsx")
    c.execute("INSERT INTO casa_voce(anno,gruppo,rif,nome,genere,importo,pago_io,pago_altro,mia,sua,nota) VALUES(2024,'','RIF-77','Prestito segreto','Altro',500000,0,500000,500000,0,'nota segreta')")
    yield c
    c.close()


@pytest.fixture
def sito(cartelle, k, ora):
    with TestClient(ospite.crea(*cartelle, URL, ora), base_url=URL, follow_redirects=False) as t:
        t.headers["origin"] = URL
        yield t


def attiva(sito, k, ora, utente="carla"):
    via = casa_accesso.invita(k, utente).removeprefix(URL)
    chiave = re.search(r"secret=([A-Z2-7]+)", sito.get(via).text)[1]
    r = sito.post(via, data={"password": PAROLA, "ancora": PAROLA, "codice": ospite.codice(chiave, int(ora.t // 30))})
    assert r.status_code == 200, r.text
    ora.t += 60
    return via, chiave, re.findall(r"<code>([A-Z0-9-]{14})</code>", r.text)


def entra(sito, chiave, ora, **k):
    return sito.post("/entra", data={"utente": "carla", "password": PAROLA, "codice": ospite.codice(chiave, int(ora.t // 30))} | k)


def test_codici_come_dice_la_norma():
    segreto = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # esempi della RFC 6238
    assert [ospite.codice(segreto, t // 30) for t in (59, 1111111109, 1234567890, 20000000000)] == ["287082", "081804", "005924", "353130"]


def test_giro_intero(sito, k, ora):
    assert sito.get("/").headers["location"] == "/entra"
    via, chiave, scorte = attiva(sito, k, ora)
    assert len(scorte) == 8 and sito.get(via).status_code == 404 and sito.post(via, data={"password": PAROLA, "ancora": PAROLA, "codice": "000000"}).status_code == 404
    r = entra(sito, chiave, ora)
    assert r.status_code == 303 and "HttpOnly" in r.headers["set-cookie"] and "SameSite=lax" in r.headers["set-cookie"]
    for p in ("/", "/energia", "/spese", "/regole", "/?anno=2024", "/energia?anno=2024", "/spese?anno=1900"):
        assert sito.get(p).status_code == 200, p
    assert "Da confermare" in sito.get("/energia?anno=2024").text and "Acqua potabile consumo" in sito.get("/spese?anno=2024").text
    assert sito.post("/esci").status_code == 303 and sito.get("/").headers["location"] == "/entra"


def test_tutto_il_resto_e_chiuso(sito, k, ora):
    """Ogni indirizzo del portale vero, con ogni verbo, prima e dopo l'ingresso."""
    from portale import web
    vere = {r.path for r in web.crea("s" * 40, "k" * 40, object(), sottofondo=False).routes} | {"/statici/segni.svg", "/statici/..%2fospite.py", "/statici/../config.py", "/docs", "/openapi.json", "/mcp", "/admin", "/casa.json", "/accesso.json", "/ospite.db"}
    comuni = {"/", "/entra", "/esci", "/vivo"}
    vie = {re.sub(r"\{[^}]+\}", "1", v) for v in vere} - comuni
    assert len(vie) > 60
    _, chiave, _ = attiva(sito, k, ora)
    for dopo in (False, True):
        if dopo:
            assert entra(sito, chiave, ora).status_code == 303
        for v in vie:
            for m in ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
                r = sito.request(m, v, headers={"Authorization": "Bearer " + "k" * 40})
                assert r.status_code in (404, 405) or r.status_code == 303 and r.headers["location"] == "/entra" and not dopo, (m, v, r.status_code)
        for m in ("POST", "PUT", "PATCH", "DELETE"):
            for v in ("/", "/energia", "/spese", "/regole"):
                assert sito.request(m, v).status_code == 405


def test_i_dati_non_cambiano(sito, k, ora, cartelle):
    prima = {f.name: f.read_bytes() for f in cartelle[0].iterdir()}
    _, chiave, _ = attiva(sito, k, ora)
    fotografia = {f.name: f.read_bytes() for f in cartelle[0].iterdir()}
    entra(sito, chiave, ora)
    for p in ("/", "/energia", "/spese", "/regole"):
        sito.get(p)
        sito.post(p, data={"importo": "1"})
    assert prima == {} and fotografia == {f.name: f.read_bytes() for f in cartelle[0].iterdir()} and set(fotografia) == {"casa.json", "accesso.json"}


def test_vede_solo_la_parte_comune(sito, k, ora, cartelle):
    _, chiave, _ = attiva(sito, k, ora)
    entra(sito, chiave, ora)
    tutto = (cartelle[0] / "casa.json").read_text("utf-8") + "".join(sito.get(p + a).text for p in ("/", "/energia", "/spese", "/regole") for a in ("", "?anno=2024", "?anno=2022"))
    for vietato in ("Segreto", "Prestito", "segreta", "RIF-77", "xlsx", "/documento", "DOC-", "saldo", "Pagata da", "12.345", "polizza", "scritti a mano", "pago_", "Suddiviso per persone", "sensor."):
        assert vietato.lower() not in tutto.lower(), vietato
    assert "Assicurazione stabili premio 2025<" in tutto
    d = json.loads((cartelle[0] / "casa.json").read_text("utf-8"))
    assert set(d) == {"io", "altro", "quota", "anno_regola", "anni", "energia", "corso", "letture", "spese", "regole"}
    assert all(set(v) == {"nome", "genere", "importo", "mia", "sua"} for a in d["spese"].values() for v in a)


def test_revoca_vale_subito(sito, k, ora, cartelle):
    _, chiave, scorte = attiva(sito, k, ora)
    entra(sito, chiave, ora)
    assert sito.get("/").status_code == 200
    casa_accesso.revoca(k)
    assert sito.get("/").status_code == 303 and not (cartelle[0] / "casa.json").exists()
    ora.t += 60
    assert entra(sito, chiave, ora).status_code == 401 and entra(sito, chiave, ora, codice=scorte[0]).status_code == 401
    casa_accesso.pubblica(k)
    assert not (cartelle[0] / "casa.json").exists()


def test_invito_nuovo_chiude_il_vecchio(sito, k, ora):
    _, chiave, _ = attiva(sito, k, ora)
    entra(sito, chiave, ora)
    vecchio = casa_accesso.invita(k, "carla").removeprefix(URL)
    assert sito.get("/").status_code == 303
    nuovo = casa_accesso.invita(k, "carla").removeprefix(URL)
    assert sito.get(vecchio).status_code == 404 and sito.get(nuovo).status_code == 200
    ora.t += casa_accesso.DURATA_INVITO + 1
    assert sito.get(nuovo).status_code == 404


def test_senza_file_valido_non_entra_nessuno(sito, k, ora, cartelle):
    _, chiave, _ = attiva(sito, k, ora)
    entra(sito, chiave, ora)
    for rotto in ("", "[]", "{", '{"attivo": "si"}'):
        (cartelle[0] / "accesso.json").write_text(rotto)
        assert sito.get("/").status_code == 303


def test_secondo_fattore(sito, k, ora):
    _, chiave, scorte = attiva(sito, k, ora)
    assert entra(sito, chiave, ora, codice="000000").status_code == 401 and entra(sito, chiave, ora, codice="").status_code in (401, 422)
    assert entra(sito, chiave, ora).status_code == 303
    assert entra(sito, chiave, ora).status_code == 401  # lo stesso codice non vale due volte
    assert entra(sito, chiave, ora, codice=scorte[0].lower()).status_code == 303 and entra(sito, chiave, ora, codice=scorte[0]).status_code == 401
    vecchio = ospite.codice(chiave, int(ora.t // 30))
    ora.t += 120
    assert entra(sito, chiave, ora, codice=vecchio).status_code == 401


def test_blocco_e_sblocco(sito, k, ora):
    _, chiave, _ = attiva(sito, k, ora)
    risposte = {entra(sito, chiave, ora, **x).text for x in ({"password": "sbagliata"}, {"utente": "altro"}, {"codice": "000000"})}
    assert len(risposte) == 1  # non si capisce che cosa era sbagliato
    for _ in range(2):
        entra(sito, chiave, ora, utente="altro")
    assert entra(sito, chiave, ora).status_code == 429 and casa_accesso.stato(k)["bloccato"]
    ora.t += 14 * 60
    assert entra(sito, chiave, ora).status_code == 429
    ora.t += 2 * 60
    assert entra(sito, chiave, ora, password="x").status_code == 401 and entra(sito, chiave, ora).status_code == 429  # finita l'attesa c'è un tentativo solo
    ora.t += 1
    casa_accesso.sblocca(k)
    assert not casa_accesso.stato(k)["bloccato"] and entra(sito, chiave, ora).status_code == 303
    assert [ospite.attesa_dopo(n) for n in (4, 5, 10, 15, 99)] == [0, 900, 3600, 86400, 86400]


def test_sessione_scade(sito, k, ora):
    _, chiave, _ = attiva(sito, k, ora)
    entra(sito, chiave, ora)
    ora.t += 31 * 60
    assert sito.get("/").status_code == 303
    entra(sito, chiave, ora)
    biscotto = {"cookie": f"casa={sito.cookies['casa']}"}  # scritto a mano: conta quello che decide il sito, non la scadenza nel browser
    for _ in range(35):
        ora.t += 20 * 60
        assert sito.get("/", headers=biscotto).status_code == 200
    ora.t += 21 * 60
    assert sito.get("/", headers=biscotto).status_code == 303


@pytest.mark.parametrize("dati,testo", [({"password": "corta", "ancora": "corta"}, "almeno 12"), ({"ancora": "un'altra parola lunga"}, "non sono uguali"), ({"password": "aaaaaaaaaaaaaaa"}, "troppo facile"), ({"password": "carla carla 1234"}, "troppo facile"), ({"codice": "000000"}, "Il codice")])
def test_password_scelta_male(sito, k, ora, dati, testo):
    via = casa_accesso.invita(k, "carla").removeprefix(URL)
    chiave = re.search(r"secret=([A-Z2-7]+)", sito.get(via).text)[1]
    r = sito.post(via, data={"password": PAROLA, "ancora": PAROLA, "codice": ospite.codice(chiave, int(ora.t // 30))} | dati)
    assert r.status_code == 422 and testo in r.text and sito.get(via).status_code == 200


def test_richieste_da_fuori(sito, k, ora):
    _, chiave, _ = attiva(sito, k, ora)
    assert sito.post("/entra", headers={"origin": "http://cattivo.test"}, data={}).status_code == 403
    assert sito.get("/entra", headers={"host": "cattivo.test"}).status_code == 421
    assert sito.post("/entra", data={"utente": "x" * 20_000}).status_code == 403
    h = sito.get("/entra").headers
    assert "default-src 'none'" in h["content-security-policy"] and h["cache-control"] == "no-store" and h["x-frame-options"] == "DENY"


def test_https(cartelle, k, ora):
    with TestClient(ospite.crea(*cartelle, "https://casa.test", ora), base_url="https://casa.test", follow_redirects=False) as t:
        t.headers["origin"] = "https://casa.test"
        config.CASA_PUBBLICO = "https://casa.test"
        via = casa_accesso.invita(k, "carla").removeprefix("https://casa.test")
        chiave = re.search(r"secret=([A-Z2-7]+)", t.get(via).text)[1]
        t.post(via, data={"password": PAROLA, "ancora": PAROLA, "codice": ospite.codice(chiave, int(ora.t // 30))})
        ora.t += 60
        r = entra(t, chiave, ora)
        assert r.headers["set-cookie"].startswith("__Host-casa=") and "Secure" in r.headers["set-cookie"] and "strict-transport-security" in r.headers


def test_segreti_non_restano_in_chiaro(sito, k, ora, cartelle):
    via, chiave, scorte = attiva(sito, k, ora)
    entra(sito, chiave, ora)
    scritto = b"".join(f.read_bytes() for d in cartelle for f in d.iterdir())
    for x in (PAROLA, via.split("/")[-1], sito.cookies["casa"], *scorte, scorte[0].replace("-", "")):
        assert x.encode() not in scritto


def test_il_sito_non_conosce_il_portale():
    """Nell'immagine entrano solo i file elencati, e nessuno di loro usa il resto del portale."""
    docker = (QUI / "deploy" / "Dockerfile.ospite").read_text("utf-8")
    moduli = set(re.findall(r"portale/(\w+)\.py", docker)) - {"__init__"}
    assert moduli == {"ospite", "vista_casa", "grafici"}
    for m in moduli:
        albero = ast.parse((QUI / "app" / "portale" / f"{m}.py").read_text("utf-8"))
        usati = {n.module or a.name for n in albero.body if isinstance(n, ast.ImportFrom) and n.level for a in n.names}
        assert usati <= moduli, m
    assert {n for n in ospite.STATICI} <= {Path(x).name for x in re.findall(r"portale/statici/\S+", docker)}
    servizio = (QUI / "deploy" / "compose.yml").read_text("utf-8").split("\n  ospite:\n")[1].split("\n  ospite_porta:\n")[0]
    assert "secrets" not in servizio and "networks: [ospite_interna]" in servizio and "casa_vetrina:/vetrina:ro" in servizio and "portale:/dati" not in servizio


def test_pagina_accesso_nel_portale(dentro, cartelle, ora):
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, consumi(), "x.xlsx")
    t = csrf(dentro)
    assert dentro.post("/casa/accesso/invita", data={"csrf": t, "nome_utente": "carla"}).status_code == 303
    p = dentro.get("/casa/accesso").text
    link = re.search(rf"{URL}/invito/[\w-]{{43}}", p)[0]
    assert link not in dentro.get("/casa/accesso").text and "aspetta di essere usato" in p
    assert "carla" in p and dentro.post("/casa/accesso/revoca", data={"csrf": t}).status_code == 303 and not casa_accesso.leggi(c)["attivo"]
    for cattivo in ("A B", "../x", "<b>", "ab"):
        dentro.post("/casa/accesso/invita", data={"csrf": t, "nome_utente": cattivo})
        assert not casa_accesso.leggi(c)["attivo"]
    (cartelle[1] / "stato.json").write_text(json.dumps({"giro": 1, "eventi": [{"ora": "x", "che": "<script>"}, 5, {"ora": "2026-01-01T10:00:00+00:00", "che": "<script>alert(1)"}]}))
    p = dentro.get("/casa/accesso").text
    assert "<script>alert" not in p and "&lt;script&gt;" in p


def test_spento_non_scrive_niente(dentro, monkeypatch):
    monkeypatch.setattr(config, "CASA_VETRINA", "")
    persone.imposta(dentro.app.state.c, [{"nome": "Mario Prova"}])
    casa.importa(dentro.app.state.c, consumi(), "x.xlsx")
    casa_accesso.pubblica(dentro.app.state.c)
    assert "è spento" in dentro.get("/casa/accesso").text
