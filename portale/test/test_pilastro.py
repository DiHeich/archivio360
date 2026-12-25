"""Terzo pilastro, con polizze e numeri inventati."""
from datetime import date

import pytest
from conftest import scheda
from test_web import app, csrf, dentro, fuori, manda  # noqa: F401

from conftest import pdf
from portale import fissi, persone, pilastro
from portale.archivio import Rifiutato

OGGI = date(2026, 6, 15)
P = {"area": "Previdenza", "categoria": "Terzo pilastro", "mittente": "Vita Finta SA", "scadenza": None, "importo": None}


def carte():
    """Una polizza tradizionale, 111222, e una con i fondi, 333444."""
    lettera = dict(P, tipo="Lettera")
    return [
        dict(P, tipo="Polizza", titolo="Polizza 111222", data=date.today().isoformat(), riassunto="Polizza 111222"),
        dict(P, tipo="Polizza", titolo="Polizza 333444", data=date.today().isoformat(), riassunto="Polizza 333444"),
        dict(lettera, titolo="Valore 111222", data="2026-01-20", riassunto="Valore della polizza 111222: al 01.01.2026 saldo CHF 6'400.00, di cui riscatto CHF 6'100.00, eccedenze CHF 200.00 e premi pagati in eccesso CHF 100.00."),
        dict(lettera, titolo="Fondi 333444", data="2025-01-10", riassunto="Fondi della polizza 333444: CHF 6'000.00 al 31.12.2024."),
        dict(lettera, titolo="Valore 333444", data="2026-01-22", riassunto="Polizza 333444: al 31.12.2025 parti acquisite CHF 9'000.00, valore di riscatto CHF 7'000.00."),
        dict(lettera, titolo="Eccedenze 333444", data="2025-07-10", riassunto="Eccedenze della polizza 333444: CHF 30.00 attribuiti il 01.08.2025."),
        dict(P, tipo="Attestato", titolo="Attestato 111222", data="2026-01-09", importo=1300, riassunto="Attestazione dei contributi versati nel 2025 al pilastro 3a, polizza 111222: CHF 1'300.00."),
        dict(P, tipo="Ricevuta", titolo="Premio 111222", data="2026-02-01", importo=100, pagato_il="2026-02-01", riassunto="Premio della polizza 111222"),
    ]


def voce(numero, fine, importo):
    return {"tipo": "Vita e infortuni", "nome": f"Vita {numero}", "fornitore": "Vita Finta SA", "persona": None, "importo": importo, "valuta": "CHF", "ogni": 1, "rinnovo": fine, "preavviso": None, "polizza": numero, "copertura": None, "franchigia": None}


@pytest.fixture
def due(c, metti):
    d = [metti(n, **k) for n, k in enumerate(carte(), 1)]
    fissi.dal_documento(c, d[0], [voce("111222", "2040-01-01", 100)])
    fissi.dal_documento(c, d[1], [voce("333444", "2042-07-01", 200)])
    a, b = pilastro.polizze(c)
    pilastro.salva(c, a["id"], dict(inizio="2020-01-01", garantito="25'000", tasso="1,2"))
    pilastro.salva(c, b["id"], dict(inizio="2022-07-01", garantito="45000", tasso="0.6", parte="7000", parte_data="2025-12-31", nei_fondi="300"))
    return c


def test_legge_versamenti_e_valori_dai_riassunti(due):
    a, b = pilastro.polizze(due)
    assert a["versato"] == {2025: (130000, "DOC-000007")} and a["contratto"]["id"] == "DOC-000001"
    assert a["valori"] == [{"giorno": "2026-01-01", "totale": 630000, "riscatto": 630000, "eccedenze": 20000, "documento": "DOC-000003"}]  # il premio anticipato non è un valore
    assert [(v["giorno"], v["totale"], v["riscatto"]) for v in b["valori"]] == [("2024-12-31", 600000, None), ("2025-12-31", 900000, 700000)]
    assert b["eccedenza"] == (3000, "2025-08-01", "DOC-000006")


