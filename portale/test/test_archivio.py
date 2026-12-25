import pytest
from conftest import pdf, scheda

from portale.archivio import Rifiutato, confronta, da_scheda, medico, sha
from portale.paperless import ErrorePaperless


def test_stessa_scheda_due_volte(arc, pl):
    assert arc.importa(scheda(), pdf()) == "nuovo"
    assert arc.importa(scheda(), None) == "invariato"
    assert pl.caricati == 1 and arc.prendi("DOC-000001")["importo_cent"] == 48735


def test_cambio_area_senza_ricaricare_il_pdf(arc, pl):
    arc.importa(scheda(), pdf())
    m = scheda(area="Salute", categoria="Referti e visite", sensibile=True)
    assert arc.importa(m, None) == "aggiornato"
    assert pl.caricati == 1 and pl.versioni == 0
    assert pl.permesso[1] == [1, 3]


def test_pdf_cambiato_diventa_versione(arc, pl):
    arc.importa(scheda(), pdf())
    with pytest.raises(Rifiutato):
        arc.importa(scheda(testo="b"), None)
    arc.importa(scheda(testo="b"), pdf("b"))
    assert pl.versioni == 1 and pl.caricati == 1


def test_pdf_diverso_dalla_scheda_rifiutato(arc):
    with pytest.raises(Rifiutato):
        arc.importa(scheda(), pdf("altro"))


def test_la_correzione_in_paperless_sopravvive(arc, pl):
    arc.importa(scheda(), pdf())
    pl.correggi(1, titolo="Titolo mio", importo_cent=100)
    arc.rinfresca()
    arc.importa(scheda(categoria="Affitto"), None)
    d = arc.prendi("DOC-000001")
    assert (d["titolo"], d["importo_cent"], d["categoria"]) == ("Titolo mio", 100, "Affitto")
    assert pl.doc[1]["s"]["titolo"] == "Titolo mio"


def test_area_cambiata_in_paperless_torna_indietro(arc, pl):
    arc.importa(scheda(), pdf())
    pl.correggi(1)
    pl.doc[1]["custom_fields"][0]["value"] = "Finanze"
    arc.rinfresca()
    assert pl.doc[1]["custom_fields"][0]["value"] == "Casa"


def test_da_verificare_si_chiude_solo_dal_portale(arc, pl):
    arc.importa(scheda(da_verificare=True, motivi_verifica=["importo"]), pdf())
    assert pl.permesso[1] == [1]
    arc.importa(scheda(da_verificare=False, categoria="Affitto"), None)
    assert arc.prendi("DOC-000001")["da_verificare"] == 1
    arc.verificato("DOC-000001")
    assert arc.prendi("DOC-000001")["da_verificare"] == 0 and pl.permesso[1] == [1, 2]


def test_conteggio_cassa_malati_e_medico(arc, pl, metti):
    d = metti(tipo="Conteggio prestazioni", area="Assicurazioni", categoria="Cassa malati")
    assert medico(d) and pl.permesso[1] == [1, 3]


def test_tipo_corretto_in_paperless_chiude_agli_agenti(arc, pl, metti):
    metti()
    assert pl.permesso[1] == [1, 2]
    pl.correggi(1, tipo="Conteggio prestazioni")
    arc.rinfresca()
    assert pl.permesso[1] == [1, 3]


def test_aggiunto_dal_portale_e_poi_archiviato(arc, pl):
    foto = b"\xff\xd8\xfffoto"
    i = arc.aggiungi("bolletta.jpg", foto)
    assert arc.prendi(i)["stato"] == "attesa" and pl.permesso[1] == [1]
    pl.correggi(1, titolo="Corretto a mano")
    arc.importa(scheda(origine={"file": "x", "sha256": sha(foto), "pagine": [1], "separazione": "unico"}), pdf())
    d = arc.prendi("DOC-000001")
    assert arc.prendi(i) is None and d["paperless_id"] == 1 and pl.caricati == 1
    assert d["titolo"] == "Corretto a mano" and d["importo_cent"] == 48735 and d["data"] == "2025-02-14"


def test_formati_e_doppioni_rifiutati(arc):
    with pytest.raises(Rifiutato):
        arc.aggiungi("a.docx", b"PK\x03\x04")
    arc.aggiungi("a.pdf", pdf("z"))
    with pytest.raises(Rifiutato):
        arc.aggiungi("b.pdf", pdf("z"))


