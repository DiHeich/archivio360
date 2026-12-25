import json

import pytest
from conftest import pdf, scheda
from test_web import PC, app, csrf, dentro, fuori, manda  # noqa: F401

from portale import chat


def fai(dentro, testo="Quanto ho speso?", **k):  # noqa: F811
    return dentro.post("/chiedi", data={"csrf": csrf(dentro), "testo": testo, **k})


def usa(t, n, nome, **a):
    return t.post(f"/api/pc/domanda/{n}/strumento", headers=PC, json={"nome": nome, "argomenti": a})


def test_domanda_strumento_risposta(dentro, app):  # noqa: F811
    manda(dentro, scheda(1, area="Salute", categoria="Fatture mediche"), pdf())
    r = fai(dentro)
    assert r.headers["location"] == "/chiedi/1"
    assert "in attesa" not in dentro.get("/chiedi/1").text and "Ferma" in dentro.get("/chiedi/1").text
    q = dentro.get("/api/pc/domanda", headers=PC).json()
    assert q["domanda"] == "Quanto ho speso?" and q["prima"] == []
    assert usa(dentro, q["id"], "cerca_documenti").json()["risultato"]["spesa_totale_dei_trovati"] == {"CHF": 487.35}
    app.state.c.execute("UPDATE documento SET area=area")
    assert usa(dentro, q["id"], "cancella_tutto").json()["errore"]
    assert usa(dentro, q["id"], "cerca_documenti", inventato=1).json()["errore"]
    assert "non esiste" in usa(dentro, q["id"], "leggi_documento", id="DOC-000009").json()["errore"]
    assert dentro.post(f"/api/pc/domanda/{q['id']}", headers=PC, json={"risposta": "Hai speso **487.35** in DOC-000001 <script>", "stato": "fatto"}).json()["continua"]
    t = dentro.get("/chiedi/1").text
    assert '<a href="/documento/DOC-000001">Conguaglio energia</a>' in t and "<strong>487.35</strong>" in t and "&lt;script&gt;" in t
    assert usa(dentro, q["id"], "cerca_documenti").status_code == 409
    fai(dentro, "E l'anno prima?", conversazione=1)
    assert dentro.get("/api/pc/domanda", headers=PC).json()["prima"][0]["domanda"] == "Quanto ho speso?"


def test_fermata(dentro):  # noqa: F811
    fai(dentro)
    q = dentro.get("/api/pc/domanda", headers=PC).json()
    dentro.post("/chiedi/1/ferma", data={"csrf": csrf(dentro)})
    assert dentro.post(f"/api/pc/domanda/{q['id']}", headers=PC, json={"risposta": "x"}).json() == {"continua": False}
    assert usa(dentro, q["id"], "scadenze", giorni=3).status_code == 409


def test_domande_solo_a_chi_e_dentro(fuori):  # noqa: F811
    assert fuori.get("/chiedi").status_code == 303 and fuori.get("/api/pc/domanda").status_code == 401
    assert fuori.post("/api/pc/domanda/1/strumento", json={"nome": "scadenze"}).status_code == 401


def test_domanda_abbandonata_riparte(c):
    chat.chiedi(c, "a")
    m = chat.prossima(c)
    assert chat.prossima(c) is None
    c.execute("UPDATE messaggio SET visto='2020-01-01T00:00:00+00:00'")
    assert chat.prossima(c)["id"] == m["id"]


def test_elimina_toglie_anche_i_messaggi(c):
    chat.chiedi(c, "a")
    c.execute("DELETE FROM conversazione")
    assert c.execute("SELECT count(*) FROM messaggio").fetchone()[0] == 0


def test_testo_del_modello_neutralizzato(c):
    h = str(chat.mostra(c, "# Titolo\n- uno\n- due\n\n1. tre\n<img src=x onerror=a> [x](http://cattivo) DOC-999999"))
    assert "<ul><li>uno</li><li>due</li></ul>" in h and "<ol><li>tre</li></ol>" in h
    assert "<img" not in h and "<a" not in h and "DOC-999999" in h


