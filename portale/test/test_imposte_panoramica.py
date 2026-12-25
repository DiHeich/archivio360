import io
import zipfile
from datetime import date, timedelta

import pytest

from conftest import pdf, scheda
from portale import imposte, panoramica, permessi, salute
from portale.archivio import Archivio, Rifiutato
from test_web import app, dentro, fuori  # noqa: F401

REGOLE = {"anno": 2025, "versione": 1, "nota": "", "voci": [
    {"nome": "Terzo pilastro", "spiegazione": "attestato 3a", "atteso": True, "documenti_attesi": ["Attestato 3a"], "per": "persona"},
    {"nome": "Spese di malattia", "spiegazione": "fatture mediche"}]}
F = {"fiscale": True, "anno_fiscale": 2025, "voce_fiscale": "Spese di malattia", "motivo_fiscale": "Fattura medica", "regole_fiscali": "2025 v1"}


@pytest.fixture
def r(c):
    imposte.ricevi_regole(c, REGOLE)


def test_dossier_e_voci_mancanti(c, metti, r):
    metti(1, **F)
    metti(2, **F | {"anno_fiscale": 2024})
    metti(3, fiscale=False)
    metti(4, **F | {"voce_fiscale": "Voce che non esiste"})
    x = imposte.dossier(c, 2025)
    assert x["quanti"] == 2 and [v["nome"] for v in x["mancano"]] == ["Terzo pilastro"] and [d["id"] for d in x["sciolti"]] == ["DOC-000004"]
    assert next(v for v in x["voci"] if v["nome"] == "Spese di malattia")["totali"] == {"CHF": 48735} and x["valutare"] == []


def test_voce_che_non_riguarda(c, r):
    imposte.riguarda(c, 2025, "Terzo pilastro", False)
    x = imposte.dossier(c, 2025)
    assert x["mancano"] == [] and x["escluse"] == ["Terzo pilastro"] and imposte.dossier(c, 2024)["escluse"] == []
    imposte.riguarda(c, 2025, "Terzo pilastro", True)
    assert imposte.dossier(c, 2025)["escluse"] == []


def test_voce_completa_solo_quando_lo_dice_il_proprietario(c, metti, r):
    k = F | {"voce_fiscale": "Terzo pilastro"}
    metti(1, **k, persone=["Mario"]), metti(2, **k, persone=["Lina"]), metti(3, **k, persone=[])
    x = imposte.dossier(c, 2025)
    assert x["mancano"] == [] == x["complete"] and x["aperte"][0]["persone"] == {"Mario": 1, "Lina": 1, "Persona non indicata": 1}
    imposte.completa(c, 2025, "Terzo pilastro", True)
    x = imposte.dossier(c, 2025)
    assert x["aperte"] == [] and len(x["complete"]) == 1 and imposte.dossier(c, 2024)["complete"] == []
    imposte.completa(c, 2025, "Terzo pilastro", False)
    assert len(imposte.dossier(c, 2025)["aperte"]) == 1
    with pytest.raises(Rifiutato):
        imposte.completa(c, 2025, "Altro", True)


def test_da_valutare(c, metti, r):
    metti(1)  # scheda vecchia, senza campi fiscali
    metti(2, **F | {"fiscale_da_confermare": True})
    metti(3, **F | {"anno_fiscale": None, "anno_riferimento": 2025, "fiscale_da_confermare": True})
    metti(4, data="2023-01-01", scadenza=None)
    assert {d["id"] for d in imposte.dossier(c, 2025)["valutare"]} == {"DOC-000001", "DOC-000002", "DOC-000003"}


def test_senza_anno_fiscale_compare_in_ogni_anno(c, metti, r):
    metti(1, **F | {"anno_fiscale": None, "fiscale_da_confermare": True}, data="2024-05-01")
    q = lambda a: [(d["id"], d["anno_proposto"]) for d in imposte.dossier(c, a)["valutare"]]
    assert q(2020) == q(2026) == q(2024) == [("DOC-000001", 2024)]


