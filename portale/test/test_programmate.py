"""Una data di pagamento nel futuro: la fattura è programmata, e quel giorno passa da sola a pagata."""
from datetime import date, timedelta

from test_solleciti import c, doc, fai, riga  # noqa: F401
from test_web import app, dentro, fuori  # noqa: F401

from portale import acquisti, costi, imposte, panoramica, strumenti

g = lambda n: (date.today() + timedelta(days=n)).isoformat()
stato = lambda c, n: (riga(c, n)["pagato"], riga(c, n)["pagato_si"])


def passano(c, n):
    c.execute("UPDATE documento SET pagato=? WHERE id=?", (g(0), f"DOC-00000{n}"))


def test_programmata_e_poi_pagata(c, dentro, doc, fai):  # noqa: F811
    doc(1, data=g(-40), scadenza=g(-3), importo=77001)
    spese = lambda: [(d["id"], d["importo_cent"]) for d in acquisti.spese(c)]
    prima = spese()
    assert panoramica.in_ritardo(panoramica.agenda(c))["quante"] == 1
    fai(1, "pagato", quando=g(10))
    assert stato(c, 1) == (g(10), 0)
    x, = panoramica.agenda(c)
    assert (x["genere"], x["mancano"], x["nota"]) == ("Pagamento programmato", 10, "Il pagamento è dopo la scadenza.")
    assert panoramica.in_ritardo([x])["quante"] == 0 and spese() == prima
    pagina = dentro.get("/documento/DOC-000001").text
    assert "Pagamento programmato per il" in pagina and "Togli la data" in pagina and "Pagata il" not in pagina
    assert "Cambia data" in dentro.get("/scadenze").text and "all'anno" not in dentro.get("/scadenze").text
    assert "pagamento programmato per il" in dentro.get("/documenti").text
    s = strumenti.scheda(riga(c, 1))
    assert (s["pagata"], s["pagata_il"], s["pagamento_programmato_il"]) == (None, None, g(10))
    passano(c, 1)
    dentro.get("/")
    assert stato(c, 1) == (g(0), 1) and not panoramica.agenda(c)
    assert c.execute("SELECT COUNT(*) FROM registro WHERE azione='pagata nel giorno programmato'").fetchone()[0] == 1


def test_si_toglie_e_si_corregge(c, dentro, doc, fai):  # noqa: F811
    doc(1, data=g(-5), scadenza=g(20))
    fai(1, "pagato", quando=g(15))
    fai(1, "pagato", scelta="no")
    assert stato(c, 1) == (None, 0) and panoramica.agenda(c)[0]["genere"] == "Da pagare"
    fai(1, "pagato", quando=g(15))
    fai(1, "pagato", scelta="oggi")
    assert stato(c, 1) == (g(0), 1)
    fai(1, "pagato", quando=g(4000))  # un anno scritto male
    assert stato(c, 1) == (g(0), 1)


def test_senza_scadenza_e_con_un_sollecito(c, doc, fai):  # noqa: F811
    doc(1, data=g(-50))
    doc(2, "Richiamo", data=g(-5), scadenza=g(5))
    fai(1, "pagato", quando=g(8))
    assert [(x["documento"], x["mancano"]) for x in panoramica.agenda(c)] == [("DOC-000002", 8)]
    doc(3, data=g(-1), mittente="Altra Prova SA", importo=66002)
    fai(3, "pagato", quando=g(30))
    assert ("DOC-000003", 30) in [(x["documento"], x["mancano"]) for x in panoramica.agenda(c)]


def test_sollecito_senza_fattura(c, doc, fai):  # noqa: F811
    doc(1, "Richiamo", data=g(-5), scadenza=g(5))
    fai(1, "sollecito", scelta="pagato", quando=g(6))
    assert stato(c, 1) == (g(6), 0) and costi.conta(riga(c, 1)) == "si"


def test_lo_scanner_non_la_cambia(c, doc, fai):  # noqa: F811
    doc(1, data=g(-5), scadenza=g(5))
    fai(1, "pagato", quando=g(6))
    doc(1, data=g(-5), scadenza=g(5), pagato=None, pagato_il=None)
    assert stato(c, 1) == (g(6), 0)


def test_per_le_imposte_non_e_ancora_pagata(c, doc, fai):  # noqa: F811
    doc(1, data=g(-5), scadenza=g(5))
    fai(1, "pagato", quando=g(300))
    assert imposte.anno_pagato(c, riga(c, 1)) is None
    passano(c, 1)
    panoramica.segna_arrivate(c)
    assert imposte.anno_pagato(c, riga(c, 1)) == date.today().year
