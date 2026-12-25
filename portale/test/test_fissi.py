import re
from datetime import date, timedelta

import pytest
from conftest import scheda
from test_web import PC, app, csrf, dentro, fuori, manda  # noqa: F401

from conftest import pdf
from portale import fissi, movimenti, panoramica
from portale.archivio import Rifiutato

OGGI = date.today()


def voce(**k):
    return {"tipo": "Auto", "nome": "Skoda", "fornitore": "Prova Assicurazioni SA", "persona": "Mario Prova", "importo": 1200, "valuta": "CHF", "ogni": 12,
            "rinnovo": None, "preavviso": None, "polizza": "12.345.678", "copertura": None, "franchigia": None} | k


def doc(n=1, giorni=30):
    return {"id": f"DOC-{n:06d}", "data": (OGGI - timedelta(days=giorni)).isoformat()}


def tutte(c, dove="1=1"):
    return c.execute(f"SELECT * FROM fisso WHERE {dove} ORDER BY id").fetchall()


def test_documento_piu_recente_aggiorna_ma_non_tocca_le_correzioni(c):
    fissi.dal_documento(c, doc(1, 300), [voce()])
    fissi.dal_documento(c, doc(2, 10), [voce(persona="Prova Mario", polizza="12345678", importo=1250)])
    r, = tutte(c)
    assert (r["importo_cent"], r["persona"], r["stato"]) == (125000, "Mario Prova", "attivo")
    fissi.dal_documento(c, doc(3, 500), [voce(importo=999)])
    assert tutte(c)[0]["importo_cent"] == 125000
    fissi.modifica(c, r["id"], voce(importo="1'300.50", ogni=6, nome="Auto di famiglia"))
    fissi.dal_documento(c, doc(4, 1), [voce(importo=50, ogni=1, nome="Altro", franchigia=500)])
    r, = tutte(c)
    assert (r["importo_cent"], r["ogni"], r["nome"], r["franchigia_cent"]) == (130050, 6, "Auto di famiglia", 50000)
    assert c.execute("SELECT count(*) FROM fisso_documento").fetchone()[0] == 4


def test_eliminata_non_torna_e_vecchia_non_conta(c):
    fissi.dal_documento(c, doc(), [voce()])
    fissi.stato(c, 1, "eliminato")
    fissi.dal_documento(c, doc(2, 1), [voce(importo=1)])
    assert len(tutte(c)) == 1 and tutte(c)[0]["stato"] == "eliminato"
    fissi.dal_documento(c, doc(3, 1500), [voce(tipo="Moto", polizza=None)])
    assert tutte(c, "tipo='Moto'")[0]["stato"] == "finito"
    fissi.dal_documento(c, doc(4, 5), [voce(tipo="Moto", polizza=None)])
    assert tutte(c, "tipo='Moto'")[0]["stato"] == "attivo"
    assert fissi.elenco(c)[1] == {"CHF": 120000}


def test_persone_e_polizze_restano_separate(c):
    fissi.dal_documento(c, doc(), [voce(tipo="Cassa malati", persona=p, polizza="1", importo=i, ogni=1) for p, i in (("Mario Prova", 300), ("Anna Prova", 400))])
    fissi.dal_documento(c, doc(), [voce(), voce(polizza="999", nome="Seconda auto")])
    assert len(tutte(c)) == 4
    g, t, _ = fissi.elenco(c)
    assert list(g) == ["Anna Prova", "Mario Prova"] and t == {"CHF": 700 * 12 * 100 + 240000}


def test_cassa_malati_una_a_testa_e_righe_dello_stesso_documento(c):
    k = dict(tipo="Cassa malati", ogni=1)
    fissi.dal_documento(c, doc(1, 400), [voce(**k, fornitore="Vecchia", polizza="1", importo=300)])
    fissi.dal_documento(c, doc(2, 20), [voce(**k, fornitore="Nuova", polizza="2", importo=280)])
    r, = tutte(c)
    assert (r["fornitore"], r["importo_cent"], r["preavviso"]) == ("Nuova", 28000, 1) and r["rinnovo"].endswith("-12-31")
    due = [voce(tipo="Telefono", nome=n, polizza=p, importo=i, ogni=1) for n, p, i in (("Linea A", "11", 20), ("Linea B", "11", 50))]
    fissi.dal_documento(c, doc(3, 40), due)
    fissi.dal_documento(c, doc(4, 10), [v | {"polizza": "12", "importo": v["importo"] + 1} for v in reversed(due)])
    assert [(r["nome"], r["importo_cent"]) for r in tutte(c, "tipo='Telefono'")] == [("Linea A", 2100), ("Linea B", 5100)]