def test_conta_l_anno_del_pagamento(c, metti):
    imposte.ricevi_regole(c, REGOLE | {"voci": [{"nome": "Spese di malattia", "regola_anno": "anno del pagamento", "da_verificare": "franchigia"}]})
    metti(1, **F, data="2024-12-20")
    metti(2, **F, data="2025-12-20")
    metti(3, **F)
    c.execute("UPDATE documento SET pagato='2026-01-15', pagato_si=1 WHERE id='DOC-000002'")
    c.execute("UPDATE documento SET pagato='2025-03-01', pagato_si=1 WHERE id='DOC-000003'")
    q = lambda a: {d["id"]: d["anno_proposto"] for d in imposte.dossier(c, a)["valutare"]}
    assert q(2025) == {"DOC-000001": 2025, "DOC-000002": 2026} and q(2026) == {"DOC-000002": 2026}
    imposte.scegli(c, "DOC-000002", True, 2026, "Spese di malattia")
    assert q(2025) == {"DOC-000001": 2025} and imposte.dossier(c, 2026)["quanti"] == 1
    assert imposte.regole(c, 2025)["voci"][0]["da_verificare"] == ["franchigia"]


def test_scelta_del_proprietario_vince(c, arc, metti, r):
    metti(1, **F)
    imposte.scegli(c, "DOC-000001", False)
    arc.importa(scheda(1, testo="1", **F), pdf("1"))
    d = arc.prendi("DOC-000001")
    assert d["motivo_fiscale"] == "Fattura medica" and d["fiscale"] == 0 and d["anno_fiscale"] is None
    with pytest.raises(Rifiutato):
        imposte.scegli(c, "DOC-000001", True, "abc")
    with pytest.raises(Rifiutato):
        imposte.scegli(c, "DOC-000001", True, 2025, "Inventata")


def test_nuove_regole_cambiano_il_segno(c, arc, metti, r):
    metti(1, **F)
    arc.importa(scheda(1, testo="1", fiscale=False, regole_fiscali="2025 v2"), pdf("1"))
    assert arc.prendi("DOC-000001")["fiscale"] == 0 and arc.prendi("DOC-000001")["regole_fiscali"] == "2025 v2"


def test_regole_di_un_altro_anno(c, r):
    assert imposte.regole(c, 2025)["esatte"] and not imposte.regole(c, 2026)["esatte"]
    with pytest.raises(Rifiutato):
        imposte.ricevi_regole(c, {"anno": 2025})


def test_zip(c, pl, metti, r):
    pl.file = lambda n, quale: (b"%PDF", "application/pdf")
    metti(1, **F, titolo="Dentista: a/b", mittente="=Studio")
    z = zipfile.ZipFile(io.BytesIO(imposte.pacchetto(c, pl, 2025)))
    assert len(z.namelist()) == 2 and z.namelist()[0].startswith("Spese di malattia/2025-02-14") and z.namelist()[0].count("/") == 1
    assert "'=Studio" in z.read("Indice.csv").decode("utf-8-sig")


def test_accesso_imposte_solo_per_quell_anno(c, metti, r):
    a, b, m = metti(1, **F), metti(2, **F | {"anno_fiscale": 2024}), metti(3, **F, area="Salute", categoria="Fatture mediche", sensibile=True)
    altro = metti(4, area="Salute", categoria="Referti", sensibile=True, fiscale=False)
    k = permessi.crea_agente(c, "Claude")
    with pytest.raises(Rifiutato):
        permessi.attiva(c, 1, [], "30 giorni", imposte=2025)
    permessi.attiva(c, 1, [], "8 ore", imposte=2025)
    p = permessi.accesso(c, k)
    assert [permessi.puo_vedere(p, d) for d in (a, b, m, altro)] == [True, False, True, False]


def test_agenda_e_pagate(c, metti):
    oggi = date.today()
    g = lambda n: (oggi + timedelta(days=n)).isoformat()
    metti(1, data=g(-10), scadenza=g(5))
    metti(2, data=g(-40), scadenza=g(-3))
    metti(3, data=g(-10), scadenza=g(8), importo=20.0)
    metti(4, data=g(-10), scadenza=g(9))
    c.execute("INSERT INTO conto(id,nome) VALUES(1,'Conto')")
    c.execute("INSERT INTO movimento(conto,data,descrizione,esercente,importo_cent,valuta,impronta) VALUES(1,?,'AZIENDA ELETTRICA PROVA SA','azienda elettrica prova',2000,'CHF','x')", (g(-1),))
    c.execute("UPDATE documento SET pagato=?, pagato_si=1 WHERE id='DOC-000004'", (g(0),))
    assert [(x["documento"], x["mancano"]) for x in panoramica.agenda(c)] == [("DOC-000002", -3), ("DOC-000001", 5)]


