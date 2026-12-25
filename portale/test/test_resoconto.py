"""Il resoconto della casa: chi ha pagato, quote e saldo si correggono sul posto, e i valori di prima restano."""
import json

import pytest
from conftest import pdf, scheda
from fogli_finti import consumi, spese
from test_web import app, dentro, fuori  # noqa: F401

from portale import casa, costi, impostazioni, persone, resoconto
from portale.archivio import Archivio, Rifiutato


@pytest.fixture
def r(c):
    persone.imposta(c, [{"nome": "Mario Prova"}])
    impostazioni.cambia(c, "casa_quota", "60")
    casa.importa(c, spese(), "s.xlsx")
    return c


def riga(c, nome):
    return next(v for x in resoconto.righe(c) for v in x if nome in v["nome"])


def cambia(c, nome, campo, valore, quanto=""):
    return resoconto.cambia(c, riga(c, nome)["chiave"], campo, valore, quanto)


def test_senza_modifiche_vale_il_foglio(r):
    x = resoconto.leggi(r)
    t = casa.registro(r)[1]["totale"]
    assert x["saldo"] == t["pago_altro"] - t["sua"] == x["pagato"] + x["entrate"] - x["tocca"] == sum(a["effetto"] for a in x["anni"])
    assert x["modificate"] == 0 and not x["annullabile"] and x["passi"] == [("Il saldo scritto nel foglio", x["saldo"])]


def test_chi_ha_pagato(r):
    prima, v = resoconto.leggi(r)["saldo"], riga(r, "Acqua")
    assert v["chi"] == "io"
    cambia(r, "Acqua", "pagata", "altro")
    n = riga(r, "Acqua")
    assert (n["chi"], n["pago_io"], n["pago_altro"], n["mia"]) == ("altro", 0, 21000, v["mia"]) and resoconto.leggi(r)["saldo"] == prima + 21000
    assert n["prima"] == {"pago_io": 21000, "pago_altro": 0}
    cambia(r, "Acqua", "pagata", "insieme", "50.60")
    assert (riga(r, "Acqua")["pago_io"], riga(r, "Acqua")["pago_altro"]) == (15940, 5060)
    cambia(r, "Acqua", "pagata", "io")  # rimessa a mano com'era: non è più una modifica
    assert not riga(r, "Acqua")["prima"] and resoconto.leggi(r)["saldo"] == prima


def test_quote_e_importo(r):
    cambia(r, "Acqua", "sua", "40%")
    assert (riga(r, "Acqua")["mia"], riga(r, "Acqua")["sua"]) == (12600, 8400)
    cambia(r, "Acqua", "importo", "1'000,50")
    v = riga(r, "Acqua")
    assert (v["importo"], v["mia"] + v["sua"], v["pago_io"], v["pago_altro"]) == (100050, 100050, 100050, 0) and v["mia"] == 60030
    cambia(r, "Sussidio", "sua", "100")
    assert riga(r, "Sussidio")["pago_altro"] == 10000 and riga(r, "Sussidio")["sua"] == 0
    cambia(r, "Acqua", "data", "3.2.2024")
    cambia(r, "Acqua", "genere", "Altro")
    assert riga(r, "Acqua")["data"] == "2024-02-03" and riga(r, "Acqua")["genere"] == "Altro"


@pytest.mark.parametrize("campo,valore,quanto", [("mia", "abc", ""), ("mia", "-5", ""), ("mia", "101%", ""), ("mia", "210.01", ""), ("importo", "0", ""), ("pagata", "insieme", "999999"), ("pagata", "nessuno", ""), ("data", "31.02.2024", ""), ("genere", "Barca", ""), ("nome", " ", ""), ("anno", "26", ""), ("anno", "2099", ""), ("saldo", "1", "")])
def test_valori_sbagliati(r, campo, valore, quanto):
    with pytest.raises(Rifiutato):
        cambia(r, "Acqua", campo, valore, quanto)
    assert not r.execute("SELECT 1 FROM casa_modifica").fetchone()


def test_annulla_e_ripristina(r):
    prima = resoconto.leggi(r)["saldo"]
    cambia(r, "Acqua", "pagata", "altro")
    cambia(r, "Assicurazione", "pagata", "io")
    meta = resoconto.leggi(r)["saldo"]
    assert "rimessi" in resoconto.ripristina(r) and resoconto.leggi(r)["saldo"] == prima
    resoconto.annulla(r)  # il ripristino di tutte si annulla in un colpo
    assert resoconto.leggi(r)["saldo"] == meta and resoconto.leggi(r)["modificate"] == 2
    resoconto.ripristina(r, riga(r, "Acqua")["chiave"])
    assert resoconto.leggi(r)["modificate"] == 1
    for _ in range(3):
        resoconto.annulla(r)
    assert resoconto.leggi(r)["saldo"] == prima and resoconto.annulla(r) == "Niente da annullare"