def test_rinnovo_e_disdetta():
    r = {"rinnovo": "2024-12-31", "preavviso": 3, "fine": None, "inizio": None}
    assert fissi.prossimo(r, date(2026, 5, 1)) == (date(2026, 12, 31), date(2026, 9, 30))
    assert fissi.prossimo(r, date(2026, 10, 1)) == (date(2027, 12, 31), date(2027, 9, 30))
    assert fissi.prossimo({"rinnovo": "2024-02-29", "preavviso": 0, "fine": None, "inizio": None}, date(2025, 1, 1))[0] == date(2025, 2, 28)
    assert fissi.prossimo({"rinnovo": "2027-02-28", "preavviso": 3, "fine": None, "inizio": None}, date(2026, 11, 1))[1] == date(2026, 11, 28)


@pytest.mark.parametrize("k", [{"tipo": "x"}, {"ogni": 5}, {"importo": "abc"}, {"importo": "nan"}, {"rinnovo": "31.12.2026"}, {"valuta": "€"}, {"preavviso": "99"}])
def test_dati_sbagliati_rifiutati(c, k):
    with pytest.raises(Rifiutato):
        fissi.aggiungi(c, voce(**k))


def test_testo_per_le_offerte_senza_dati_personali(c):
    n = fissi.aggiungi(c, voce(copertura="Casco totale per Mario, targa TI 123456, polizza 12345678, via Esempio 2, RC 100 milioni", franchigia=1000))
    t = fissi.testo_offerte(fissi.prendi(c, n))
    assert "Casco totale" in t and "1200.00" in t and "1000.00" in t
    assert not any(x in t for x in ("Mario", "Prova", "123456", "12.345", "Esempio"))


def test_csv_di_banche_diverse():
    a = "Conto;X\n\nData transazione;Descrizione;Importo;Valuta\n04.01.2026;NETFLIX.COM;18.90;CHF\n05.01.2026;Reso;-5.00;EUR\n06.01.2026;Bar;1'003,50;CHF"
    assert movimenti.leggi(a.encode("cp1252")) == [["2026-01-04", "NETFLIX.COM", 1890, "CHF"], ["2026-01-05", "Reso", -500, "EUR"], ["2026-01-06", "Bar", 100350, "CHF"]]
    b = '\ufeff"Buchungsdatum","Buchungstext","Betrag","Valuta"\n"2026-01-04","Miete","-1500.00","04.01.2026"\n"2026-01-05","Strom","-80.00","x"\n"2026-01-25","Lohn","6000.00","x"'
    assert [x[2] for x in movimenti.leggi(b.encode())] == [150000, 8000, -600000]
    d = "Datum;Text;Belastung;Gutschrift\n04.01.26;Kauf;12.00;\n05.01.26;Lohn;;100.00"
    assert [x[2] for x in movimenti.leggi(d.encode())] == [1200, -10000]
    with pytest.raises(Rifiutato):
        movimenti.leggi(b"ciao;mondo\n1;2")


def test_excel_e_camt():
    import io

    import openpyxl
    w = openpyxl.Workbook()
    for r in (["BancaStato"], ["Data operazione", "Data valuta", "Testo", "Addebito (CHF)", "Accredito (CHF)"], [date(2026, 1, 4), None, "Cassa", 12.5, None], ["05.01.2026", "", "Paga", None, 100]):
        w.active.append(r)
    b = io.BytesIO()
    w.save(b)
    assert movimenti.leggi(b.getvalue()) == [["2026-01-04", "Cassa", 1250, "CHF"], ["2026-01-05", "Paga", -10000, "CHF"]]
    voce_ = lambda i, s, extra: f'<Ntry><Amt Ccy="CHF">{i}</Amt><CdtDbtInd>{s}</CdtDbtInd><BookgDt><Dt>2026-02-03</Dt></BookgDt>{extra}</Ntry>'
    parte = lambda i, n: f'<TxDtls><Amt Ccy="CHF">{i}</Amt><CdtDbtInd>DBIT</CdtDbtInd><RltdPties><Cdtr><Pty><Nm>{n}</Nm></Pty></Cdtr></RltdPties></TxDtls>'
    x = ('<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"><BkToCstmrStmt><Stmt>'
         + voce_("30.00", "DBIT", f"<NtryDtls>{parte('10.00', 'Uno')}{parte('20.00', 'Due')}</NtryDtls>") + voce_("5.50", "CRDT", "<AddtlNtryInf>Paga</AddtlNtryInf>") + "</Stmt></BkToCstmrStmt></Document>")
    assert movimenti.leggi(x.encode()) == [["2026-02-03", "Uno", 1000, "CHF"], ["2026-02-03", "Due", 2000, "CHF"], ["2026-02-03", "Paga", -550, "CHF"]]
    for male in (b"PKrotto", b"<a", b"<!DOCTYPE x><a/>", b"<a/>"):
        with pytest.raises(Rifiutato):
            movimenti.leggi(male)