def test_versato_da_attestati_contratto_e_pagamenti(due):
    q = pilastro.quadro(due, persone.nostro(due), oggi=OGGI)
    a, b = q["polizze"]
    assert a["anni"][2024] == (120000, "contratto") and a["anni"][2025] == (130000, "attestato")
    assert a["anni"][2026] == (10000 + 6 * 10000, "pagamenti")  # pagato una volta, mancano le rate da luglio
    assert a["anni"][2027] == (120000, "futuro") and a["anni"][2040][0] == 0 and b["anni"][2022][0] == 6 * 20000
    assert b["anni"][2042][0] == 6 * 20000 and q["finora"] == a["finora"] + b["finora"]


def test_la_previsione_arriva_alla_somma_garantita(due):
    for r in pilastro.RENDIMENTI:
        for p in pilastro.quadro(due, persone.nostro(due), r, OGGI)["polizze"]:
            garantita, fondi = p["alla_fine"]
            assert abs(garantita - p["condizioni"]["garantito"]) <= 1 and fondi > 0
            serie = [x for x, _ in p["futuro"].values()]
            assert serie == sorted(serie)
    basso, alto = (pilastro.quadro(due, persone.nostro(due), r, OGGI)["alla_fine"] for r in (0, 4))
    assert basso < alto
    b = pilastro.quadro(due, persone.nostro(due), 0, OGGI)["polizze"][1]
    assert abs(b["alla_fine"][1] - (200000 + 33000 * 16.5)) < 200  # al 0% i fondi sono quelli di oggi più quanto ci entra


def test_dopo_la_scadenza_la_somma_resta_e_i_vuoti_non_si_inventano(due):
    q = pilastro.quadro(due, persone.nostro(due), oggi=OGGI)
    r = {x["anno"]: x for x in q["righe"]}
    a, b = q["polizze"]
    assert r[2042]["valore"] == sum(a["alla_fine"]) + sum(b["alla_fine"]) == q["alla_fine"]
    assert r[2040]["scade"] == [a] and r[2023]["valore"] is None and r[2025]["valore"] == 630000 + 900000
    assert not any(x["valore"] for x in q["righe"] if x["anno"] < 2025)  # della prima non c'è un valore più vecchio


def test_senza_condizioni_niente_previsione(due):
    b = pilastro.polizze(due)[1]
    pilastro.salva(due, b["id"], dict(garantito="45000", nei_fondi="300"))
    q = pilastro.quadro(due, persone.nostro(due), oggi=OGGI)
    assert [p["id"] for p in q["manca"]] == [b["id"]] and q["alla_fine"] is None and q["righe"][-1]["valore"] is None
    for v in (dict(tasso="abc"), dict(tasso="nan"), dict(tasso="50"), dict(parte="100"), dict(garantito="x")):
        with pytest.raises(Rifiutato):
            pilastro.salva(due, b["id"], v)
    with pytest.raises(Rifiutato):
        pilastro.salva(due, 99, {})


def test_pagina(app, dentro):  # noqa: F811
    assert "Non c'è ancora una polizza" in dentro.get("/pilastro").text
    for n, k in enumerate(carte(), 1):
        manda(dentro, scheda(n, testo=str(n), **k), pdf(str(n)))
    from test_web import PC
    for n, v in ((1, voce("111222", "2040-01-01", 100)), (2, voce("333444", "2042-07-01", 200))):
        assert dentro.post(f"/api/pc/fissi/DOC-{n:06d}", headers=PC, json={"voci": [v]}).status_code == 200
    p = dentro.get("/pilastro").text
    assert "Per la previsione mancano le condizioni" in p and "<svg" in p
    t = csrf(dentro)
    assert dentro.post("/pilastro/1", data={"garantito": "1"}).status_code == 403
    assert dentro.post("/pilastro/1", data=dict(csrf=t, inizio="2020-01-01", garantito="25000", tasso="1.2")).status_code == 303
    assert dentro.post("/pilastro/2", data=dict(csrf=t, inizio="2022-07-01", garantito="45000", tasso="0.6", parte="7000", parte_data="2025-12-31", nei_fondi="300")).status_code == 303
    p = dentro.get("/pilastro?fondi=4").text
    assert "70’000" in p and "Fondi al 4%" in p and "Scade Vita 111222" in p and "/documento/DOC-000003" in p and "Per la previsione mancano" not in p
    assert dentro.get("/pilastro?fondi=99").status_code == 200