def test_stesso_periodo_dell_anno_prima(c, metti):
    metti(1, data="2024-03-01")
    metti(2, data="2024-11-01")
    metti(3, data="2025-02-01")
    s = panoramica.soldi(c, date(2025, 6, 30))
    assert (s["totale"], s["prima"]) == (48735, 48735)


def test_salute_divisa_per_persona(c, metti):
    v = {"data": "2025-01-02", "nome": "Glucosio", "valore": 9, "unita": "mmol/L", "minimo": 3.9, "massimo": 5.6, "pagina": 1}
    for n, chi in ((1, "Anna Prova"), (2, "Luca Prova")):
        metti(n, persone=[chi], area="Salute", categoria="Esami di laboratorio")
        salute.proponi(c, f"DOC-{n:06d}", [v | {"valore": 9 if n == 1 else 5}])
        salute.conferma(c, n, v | {"valore": 9 if n == 1 else 5})
    assert [s[0] for s in salute.serie(c)] == ["Anna Prova", "Luca Prova"]
    salute.proponi(c, "DOC-000002", [v | {"data": "2025-02-10", "valore": 90}])
    assert any("valore:3" in k and dove == "/salute?sezione=confermare" for k, _, _, dove in panoramica.da_controllare(c))
    p = panoramica.persone_salute(c)
    assert len(p["Anna Prova"]["fuori"]) == 1 and p["Luca Prova"]["fuori"] == []


def test_fiscale_senza_anno_resta_da_confermare(c, metti):
    from portale import imposte, strumenti
    metti(1)
    c.execute("UPDATE documento SET data='2026-01-20', anno_riferimento=NULL, fiscale=1, anno_fiscale=NULL, fiscale_da_confermare=1, voce_fiscale='Spese mediche', motivo_fiscale='Cure del 2025.', da_verificare=0 WHERE id='DOC-000001'")
    for anno, quanti in ((2024, 1), (2025, 1), (2026, 1)):
        v = imposte.dossier(c, anno)["valutare"]
        assert len(v) == quanti and all(x["perche"] == "Anno da confermare. Cure del 2025." for x in v)

    class S(strumenti.SessioneLocale):
        def visibili(self, *a):
            return []
    r = strumenti.imposte_anno(S(c, None, "x"), 2025)
    assert r["da_decidere_che_non_vedi"] == 1 and r["documenti_ancora_da_decidere"] == []
    imposte.scegli(c, "DOC-000001", True, 2025)
    assert imposte.dossier(c, 2026)["valutare"] == [] and imposte.dossier(c, 2025)["quanti"] == 1


def test_ogni_anno_si_apre_anche_senza_le_sue_regole(app, dentro, pl):  # noqa: F811
    from portale.archivio import Archivio
    c, a = app.state.c, Archivio(app.state.c, pl)
    imposte.ricevi_regole(c, {"anno": 2025, "versione": 1, "voci": [{"nome": "Premi", "atteso": True}]})
    f = {"fiscale": True, "voce_fiscale": "Premi"}
    for n, titolo, k in ((1, "Premio vecchio", {"anno_fiscale": 2022, **f}), (2, "Premio di oggi", {"anno_fiscale": 2026, **f}), (3, "Voce sparita", {"anno_fiscale": 2026, "fiscale": True, "voce_fiscale": "Altra"}),
                         (4, "Da decidere", {"fiscale": None, "data": "2019-05-01"})):
        a.importa(scheda(n, testo=str(n), titolo=titolo, **k), pdf(str(n)))
    assert {2026, 2022, 2019} <= set(imposte.anni(c)) and dict(imposte.segnati(c)) == {2022: 1, 2026: 2}
    vede = lambda anno: {t for t in ("Premio vecchio", "Premio di oggi", "Voce sparita", "Da decidere") if t in dentro.get(f"/imposte?anno={anno}").text}
    assert [vede(x) for x in (2022, 2026, 2019, 2024)] == [{"Premio vecchio"}, {"Premio di oggi", "Voce sparita"}, {"Da decidere"}, set()]
    imposte.completa(c, 2022, "Premi", True)
    assert "la dichiarazione può partire" not in dentro.get("/imposte?anno=2022").text  # mancano le regole del 2022
    assert "/imposte?anno=2022" in dentro.get("/").text and "imposte 2022" in dentro.get("/documenti").text