def test_carta_non_contata_due_volte(c):
    movimenti.importa(c, "Cembra Money Bank AG", "", [("2026-01-04", "NETFLIX.COM", 1890, "CHF"), ("2026-01-04", "BAR", 1890, "CHF")])
    assert movimenti.importa(c, "cembra", "", [("2026-01-04", "Netflix Amsterdam", 1890, "CHF"), ("2026-01-04", "Bar", 1890, "CHF")]) == 0
    movimenti.importa(c, "Banca Stato", "", mesi("ORDINE PERMANENTE CEMBRA MONEY BANK", 50000) + mesi("CEMBRA LEASING AUTO", 39900) + mesi("VISECA PAYMENT", 30000))
    movimenti.ricorrenti(c)
    assert [r["importo_cent"] for r in tutte(c)] == [39900]
    assert [r["nome"] for r in c.execute("SELECT nome FROM conto ORDER BY 1")] == ["BancaStato", "Cembra"]


def test_numeri_di_carta_nascosti():
    assert movimenti.nascondi_numeri("Carta 5555 4444 3333 1234 a CH93 0076 2011 6238 5295 7") == "Carta [carta 1234] a [conto]"
    assert movimenti.esercente("PAYPAL *SPOTIFY 35314369001") == "spotify" and movimenti.esercente("NETFLIX.COM 866-579") == "netflix"


def mesi(nome, cent, quanti=6, da=0):
    return [((OGGI - timedelta(days=30 * (i + da))).isoformat(), nome, cent, "CHF") for i in range(quanti)]


def test_ricorrenti(c):
    righe = mesi("NETFLIX.COM", 1890) + mesi("SPOTIFY", 1000, 3) + mesi("SPOTIFY", 1200, 3, 3) + mesi("PALESTRA", 5900, 3, 4) + mesi("APPLE.COM", 100) + mesi("APPLE.COM", 999)
    righe += [((OGGI - timedelta(days=g)).isoformat(), "COOP", 3000 + g * 90, "CHF") for g in (1, 4, 15, 40, 44, 61, 90)]
    assert movimenti.importa(c, "Visa", "Mario Prova", righe) == len(righe) and movimenti.importa(c, "Visa", "", righe[:9]) == 0
    fissi.dal_documento(c, doc(), [voce(tipo="Streaming e software", fornitore="Netflix", importo=18.9, ogni=1, polizza=None)])
    assert movimenti.ricorrenti(c) == 3
    assert [(r["nome"], r["importo_cent"], r["ogni"], r["persona"]) for r in tutte(c, "origine='movimenti'")] == [
        ("Spotify", 1000, 1, "Mario Prova"), ("Apple", 100, 1, "Mario Prova"), ("Apple", 999, 1, "Mario Prova")]
    assert c.execute("SELECT count(*) FROM movimento WHERE fisso=1").fetchone()[0] == 6
    fissi.stato(c, 2, "eliminato")
    movimenti.importa(c, "Visa", "", [((OGGI + timedelta(days=30)).isoformat(), "SPOTIFY", 1000, "CHF")])
    assert movimenti.ricorrenti(c) == 0 and tutte(c, "id=2")[0]["stato"] == "eliminato"
    movimenti.capito(c, 3, "Streaming e software", "Apple iCloud")
    assert tutte(c, "id=3")[0]["nome"] == "Apple iCloud" and {x["id"] for x in movimenti.da_capire(c)} == {4}