def test_spostamento_resiste_finche_il_pc_non_ha_finito(arc, c):
    arc.importa(scheda(), pdf())
    arc.sposta("DOC-000001", "Salute", "Radiologia")
    arc.importa(scheda(pagine=2), None)
    assert arc.prendi("DOC-000001")["area"] == "Salute"
    n = c.execute("SELECT id FROM richiesta").fetchone()[0]
    arc.chiudi_richiesta(n, False, "file aperto")
    arc.importa(scheda(pagine=2), None)
    assert arc.prendi("DOC-000001")["area"] == "Casa"
    with pytest.raises(Rifiutato):
        arc.sposta("DOC-000001", "Casa", "Inventata")


def test_mancante_non_si_cancella_e_torna(arc, pl):
    arc.importa(scheda(), pdf())
    assert arc.mancanti([]) == ["DOC-000001"]
    assert arc.prendi("DOC-000001")["stato"] == "mancante" and len(pl.doc) == 1
    arc.importa(scheda(), None)
    assert arc.prendi("DOC-000001")["stato"] == "archiviato"


def test_cestino_chiude_agli_agenti(arc, pl):
    arc.importa(scheda(), pdf())
    arc.cestina("DOC-000001")
    assert pl.permesso[1] == [1] and "Cestino" in pl.doc[1]["etichette"]
    arc.ripristina("DOC-000001")
    assert pl.permesso[1] == [1, 2]


def test_invio_interrotto_non_cancella_i_dati(arc, pl):
    vera = pl.modifica

    def cade(*a):
        raise ErrorePaperless("Paperless non risponde")

    pl.modifica = cade
    with pytest.raises(ErrorePaperless):
        arc.importa(scheda(), pdf())
    arc.rinfresca()
    pl.modifica = vera
    arc.rinfresca()
    d = arc.prendi("DOC-000001")
    assert d["mittente"] and d["importo_cent"] == 48735 and d["da_inviare"] == 0
    assert pl.doc[1]["s"]["importo_cent"] == 48735


def test_elenco_vecchio_non_cancella_i_dati(arc, pl):
    """Paperless viene riletto proprio mentre arriva un documento: la risposta è già superata."""
    import copy
    vera = pl.permessi

    def permessi(*a):
        vera(*a)
        pl.vecchio = copy.deepcopy(pl.doc[1])

    pl.permessi = permessi
    arc.importa(scheda(), pdf())
    pl.permessi = vera
    pl.modificati = lambda da=None: [pl.vecchio]
    arc.rinfresca()
    assert arc.prendi("DOC-000001")["importo_cent"] == 48735


def test_documento_sparito_viene_chiuso_agli_agenti(arc, pl):
    arc.importa(scheda(), pdf())
    arc.mancanti([])
    arc.rinfresca()
    assert pl.permesso[1] == [1]


@pytest.mark.parametrize("azione", [lambda a: a.verificato("DOC-000001"), lambda a: a.sposta("DOC-000001", "Finanze", "Prestiti"),
                                    lambda a: a.cestina("DOC-000001"), lambda a: a.importa(scheda(da_verificare=True, area="Finanze"), None)])
def test_correzione_appena_fatta_in_paperless_non_si_perde(arc, pl, azione):
    arc.importa(scheda(da_verificare=True), pdf())
    pl.correggi(1, titolo="Corretto", importo_cent=100)
    azione(arc)
    assert (arc.prendi("DOC-000001")["titolo"], pl.doc[1]["s"]["titolo"], pl.doc[1]["s"]["importo_cent"]) == ("Corretto", "Corretto", 100)


def test_documento_senza_data(arc, pl):
    arc.importa(scheda(data=None), pdf())
    arc.rinfresca()
    d = arc.prendi("DOC-000001")
    assert d["data"] is None and d["da_inviare"] == 0
    pl.correggi(1, data="2024-05-06")
    arc.rinfresca()
    assert arc.prendi("DOC-000001")["data"] == "2024-05-06"


def test_secondo_tentativo_e_cestino_di_un_file_fallito(arc, pl):
    uno = arc.aggiungi("a.pdf", pdf())
    arc.esito_ingresso(uno, "illeggibile")
    due = arc.aggiungi("a.pdf", pdf())
    assert due != uno and arc.prendi(uno) is None and arc.prendi(due)["stato"] == "attesa" and pl.caricati == 1
    arc.esito_ingresso(due, "illeggibile")
    arc.cestina(due)
    assert arc.prendi(due)["stato"] == "cestino"
    arc.ripristina(due)
    assert arc.prendi(due)["stato"] == "errore"