def test_un_documento_puo_servire_in_piu_anni(app, dentro, pl):  # noqa: F811
    from portale.archivio import Archivio
    c, a = app.state.c, Archivio(app.state.c, pl)
    imposte.ricevi_regole(c, {"anno": 2025, "versione": 1, "voci": [{"nome": "Premi"}, {"nome": "Mutuo", "conta_il_pagamento": True}]})
    f = {"titolo": "Stima della casa", "fiscale": True, "anno_fiscale": 2025, "voce_fiscale": "Premi"}
    a.importa(scheda(1, testo="1", altri_anni_fiscali=[2026, 2024, 2025, "x"], **f), pdf("1"))
    a.importa(scheda(2, testo="2", fiscale=True, anno_fiscale=2025, altri_anni_fiscali=[2026], voce_fiscale="Mutuo", pagato_il="2026-02-01", fiscale_da_confermare=True), pdf("2"))
    leggi = lambda: tuple(c.execute("SELECT anno_fiscale, altri_anni_fiscali, voce_fiscale FROM documento WHERE id='DOC-000001'").fetchone())
    assert leggi() == (2025, "[2024, 2026]", "Premi") and dict(imposte.segnati(c)) == {2024: 1, 2025: 2, 2026: 2} and {2024, 2025, 2026} <= set(imposte.anni(c))
    assert all("Stima della casa" in dentro.get(f"/imposte?anno={x}").text for x in (2024, 2025, 2026)) and "Stima della casa" not in dentro.get("/imposte?anno=2023").text
    assert [[d["id"] for d in imposte.dossier(c, x)["valutare"]] for x in (2025, 2026)] == [["DOC-000002"]] * 2 and "Risulta pagata" not in dentro.get("/imposte?anno=2026").text
    ok = lambda x: permessi.puo_vedere(permessi.Permesso(1, "x", frozenset(), False, False, x), c.execute("SELECT * FROM documento WHERE id='DOC-000001'").fetchone())
    assert [ok(x) for x in (2023, 2024, 2025, 2026)] == [False, True, True, True]
    assert "imposte 2024 e 2025 e 2026" in dentro.get("/documenti").text
    imposte.scegli(c, "DOC-000001", True, 2026, "Mutuo")  # cambio la voce dalla pagina del 2026: gli altri anni restano
    assert leggi() == (2026, "[2024, 2025]", "Mutuo")
    imposte.scegli(c, "DOC-000001", True, 2026, "Mutuo", "2025")
    a.importa(scheda(1, testo="1", altri_anni_fiscali=[2024], motivi_verifica=["altro"], **f), None)
    assert leggi() == (2026, "[2025]", "Mutuo")
    with pytest.raises(Rifiutato):
        imposte.scegli(c, "DOC-000001", True, 2026, "Mutuo", "1025")
    imposte.scegli(c, "DOC-000001", True, 2026, "Mutuo", "")
    assert leggi() == (2026, "[]", "Mutuo")


def test_regole_provvisorie_e_limiti_di_un_altro_anno(app, dentro, c):  # noqa: F811
    c = app.state.c
    r = lambda anno, **k: imposte.ricevi_regole(c, {"anno": anno, "versione": 1, "voci": [{"nome": "Premi", "limiti": f"CHF 5000 nel {anno}", "atteso": True}]} | k)
    r(2025), r(2026)
    assert [(imposte.regole(c, a)["esatte"], imposte.regole(c, a)["provvisorie"]) for a in (2025, 2026)] == [(True, False), (True, True)]
    assert "CHF 5000 nel 2025" in dentro.get("/imposte?anno=2025").text and "CHF 5000" not in dentro.get("/imposte?anno=2023").text
    t = dentro.get("/imposte?anno=2026").text
    assert "provvisorie" in t and "CHF 5000 nel 2026" in t
    r(2026, provvisorie=False)
    assert not imposte.regole(c, 2026)["provvisorie"]


