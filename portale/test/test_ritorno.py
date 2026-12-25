"""Chi parte da un elenco ci torna con un gesto."""
import re
from datetime import date, timedelta

import pytest
from conftest import pdf, scheda
from test_web import app, dentro, fuori  # noqa: F401

from portale import config, fissi, ritorno
from portale.archivio import Archivio

DA = "ritorno=%2Fcontrollare"


@pytest.mark.parametrize("dove", ["https://male.example/controllare", "//male.example/controllare", "/\\male.example", "javascript:alert(1)", "/esci", "/documento/DOC-000001", "", None, "http://[", "/controllare/../esci"])
def test_solo_elenchi_del_portale(dove):
    assert ritorno.valido(dove) == ""


def test_indirizzo_ripulito():
    assert ritorno.valido("/costi?anno=2026&ritorno=/x#y") == "/costi?anno=2026" and ritorno.valido("/costi", "/costi") == ""
    assert ritorno.aggiungi("/salute#confermare", "/controllare") == f"/salute?{DA}#confermare"
    assert ritorno.aggiungi("/controllare#doppi", "/controllare") == "/controllare#doppi"


@pytest.fixture
def invia(dentro):  # noqa: F811
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/").text)[1]
    return lambda dove, da="", **d: dentro.post(dove, data={"csrf": k} | d, headers={"referer": config.PUBBLICO + da} if da else {}).headers["location"]


def test_documento_da_verificare(app, dentro, pl, invia):  # noqa: F811
    a = Archivio(app.state.c, pl)
    for i in (1, 2):
        a.importa(scheda(i, testo=str(i), titolo=f"Foglio {i}", mittente=f"Ditta{i}", importo=10 * i, da_verificare=True, motivi=["Data incerta"]), pdf(str(i)))
    assert f'href="/documento/DOC-000001?{DA}"' in dentro.get("/controllare").text
    pagina = dentro.get(f"/documento/DOC-000001?{DA}").text
    assert "Torna a Da controllare" in pagina and 'name="ritorno" value="/controllare"' in pagina
    assert "Torna a" not in dentro.get("/documento/DOC-000001?ritorno=https://male.example").text
    r = {"ritorno": "/controllare"}
    assert invia("/documento/DOC-000001/persone", **r) == f"/documento/DOC-000001?{DA}"  # aspetta ancora la verifica
    assert "ancora qualcosa" in dentro.get(f"/documento/DOC-000001?{DA}").text
    assert invia("/documento/DOC-000001/verificato", **r) == "/controllare"
    dopo = dentro.get("/controllare").text
    assert "Prossima: Foglio 2" in dopo and "/documento/DOC-000001" not in dopo
    assert invia("/documento/DOC-000002/verificato", ritorno="//male.example") == "/documento/DOC-000002"


def test_verificato_ma_importo_ancora_da_confermare(app, dentro, pl, invia):  # noqa: F811
    for i in (1, 2):
        Archivio(app.state.c, pl).importa(scheda(i, testo=str(i), tipo="Richiamo", mittente=f"Ditta{i}", importo=10 * i, da_verificare=True), pdf(str(i)))
    r = {"ritorno": "/controllare"}
    assert invia("/documento/DOC-000001/verificato", **r) == f"/documento/DOC-000001?{DA}"
    assert invia("/documento/DOC-000001/costo", f"/documento/DOC-000001?{DA}", scelta="no", **r) == "/controllare"


def test_spesa_fissa_in_due_passaggi(app, dentro, invia):  # noqa: F811
    c, v = app.state.c, {"tipo": "Telefono", "fornitore": "Ditta Prova", "importo": "10", "ogni": 1}
    n, altra = (fissi.aggiungi(c, fissi.pulisci(v | {"nome": x}), "documento") for x in ("Prima", "Seconda"))
    assert f'href="/fissi?{DA}"' in dentro.get("/controllare").text
    elenco = dentro.get(f"/fissi?{DA}").text
    assert f'href="/fissi/{n}?{DA}"' in elenco and "Torna a Da controllare" in elenco
    assert invia(f"/fissi/{n}/salva", f"/fissi/{n}?{DA}", ritorno="/controllare", **v, nome="Prima") == "/controllare"
    assert "Prossima: Seconda" in dentro.get("/controllare").text
    assert invia("/fissi/controllate", f"/fissi?{DA}", ritorno="/controllare", persona="") == "/controllare"  # l'elenco è finito
    assert f'href="/fissi/{altra}?ritorno=%2Ffissi"' in dentro.get("/fissi").text
    assert invia(f"/fissi/{altra}/salva", f"/fissi/{altra}?ritorno=%2Ffissi", ritorno="/fissi", **v, nome="Seconda") == "/fissi"


def test_pagamento_dalle_scadenze(app, dentro, pl, invia):  # noqa: F811
    for i, giorni in ((1, 60), (2, -5)):
        Archivio(app.state.c, pl).importa(scheda(i, testo=str(i), tipo="Fattura", mittente=f"Ditta{i}", scadenza=(date.today() - timedelta(days=giorni)).isoformat(), pagato=None), pdf(str(i)))
    da = "ritorno=%2Fscadenze"
    assert invia("/documento/DOC-000001/pagato", "/scadenze") == f"/documento/DOC-000001?{da}#pagamento"  # chiede la data
    assert invia("/documento/DOC-000001/pagato", f"/documento/DOC-000001?{da}", ritorno="/scadenze", scelta="senza") == "/scadenze"
    assert invia("/documento/DOC-000002/persone", f"/documento/DOC-000002?{da}", ritorno="/scadenze") == f"/documento/DOC-000002?{da}"
    assert invia("/documento/DOC-000002/cestina", f"/documento/DOC-000002?{da}", ritorno="/scadenze") == "/scadenze"
