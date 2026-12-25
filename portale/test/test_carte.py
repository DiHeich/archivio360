"""Di una carta contano gli acquisti, non il pagamento della sua fattura."""
from test_solleciti import c, doc, riga, totale  # noqa: F401
from test_web import app, dentro, fuori  # noqa: F401

from portale import costi, movimenti

CARTA = {"area": "Finanze", "categoria": "Conti e carte", "mittente": "Carta Finta", "titolo": "Fattura carta di credito"}


def test_acquisto_gia_in_archivio(c, doc):  # noqa: F811
    doc(1, "Scontrino", 80, "2026-03-01", mittente="Negozio Finto")
    doc(2, importo=110, data="2026-04-01", **CARTA)
    assert costi.conta(riga(c, 2)) == "no" and totale(c) == 8000
    movimenti.importa(c, "Carta Finta", "", [("2026-03-02", "Negozio Finto", 8000, "CHF"), ("2026-03-05", "Bar Finto", 3000, "CHF")], "DOC-000002")
    assert totale(c) == 11000 and costi.conta(riga(c, 2)) == "no"  # il bar non ha uno scontrino: conta dal movimento
    doc(3, "Scontrino", 30, "2026-03-05", mittente="Bar Finto")
    assert totale(c) == 11000 and costi.conta(riga(c, 2)) == "no"
    costi.scegli(c, "DOC-000002", "si")
    assert totale(c) == 22000  # la scelta a mano resta


def test_la_rata_non_conta_e_si_vede_che_mancano_gli_acquisti(c, dentro, doc):  # noqa: F811
    doc(1, "Richiamo", 300, "2026-03-11", **CARTA | {"titolo": "Sollecito Mastercard"})
    c.execute("UPDATE documento SET pagato_si=1")
    assert costi.conta(riga(c, 1)) == "no" and totale(c) == 0
    doc(2), doc(3, importo=20, categoria="Conti e carte", area="Finanze", mittente="Banca Finta", titolo="Spese di gestione del conto")
    t = dentro.get("/costi?anno=2026").text
    assert totale(c) == 10000 and "Per Carta Finta non c'è ancora nessun elenco" in t.replace("&#39;", "'")
    assert "contano gli acquisti" in dentro.get("/documento/DOC-000001").text