def test_dopo_un_cambio_di_prezzo_vale_l_ultimo_pagamento(c):
    # Due pagamenti nello stesso giorno separano i prezzi in due gruppi: quello più caro è il più vecchio.
    movimenti.importa(c, "Banca", "Mario Prova", mesi("TELEFONIA PROVA", 6000, 4) + mesi("TELEFONIA PROVA", 7500, 8, 3))
    for _ in range(2):
        movimenti.ricorrenti(c)
        assert [r["importo_cent"] for r in tutte(c, "origine='movimenti'")] == [6000]


def test_pagine_e_giro_dal_pc(dentro, app):  # noqa: F811
    manda(dentro, scheda(1, tipo="Polizza", area="Assicurazioni", categoria="Veicoli"), pdf())
    manda(dentro, scheda(2, testo="b", tipo="Fattura", area="Veicoli e mobilità", categoria="Veicoli"), pdf("b"))
    assert dentro.get("/api/pc/fissi", headers=PC).json()["documenti"] == ["DOC-000001"]
    r = dentro.post("/api/pc/fissi/DOC-000001", headers=PC, json={"voci": [voce(nome="<b>x</b>"), voce(tipo="no")]}).json()
    assert r == {"nuove": 1, "aggiornate": 0, "scartate": 1} and dentro.get("/api/pc/fissi", headers=PC).json()["documenti"] == []
    t = csrf(dentro)
    p = dentro.get("/fissi").text
    assert "&lt;b&gt;x" in p and "Mario Prova" in p and "Da controllare" in p and "1’200.00" in p
    modulo = {k: v for k, v in voce(nome="Auto", importo="900").items() if v is not None} | {"csrf": t}
    assert dentro.post("/fissi/1/salva", data=modulo).status_code == 303
    assert "900.00" in dentro.get("/fissi/1").text and dentro.get("/fissi/9").status_code == 404
    csv = "Data;Descrizione;Importo\n" + "\n".join(f"{d};{n};{i / 100:.2f}" for d, n, i, _ in mesi("NETFLIX", 1890))
    dentro.post("/movimenti", data={"csrf": t, "conto": "Visa", "persona": "Anna"}, files={"file": ("a.csv", csv)})
    dentro.post("/movimenti/verso", data={"csrf": t, "scelta": "giusto"})
    assert "Netflix" in dentro.get("/fissi").text and "Netflix" in dentro.get("/movimenti").text
    dentro.post("/api/pc/estratto/DOC-000002", headers=PC, json={"persona": None, "movimenti": [
        {"data": "2026-01-01", "descrizione": "Stipendio", "importo": 10, "valuta": "CHF", "entrata": True}]})
    assert app.state.c.execute("SELECT importo_cent FROM movimento WHERE documento='DOC-000002'").fetchone()[0] == -1000
    assert dentro.post("/fissi/1/elimina", data={"csrf": t}).status_code == 303 and "Eliminate, 1" in dentro.get("/fissi").text
    assert dentro.post("/fissi", data={"tipo": "Auto"}).status_code == 403


def test_agenti_vedono_solo_le_spese_dei_documenti_permessi(c, metti):
    from portale import strumenti

    class S:
        medici, aree, nota = False, {"Assicurazioni"}, lambda *a, **k: None

        def visibili(self):
            return c.execute("SELECT * FROM documento WHERE id='DOC-000001'").fetchall()

    s = S()
    s.c = c
    metti(1), metti(2)
    fissi.dal_documento(c, doc(1), [voce()])
    fissi.dal_documento(c, doc(2), [voce(tipo="Cassa malati", polizza=None)])
    fissi.aggiungi(c, voce(tipo="Telefono"))
    r = strumenti.spese_fisse(s)
    assert [v["tipo"] for v in r["voci"]] == ["Auto"] and r["totale_annuo"]["assicurazioni"] == {"CHF": 1200} and "12.345.678" not in str(r)
    s.aree = {"Finanze"}
    assert "Telefono" in [v["tipo"] for v in strumenti.spese_fisse(s)["voci"]]


def test_il_pc_tiene_solo_cio_che_e_scritto():
    import test_pc  # noqa: F401
    from fissi import _pezzi, movimenti as estratto, voci
    testo = "Anna Prova\nPolizza 12.34\nPremio annuo CHF 1'184.60\nTotale"
    grezze = [voce(persona="Anna Prova", polizza="1234", importo=1184.6, franchigia=300), voce(persona="Luca Finto", polizza="777", importo=5), voce(ogni=None, importo=1184.6)]
    a, b, d = voci(testo, [], ["Auto"], lambda *x: {"voci": grezze}, lambda x: x)
    assert (a["importo"], a["franchigia"], a["polizza"]) == (1184.6, None, "1234") and (b["importo"], b["persona"], b["polizza"]) == (None, None, None) and d["importo"] is None
    m = {"data": "2026-01-01", "descrizione": "x", "importo": 12.5, "valuta": "CHF", "entrata": False}
    assert len(estratto(["pagina 12.50", "senza numeri"], lambda *x: {"movimenti": [dict(m), m | {"importo": 99}]}, lambda x: x)) == 1
    assert len(_pezzi("\n".join(map(str, range(100))))) == 3


