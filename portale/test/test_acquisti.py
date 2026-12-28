"""Ogni spesa conta una volta sola, dal suo documento o dal movimento. Nomi, date e importi sono inventati."""
import re
import json

import pytest
from test_solleciti import c, doc, riga, totale  # noqa: F401
from test_web import app, dentro, fuori  # noqa: F401

from portale import acquisti, costi, db, impostazioni, movimenti, panoramica
from portale.archivio import Rifiutato

G = "2026-03-10"
stati = lambda c: {m["descrizione"]: m["esito"] for m in c.execute("SELECT * FROM movimento")}
n = lambda c, testo: c.execute("SELECT id FROM movimento WHERE descrizione=?", (testo,)).fetchone()[0]


def conto(c, *righe, nome="Conto Finto"):
    movimenti.importa(c, nome, "", [(g, t, round(x * 100), "CHF") for g, t, x in righe])


def test_non_sono_spese(c):  # noqa: F811
    conto(c, (G, "LSV Viseca Payment Services", 400), (G, "Mastercard Finta marzo", 300), (G, "Prelievo ATM Paese", 100), (G, "LSV TWI1W TWINT AG", 40), (G, "Revolut*1234", 50), (G, "Stipendio Ditta Finta", -5000),
          (G, "Ricarica auto Colonnina Finta", 12), (G, "Acquisto Visa Debit Panetteria Finta", 8), (G, "Leasing Cembra auto", 200))
    s = stati(c)
    assert [s[k] for k in ("LSV Viseca Payment Services", "Mastercard Finta marzo", "Prelievo ATM Paese", "LSV TWI1W TWINT AG", "Revolut*1234", "Stipendio Ditta Finta")] == ["carta", "carta", "contanti", "giro", "giro", "entrata"]
    assert totale(c) == 22000  # colonnina, panetteria e leasing sono spese
    assert acquisti.senza_dettaglio(acquisti.righe(c)) == {"CHF": 19000}


def test_fattura_e_movimento_contano_una_volta(c, doc):  # noqa: F811
    doc(1, importo=123.45, data="2026-02-20", mittente="Idraulico Finto SA")
    conto(c, (G, "IDRAULICO FINTO SA 6500", 123.45), (G, "Idraulico Finto SA", 77))
    assert totale(c) == 12345 + 7700 and stati(c)["IDRAULICO FINTO SA 6500"] == "documento"
    assert acquisti.di(c, "DOC-000001")[0]["importo_cent"] == 12345 and panoramica.pagamento(c, riga(c, 1))["data"] == G
    c.execute("UPDATE documento SET stato='cestino'")
    acquisti.collega(c)
    assert totale(c) == 20045  # senza la fattura resta il movimento


def test_un_addebito_paga_piu_fatture(c, doc):  # noqa: F811
    for i, x in enumerate((30, 45.5, 60), 1):
        doc(i, importo=x, data=f"2026-02-{10 + i}", mittente="Cassa Inventata")
    conto(c, (G, "Cassa Inventata addebito", 105.5))
    assert totale(c) == 13550 and json.loads(c.execute("SELECT documenti FROM movimento").fetchone()[0]) == ["DOC-000002", "DOC-000003"]
    assert panoramica.pagamento(c, riga(c, 2)) and panoramica.pagamento(c, riga(c, 3)) and not panoramica.pagamento(c, riga(c, 1))


def test_intermediario(c, doc):  # noqa: F811
    """Chi incassa per il negozio ha un altro nome: due importi non tondi uguali a due sue fatture tolgono il dubbio, uno solo no."""
    doc(1, importo=61.35, data="2026-03-01", mittente="Negozio Finto")
    conto(c, (G, "Incassi Riuniti AG", 61.35))
    assert stati(c)["Incassi Riuniti AG"] == "forse" and totale(c) == 6135
    doc(2, importo=18.2, data="2026-03-02", mittente="Negozio Finto")
    conto(c, ("2026-03-11", "Incassi Riuniti AG Zurigo", 18.2))
    assert set(stati(c).values()) == {"documento"} and totale(c) == 7955