def test_un_foglio_nuovo_non_perde_le_modifiche(r):
    cambia(r, "Acqua", "pagata", "altro")
    casa.importa(r, spese(), "s.xlsx")
    assert riga(r, "Acqua")["chi"] == "altro" and not resoconto.leggi(r)["perse"]
    r.execute("DELETE FROM casa_voce WHERE nome LIKE 'Acqua%'")
    assert len(resoconto.leggi(r)["perse"]) == 1


def test_fattura_piu_nuova_del_foglio(r, pl):
    prima = resoconto.leggi(r)["saldo"]
    r.execute("UPDATE casa_voce SET anno=2024")
    Archivio(r, pl).importa(scheda(991, testo="991", titolo="Pulizia camino", data="2025-03-01", tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=200, scadenza=None), pdf("991"))
    v = riga(r, "camino")
    assert v["mia"] is None and v["chi"] == "io" and resoconto.leggi(r)["senza_quota"] == 1
    cambia(r, "camino", "pagata", "altro")
    cambia(r, "camino", "mia", "40%")
    d = r.execute("SELECT * FROM documento WHERE id='DOC-000991'").fetchone()
    assert (d["paga_altro"], d["paga_nome"], d["quota_cent"]) == (1, "Carla", 8000)
    x = resoconto.leggi(r)
    assert x["saldo"] == prima and x["aperto"] == 8000 and riga(r, "camino")["prima"]["mia"] is None
    r.execute("UPDATE documento SET quota_cent=5000 WHERE id='DOC-000991'")
    assert "nella sua scheda" in resoconto.annulla(r) and riga(r, "camino")["mia"] == 5000  # vale la correzione più nuova
    resoconto.annulla(r)
    assert not r.execute("SELECT 1 FROM casa_modifica").fetchone()


def documento(r, id_="DOC-000991"):
    return dict(r.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone())


def test_una_fattura_nuova_si_corregge_senza_toccare_il_documento(r, pl):
    camino(r, pl, 200)
    cambia(r, "camino", "mia", "40%")
    d, saldo = documento(r), resoconto.leggi(r)["saldo"]
    for campo, valore in (("anno", "2024"), ("data", "1.2.2024"), ("genere", "Altro"), ("nome", "Spazzacamino")):
        cambia(r, "camino" if campo != "nome" else "Pulizia", campo, valore)
    v = riga(r, "Spazzacamino")
    assert (v["anno"], v["data"], v["genere"], v["mia"], v["inizio"]["anno"]) == (2024, "2024-02-01", "Altro", 8000, 2025) and not v["solo_qui"]
    x = resoconto.leggi(r, 2024)
    assert x["saldo"] == saldo and x["scelte"][0]["aperto"] == -12000 and x["modificate"] == 1
    cambia(r, "Spazzacamino", "importo", "100")
    v = riga(r, "Spazzacamino")
    assert (v["mia"], v["sua"], v["pago_io"], v["solo_qui"]) == (4000, 6000, 10000, True)
    assert (riga(r, "Spazzacamino")["del_documento"]["mia"], riga(r, "Spazzacamino")["del_documento"]["importo"]) == (8000, 20000)  # le spese fisse usano questi
    cambia(r, "Spazzacamino", "regola", "meta")
    cambia(r, "Spazzacamino", "pagata", "altro")
    assert (riga(r, "Spazzacamino")["sua"], riga(r, "Spazzacamino")["effetto"]) == (5000, 5000) and documento(r) == d and costi.anno(d, True) == 2025
    cambia(r, "Spazzacamino", "importo", "200")  # di nuovo l'importo del documento: valgono le sue quote
    assert (riga(r, "Spazzacamino")["mia"], riga(r, "Spazzacamino")["chi"]) == (8000, "io")
    resoconto.annulla(r)
    assert riga(r, "Spazzacamino")["sua"] == 5000
    resoconto.ripristina(r, "DOC-000991")
    assert riga(r, "camino")["anno"] == 2025 and riga(r, "camino")["mia"] is None and not riga(r, "camino")["prima"]
    resoconto.annulla(r)
    assert riga(r, "Spazzacamino")["importo"] == 10000 and documento(r)["quota_cent"] == 8000