def test_anno_della_scadenza_preso_dal_testo():
    from fissi import data_scritta
    testo = "Contratto dal 01.07.2024 al 30.06.2029, fattura del 3.2.26"
    assert data_scritta("2025-06-30", testo) == "2029-06-30"
    assert data_scritta("2024-07-01", testo) == "2024-07-01"
    assert data_scritta("2026-02-03", testo) == "2026-02-03"
    assert data_scritta("2027-12-31", testo) == "2027-12-31" and data_scritta(None, testo) is None


def test_carta_di_uno_e_contratto_di_un_altro_sono_la_stessa_spesa(c):
    n = fissi.aggiungi(c, {"tipo": "Altro costo fisso", "nome": "Telefonia finta", "fornitore": "Telefonia finta", "persona": "Mario Prova", "importo_cent": 4990,
                           "valuta": "CHF", "ogni": 1}, "movimenti", esercente="telefonia finta")
    tel = dict(tipo="Telefono", fornitore="Telefonia Finta SA", ogni=1, polizza=None)
    fissi.dal_documento(c, doc(1), [voce(**tel, nome="Swiss L", persona="Anna Prova", importo=49.9), voce(**tel, nome="Swiss M", persona="Luca Prova", importo=49.9)])
    a, b = tutte(c)
    assert (a["id"], a["persona"], a["tipo"], a["capito"]) == (n, "Anna Prova", "Telefono", 1) and b["persona"] == "Luca Prova"


def test_un_prezzo_scritto_una_volta_non_vale_due_volte():
    from fissi import prezzo_unico
    p = lambda *q: [dict(tipo=t, persona="Mario", importo=i) for t, i in q]
    assert len(prezzo_unico(p(("Protezione giuridica", 249), ("Protezione giuridica", 249)), "Premio annuo CHF 249.00")) == 1
    assert [x["importo"] for x in prezzo_unico(p(("Casa", 312), ("Mobilia domestica", 312)), "Totale CHF 312.00")] == [None, None]
    assert [x["importo"] for x in prezzo_unico(p(("Telefono", 1020), ("Telefono", 1020)), "Mario 1'020.00\nAnna 1'020.-")] == [1020, 1020]
    assert len(prezzo_unico(p(("Casa", None), ("Casa", None)), "")) == 2


def test_fatture_aperte_e_totali_per_persona(c, metti):
    from portale import strumenti
    for n, quando in ((1, -18), (2, 10), (3, -400)):
        metti(n)
        c.execute("UPDATE documento SET tipo='Fattura', scadenza=? WHERE id=?", ((OGGI + timedelta(days=quando)).isoformat(), f"DOC-{n:06d}"))
    s = strumenti.SessioneLocale(c, None, "prova")
    assert [x["giorni_alla_scadenza"] for x in strumenti.fatture_da_pagare(s)["fatture"]] == [-18, 10]
    c.execute("UPDATE documento SET pagato='2026-01-01', pagato_si=1 WHERE id='DOC-000001'")
    assert len(strumenti.fatture_da_pagare(s)["fatture"]) == 1
    fissi.aggiungi(c, voce(persona="Mario Prova")), fissi.aggiungi(c, voce(persona="", importo=100))
    assert strumenti.spese_fisse(s)["totale_annuo_per_persona"] == {"Mario Prova": {"assicurazioni": {"CHF": 1200}}, "tutta la famiglia": {"assicurazioni": {"CHF": 100}}}