def test_dubbio_e_risposte(c, dentro, doc):  # noqa: F811
    doc(1, "Scontrino", 118, G, mittente="Elettro Finta")
    conto(c, (G, "elettro finta", 95), ("2026-03-01", "Affitti Inventati", 900), ("2026-03-20", "Affitti Inventati", -250))
    assert totale(c) == 11800 + 90000 and len(acquisti.dubbi(c)) == 2
    assert next(k for k, *_, dove in panoramica.da_controllare(c) if dove == "/controllare#movimenti")
    assert "Vai alle domande" in dentro.get("/costi?anno=2026").text
    t = dentro.get("/controllare").text.replace("&#39;", "'")
    assert "Movimenti da abbinare" in t and "È la spesa di questo documento?" in t and "È il rimborso di una spesa?" in t
    a, b = n(c, "elettro finta"), c.execute("SELECT id FROM movimento WHERE importo_cent<0").fetchone()[0]
    acquisti.scegli(c, b, "conta")
    assert totale(c) == 11800 + 65000
    acquisti.scegli(c, a, "DOC-000001")
    assert totale(c) == 76800 and not acquisti.dubbi(c)
    acquisti.scegli(c, a, "conta")
    assert totale(c) == 86300
    acquisti.scegli(c, a, "")
    assert len(acquisti.dubbi(c)) == 1
    with pytest.raises(Rifiutato):
        acquisti.scegli(c, a, "DOC-999999")
    for i in (a, b):
        assert dentro.get(f"/movimento/{i}").status_code == 200
    assert dentro.get("/movimento/9999").status_code == 404


def test_rimborso_sulla_carta(c):  # noqa: F811
    conto(c, (G, "Scarpe Finte", 90), ("2026-03-20", "Scarpe Finte", -90), ("2026-03-21", "Pagamento ricevuto, grazie", -500), nome="Carta Visa")
    assert totale(c) == 0 and stati(c)["Pagamento ricevuto, grazie"] == "carta"


def test_si_puo_spegnere(c, doc):  # noqa: F811
    conto(c, (G, "Bar Finto", 12))
    assert totale(c) == 1200
    impostazioni.cambia(c, "movimenti_spese", impostazioni.NO)
    acquisti.collega(c)
    assert totale(c) == 0 and not acquisti.dubbi(c)


def test_pagine(c, dentro, doc):  # noqa: F811
    doc(1, importo=50, data="2026-03-02", mittente="Assicura Finta", area="Previdenza", categoria="Terzo pilastro")
    conto(c, (G, "Assicura Finta", 70), (G, "Prelievo ATM Paese", 100), (G, "Bar Finto", 12))
    g = costi.totali(acquisti.spese(c), 2026)["CHF"]["categorie"]
    assert g == {"Previdenza / Risparmio, terzo pilastro": 12000, "Carte e conti / Senza documento": 1200}
    t = dentro.get("/costi?anno=2026").text
    assert re.search(r"82\.00 da <a [^>]*>movimenti", t) and "100.00 sono usciti in" in t and "I movimenti ci sono solo per Conto Finto" in t and "Mesi con i movimenti" in t
    assert "2 movimenti senza documento" in dentro.get("/costi?anno=2026&mese=3").text
    assert "Prelievo ATM" in (s := dentro.get("/movimenti?anno=2026&solo=senza").text) and "Bar Finto" not in s
    assert dentro.get("/").status_code == 200 and dentro.get("/persone").status_code == 200


def test_una_parola_in_comune_non_basta(c, doc):  # noqa: F811
    doc(1, importo=3000, data="2026-02-01", mittente="Intonaci Giardino Sagl", titolo="Saldo dopo l'acconto")
    conto(c, (G, "Pizzeria Giardino", 24))
    assert stati(c)["Pizzeria Giardino"] == "acquisto" and totale(c) == 302400


