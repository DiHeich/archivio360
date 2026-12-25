import pytest

from portale import costi, salute
from portale.archivio import Rifiutato
from portale.paperless import cent, denaro


def test_cosa_conta(c, metti):
    attesi = {"Fattura": "si", "Scontrino": "si", "Ricevuta": "si", "Conteggio prestazioni": "da_confermare", "Richiamo": "da_confermare",
              "Decisione": "da_confermare", "Contratto": "no", "Polizza": "no", "Estratto conto": "no", None: "no"}
    for n, (t, e) in enumerate(attesi.items(), 1):
        assert costi.conta(metti(n, tipo=t, mittente=f"Ditta{chr(64 + n)}")) == e, t
    assert costi.conta(metti(50, importo=None, valuta=None)) == "no"


def test_la_scelta_a_mano_vince(c, metti, arc):
    metti(1)
    costi.scegli(c, "DOC-000001", "no")
    assert costi.conta(arc.prendi("DOC-000001")) == "no"
    with pytest.raises(Rifiutato):
        costi.scegli(c, "DOC-000001", "forse")


def test_totali(c, metti):
    metti(1, importo=100.10)
    metti(2, importo=-20, data="2025-03-01")
    metti(3, importo=50, valuta="EUR")
    metti(4, importo=80, data="2024-05-01")
    metti(5, importo=7, data=None, mittente=None)
    metti(6, importo=30, data="2026-01-10", anno_riferimento=2025)
    metti(7, importo=200, tipo="Conteggio prestazioni")
    costi.scegli(c, "DOC-000007", "si")
    t = costi.totali(costi.righe(c), 2025)
    assert t["CHF"]["totale"] == 8010 and t["CHF"]["precedente"] == 8000 and t["CHF"]["rimborsi"] == 20000
    assert t["EUR"]["totale"] == 5000
    assert t["CHF"]["mesi"][1] == 10010 and t["CHF"]["mesi"][2] == -2000
    assert costi.totali(costi.righe(c), None)["CHF"]["totale"] == 700
    r = costi.totali(costi.righe(c), 2025, True)["CHF"]
    assert r["totale"] == 11010 and r["senza_mese"] == 3000


def test_doppioni(c, metti):
    metti(1, data="2025-01-01")
    metti(2, data="2025-02-10", tipo="Ricevuta")
    metti(3, data="2025-06-01")
    assert [(a["id"], b["id"]) for a, b in costi.doppioni(costi.righe(c))] == [("DOC-000001", "DOC-000002")]
    costi.scegli(c, "DOC-000001", "si")
    costi.scegli(c, "DOC-000002", "si")
    assert costi.doppioni(costi.righe(c)) == []


def gruppi(c):
    return [[int(d["id"][-1]) for d in g] for g in costi.doppioni(costi.righe(c))]


def test_una_spesa_a_se_non_torna(c, metti):
    for n in (1, 2, 3):
        metti(n, data=f"2025-01-0{n}")
    assert gruppi(c) == [[1, 2, 3]]  # un gruppo solo, ognuna una volta
    costi.scegli(c, "DOC-000001", "a_se")
    assert gruppi(c) == [[2, 3]] and costi.conta(costi.righe(c)[0]) == "si"
    costi.scegli(c, "DOC-000002", "a_se")
    assert gruppi(c) == []  # ne resta una: niente da confrontare
    c.execute("UPDATE documento SET a_se='2020-01-01T00:00:00+00:00' WHERE id='DOC-000001'")
    assert gruppi(c) == [[1, 3]]  # arrivata dopo la risposta: si chiede


@pytest.mark.parametrize("uno, due, tipi, dubbio", [
    ("Pedaggio, 03.05.2024", "Pedaggio, 22.05.2024", ("Fattura", "Fattura"), False), ("Multa n. 700111", "Multa n. 700222", ("Fattura", "Fattura"), False),
    ("Multa n. 700111", "Multa n. 700111", ("Fattura", "Fattura"), True), ("Multa n. 700111", "Multa", ("Fattura", "Fattura"), True),
    ("Pedaggio, 03.05.2024", "Pedaggio, 06.05.2024", ("Fattura", "Ricevuta"), True)])