def test_una_voce_disdetta_non_chiede_la_disdetta_e_finisce_da_sola(c, metti):
    from portale import panoramica
    g = lambda n: (OGGI + timedelta(days=n)).isoformat()
    n = fissi.aggiungi(c, voce(rinnovo=g(80), preavviso=1))
    assert [x["genere"] for x in panoramica.agenda(c)] == ["Ultimo giorno per disdire"]
    fissi.modifica(c, n, voce(rinnovo=g(80), preavviso=1, fine=g(80)))
    assert [(x["genere"], x["data"]) for x in panoramica.agenda(c)] == [("Finisce, già disdetta", g(80))]
    gruppi, totali, disdette = fissi.elenco(c)
    assert gruppi and totali and not disdette
    assert not panoramica.agenda(c, OGGI + timedelta(days=81)) and fissi.prendi(c, n)["stato"] == "finito"
    fissi.stato(c, n, "attivo")
    assert fissi.prendi(c, n)["fine"] is None


def test_senza_nuove_ricevute_la_spesa_fissa_resta_attiva(c, metti):
    n = fissi.aggiungi(c, voce())
    c.execute("UPDATE fisso SET origine='documento', controllato=0 WHERE id=?", (n,))
    metti(1, data="2020-01-01")
    c.execute("INSERT INTO fisso_documento VALUES(?,?,?,?,?)", (n, "DOC-000001", "2020-01-01", 100, 1))
    assert fissi.elenco(c)[0] and fissi.prendi(c, n)["stato"] == "attivo"


def test_verso_dei_movimenti_si_conferma(dentro, app):
    """Più entrate che uscite in una sola colonna: il portale non indovina, chiede."""
    c, t = app.state.c, csrf(dentro)
    f = b"Data;Descrizione;Importo\n04.01.2026;Stipendio;5000.00\n05.01.2026;Regalo;100.00\n06.01.2026;Affitto 4111 1111 1111 1234;-1500.00\n"
    carica = lambda dati=f: dentro.post("/movimenti", data={"csrf": t, "conto": "Conto prova"}, files={"file": ("a.csv", dati)}).headers["location"]
    decidi = lambda s: dentro.post("/movimenti/verso", data={"csrf": t, "scelta": s})
    tutti = lambda: [r[0] for r in c.execute("SELECT importo_cent FROM movimento ORDER BY data")]
    assert carica() == "/movimenti/verso" and not tutti()
    pagina = dentro.get("/movimenti/verso").text
    assert "Stipendio" in pagina and "4111" not in pagina
    decidi("annulla")
    assert not tutti() and dentro.get("/movimenti/verso").status_code == 303
    carica()
    decidi("scambia")
    assert tutti() == [-500000, -10000, 150000]
    decidi("giusto")
    assert len(tutti()) == 3  # niente da confermare due volte
    assert carica(b"Data;Descrizione;Addebito;Accredito\n07.01.2026;Paga;;10.00\n") != "/movimenti/verso" and tutti()[-1] == -1000


def test_copia_caricata_o_no(dentro):
    for dati, frase in ((None, "non so se è già caricata"), ({"attesa": 0}, "già caricata su OneDrive"), ({"attesa": 3}, "deve ancora caricare 3 file")):
        assert dentro.post("/api/pc/copia", headers=PC, json=dati).status_code == 200
        assert frase in dentro.get("/").text


def test_promemoria(dentro, app):
    t = csrf(dentro)
    fra = lambda n: (date.today() + timedelta(days=n)).isoformat()
    aggiungi = lambda d, x="Scegliere l'assicurazione": dentro.post("/scadenze", data={"csrf": t, "data": d, "testo": x})
    aggiungi(fra(-1)), aggiungi("domani"), aggiungi(fra(5), "  ")
    assert app.state.c.execute("SELECT count(*) FROM promemoria").fetchone()[0] == 0
    aggiungi(fra(5))
    manda(dentro, scheda(1), pdf())  # senza documenti la panoramica spiega solo come iniziare
    assert all("Scegliere l&#39;assicurazione" in dentro.get(p).text for p in ("/", "/scadenze")) and dentro.get("/persone").status_code == 200
    app.state.c.execute("UPDATE promemoria SET data=?", (fra(-500),))
    assert "Scegliere" in dentro.get("/scadenze").text  # anche in ritardo resta finché non è fatto
    dentro.post("/scadenze/1/fatto", data={"csrf": t})
    assert "Scegliere" not in dentro.get("/scadenze").text


