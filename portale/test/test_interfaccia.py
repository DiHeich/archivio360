"""Quello che si vede: errori, pagamenti, confronti con l'anno prima, misure dello stesso giorno."""
from datetime import date, timedelta

from conftest import pdf, scheda
from portale import costi, fissi, grafici, imposte, panoramica, salute, vista_salute
from test_web import PC, app, csrf, dentro, fuori, manda  # noqa: F401


def misura(v, giorno="2025-08-10", minimo=3.9, massimo=5.6, doc="DOC-000001"):
    return {"data": giorno, "valore": v, "minimo": minimo, "massimo": massimo, "unita": "mmol/L", "documento": doc}


def test_errori_in_una_pagina(dentro):
    for via, codice in (("/nonesiste", 404), ("/documenti?da=abc", 422), ("/documento/DOC-999999", 404)):
        r = dentro.get(via)
        assert r.status_code == codice and "Torna alla panoramica" in r.text and "detail" not in r.text, via
    r = dentro.post("/api/pc/animali", json={"animali": [{"specie": "cane"}]}, headers=PC)
    assert r.status_code == 422 and "errore" in r.json() and dentro.get("/api/nonesiste").headers["content-type"].startswith("application/json")


def test_pagata_oggi_e_una_scelta_e_si_corregge(dentro):
    manda(dentro, scheda(1, scadenza=str(date.today() + timedelta(5)), data=str(date.today())), pdf())
    t = csrf(dentro)
    assert "Ho pagato" in dentro.get("/").text
    r = dentro.post("/documento/DOC-000001/pagato", data={"csrf": t, "scelta": "oggi"}, follow_redirects=True)
    assert f"Segnata come pagata il {date.today().day} " in r.text
    assert f'name="quando" value="{date.today()}"' in dentro.get("/documento/DOC-000001").text


def test_ritardo_conta_solo_le_fatture():
    v = lambda m, g, i, val="CHF": {"mancano": m, "genere": g, "importo": i, "valuta": val}
    r = panoramica.in_ritardo([v(-3, "Da pagare", 1000), v(-1, "Da pagare", 550), v(-2, "Da pagare", 200, "EUR"), v(-9, "Da pagare", None), v(-5, "Ultimo giorno per disdire", 9900), v(4, "Da pagare", 700)])
    assert r == {"quante": 4, "somme": {"CHF": 1550, "EUR": 200}}


def test_anno_prima_mese_per_mese(c, metti):
    metti(1, data="2024-03-10", scadenza=None), metti(2, data="2024-11-10", scadenza=None), metti(3, data="2025-03-10", scadenza=None)
    t = costi.totali(c.execute("SELECT * FROM documento").fetchall(), 2025, oggi=date(2025, 6, 1))["CHF"]
    assert t["mesi_prima"][2] == t["mesi_prima"][10] == t["precedente_finora"] == 48735 and t["precedente"] == 2 * 48735
    svg = str(grafici.colonne(t["mesi"], "CHF", t["mesi_prima"], 2025, 6))
    assert svg.count("<svg") == 2 and "nel 2024 CHF 487.35" in svg and "nov: ancora niente, nel 2024" in svg and 'class="legenda"' in svg
    assert "legenda" not in str(grafici.colonne(t["mesi"], "CHF"))


def test_due_misure_lo_stesso_giorno():
    r = [misura(4.4, "2025-03-01"), misura(6.2), misura(5.1)]
    assert salute.ultimo(r)["valore"] == 6.2 and [x["valore"] for x in salute.ultime(r)] == [6.2, 5.1]
    assert salute.ultimo([misura(5.3), misura(5.1)])["valore"] == 5.1
    # Una sola linea: dal primo giorno alla prima delle due, mai tra le due dello stesso giorno.
    punti = [vista_salute.prepara(x | {"nome": "Glucosio", "stato": "confermato"}, "Foglio") for x in r]
    svg = str(grafici.traccia(punti, 2025, 2025, "Glucosio"))
    assert svg.count('class="tratto"') == 1 and svg.count("data-nota=") == 3 and 'aria-label="Glucosio"' in svg
    assert svg.count('class="punto fuori"') == 1 and svg.count('class="fascia laboratorio"') == 1


def test_prezzi_nel_tempo():
    r = lambda i, ogni=1: {"importo_cent": i, "ogni": ogni}
    s = fissi.storia([r(1200), r(1000), r(1000)])
    assert [x["differenza"] for x in s] == [12 * 200, 0, None]


def test_le_cose_definitive_chiedono_conferma(dentro):
    t = csrf(dentro)
    dentro.post("/agenti", data={"csrf": t, "nome": "Prova"})
    p = dentro.get("/agenti").text
    assert '<details class="sicuro"><summary>Elimina agente</summary>' in p and "Sì, elimina" in p