class Modello:
    def __init__(self, *giri):
        self.giri, self.visti = list(giri), []

    def __call__(self, messaggi, strumenti):
        self.visti.append(json.loads(json.dumps(messaggi)))
        x = self.giri.pop(0)
        if isinstance(x, str):
            yield "testo", x
            yield "chiamate", []
        else:
            yield "chiamate", [{"id": "1", "type": "function", "function": {"name": x[0], "arguments": x[1]}}]


def test_giro_degli_strumenti():
    import test_pc  # noqa: F401  aggiunge la cartella pc
    from assistente import rispondi
    fatti = []

    def usa_(nome, a):
        fatti.append((nome, a))
        return {"risultato": 1}

    m = Modello(("cerca_documenti", '{"testo":"luce","limite":500}'), ("cerca_documenti", '{"testo":"luce","limite":500}'), ("scadenze", "non json"), "Ecco")
    assert rispondi({"domanda": "x", "prima": []}, usa_, lambda *a: None, m) == "Ecco"
    assert fatti == [("cerca_documenti", {"testo": "luce", "limite": 15})]
    assert "Hai già fatto" in m.visti[2][-1]["content"] and "non validi" in m.visti[3][-1]["content"]


def test_conversazione_lunga_accorciata():
    from assistente import MASSIMO, accorcia
    m = [{"role": "user", "content": "d"}] + [{"role": "tool", "content": str(i) + "x" * 19000} for i in range(6)]
    accorcia(m)
    assert sum(len(x["content"]) for x in m) <= MASSIMO and m[-1]["content"].startswith("5x") and m[1]["content"].startswith("(")


@pytest.mark.parametrize("bloccata", [True, False])
def test_scansioni_prima_ma_non_per_sempre(tmp_path, monkeypatch, bloccata):
    import assistente
    monkeypatch.setattr(assistente, "ATTESA_SCANSIONI", 0.05)
    monkeypatch.setattr(assistente.time, "sleep", lambda s: None)
    monkeypatch.setattr(assistente, "rispondi", lambda *a: "ok")
    if bloccata:
        (tmp_path / "vecchia.pdf").write_bytes(b"x")
    stati = []

    class R:
        status_code = 200

        def __init__(self, j):
            self.json = lambda: j
            self.raise_for_status = lambda: None

    class H:
        def get(self, *a, **k):
            return R({"id": 1, "domanda": "x", "prima": []})

        def post(self, via, json, **k):
            stati.append((json["stato"], json["passo"]))
            return R({"continua": True})

    assert assistente.Assistente(H(), lambda: {}, tmp_path).giro()
    assert stati[-1][0] == "fatto" and any("scansioni" in p for _, p in stati) == bloccata


def test_chiamata_scritta_nel_testo_e_argomenti_inventati():
    from assistente import rispondi
    fatti = []
    grezza = "Cerco.\n<tool_call>\n<function=cerca_movimenti>\n<parameter=anno>\n2026\n</parameter>\n<parameter=testo>\npalestra\n</parameter>\n<parameter=tipo>\nuscite\n</parameter>\n</function>\n</tool_call>"
    m = Modello(grezza, "177 franchi")
    assert rispondi({"domanda": "x", "prima": []}, lambda n, a: fatti.append((n, a)) or {}, lambda *a: None, m) == "177 franchi"
    assert fatti == [("cerca_movimenti", {"anno": 2026, "testo": "palestra"})]


def test_mai_una_chiamata_grezza_come_risposta():
    from assistente import GIRI, rispondi
    m = Modello(*[("scadenze", json.dumps({"giorni": n})) for n in range(GIRI - 1)], "<tool_call>\n<function=scadenze>\n</function>\n</tool_call>")
    assert rispondi({"domanda": "x", "prima": []}, lambda n, a: {}, lambda *a: None, m) == ""