def test_una_spesa_futura_si_vede_ma_non_conta(app, dentro):  # noqa: F811
    c, tra = app.state.c, (date.today() + timedelta(days=40)).isoformat()
    base = {"tipo": "Cassa malati", "fornitore": "Cassa Prova", "importo": "100", "ogni": 1}
    fissi.aggiungi(c, base | {"nome": "Di oggi"})
    n = fissi.aggiungi(c, base | {"nome": "Di domani", "inizio": tra, "rinnovo": f"{date.today().year - 1}-12-31", "preavviso": 1})
    gruppi, totali, _ = fissi.elenco(c)
    assert totali == {"CHF": 120000} and [v["futura"] for v in gruppi[""]["assicurazioni"]] == [True, False]
    assert fissi.prossimo(fissi.prendi(c, n))[1].isoformat() > tra  # nessuna disdetta prima di cominciare
    assert "non ancora contata" in dentro.get("/fissi").text and "Fino ad allora non entra nei totali" in dentro.get(f"/fissi/{n}").text
    c.execute("UPDATE fisso SET inizio=? WHERE id=?", (date.today().isoformat(), n))
    assert fissi.elenco(c)[1] == {"CHF": 240000}


def test_il_pagamento_chiede_sempre_la_data(app, dentro, pl):  # noqa: F811
    from portale.archivio import Archivio
    c, a, oggi = app.state.c, Archivio(app.state.c, pl), date.today()
    for i, giorni in enumerate((60, 5), 1):
        a.importa(scheda(i, testo=str(i), tipo="Fattura", mittente=f"Ditta{i}", scadenza=(oggi - timedelta(days=giorni)).isoformat(), pagato=None), pdf(str(i)))
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/").text)[1]
    paga = lambda i, **d: dentro.post(f"/documento/DOC-00000{i}/pagato", data={"csrf": k} | d).headers["location"]
    stato = lambda i: tuple(c.execute("SELECT pagato, pagato_si FROM documento WHERE id=?", (f"DOC-00000{i}",)).fetchone())
    for i in (1, 2):  # mai la data di oggi senza dirlo
        assert paga(i) == f"/documento/DOC-00000{i}#pagamento" and stato(i) == (None, 0)
    t = dentro.get("/documento/DOC-000001").text
    assert "Data del pagamento" in t and "Non ricordo la data" in t and "conta l&#39;anno del pagamento" in t.replace("conta l'anno", "conta l&#39;anno")
    paga(1, scelta="senza")
    assert stato(1) == (None, 1)
    paga(1, quando="2020-01-02")
    assert stato(1) == ("2020-01-02", 1)
    paga(1, scelta="senza", quando="2020-01-02")  # la data si può anche togliere
    assert stato(1) == (None, 1)
    paga(2, scelta="oggi")
    assert stato(2) == (oggi.isoformat(), 1)
    dentro.post("/documento/DOC-000002/cestina", data={"csrf": k})
    assert tuple(c.execute("SELECT chi, azione, documento FROM registro ORDER BY id DESC").fetchone()) == ("Tu", "spostato nel cestino", "DOC-000002")


def test_un_rinnovo_non_fa_ricominciare_una_voce(c):
    fissi.dal_documento(c, doc(1, 300), [voce()])
    fissi.dal_documento(c, doc(2, 5), [voce(importo=1250, inizio=(OGGI + timedelta(days=60)).isoformat())])
    r, = tutte(c)
    assert r["inizio"] is None and not fissi.futura(r) and r["importo_cent"] == 125000


def test_il_sussidio_si_toglie_e_il_prezzo_nuovo_subentra_da_solo(app, dentro):  # noqa: F811
    c = app.state.c
    fine, inizio = OGGI + timedelta(days=5), OGGI + timedelta(days=6)
    base = {"tipo": "Cassa malati", "nome": "Base", "fornitore": "Cassa Prova", "persona": "Mario Prova", "ogni": 1}
    n = fissi.aggiungi(c, base | {"importo": "400", "sussidio": "150", "fine": fine.isoformat()})
    fissi.aggiungi(c, base | {"importo": "500", "sussidio": "120", "inizio": inizio.isoformat()})
    assert fissi.elenco(c)[1] == {"CHF": 300000} and not [x for x in panoramica.agenda(c) if x["genere"].startswith("Finisce")]
    pagina, elenco = dentro.get(f"/fissi/{n}").text, dentro.get("/fissi").text
    assert "di sussidio: da pagare" in pagina and 'name="sussidio"' in pagina and "poi cambia il prezzo" in elenco and "Già disdetta, finisce il" not in elenco.split("Aggiungi una voce")[0]
    assert "4800.00 all'anno, prima del sussidio" in fissi.testo_offerte(fissi.prendi(c, n))
    fissi.chiudi_disdette(c, inizio)
    assert [(fissi.annuo(r), fissi.futura(r, inizio)) for r in tutte(c, "stato='attivo'")] == [(456000, False)]
    fissi.modifica(c, n, base | {"importo": "100", "sussidio": "130"})
    assert fissi.annuo(fissi.prendi(c, n)) == -36000