def test_una_stima_vale_finche_non_ne_arriva_una_nuova(app, dentro, pl):  # noqa: F811
    from portale.archivio import Archivio
    c, a = app.state.c, Archivio(app.state.c, pl)
    imposte.ricevi_regole(c, {"anno": 2025, "versione": 1, "voci": [{"nome": imposte.RESTA_VALIDA, "atteso": True}, {"nome": "Premi"}]})
    f = {"fiscale": True, "voce_fiscale": imposte.RESTA_VALIDA, "tipo": "Decisione"}
    for n, titolo, k in ((1, "Stima fondo 12", {"anno_fiscale": 2022, **f}), (2, "Nuova stima fondo 12", {"anno_fiscale": 2025, "altri_anni_fiscali": [2024], **f}), (3, "Stima fondo 99", {"anno_fiscale": 2023, **f}),
                         (4, "Cartella ipotecaria fondo 99", {"anno_fiscale": 2025, **f, "tipo": "Altro"}), (5, "Avviso generale", {"anno_fiscale": 2025, **f, "tipo": "Lettera"}), (6, "Premio", {"anno_fiscale": 2022, **f, "voce_fiscale": "Premi"})):
        a.importa(scheda(n, testo=str(n), titolo=titolo, parole_chiave=[], **k), pdf(str(n)))
    ids = lambda anno: [int(d["id"][-1]) for v in imposte.dossier(c, anno)["voci"] for d in v["documenti"]]
    assert [sorted(ids(x)) for x in (2021, 2022, 2023, 2024, 2025, 2026)] == [[], [1, 6], [1, 3], [1, 2, 3], [2, 3, 4, 5], [2, 3, 4, 5]]
    assert {x: imposte.segnati(c)[x] for x in imposte.anni(c)} == {x: imposte.dossier(c, x)["quanti"] for x in imposte.anni(c)}
    assert "Una stima vale" in dentro.get("/imposte?anno=2026").text and "Una stima vale" not in dentro.get("/imposte?anno=2022").text
    chiave = permessi.crea_agente(c, "Claude")
    permessi.attiva(c, 1, [], "8 ore", imposte=2026)
    p = permessi.accesso(c, chiave)
    assert [n for n in range(1, 7) if permessi.puo_vedere(p, a.prendi(f"DOC-{n:06d}"))] == [2, 3, 4, 5]


def test_un_attestato_in_due_voci(c, pl, arc, metti, dentro):  # noqa: F811
    imposte.ricevi_regole(c, REGOLE | {"voci": [{"nome": "Premi", "atteso": True}, {"nome": "Cure", "atteso": True, "regola_anno": "anno del pagamento"}]})
    due = F | {"voce_fiscale": "Premi", "voci_fiscali": [{"voce": "Premi", "importo": 1234.5}, {"voce": "Cure", "importo": 67.85}], "tipo": "Attestato", "importo": None, "titolo": "Attestato della cassa"}
    metti(1, **due)
    x = imposte.dossier(c, 2025)
    assert {v["nome"]: v["totali"] for v in x["voci"]} == {"Premi": {"CHF": 123450}, "Cure": {"CHF": 6785}} and x["quanti"] == 1
    assert x["mancano"] == x["sciolti"] == x["valutare"] == []  # l'importo è già quello dell'anno: non si chiede quando è stata pagata
    c2 = dentro.app.state.c
    imposte.ricevi_regole(c2, REGOLE | {"voci": [{"nome": "Premi"}, {"nome": "Cure"}]})
    Archivio(c2, pl).importa(scheda(1, testo="1", **due), pdf("1"))
    pagina, doc = dentro.get("/imposte?anno=2025").text, dentro.get("/documento/DOC-000001").text
    assert pagina.count("Attestato della cassa") == 2 and "67.85" in pagina and "1’234.50" in pagina.replace("'", "’").replace("&#39;", "’")
    assert "«Premi» con" in doc and "«Cure» con" in doc
    pl.file = lambda n, quale: (b"%PDF", "application/pdf")
    z = zipfile.ZipFile(io.BytesIO(imposte.pacchetto(c, pl, 2025)))
    indice = z.read("Indice.csv").decode("utf-8-sig")
    assert [n.split("/")[0] for n in z.namelist()[:2]] == ["Premi", "Cure"] and ";1234.50;" in indice and ";67.85;" in indice
    imposte.scegli(c, "DOC-000001", True, 2025, "Premi")  # confermare una delle sue voci non toglie l'altra
    assert all(v["documenti"] for v in imposte.dossier(c, 2025)["voci"])
    metti(2, **due | {"voci_fiscali": [{"voce": "Premi", "importo": None}, {"voce": "Sconosciuta", "importo": 5}]})
    assert [d["id"] for d in imposte.dossier(c, 2025)["sciolti"]] == ["DOC-000002"]
    imposte.scegli(c, "DOC-000002", True, 2025, "Cure")
    assert arc.prendi("DOC-000002")["voci_fiscali"] == "[]" and arc.prendi("DOC-000002")["voce_fiscale"] == "Cure"