def test_file_con_la_colonna_del_verso():
    a = "Account number,Booking date,Description,Type,Amount (CHF)\n1,05-02-2026,Bar Finto,Debit,12.40\n1,06-02-2026,Bonifico ricevuto,Credit,300.00\n"
    assert movimenti.leggi(a.encode("utf-8-sig")) == [["2026-02-05", "Bar Finto", 1240, "CHF"], ["2026-02-06", "Bonifico ricevuto", -30000, "CHF"]]


def test_costi_della_carta(c):  # noqa: F811
    """Gli interessi sono una spesa, le ricariche e i giri a sé stessi no, e nessuno dei due è un abbonamento."""
    persona = "Anna Finta"
    db.scrivi_impostazione(c, "famiglia", json.dumps([{"nome": persona, "breve": "Anna", "figlio": False, "noti": []}]))
    conto(c, *[(f"2026-0{m}-28", "Interessi debitori", 21.35) for m in (1, 2, 3, 4)], *[(f"2026-0{m}-05", "Revolut*1234 Dublin", 60) for m in (1, 2, 3, 4)],
          (G, f"Scan2Pay:{persona} Importo: 75.00", 75), nome="Carta Finta")
    movimenti.ricorrenti(c)
    acquisti.collega(c)
    assert totale(c) == 4 * 2135 and stati(c)[f"Scan2Pay:{persona} Importo: 75.00"] == "giro"
    assert not c.execute("SELECT 1 FROM fisso").fetchone()
    assert {r["categoria"] for r in acquisti.righe(c) if r["esito"] != "giro"} == {"Interessi e commissioni"}


def test_fattura_in_unaltra_valuta(c, doc):  # noqa: F811
    doc(1, importo=212.35, data="2026-03-09", mittente="Volo Inventato", valuta="EUR")
    conto(c, (G, "VOLOINV00X1 DUBLIN IRL03/09/26 212,35 EUR FX00.95", 203.1), (G, "Altro Negozio ITA03/09/26 50,00 EUR FX00.95", 47.6), nome="Carta Finta")
    assert sorted(stati(c).values()) == ["acquisto", "documento"] and totale(c) == 4760


def test_fattura_pagata_in_piu_volte(c, doc):  # noqa: F811
    doc(1, importo=930, data=G, mittente="Clinica Inventata")
    conto(c, (G, "Clinica Inventata Paese", 400), ("2026-03-11", "Clinica Inventata Paese", 530), ("2026-03-11", "Clinica Inventata Paese", 25), nome="Carta Finta")
    assert totale(c) == 93000 + 2500 and sorted(stati(c).values()) != ["documento"] * 3
    assert len(acquisti.di(c, "DOC-000001")) == 2


def test_acconto_scritto_nella_fattura(c, doc):  # noqa: F811
    doc(1, importo=2310.4, data=G, mittente="Clinica Inventata", riassunto="Acconto di CHF 1'100.00 e saldo di CHF 1'210.40 con la carta.")
    doc(2, importo=880.3, data="2026-04-10", mittente="Officina Inventata")
    conto(c, (G, "Clinica Inventata Paese", 1210.4), ("2026-04-10", "Officina Inventata", 440.3), nome="Carta Finta")
    assert stati(c) == {"Clinica Inventata Paese": "documento", "Officina Inventata": "forse"} and totale(c) == 231040 + 88030
    assert len(acquisti.dubbi(c)) == 1


def test_il_terminale_non_e_il_negozio(c, doc):  # noqa: F811
    doc(1, importo=31, data="2026-01-10", mittente="Pax Assicurazione Finta")
    conto(c, (G, "PAX*Chiosco Finto Paese", 31), (G, "Bistrot NICE FRA", 18))
    doc(2, importo=60, data="2026-01-10", mittente="Nice Palestra")
    acquisti.collega(c)
    assert set(stati(c).values()) == {"acquisto"}
    assert not any("Pax" in r["mittente"] or "Palestra" in r["mittente"] for r in acquisti.righe(c))