def test_ipoteca_si_vede_un_anno_prima_e_dice_da_dove_viene_la_data(c, metti):
    oggi = date(2026, 12, 23)
    metti(1, tipo="Offerta", categoria="Ipoteca", data="2021-03-01", scadenza="2027-04-15")
    metti(2, tipo="Contratto", scadenza="2027-04-15")
    (x,) = panoramica.agenda(c, oggi)
    assert x["dove"].endswith("DOC-000001") and x["genere"] == "Scade" and x["importo"] is None and "dall'offerta del 2021" in x["nota"]
    assert [v.get("nota") for v in panoramica.agenda(c, oggi, giorni=365)].count("") == 1


def test_fattura_e_sollecito_sono_un_pagamento_solo(dentro, app):
    oggi = date.today()
    for n, tipo, fa, importo in ((1, "Fattura", 40, 80), (2, "Richiamo", 20, 80), (3, "Fattura", 30, 80), (4, "Fattura", 30, 95), (5, "Fattura", 300, 80)):
        manda(dentro, scheda(n, testo=str(n), tipo=tipo, importo=importo, data=str(oggi - timedelta(fa)), scadenza=str(oggi - timedelta(fa - 10)), mittente="Negozio Prova" if n != 3 else "Altro Negozio"), pdf(str(n)))
    c = app.state.c
    resta = lambda: {x["documento"][-1] for x in panoramica.agenda(c, indietro=400)}
    assert resta() == {"2", "3", "4", "5"} and panoramica.in_ritardo(panoramica.agenda(c, indietro=400))["somme"] == {"CHF": 33500}
    dentro.post("/documento/DOC-000002/pagato", data={"csrf": csrf(dentro), "scelta": "senza"})
    assert resta() == {"3", "4", "5"} and c.execute("SELECT pagato_si FROM documento WHERE id='DOC-000001'").fetchone()[0] == 1


def test_un_sollecito_non_paga_le_altre_rate_uguali(c, metti):
    k = {"mittente": "Rata Prova", "importo": 50}
    metti(1, data="2026-01-10", scadenza="2026-02-10", **k), metti(2, data="2026-02-10", scadenza="2026-03-10", **k)
    metti(3, tipo="Richiamo", data="2026-02-20", scadenza="2026-02-28", **k), metti(4, tipo="Richiamo", data="2026-03-20", scadenza="2026-03-30", **k)
    q = lambda n: [x["id"][-1] for x in panoramica.stessa_fattura(c, c.execute("SELECT * FROM documento WHERE id=?", (f"DOC-00000{n}",)).fetchone())]
    assert q(1) == [] and q(2) == ["3", "4"] and q(4) == ["2", "3"]
    resta = lambda: [x["documento"][-1] for x in panoramica.agenda(c, date(2026, 4, 1), indietro=90)]
    assert resta() == ["1", "4"]
    c.execute("UPDATE documento SET pagato_si=1 WHERE id='DOC-000002'")
    assert resta() == ["1"]


def test_spesa_in_comune_conta_solo_la_propria_parte(dentro, app):
    oggi = date.today()
    k = {"importo": 200, "data": str(oggi), "scadenza": str(oggi + timedelta(9)), "fiscale": True, "anno_fiscale": oggi.year, "voce_fiscale": "Lavori"}
    manda(dentro, scheda(1, testo="1", quota=100.5, paga_altro=True, **k), pdf("1"))
    manda(dentro, scheda(2, testo="2", **k | {"mittente": "Altra Azienda", "importo": 80}), pdf("2"))
    c = app.state.c
    totale = lambda: costi.totali(costi.righe(c), oggi.year)["CHF"]["totale"]
    assert totale() == 18050 == panoramica.soldi(c)["totale"]
    assert [x["documento"] for x in panoramica.agenda(c)] == ["DOC-000002"]
    assert "la tua parte" in dentro.get("/documenti").text and "Nelle spese e nelle imposte conta solo la tua parte" in dentro.get("/documento/DOC-000001").text
    fai = lambda **d: dentro.post("/documento/DOC-000001/quota", data={"csrf": csrf(dentro), **d})
    fai(parte="250")
    assert totale() == 18050  # più dell'importo: rifiutata
    fai(parte="60,00")
    assert totale() == 14000 and len(panoramica.agenda(c)) == 2
    manda(dentro, scheda(1, testo="1", quota=100, paga_altro=True, titolo="Altro", **k))
    assert totale() == 14000  # una scelta fatta a mano resta
    fai(altro="si")
    assert totale() == 8000 and costi.conta(c.execute("SELECT * FROM documento WHERE id='DOC-000001'").fetchone()) == "da_confermare"