@pytest.mark.parametrize("voci", [["Premi"], [{"importo": 3}], [{"voce": "Premi", "importo": "tre"}], [{"voce": "Premi"}, {"voce": "Premi"}], [{"voce": "Cure", "importo": 3}],
                                  [{"voce": "Premi", "importo": 3, "anno": "2025"}], [{"voce": "Premi", "anno": 2025}], [{"voce": "Premi", "importo": 3, "anno": 2025}, {"voce": "Premi", "importo": 4, "anno": 2025}]])
def test_voci_fiscali_sbagliate(metti, voci):
    with pytest.raises(Rifiutato):
        metti(1, **F | {"voce_fiscale": "Premi", "voci_fiscali": voci})


@pytest.mark.parametrize("campi, che", [
    ({"motivo_fiscale": "È un'entrata, non una spesa: il contributo riduce la spesa deducibile."}, "entrata"),
    ({"motivo_fiscale": "Il sussidio riduce i premi deducibili."}, "entrata"),
    ({"motivo_fiscale": "La riduzione abbassa i premi deducibili."}, "entrata"),
    ({"riassunto": "Conteggio dell'imposta. Restano CHF 1'234.50 a favore di Anna."}, "entrata"),
    ({"motivo_fiscale": "Prova del pagamento. Non va sommata alla fattura."}, "prova"),
    ({"motivo_fiscale": "È un'entrata.", "genere_fiscale": "spesa"}, "spesa"),
    ({"genere_fiscale": "entrata"}, "entrata"),
    ({"genere_fiscale": "altro"}, "spesa"),
    ({"motivo_fiscale": "Contributi versati al pilastro 3a."}, "spesa"),
    ({"motivo_fiscale": "Contributo annuo del consorzio, da pagare."}, "spesa"),
    ({"motivo_fiscale": "Premi al netto del sussidio."}, "spesa"),
    ({"motivo_fiscale": "Conta solo la parte non rimborsata."}, "spesa")])
def test_genere_di_un_documento_fiscale(c, metti, campi, che):
    metti(1, **F | campi)
    assert imposte.genere(c.execute("SELECT * FROM documento").fetchone()) == che