def test_due_acquisti_uguali_non_sono_un_abbonamento(c):  # noqa: F811
    conto(c, *[(f"2026-0{m}-0{g}", "Servizio Finto", x) for m, g, x in ((1, 5, 7.2), (1, 9, 31.4), (2, 5, 7.2), (2, 8, 55.1), (3, 2, 12.9))])
    movimenti.ricorrenti(c)
    assert not c.execute("SELECT 1 FROM fisso").fetchone()


def casa_finta(c):  # noqa: F811
    db.scrivi_impostazione(c, "famiglia", json.dumps([{"nome": "Carlo Finti", "breve": "Carlo", "figlio": False, "noti": []}, {"nome": "Anna Finti", "breve": "Anna", "figlio": False, "noti": []}]))


BANCA = """IBAN,Data,Data valuta,Numero di ordine,Tipo di ordine,Testo di contabilizzazione,Addebiti (CHF),Accrediti (CHF),Saldo (CHF)
CH00,2026-03-02,2026-03-02,1,Addebito,Maestro 12345678 - Acquisto POS - Panetteria Finta - 02.03.2026 10:11,8.40,,100.00
CH00,2026-03-03,2026-03-03,2,Addebito,"Twint ********1234 - Addebito carta - Finti, Anna CH",25.00,,100.00
CH00,2026-03-04,2026-03-04,3,Giroconto,Pagamento a favore di: Risparmi,700.00,,100.00
CH00,2026-03-05,2026-03-05,4,Accredito,Pagamento in entrata: Ditta Paga SA,,3000.00,100.00
"""


def test_il_file_della_banca(c):  # noqa: F811
    """Addebiti e accrediti in due colonne: il nome del negozio si legge dentro la frase della banca, e chi è di casa non è un negozio."""
    casa_finta(c)
    righe, chiaro = movimenti.esamina(("\ufeff" + BANCA).encode())
    assert chiaro and movimenti.importa(c, "Conto Finto", "", righe) == 4
    assert movimenti.importa(c, "Conto Finto", "", righe) == 0  # lo stesso file due volte
    assert [(m["importo_cent"], m["esito"]) for m in c.execute("SELECT * FROM movimento ORDER BY data")] == [(840, "acquisto"), (2500, "giro"), (70000, "giro"), (-300000, "entrata")]
    assert totale(c) == 840 and acquisti.righe(c, dove="m.importo_cent=840")[0]["titolo"] == "Panetteria Finta"
    assert acquisti.senza_dettaglio(acquisti.righe(c)) == {}


def test_della_rata_contano_gli_interessi(c, doc):  # noqa: F811
    doc(1, tipo="Lettera", importo=1500, data="2026-03-01", mittente="Banca Inventata", riassunto="Rata di CHF 1'500.00: interessi CHF 610.40 e ammortamento CHF 889.60.")
    conto(c, ("2026-03-31", "Pagamento interessi/ammortamento: Prestito finto", 1500), ("2026-06-30", "Pagamento interessi/ammortamento: Prestito finto", 1490))
    assert totale(c) == 61040  # della seconda manca la lettera
    assert sorted(m["esito"] for m in c.execute("SELECT esito FROM movimento")) == ["acquisto", "ipoteca"]
    assert acquisti.righe(c, dove="m.importo_cent=150000")[0]["rata_cent"] == 150000


def test_premio_di_piu_mesi_pagato_a_rate(c, doc):  # noqa: F811
    doc(1, importo=300.30, data="2026-01-05", mittente="Assicura Finta")
    conto(c, *((f"2026-0{k}-20", "Pagamento a favore di: Assicura Finta 1000 Paese", 100.10) for k in (1, 2, 3)))
    assert totale(c) == 30030 and set(stati(c).values()) == {"documento"}


def test_pagata_prima_della_data(c, doc):  # noqa: F811
    """La fattura già scaduta ha la precedenza su quella che deve ancora arrivare."""
    doc(1, importo=44.10, data="2026-02-01", mittente="Assicura Finta")
    doc(2, importo=44.10, data="2026-03-22", mittente="Assicura Finta")
    conto(c, (G, "Assicura Finta 1000 Paese", 44.10))
    assert json.loads(c.execute("SELECT documenti FROM movimento").fetchone()[0]) == ["DOC-000001"]
    conto(c, ("2026-03-12", "Assicura Finta 1000 Paese", 44.10))
    assert totale(c) == 8820


