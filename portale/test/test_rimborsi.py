"""Un rimborso toglie dalle spese solo quello che era contato, e una volta sola. Nomi, date e importi sono inventati."""
import pytest
from conftest import pdf, scheda
from test_acquisti import conto, stati
from test_solleciti import c, doc, riga, totale  # noqa: F401
from test_web import app, dentro, fuori  # noqa: F401

from portale import acquisti, costi, rimborsi, strumenti
from portale.archivio import Archivio, Rifiutato

G = "2026-05-10"


@pytest.fixture
def conteggio(doc):  # noqa: F811
    return lambda n, rimborso, data=G, **k: doc(n, "Conteggio prestazioni", None, data, mittente="Cassa Inventata", rimborso=rimborso, **k)


def test_toglie_dalla_fattura_contata(c, dentro, doc, conteggio):  # noqa: F811
    doc(1, importo=300, data="2025-12-20", mittente="Ottica Finta")
    conteggio(2, {"importo": 80, "fatture": ["DOC-000001"]})
    t = costi.totali(acquisti.spese(c), 2025)["CHF"]
    assert t["totale"] == 22000 and t["mesi"][11] == 22000 and t["mittenti"]["Ottica Finta"] == 22000 and totale(c) == 0  # nell'anno della fattura
    assert "ha rimborsato" in dentro.get("/documento/DOC-000001").text and "Toglie dalle spese" in dentro.get("/documento/DOC-000002").text
    pagina = dentro.get("/costi?anno=2025&mese=12").text
    assert "Un rimborso tolto dalle spese" in pagina and "Sono già tolti" in pagina and "/documento/DOC-000002" in pagina
    assert strumenti.statistiche(strumenti.SessioneLocale(c, None, "x"), 2025)["valute"]["CHF"]["totale"] == 220


def test_mai_piu_della_fattura(c, doc, conteggio):  # noqa: F811
    doc(1, importo=100, mittente="Studio Finto")
    conteggio(2, {"importo": 70, "fatture": ["DOC-000001"]})
    conteggio(3, {"importo": 70, "fatture": ["DOC-000001"]}, data="2026-05-12")
    assert totale(c) == 0 and [sum(n for _, n in r["parti"]) for r in rimborsi.tutti(c)] == [7000, 3000]


def test_non_toglie_quello_che_non_conta(c, dentro, doc, conteggio):  # noqa: F811
    doc(1, importo=100, mittente="Studio Finto")
    doc(2, importo=50, mittente="Altro Studio")
    c.execute("UPDATE documento SET costo='no' WHERE id='DOC-000001'")
    conteggio(3, {"importo": 60, "fatture": ["DOC-000001", "DOC-000002"]})
    conteggio(4, {"importo": 60, "fatture": ["DOC-000999"]})
    assert totale(c) == 5000 and all(not r["parti"] and r["perche"] for r in rimborsi.tutti(c))
    assert "Non cambia le spese: la fattura rimborsata non è contata" in dentro.get("/documento/DOC-000003").text


def test_piu_fatture_in_proporzione(c, doc, conteggio):  # noqa: F811
    doc(1, importo=100, mittente="Clinica Finta")
    doc(2, importo=200, mittente="Clinica Finta", data="2026-04-01")
    conteggio(3, {"importo": 100, "fatture": ["DOC-000001", "DOC-000002"]})
    assert [n for _, n in rimborsi.tutti(c)[0]["parti"]] == [3333, 6667] and totale(c) == 20000


def test_fattura_in_unaltra_valuta(c, doc, conteggio):  # noqa: F811
    doc(1, importo=100, valuta="EUR", mittente="Clinica Finta")
    conteggio(2, {"importo": 40, "fatture": ["DOC-000001"]})
    t = costi.totali(acquisti.spese(c), 2026)
    assert (t["EUR"]["totale"], t["CHF"]["totale"]) == (10000, -4000)


def test_spesa_vista_solo_nei_movimenti(c, dentro, doc, conteggio):  # noqa: F811
    """La fattura non è in archivio, ma l'acquisto con la carta sì. Quando la fattura arriva il rimborso passa a lei."""
    conto(c, ("2026-05-01", "Sanitaria Finta Paese", 412.3), nome="Carta Finta")
    conteggio(1, [{"importo": 300, "spesa": 412.3}, {"importo": 20, "spesa": 99.9}])
    assert totale(c) == 11230 and [bool(r["parti"]) for r in rimborsi.tutti(c)] == [True, False]
    n = c.execute("SELECT id FROM movimento").fetchone()[0]
    assert "ha rimborsato" in dentro.get(f"/movimento/{n}").text and f"/movimento/{n}" in dentro.get("/documento/DOC-000001").text
    doc(2, importo=412.3, data="2026-04-28", mittente="Sanitaria Finta")
    acquisti.collega(c)
    assert totale(c) == 11230 and rimborsi.tutti(c)[0]["parti"][0][0]["id"] == "DOC-000002"
    conto(c, ("2026-05-02", "Altro Negozio", 99.9), ("2026-05-03", "Terzo Negozio", 99.9), nome="Carta Finta")
    assert not rimborsi.tutti(c)[1]["parti"]  # due spese uguali: non si sa quale


def test_accredito_gia_tolto(c, doc, conteggio):  # noqa: F811
    """Lo stesso rimborso è anche un accredito sulla carta: si toglie una volta sola."""
    doc(1, importo=200, mittente="Studio Finto")
    conteggio(2, {"importo": 90, "fatture": ["DOC-000001"]})
    assert totale(c) == 11000
    conto(c, ("2026-05-14", "Cassa Inventata accredito", -90), nome="Carta Finta")
    assert set(stati(c).values()) == {"rimborso"} and totale(c) == 11000


@pytest.mark.parametrize("male", [{"importo": 0, "fatture": ["DOC-000001"]}, {"importo": 10}, {"importo": 10, "fatture": ["fattura 3"]}, {"importo": "x", "spesa": 3}, "dieci", {"importo": 10, "spesa": -4}, {"importo": float("nan"), "spesa": 4}])
def test_campo_sbagliato(c, pl, male):  # noqa: F811
    with pytest.raises(Rifiutato):
        Archivio(c, pl).importa(scheda(1, testo="1", tipo="Conteggio prestazioni", rimborso=male), pdf("1"))


def test_il_campo_si_corregge(c, doc, conteggio):  # noqa: F811
    doc(1, importo=100, mittente="Studio Finto")
    conteggio(2, {"importo": 30, "fatture": ["DOC-000001"]})
    conteggio(2, None)
    assert totale(c) == 10000