def test_contributi_ricevuti_fuori_dal_totale(app, dentro, pl):  # noqa: F811
    from portale import strumenti
    c, a = app.state.c, Archivio(app.state.c, pl)
    imposte.ricevi_regole(c, {"anno": 2025, "versione": 1, "voci": [{"nome": n} for n in ("Lavori", "Salario", "Atti fiscali")]})
    metti = lambda i, voce, importo, **x: a.importa(scheda(i, testo=str(i), **F | {"voce_fiscale": voce, "importo": importo} | x), pdf(str(i)))
    metti(1, "Lavori", 1000)
    metti(2, "Lavori", 300, tipo="Decisione", motivo_fiscale="È un'entrata, non una spesa.")
    metti(3, "Lavori", 1000, tipo="Altro", genere_fiscale="prova")
    metti(4, "Salario", 500, motivo_fiscale="Entrata del 2025.")
    metti(5, "Atti fiscali", 40, genere_fiscale="entrata")
    v = {x["nome"]: x for x in imposte.dossier(c, 2025)["voci"]}
    assert (v["Lavori"]["totali"], v["Lavori"]["ricevuti"], v["Lavori"]["prove"]) == ({"CHF": 100000}, {"CHF": 30000}, 1)
    assert (v["Salario"]["totali"], v["Salario"]["ricevuti"]) == ({"CHF": 50000}, {})  # qui le entrate sono la voce stessa
    assert (v["Atti fiscali"]["totali"], v["Atti fiscali"]["ricevuti"]) == ({}, {"CHF": 4000})
    t = dentro.get("/imposte?anno=2025").text
    assert t.count("Contributi ricevuti: ") == 1 and t.count("Possono ridurre la deduzione") == 1 and t.count("Soldi ricevuti: ") == 1 and "Una prova di pagamento non è sommata" in t
    x = next(x for x in strumenti.imposte_anno(strumenti.SessioneLocale(c, None, "x"), 2025)["voci"] if x["nome"] == "Lavori")
    assert x["totali_documenti"] == {"CHF": 1000} and x["ricevuti_non_sottratti"] == {"CHF": 300} and x["prove_di_pagamento_non_sommate"] == 1


def test_importo_di_un_anno_solo(app, dentro, pl):  # noqa: F811
    from portale import strumenti
    c, a = app.state.c, Archivio(app.state.c, pl)
    for anno in (2025, 2026):
        imposte.ricevi_regole(c, {"anno": anno, "versione": 1, "voci": [{"nome": "Interessi"}, {"nome": "Premi"}]})
    def metti(i, voci):
        a.importa(scheda(i, testo=str(i), **F | {"altri_anni_fiscali": [2026], "voce_fiscale": "Interessi", "voci_fiscali": voci, "importo": 9000}), pdf(str(i)))
    totali = lambda anno: {v["nome"]: v["totali"] for v in imposte.dossier(c, anno)["voci"]}
    metti(1, [{"voce": "Interessi", "importo": 12.5, "anno": 2025}, {"voce": "Premi", "importo": 7}])
    assert totali(2025) == {"Interessi": {"CHF": 1250}, "Premi": {"CHF": 700}} and totali(2026) == {"Interessi": {}, "Premi": {"CHF": 700}}  # senza anno vale sempre
    assert "Importo da verificare" in dentro.get("/imposte?anno=2026").text and "Importo da verificare" not in dentro.get("/imposte?anno=2025").text
    assert "solo per il 2025" in dentro.get("/documento/DOC-000001").text
    v = {anno: strumenti.imposte_anno(strumenti.SessioneLocale(c, None, "x"), anno)["voci"][0]["documenti"][0] for anno in (2025, 2026)}
    assert v[2025]["importo"] == 12.5 and "importo_da_verificare" not in v[2025] and v[2026]["importo"] is None and v[2026]["importo_da_verificare"]
    pl.file = lambda n, quale: (b"%PDF", "application/pdf")
    assert ";da verificare;" in zipfile.ZipFile(io.BytesIO(imposte.pacchetto(c, pl, 2026))).read("Indice.csv").decode("utf-8-sig")
    metti(2, [{"voce": "Interessi", "importo": 1, "anno": 2025}, {"voce": "Interessi", "importo": 2, "anno": 2026}])
    assert totali(2025)["Interessi"] == {"CHF": 1350} and totali(2026)["Interessi"] == {"CHF": 200}


def test_stima_con_anno_vale_anche_dopo(c, metti):
    imposte.ricevi_regole(c, REGOLE | {"voci": [{"nome": imposte.RESTA_VALIDA}]})
    metti(1, **F | {"anno_fiscale": 2023, "voce_fiscale": imposte.RESTA_VALIDA, "voci_fiscali": [{"voce": imposte.RESTA_VALIDA, "importo": 50, "anno": 2023}]})
    assert imposte.dossier(c, 2025)["voci"][0]["totali"] == {"CHF": 5000}