def test_parte_da_scrivere(dentro, app):
    """La paga un altro e la mia parte non si sa: non conta da nessuna parte e la pagina delle spese dice dove scriverla."""
    oggi = date.today()
    c = app.state.c
    from test_imposte_panoramica import REGOLE
    imposte.ricevi_regole(c, REGOLE | {"anno": oggi.year})
    voce = imposte.regole(c, oggi.year)["voci"][0]["nome"]
    manda(dentro, scheda(1, paga_altro=True, data=str(oggi), fiscale=True, anno_fiscale=oggi.year, voce_fiscale=voce), pdf())
    fai = lambda azione, **d: dentro.post(f"/documento/DOC-000001/{azione}", data={"csrf": csrf(dentro), **d})
    lavori = lambda: next(v for v in imposte.dossier(c, oggi.year)["voci"] if v["documenti"])["totali"].get("CHF", 0)
    assert "Manca la tua parte" in dentro.get("/costi").text and "finché manca" in dentro.get("/documento/DOC-000001").text
    fai("costo", scelta="si")
    assert lavori() == 0 and costi.totali(costi.righe(c), oggi.year) == {}
    fai("quota", parte="100", altro="si")
    assert lavori() == 10000 and "Manca la tua parte" not in dentro.get("/costi").text
    fai("costo", scelta="no")
    assert "ma questa spesa non è contata" in dentro.get("/documento/DOC-000001").text


def test_fattura_e_sollecito(c, metti):
    oggi = date(2026, 12, 23)
    k = {"mittente": "Ditta Prova SA", "importo": 90}
    metti(1, data="2026-10-20", scadenza="2026-12-01", **k)
    metti(2, data="2026-12-10", scadenza=None, tipo="Richiamo", **k)
    assert [x["documento"] for x in panoramica.agenda(c, oggi)] == ["DOC-000001"]  # il sollecito senza scadenza non la nasconde
    c.execute("UPDATE documento SET scadenza='2026-12-30' WHERE id='DOC-000002'")
    assert [x["documento"] for x in panoramica.agenda(c, oggi)] == ["DOC-000002"]
    c.execute("UPDATE documento SET paga_altro=1 WHERE id='DOC-000001'")
    assert not panoramica.agenda(c, oggi)


def test_un_movimento_salda_una_fattura_sola(c, metti):
    k = {"mittente": "Ditta Prova SA", "importo": 90, "scadenza": None}
    a, b = metti(1, data="2026-11-10", **k), metti(2, data="2026-12-10", **k)
    c.execute("INSERT INTO conto(nome) VALUES('x')")
    muovi = lambda g: c.execute("INSERT INTO movimento(conto,data,descrizione,esercente,importo_cent,valuta,impronta) VALUES(1,?,'Ditta Prova SA','ditta',9000,'CHF',?)", (g, g))
    muovi("2026-12-12")
    assert panoramica.pagamento(c, a)["data"] == "2026-12-12" and panoramica.pagamento(c, b) is None
    muovi("2027-01-08")
    assert imposte.anno_pagato(c, b) == 2027
    c.execute("UPDATE documento SET pagato='2026-11-20', pagato_si=1 WHERE id='DOC-000001'")  # pagata con un altro conto
    assert panoramica.pagamento(c, b)["data"] == "2026-12-12"


def test_i_codici_restano_protetti(arc, metti):
    prendi = lambda: arc.prendi("DOC-000001")["sensibile"]
    metti(1, sensibile=True)
    arc.sposta("DOC-000001", "Casa", "Lavori e manutenzione")
    assert prendi() == 1
    m = scheda(1, testo="1", sensibile=False, categoria="Lavori e manutenzione")
    arc.importa(m, None)
    assert prendi() == 1


def test_scelta_fatta_durante_un_invio(arc, c, metti, pl):
    metti(1, quota=100)
    vera = pl.nuova_versione

    def lenta(*a):
        c.execute("UPDATE documento SET quota_cent=6000, quota_mano=1, pagato_si=1, pagato_mano=1 WHERE id='DOC-000001'")
        vera(*a)
    pl.nuova_versione = lenta
    arc.importa(scheda(1, testo="nuovo", quota=100, pagato=None), pdf("nuovo"))
    d = arc.prendi("DOC-000001")
    assert (d["quota_cent"], d["pagato_si"]) == (6000, 1)


def test_indirizzi_strani_non_rompono(dentro):
    manda(dentro, scheda(1, scadenza="9999-12-31"), pdf())
    for p in ("/costi?anno=²", "/imposte?anno=99999999999999999999", "/registro?da=99999999999999999999", "/documenti?da=99999999999999999999", "/documento/DOC-000001"):
        assert dentro.get(p).status_code < 500, p