def test_cambiare_l_importo_di_una_fattura_ancora_da_dividere(r, pl):
    camino(r, pl, 200)
    cambia(r, "camino", "importo", "50")
    assert (riga(r, "camino")["mia"], riga(r, "camino")["pago_io"]) == (None, 5000)
    cambia(r, "camino", "sua", "20")
    assert riga(r, "camino")["effetto"] == -2000 and documento(r)["quota_cent"] is None


def test_spostare_una_riga_del_foglio_non_la_conta_due_volte(r, pl):
    r.execute("UPDATE casa_voce SET anno=2024")
    r.execute("UPDATE casa_voce SET data='2024-10-20' WHERE nome LIKE 'Assicurazione%'")
    Archivio(r, pl).importa(scheda(991, testo="991", titolo="Premio assicurazione stabile", data="2024-10-20", anno_riferimento=2025, tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=1000, scadenza=None), pdf("991"))
    Archivio(r, pl).importa(scheda(992, testo="992", titolo="Pulizia camino", data="2025-03-01", tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=200, scadenza=None), pdf("992"))
    prima = resoconto.leggi(r)
    aperte = lambda: {v["chiave"] for x in resoconto.righe(r)[1:3] for v in x}
    assert aperte() == {"DOC-000992"}
    for campo, valore in (("anno", "2026"), ("importo", "900"), ("importo", "1000"), ("data", ""), ("anno", "2021")):
        cambia(r, "Assicurazione", campo, valore)
        x = resoconto.leggi(r)
        assert aperte() == {"DOC-000992"} and (campo == "importo" and valore == "900" or x["saldo"] == prima["saldo"] == sum(n for _, n in x["passi"]))
    v = riga(r, "Assicurazione")
    assert v["anno"] == 2021 and [d["id"] for d in casa.documenti_di(r, [v])[v["id"]]] == ["DOC-000991"]
    assert {a["anno"] for a in resoconto.leggi(r)["anni"]} == {2021, 2024}  # la fattura da decidere è a parte
    resoconto.annulla(r)
    assert riga(r, "Assicurazione")["anno"] == 2026


def test_una_fattura_tutta_mia_non_si_richiede_l_anno_dopo(r, pl):
    r.execute("UPDATE casa_voce SET anno=2024")
    for n, titolo, data, chi in ((991, "Contributo argine 2025", "2025-03-01", "Argine Finto"), (992, "Contributo argine 2026", "2026-03-01", "Argine Finto"), (993, "Lavori argine 2026", "2026-03-01", "Argine Finto"), (994, "Contributo argine 2026", "2026-03-01", "Altro Finto")):
        Archivio(r, pl).importa(scheda(n, testo=str(n), titolo=titolo, mittente=chi, data=data, tipo="Fattura", area="Casa", categoria="Tasse e contributi", importo=30, scadenza=None), pdf(str(n)))
    assert resoconto.leggi(r)["senza_quota"] == 4
    resoconto.cambia(r, "DOC-000991", "regola", "io")
    x = resoconto.leggi(r)
    assert x["senza_quota"] == 2 and {v["chiave"]: v["regola"] for v in x["fuori"]} == {"DOC-000991": "io", "DOC-000992": "io", "DOC-000993": "scegliere", "DOC-000994": "scegliere"}
    assert documento(r, "DOC-000992")["quota_cent"] is None  # nel documento non si scrive niente
    resoconto.cambia(r, "DOC-000991", "regola", "meta")
    assert resoconto.leggi(r)["senza_quota"] == 3