def test_ordine_senza_destinatario_va_chiesto(c):  # noqa: F811
    casa_finta(c)
    conto(c, (G, "Carlo Finti rata", 500), (G, "Deposito contanti", -200))
    assert stati(c) == {"Carlo Finti rata": "forse", "Deposito contanti": "entrata"}


def test_quanto_manca_delle_carte(c):  # noqa: F811
    conto(c, (G, "LSV Viseca Payment Services", 900), (G, "Cembra Money Bank SA", 400), (G, "Giroconto: Risparmi", 1000), (G, "Revolut*1234", 50))
    conto(c, (G, "Libreria Finta", 390), (G, "Fioraio Finto", 10), nome="Cembra")
    mov = acquisti.righe(c)
    assert acquisti.senza_elenco(mov) == [("Viseca", "CHF", 90000, 90000)]
    assert acquisti.senza_dettaglio(mov) == {"CHF": 5000}  # il giroconto è rimasto in casa


def test_segna_le_fatture_gia_pagate(c, doc, dentro):  # noqa: F811
    for i, x in enumerate((81.35, 92.45, 73.15, 64.25), 1):
        doc(i, importo=x, data="2026-02-20", mittente=f"Bottega{'abcd'[i - 1] * 4}")
    c.execute("UPDATE documento SET pagato='2026-05-30', pagato_si=1, pagato_mano=1 WHERE id='DOC-000002'")
    c.execute("UPDATE documento SET pagato_si=0, pagato_mano=1 WHERE id='DOC-000003'")  # l'utente ha detto che non è pagata
    conto(c, *((G, f"Bottega{'abcd'[i - 1] * 4} Paese", x) for i, x in enumerate((81.35, 92.45, 73.15), 1)))
    assert {d["id"]: g for d, g, _ in acquisti.da_segnare(c)} == {"DOC-000001": G, "DOC-000002": G}
    p = dentro.get("/movimenti/pagate").text
    assert "Bottegaaaaa" in p and "La data è diversa" in p and p.count(" checked") == 1
    k = re.search(r'name="csrf" value="([^"]+)', p)[1]
    dentro.post("/movimenti/pagate", data={"csrf": k, "scelte": ["DOC-000001", "DOC-000003"]})
    assert [riga(c, i)["pagato"] for i in (1, 2, 3)] == [G, "2026-05-30", None]
    assert "Una fattura risulta pagata" in dentro.get("/movimenti").text


def test_sollecito_pagato_senza_le_spese(c, doc):  # noqa: F811
    doc(1, tipo="Richiamo", importo=210.40, data="2026-03-09", mittente="Assicura Finta", riassunto="Primo richiamo: CHF 210.40, compresi CHF 10.00 di spese.")
    c.execute("UPDATE documento SET costo='si'")
    conto(c, (G, "Pagamento a favore di: Assicura Finta", 150.10), (G, "Pagamento a favore di: Assicura Finta 2", 50.30))
    assert totale(c) == 21040 and set(stati(c).values()) == {"documento"}


def test_pagata_molto_dopo_o_con_un_altro_importo_va_chiesto(c, doc):  # noqa: F811
    doc(1, importo=231.15, data="2025-09-01", mittente="Assicura Finta")
    doc(2, importo=202.80, data="2026-02-20", mittente="Mangimi Inventati")
    conto(c, (G, "Pagamento a favore di: Assicura Finta", 231.15), (G, "Pagamento a favore di: Mangimi Inventati", 197.80), (G, "Pagamento a favore di: Mangimi Inventati 2", 900))
    assert sorted(stati(c).values()) == ["acquisto", "forse", "forse"]