def test_servizi_diversi_dello_stesso_fornitore_restano_separati(c):
    tassa = lambda n, giorni, nome, importo, titolo, tipo="Tasse ricorrenti": fissi.dal_documento(c, doc(n, giorni) | {"titolo": titolo}, [voce(tipo=tipo, nome=nome, fornitore="Comune di Provaluna", persona=None, polizza=None, importo=importo)])
    tassa(1, 700, "Tassa rifiuti", 90, "Tassa rifiuti, primo anno")
    tassa(2, 600, "Uso delle canalizzazioni", 210, "Canalizzazioni, primo anno")
    tassa(3, 300, "Tassa raccolta rifiuti", 95, "Tassa rifiuti, secondo anno")
    tassa(4, 200, "Tassa di utilizzo", 220, "Uso delle canalizzazioni, secondo anno")
    acqua = lambda *x: tassa(*x, tipo="Energia e acqua")
    acqua(5, 500, "Acqua potabile", 300, "Acqua potabile, tassa base"), acqua(6, 400, "Acqua potabile", 80, "Acqua potabile, consumo")
    acqua(7, 150, "Acqua potabile", 310, "Acqua potabile, secondo anno"), acqua(8, 100, "Consumo di acqua potabile", 85, "Fattura")
    legati = [([x[0][-1] for x in c.execute("SELECT documento FROM fisso_documento WHERE fisso=? ORDER BY documento", (r["id"],))], r["importo_cent"]) for r in tutte(c)]
    assert legati == [(["1", "3"], 9500), (["2", "4"], 22000), (["5", "7"], 31000), (["6", "8"], 8500)]


def test_un_nome_che_non_dice_il_servizio_si_unisce_come_prima(c):
    for n, nome in ((1, "Bolletta di casa"), (2, "Elettricità"), (3, "Consumi")):
        fissi.dal_documento(c, doc(n, 90 - n), [voce(tipo="Energia e acqua", nome=nome, fornitore="Luce Prova SA", persona=None, polizza=str(n), ogni=3)])
    assert len(tutte(c)) == 1
    assert fissi.servizio("Acqua e canalizzazioni") == "" and fissi.servizio("Acqua potabile: tassa base e consumo") == "Acqua potabile"


def test_di_una_spesa_divisa_conta_solo_la_propria_parte(app, dentro):  # noqa: F811
    c = app.state.c
    for n, data, importo, quota in ((971, "2025-03-01", 40000, 10000), (972, "2026-03-01", 60000, None)):
        c.execute("INSERT INTO documento(id, titolo, data, tipo, area, categoria, stato, importo_cent, valuta, quota_cent, aggiunto, modificato) VALUES(?,?,?,'Fattura','Casa','Casa e responsabilità civile','archiviato',?,'CHF',?,'2026-01-01','2026-01-01')", (f"DOC-{n:06d}", f"Prova {n}", data, importo, quota))
        fissi.dal_documento(c, {"id": f"DOC-{n:06d}", "data": data}, [voce(tipo="Casa", nome="Stabile di prova", polizza="77.1", importo=importo / 100)])
    r, = tutte(c)
    assert fissi.parti(c) == {r["id"]: (10000, 40000, True)}  # l'ultima non è ancora divisa: stessa proporzione, stimata
    gruppi, totali, _ = fissi.elenco(c)
    assert totali == {"CHF": 15000} and (fissi.annuo(r), fissi.annuo_mio(r, fissi.parti(c))) == (60000, 15000)
    c.execute("UPDATE documento SET quota_cent=20000 WHERE id='DOC-000972'")
    assert fissi.parti(c) == {r["id"]: (20000, 60000, False)} and fissi.elenco(c)[1] == {"CHF": 20000}
    elenco, pagina = dentro.get("/fissi").text, dentro.get(f"/fissi/{r['id']}").text
    assert "Fattura intera" in elenco and "È la tua parte" in pagina and "33%" in pagina
    c.execute("UPDATE documento SET quota_cent=60000 WHERE id='DOC-000972'")
    assert not fissi.parti(c) and fissi.elenco(c)[1] == {"CHF": 60000} and "Fattura intera" not in dentro.get("/fissi").text