def test_portare_nel_resoconto_una_fattura_vecchia(r, pl):
    r.execute("UPDATE casa_voce SET anno=2024")
    r.execute("UPDATE casa_voce SET rif='12.34 - Ferraio Finto' WHERE nome LIKE 'Acqua%'")
    Archivio(r, pl).importa(scheda(991, testo="991", titolo="Pulizia camino", data="2023-03-01", tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=200, scadenza=None), pdf("991"))
    for n, titolo in ((992, "Fattura Ferraio 12.34, pagina 1"), (993, "Fattura Ferraio 112.34")):  # la pagina non ha il totale
        Archivio(r, pl).importa(scheda(n, testo=str(n), titolo=titolo, mittente="Ferraio Finto SA", data="2024-03-01", tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=None, scadenza=None), pdf(str(n)))
    v = riga(r, "Acqua")
    assert [d["id"] for d in casa.documenti_di(r, [v])[v["id"]]] == ["DOC-000992"]
    x = resoconto.leggi(r)
    assert [d["id"] for d in x["aggiungibili"]] == ["DOC-000991"] and not x["fuori"]
    assert "scegli la sua quota" in resoconto.aggiungi(r, "DOC-000991")
    x = resoconto.leggi(r)
    assert (x["fuori"][0]["regola"], x["senza_quota"], x["aggiungibili"]) == ("scegliere", 1, [])
    cambia(r, "camino", "regola", "meta")
    y = resoconto.leggi(r)
    assert y["saldo"] == x["saldo"] and y["aperto"] == -10000 and riga(r, "camino")["anno"] == 2023
    resoconto.annulla(r)
    resoconto.aggiungi(r, "DOC-000991", False)
    assert resoconto.leggi(r)["aggiungibili"] and not resoconto.leggi(r)["fuori"]
    for k in ("", "DOC-000992", "DOC-999999"):
        with pytest.raises(Rifiutato):
            resoconto.aggiungi(r, k)


def camino(r, pl, importo=200.01):
    r.execute("UPDATE casa_voce SET anno=2024")
    Archivio(r, pl).importa(scheda(991, testo="991", titolo="Pulizia camino", data="2025-03-01", tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=importo, scadenza=None), pdf("991"))


def test_ogni_riga_dice_la_sua_regola(r):
    casa.importa(r, consumi(), "e.xlsx")
    prima = resoconto.leggi(r)["saldo"]
    assert (riga(r, "Acqua")["regola"], riga(r, "Assicurazione")["regola"], riga(r, "Sussidio")["regola"]) == ("persone", "proprieta", "meta")
    assert riga(r, "energia")["regola"] == "mano"  # nessun foglio dei consumi la spiega
    for regola, mia in (("meta", 10500), ("proprieta", 8400), ("io", 21000), ("altro", 0)):
        cambia(r, "Acqua", "regola", regola)
        v = riga(r, "Acqua")
        assert (v["regola"], v["mia"], v["mia"] + v["sua"]) == (regola, mia, 21000) and v["regola_prima"] == "persone"
    cambia(r, "Acqua", "regola", "persone")
    assert not riga(r, "Acqua")["prima"] and resoconto.leggi(r)["saldo"] == prima
    with pytest.raises(Rifiutato):
        cambia(r, "Acqua", "regola", "consumi")
    cambia(r, "Sussidio", "regola", "altro")
    assert riga(r, "Sussidio")["pago_altro"] == 30000 and riga(r, "Sussidio")["chi"] == "entrata"


def test_regola_dei_consumi_e_della_tariffa(c):
    from fogli_finti import spartisci
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, spese((130, 80), "Tassa base economie domestiche"), "s.xlsx")
    assert riga(c, "Acqua")["regola"] == "tariffa"
    casa.importa(c, consumi(costo=900), "e.xlsx")
    a, b = casa.energia(c)[2024]["totali"]
    c.execute("UPDATE casa_voce SET anno=2024, mia=?, sua=? WHERE nome LIKE 'Fattura energia%'", (round(a * 100), 90000 - round(a * 100)))
    assert spartisci and riga(c, "energia")["regola"] == "consumi"
    cambia(c, "energia", "regola", "meta")
    cambia(c, "energia", "regola", "consumi")
    assert riga(c, "energia")["mia"] == round(a * 100) and not riga(c, "energia")["prima"]


def test_senza_quota_resta_fuori_finche_non_si_decide(r, pl):
    prima = resoconto.leggi(r)
    camino(r, pl)
    x = resoconto.leggi(r)
    assert [v["regola"] for v in x["fuori"]] == ["scegliere"] and x["senza_quota"] == 1 and x["aperte"] == 0 and x["saldo"] == prima["saldo"]
    assert not any("camino" in v["nome"] for a in x["anni"] for v in a["righe"]) and "camino" not in json.dumps(casa.condivisi(r))
    r.execute("UPDATE documento SET quota_cent=0")  # rimborsata: solo sua, niente da decidere
    x = resoconto.leggi(r)
    assert [v["regola"] for v in x["fuori"]] == ["nessuna"] and x["senza_quota"] == 0
    cambia(r, "camino", "regola", "meta")
    x = resoconto.leggi(r)
    assert not x["fuori"] and x["aperte"] == 1 and riga(r, "camino")["regola"] == "meta"
    resoconto.annulla(r)
    assert len(resoconto.leggi(r)["fuori"]) == 1