def test_nome_cambiato_in_paperless(arc, pl, c):
    pl.elenchi = {"correspondents": {"1": "Azienda Elettrica Prova"}, "document_types": {"1": "Fattura"}, "tags": {"1": "luce"}}
    arc.importa(scheda(), pdf())
    arc.rinfresca()
    pl.elenchi = {"correspondents": {"1": "AEP SA"}, "document_types": {"1": "Conteggio prestazioni"}, "tags": {"1": "energia"}}
    pl.doc[1]["s"] |= {"mittente": "AEP SA", "tipo": "Conteggio prestazioni", "parole": '["energia"]'}
    arc.rinfresca()
    d = arc.prendi("DOC-000001")
    assert (d["mittente"], d["tipo"], d["parole"]) == ("AEP SA", "Conteggio prestazioni", '["energia"]') and pl.permesso[1] == [1, 3]


def test_correzioni_dello_scanner_arrivano(arc, pl):
    arc.importa(scheda(importo=None, tipo="Richiamo"), pdf())
    nuova = {"titolo": "Titolo giusto", "importo": 12.35, "riassunto": "Altro testo", "parole_chiave": ["gas"], "data": "2025-02-15", "scadenza": None, "tipo": "Fattura"}
    assert arc.importa(scheda(**nuova), None) == "aggiornato"
    d = arc.prendi("DOC-000001")
    assert [d[k] for k in ("titolo", "importo_cent", "valuta", "riassunto", "parole", "data", "scadenza", "tipo")] == ["Titolo giusto", 1235, "CHF", "Altro testo", '["gas"]', "2025-02-15", None, "Fattura"]
    assert pl.doc[1]["s"]["importo_cent"] == 1235 and arc.resoconto["dubbi"] == arc.resoconto["corretti_a_mano"] == []
    assert {"titolo", "importo_cent", "riassunto", "parole", "data", "scadenza", "tipo"} <= set(arc.resoconto["applicati"])
    arc.importa(scheda(**nuova | {"importo": None}), None)  # anche togliere un importo è una correzione
    assert arc.prendi("DOC-000001")["importo_cent"] is None


def test_la_correzione_dell_utente_vince_sempre(arc, pl):
    arc.importa(scheda(), pdf())
    pl.correggi(1, titolo="Titolo mio", importo_cent=100)
    for importo in (55.5, 66.6):  # non rinfrescata prima: conta anche se il portale non l'ha ancora riletta
        arc.importa(scheda(titolo="Titolo dello scanner", importo=importo, riassunto=f"Testo {importo}"), None)
        d = arc.prendi("DOC-000001")
        assert (d["titolo"], d["importo_cent"], d["riassunto"]) == ("Titolo mio", 100, f"Testo {importo}")
        assert arc.resoconto["corretti_a_mano"] == ["importo_cent", "titolo"] and "riassunto" in arc.resoconto["applicati"]


def test_scelte_fatte_nel_portale_nel_resoconto(arc):
    arc.importa(scheda(), pdf())
    arc.c.execute("UPDATE documento SET pagato='2025-03-01', pagato_si=1, pagato_mano=1")
    arc.importa(scheda(pagato=False, pagato_il=None), None)
    assert arc.prendi("DOC-000001")["pagato_si"] == 1 and arc.resoconto["corretti_a_mano"] == ["pagato", "pagato_si"]


def test_senza_l_ultima_scheda_e_un_dubbio(arc):
    arc.importa(scheda(), pdf())
    arc.c.execute("UPDATE documento SET scheda=NULL")
    for categoria in ("Affitto", "Lavori e manutenzione"):  # resta un dubbio finché qualcuno non decide
        arc.importa(scheda(importo=1.0, categoria=categoria), None)
        assert arc.prendi("DOC-000001")["importo_cent"] == 48735 and arc.resoconto["dubbi"] == ["importo_cent"]
    arc.importa(scheda(importo=1.0, titolo="Nuovo"), None)  # gli altri campi intanto si conoscono
    assert arc.prendi("DOC-000001")["titolo"] == "Nuovo"


def test_differenze_solo_di_forma(arc):
    arc.importa(scheda(mittente="Ditta Prova", importo=None, valuta="CHF", parole_chiave=["Luce"]), pdf())
    d = dict(arc.prendi("DOC-000001")) | {"mittente": "DITTA PROVA", "valuta": None, "parole": '["luce"]', "scheda": None}
    assert confronta(d, da_scheda(scheda(mittente="Ditta Prova ", importo=None, valuta="CHF", parole_chiave=["Luce", "luce"]))) == ([], [], [])