def test_prestito_contano_solo_gli_interessi(c, doc):  # noqa: F811
    casa_finta(c)
    doc(1, "Altro", 150.10, G, mittente="Banca Prestiti Finta", categoria="Prestiti")
    doc(2, "Estratto conto", 9000, "2027-01-10", mittente="Banca Prestiti Finta", categoria="Prestiti", riassunto="Al 31.12.2026 il debito è di CHF 9'000.00 e gli interessi addebitati nel 2026 sono CHF 310.20.")
    c.execute("UPDATE documento SET area='Finanze'")
    conto(c, (G, "Pagamento a favore di: Carlo Finti Via Inventata", 150.10), ("2026-04-10", "Ordine permanente", 150.10), ("2026-05-10", "Banca Prestiti Finta", 150.10))
    assert {m["esito"] for m in c.execute("SELECT esito FROM movimento")} == {"prestito"} and totale(c) == 31020


def test_sollecito_pagato_dal_conto_conta(c, doc):  # noqa: F811
    """La fattura non c'è e nessuno l'ha segnata pagata: il pagamento sul conto basta, a meno che l'utente dica di no."""
    doc(1, tipo="Richiamo", importo=137.60, data="2026-02-20", mittente="Assicura Finta")
    assert totale(c) == 0
    conto(c, (G, "Assicura Finta", 137.60))
    assert totale(c) == 13760 and riga(c, 1)["pagato"] is None
    c.execute("UPDATE documento SET pagato_mano=1")
    assert totale(c) == 0


def test_imposte_da_verificare(c, doc):  # noqa: F811
    doc(1, importo=80, data="2025-01-01", mittente="Ufficio esazione Paese", categoria="Procedimenti e multe")
    conto(c, (G, "Pagamento a favore di: Ufficio esazione Paese", 700))
    assert (x := acquisti.righe(c)[0])["area"] == "Imposte" and x["categoria"] == "Imposte da verificare"


def test_comune_e_ordine_con_il_nome(c, doc):  # noqa: F811
    for i in (1, 2, 3):
        doc(i, importo=30 + i, data=f"2025-0{i}-01", mittente="Comune di Borgofinto", categoria="Famiglia")
    c.execute("UPDATE documento SET area=CASE id WHEN 'DOC-000001' THEN 'Imposte' ELSE 'Persona e famiglia' END")
    conto(c, (G, "Pagamento a favore di: Comune di Borgofinto", 700), (G, "Ordine permanente: Leasing Finto SA", 300))
    assert {(m["categoria"], m["esito"]) for m in acquisti.righe(c)} == {("Imposte da verificare", "acquisto"), ("Senza documento", "acquisto")}


def test_dubbi_in_gruppi(c, dentro, doc):  # noqa: F811
    casa_finta(c)
    for k in range(1, 6):
        doc(k, importo=90 + k, data=f"2026-0{k}-01", mittente="Telefonia Finta")
    conto(c, *((f"2026-0{k}-20", "Pagamento a favore di: Telefonia Finta", 50 + k) for k in range(1, 6)), *((f"2026-0{k}-25", "Ordine permanente", 77.70) for k in range(1, 4)), (G, "Carlo Finti rata", 500), ("2026-03-11", "Anna Finti saldo", 60))
    g = {x["chiave"]: len(x["righe"]) for x in acquisti.gruppi(c)}
    assert g == {"azienda:Telefonia Finta": 5, "ordini": 3, "nomi": 2}
    p = dentro.get("/controllare").text
    assert "Ordini permanenti senza destinatario, 3" in p and "3 volte, dal 25 gennaio 2026 al 25 marzo 2026" in p
    k, prima = re.search(r'name="csrf" value="([^"]+)', p)[1], totale(c)
    manda_ = lambda gruppo, scelta: dentro.post("/controllare/movimenti", data={"csrf": k, "gruppo": gruppo, "scelta": scelta})
    manda_("ordini:7770:CHF", "conta")
    assert totale(c) == prima + 3 * 7770
    conto(c, ("2026-04-25", "Ordine permanente", 77.70))  # il prossimo uguale non si chiede più
    assert "ordini" not in {x["chiave"] for x in acquisti.gruppi(c)} and totale(c) == prima + 4 * 7770
    manda_("azienda:Telefonia Finta", "no"), manda_("nomi", "conta")
    assert not acquisti.gruppi(c) and totale(c) == prima + 4 * 7770 + 56000
    assert manda_("nomi", "conta").status_code == 422 or totale(c) == prima + 4 * 7770 + 56000