def test_pagata_a_meta(r, pl):
    cambia(r, "Acqua", "pagata", "meta")
    assert (riga(r, "Acqua")["pago_io"], riga(r, "Acqua")["pago_altro"]) == (10500, 10500)
    camino(r, pl)
    cambia(r, "camino", "regola", "meta")
    r.execute("UPDATE documento SET quota_cent=10000")  # 200.01: il centesimo dispari tocca all'altro
    cambia(r, "camino", "pagata", "meta")
    v = riga(r, "camino")
    assert (v["pago_io"], v["pago_altro"], v["effetto"], v["chi"]) == (10000, 10001, 0, "insieme")
    cambia(r, "camino", "pagata", "insieme", "50")
    d = r.execute("SELECT * FROM documento").fetchone()
    assert (d["paga_altro"], d["altro_cent"]) == (0, 5000) and riga(r, "camino")["pago_altro"] == 5000
    cambia(r, "camino", "pagata", "altro")
    assert (riga(r, "camino")["pago_io"], riga(r, "camino")["chi"]) == (0, "altro")
    resoconto.annulla(r)
    assert riga(r, "camino")["pago_altro"] == 5000


def test_chi_paga_cambiato_dalla_scheda_del_documento(r, pl):
    camino(r, pl)
    cambia(r, "camino", "pagata", "meta")
    doc = lambda: r.execute("SELECT * FROM documento").fetchone()
    costi.spartisci(r, doc(), 9000, False)  # cambia solo la quota: resta pagata a metà
    assert riga(r, "camino")["pago_altro"] == 10000 and doc()["quota_cent"] == 9000
    costi.spartisci(r, doc(), 9000, True, "Carla")
    assert doc()["altro_cent"] is None and riga(r, "camino")["chi"] == "altro"
    costi.spartisci(r, doc(), 9000, False)
    assert (riga(r, "camino")["chi"], riga(r, "camino")["pago_altro"]) == ("io", 0)


def test_modifiche_salvate_prima_del_pagamento_diviso(r, pl):
    camino(r, pl)
    r.execute("UPDATE documento SET paga_altro=0, quota_cent=10000")
    vecchia = lambda p: json.dumps({"paga_altro": p, "paga_nome": "", "quota_cent": 10000, "quota_mano": 0})
    r.execute("INSERT INTO casa_modifica(passo,chiave,prima,dopo,quando) VALUES(1,'DOC-000991',?,?,'2026-01-01')", (vecchia(1), vecchia(0)))
    assert riga(r, "camino")["prima"] == {"pago_io": 0, "pago_altro": 20001}
    resoconto.annulla(r)
    assert riga(r, "camino")["chi"] == "altro"


def test_un_premio_pagato_in_anticipo_non_conta_due_volte(r, pl):
    r.execute("UPDATE casa_voce SET anno=2024, data='2024-10-20' WHERE nome LIKE 'Assicurazione%'")
    r.execute("UPDATE casa_voce SET anno=2024")
    prima = resoconto.leggi(r)
    for n, data, anno in ((991, "2024-10-20", 2025), (992, "2025-01-10", 2025)):  # il premio del foglio, e un'altra fattura uguale arrivata dopo
        Archivio(r, pl).importa(scheda(n, testo=str(n), titolo="Premio assicurazione stabile", data=data, anno_riferimento=anno, tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=1000, scadenza=None), pdf(str(n)))
        r.execute("UPDATE documento SET quota_cent=40000")
        x = resoconto.leggi(r)
        assert x["saldo"] == prima["saldo"] and [v["chiave"] for a in x["anni"] for v in a["righe"] if v.get("documento")] == ["DOC-000992"] * (n == 992)


def test_documenti_della_riga_giusta(r, pl):
    r.execute("UPDATE casa_voce SET anno=2022, rif='98765/A' WHERE nome LIKE 'Acqua%'")
    r.execute("UPDATE casa_voce SET anno=2023, rif='98765/A' WHERE nome LIKE 'Fattura energia%'")  # numero ricopiato dalla riga dell'anno prima
    r.execute("UPDATE casa_voce SET anno=2023, nome='Cassa energie rinnovabili' WHERE nome LIKE 'Sussidio%'")
    impostazioni.cambia(r, "casa_solare", "Rete Finta")
    Archivio(r, pl).importa(scheda(991, testo="991", titolo="Conguaglio", riferimento="98765/A", data="2022-12-01", tipo="Fattura", area="Casa", categoria="Energia e acqua", importo=33, scadenza=None), pdf("991"))
    Archivio(r, pl).importa(scheda(992, testo="992", titolo="Nota di credito", mittente="Rete Finta SA", data="2023-07-01", tipo="Altro", area="Casa", categoria="Energia e acqua", importo=12, scadenza=None), pdf("992"))
    voci = casa.registro(r)[0]
    docs = {v["nome"][:5]: [d["id"] for d in x] for v, x in zip(voci, casa.documenti_di(r, voci).values())}
    assert docs["Acqua"] == ["DOC-000991"] and "DOC-000991" not in docs["Fattu"] and docs["Cassa"] == ["DOC-000992"]