def test_date_e_numeri_diversi_sono_spese_diverse(c, metti, uno, due, tipi, dubbio):
    metti(1, titolo=uno, tipo=tipi[0], data="2026-07-02"), metti(2, titolo=due, tipo=tipi[1], data="2026-07-12")
    assert bool(gruppi(c)) == dubbio


V = {"data": "2025-01-02", "nome": "Glucosio", "valore": 5.1, "unita": "mmol/L", "minimo": 3.9, "massimo": 5.6, "pagina": 1}


def test_solo_confermati_nei_grafici(c, metti):
    metti(1)
    assert salute.proponi(c, "DOC-000001", [V, V, {**V, "unita": "mg/dL", "valore": "92"}]) == 2
    assert salute.serie(c) == []
    salute.conferma(c, 1, {**V, "valore": "5,2"})
    salute.conferma(c, 1, {**V, "valore": "5,2"})
    salute.conferma(c, 2, {**V, "unita": "mg/dL", "valore": 92})
    s = salute.serie(c)
    assert [(n, u, [r["valore"] for r in g]) for _, n, u, g in s] == [("Glucosio", "mmol/L", [5.2]), ("Glucosio", "mg/dL", [92.0])]
    with pytest.raises(Rifiutato):
        salute.conferma(c, 2, V)
    # Riproporre non riapre ciò che il proprietario ha già deciso.
    salute.scarta(c, 2)
    assert salute.proponi(c, "DOC-000001", [{**V, "unita": "mg/dL"}]) == 0


@pytest.mark.parametrize("sbagliato", [{"valore": "abc"}, {"valore": "nan"}, {"data": "ieri"}, {"nome": " "}])
def test_valori_non_validi(sbagliato):
    with pytest.raises(Rifiutato):
        salute.pulisci({**V, **sbagliato})


def test_denaro():
    for v, n in (("CHF", 48735), ("EUR", -5), ("CHF", 0)):
        assert cent(denaro(v, n)) == (v, n)
    assert cent("") == (None, None) and denaro("CHF", None) is None


def test_una_decisione_per_tutto_il_tipo(c, metti, arc):
    metti(1, tipo="Decisione"), metti(2, tipo="Decisione"), metti(3, tipo="Richiamo")
    costi.scegli(c, "DOC-000001", "si")
    assert costi.scegli_tipo(c, "Decisione", "no") == 1
    assert [arc.prendi(f"DOC-00000{n}")["costo"] for n in (1, 2, 3)] == ["si", "no", None]


def test_conferma_un_referto_intero(c, metti):
    metti(1), metti(2)
    v = {"data": "2025-02-01", "unita": "g/L", "valore": 1}
    salute.proponi(c, "DOC-000001", [v | {"nome": "A"}, v | {"nome": "B"}])
    salute.proponi(c, "DOC-000002", [v | {"nome": "A"}])
    assert salute.conferma_referto(c, "DOC-000001") == 2 and salute.conferma_referto(c, "DOC-000001") == 0
    assert c.execute("SELECT count(*) FROM valore WHERE stato='proposto'").fetchone()[0] == 1


@pytest.mark.parametrize("uno, due, tipi, dubbio", [
    ("Premio agosto 2026", "Premio settembre 2026", ("Ricevuta", "Ricevuta"), False), ("Premio agosto 2026", "Premio agosto 2026", ("Ricevuta", "Ricevuta"), True),
    ("Premio agosto 2026", "Premio", ("Ricevuta", "Ricevuta"), True), ("Premio agosto 2026", "Pagamento settembre 2026", ("Fattura", "Ricevuta"), True)])
def test_un_premio_mensile_non_e_un_doppione(c, metti, uno, due, tipi, dubbio):
    metti(1, titolo=uno, tipo=tipi[0], data="2026-07-02"), metti(2, titolo=due, tipo=tipi[1], data="2026-07-27")
    assert bool(costi.doppioni(costi.righe(c))) == dubbio