def test_anno_incompleto_e_risparmio(c, dentro, doc):  # noqa: F811
    doc(1, importo=600, data=G, mittente="Vita Finta", categoria="Terzo pilastro")
    c.execute("UPDATE documento SET area='Previdenza'")
    conto(c, (G, "LSV Viseca Payment Services", 900), (G, "Libreria Finta", 20))
    p = dentro.get("/costi?anno=2026").text
    assert "Il 2026 è incompleto." in p and "sono risparmio" in p and totale(c) == 62000
    assert "è incompleto" not in dentro.get("/costi?anno=2026&mese=3").text


def test_carta_con_il_nome_della_banca(c):  # noqa: F811
    """L'elenco della carta scrive «Suo pagamento - Grazie»: non è un'entrata, e i giorni con solo quello restano senza acquisti."""
    conto(c, ("2026-01-08", "LSV Viseca Payment Services", 900), (G, "LSV Viseca Payment Services", 700))
    conto(c, ("2026-01-09", "Suo pagamento - Grazie", -900), (G, "Suo pagamento - Grazie", -700), (G, "Libreria Finta", 660), (G, "Interesse debitore", 3), nome="Banca Finta")
    assert stati(c)["Suo pagamento - Grazie"] == "carta" and stati(c)["Libreria Finta"] == "acquisto" and totale(c) == 66300
    assert c.execute("SELECT esercente, categoria FROM movimento WHERE descrizione='Interesse debitore'").fetchone()[:] == ("", "Interessi e commissioni")
    mov = [m for m in acquisti.righe(c)]
    assert acquisti.senza_elenco(mov) == [("Viseca", "CHF", 160000, 93700)]
    solo = [m for m in mov if m["conto_nome"] == "Banca Finta"]
    assert acquisti.periodi(solo) == [("Banca Finta", G, G)] and acquisti.mesi(solo, 2026) == {3}


def test_un_accredito_qualunque_resta_un_entrata(c):  # noqa: F811
    conto(c, (G, "Ditta Finta, suo pagamento di marzo", -900))
    assert set(stati(c).values()) == {"entrata"}


@pytest.mark.parametrize("mittente, testo, suo", [
    ("Ufficio dei Restauri Finti", "Bar dei Sogni Finti, Paese CH", False),  # una preposizione in comune
    ("Ufficio dei Restauri Finti", "Restauri Finti Paese", True),
    ("Solare24 Sagl", "SOLARE SERVICE STATION, Paese DE", False),  # il numero fa parte del nome
    ("Solare24 Sagl", "Pagamento a favore di: Solare24 Sagl Paese", True),
    ("Aldina Finti Rossini", "Twint [carta 9999] - Addebito carta - BIANCHINI, ALDINA>+41000000000 CH - 10.03.2026 09:00", False),  # solo il nome di battesimo
    ("Aldina Finti Rossini", "Twint [carta 9999] - Addebito carta - ROSSINI, ALDINA>+41000000000 CH - 10.03.2026 09:00", True),
    ("Aldina Finti Rossini", "Pagamento a favore di: Aldina Rossini 1000 Paese", True)])
def test_fornitore_da_una_parola_in_comune(c, doc, mittente, testo, suo):  # noqa: F811
    doc(1, importo=777.10, data="2023-02-20", mittente=mittente)
    c.execute("UPDATE documento SET area='Casa', categoria='Lavori e manutenzione'")
    conto(c, (G, testo, 31.45))
    assert (c.execute("SELECT mittente, area FROM movimento").fetchone()[:] == (mittente, "Casa")) is suo