def test_un_entrata_dell_anno_in_corso_non_nasconde_le_fatture(r, pl):
    camino(r, pl)
    r.execute("UPDATE casa_voce SET anno=2025 WHERE nome LIKE 'Sussidio%'")
    assert [v["chiave"] for v in resoconto.leggi(r)["fuori"]] == ["DOC-000991"]


def test_togliere_e_rimettere(r, pl):
    x, v = resoconto.leggi(r), riga(r, "Assicurazione")
    cambia(r, "Assicurazione", "nome", "Polizza dello stabile")
    resoconto.togli(r, v["chiave"])
    y = resoconto.leggi(r)
    assert y["saldo"] == x["saldo"] - v["effetto"] and [t["nome"] for t in y["tolte"]] == ["Polizza dello stabile"] and sum(n for _, n in y["passi"]) == y["saldo"]
    assert "Polizza" not in json.dumps(casa.condivisi(r)) and r.execute("SELECT count(*) FROM casa_voce").fetchone()[0] == 4
    with pytest.raises(Rifiutato):
        cambia(r, "Polizza", "pagata", "io")
    resoconto.ripristina(r)  # rimette i valori, non le voci tolte
    assert resoconto.leggi(r)["tolte"]
    resoconto.annulla(r)
    resoconto.togli(r, v["chiave"], False)
    assert resoconto.leggi(r)["saldo"] == x["saldo"] and riga(r, "Polizza")
    camino(r, pl)
    cambia(r, "camino", "regola", "meta")
    resoconto.togli(r, "DOC-000991")
    assert resoconto.leggi(r)["aperto"] == 0 and r.execute("SELECT stato FROM documento").fetchone()[0] == "archiviato"
    resoconto.annulla(r)
    assert resoconto.leggi(r)["aperto"] < 0


def test_boiler_come_nel_foglio(r):
    casa.importa(r, consumi(), "e.xlsx")
    t, e = casa.termopompa(r)[0], casa.energia(r)[2024]
    assert t["acqua"] == [p["acqua calda"] for p in e["parti"]] and round(t["kwh_acqua"]) == 1200 and round(t["kwh_caldo"]) == 2400
    assert round(t["acqua"][0] / t["acqua"][1], 6) == 2 and round(t["caldo"][0] / t["caldo"][1], 6) == 1.25


def test_pagina_e_sito_dell_altro(dentro):  # noqa: F811
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, spese(), "s.xlsx")
    casa.importa(c, consumi(), "e.xlsx")
    t = dentro.get("/casa/resoconto").text
    gettone = t.split('data-csrf="')[1].split('"')[0]
    chiave = riga(c, "Acqua")["chiave"]
    manda = lambda **k: dentro.post("/casa/resoconto", data={"csrf": gettone, **k})
    x = manda(azione="cambia", chiave=chiave, campo="pagata", valore="altro")
    assert x.status_code == 200 and x.json()["detto"] == "Salvato" and "Prima: Mario" in x.json()["pagina"]
    x = manda(azione="cambia", chiave=chiave, campo="mia", valore="boh", anno="2024")
    assert x.status_code == 422 and "40%" in x.json()["errore"]
    assert dentro.post("/casa/resoconto", data={"csrf": "no", "azione": "annulla"}).status_code == 403
    manda(azione="cambia", chiave=chiave, campo="nome", valore="<b>Acqua</b>")
    t = dentro.get("/casa/resoconto?anno=2024").text
    assert "&lt;b&gt;Acqua" in t and "<b>Acqua" not in t and dentro.get("/casa/resoconto?anno=1995").status_code == 200
    fuori = json.dumps(casa.condivisi(c))
    assert "pago_altro" not in fuori and '"prima": {' not in fuori and "chiave" not in fuori
    assert manda(azione="ripristina").json()["detto"] == "Valori di partenza rimessi"
