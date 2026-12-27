"""Più voci scelte insieme, con dati inventati."""
import re

import pytest
from test_acquisti import G, conto, doc  # noqa: F401
from test_web import app, csrf, dentro, fuori  # noqa: F401

from portale import acquisti, config, scelti
from portale.archivio import Rifiutato


@pytest.fixture
def c(app):  # noqa: F811
    return app.state.c


def stato(c, id_):
    return c.execute("SELECT * FROM documento WHERE id=?", (id_,)).fetchone()


def scelta(c):
    return [r[0] for r in c.execute("SELECT scelta FROM movimento ORDER BY id")]


def rifiutata(t, *a, **k):
    """La risposta non vale: si vede l'errore, oppure si torna alla pagina di prima con il motivo."""
    r = manda(t, *a, **k)
    if r.status_code == 422:
        return True
    avviso = re.search(r'role="status">([^<]*)', t.get("/controllare").text)[1]
    return r.headers["location"] == config.PUBBLICO + "/controllare" and any(x in avviso for x in ("Non ho", "Metti prima", "annullare", "non è in archivio", "Non hai"))


def manda(t, dove="/scelti", **k):
    return t.post(dove, data={"csrf": csrf(t), **k}, headers={"referer": config.PUBBLICO + "/controllare"})


def test_una_risposta_per_movimenti_e_documenti_e_si_annulla(c, dentro, doc, monkeypatch):  # noqa: F811
    doc(1, tipo="Contratto", importo=7001, data=G, mittente="Ditta Inventata")
    conto(c, (G, "Carlo Finti rata", 71000), (G, "Anna Finti saldo", 72000), (G, "Terzo Inventato", 73000))
    giri, vera = [], acquisti.collega
    monkeypatch.setattr(acquisti, "collega", lambda c: (giri.append(1), vera(c)))
    r = manda(dentro, azione="no", scelti=["m:1", "m:2", "d:DOC-000001"])
    assert r.status_code == 303 and scelta(c) == ["no", "no", None] and stato(c, "DOC-000001")["costo"] == "no" and len(giri) == 1
    p = dentro.get("/controllare").text
    assert "Risposta salvata per 3 voci" in p and "Ultima risposta: 3 voci" in p
    c.execute("UPDATE movimento SET scelta='conta' WHERE id=2")  # cambiata dopo: non si tocca
    manda(dentro, "/scelti/annulla")
    assert scelta(c) == [None, "conta", None] and stato(c, "DOC-000001")["costo"] is None
    assert rifiutata(dentro, "/scelti/annulla")


def test_una_voce_sbagliata_non_cambia_niente(c, dentro):  # noqa: F811
    conto(c, (G, "Carlo Finti rata", 71000))
    for male in (["m:1", "m:99"], ["m:1", "d:DOC-000999"], ["m:1", "x"], ["m:1", "s:ordini:5:CHF"], ["m:1 OR 1=1"], []):
        assert rifiutata(dentro, azione="no", scelti=male), male
    assert manda(dentro, azione="inventata", scelti=["m:1"]).status_code == 404 and scelta(c) == [None]
    with pytest.raises(Rifiutato):
        scelti.leggi(c, [f"m:{n}" for n in range(scelti.MASSIMO + 1)])


def test_si_abbina_un_documento_mai_proposto(c, dentro, doc):  # noqa: F811
    doc(1, importo=9100, data="2025-06-01", mittente="Falegnameria Finta", titolo="Armadio inventato")
    doc(2, importo=55, data=G, mittente="Altra Ditta", titolo="Penna inventata")
    conto(c, (G, "Rata uno", 4500), (G, "Rata due", 4600))
    r = manda(dentro, azione="abbina", scelti=["m:1", "m:2"])
    assert r.headers["location"].startswith("/scelti/abbina?")
    p = dentro.get(r.headers["location"]).text
    assert p.index("Armadio inventato") < p.index("Penna inventata") and "Torna a Da controllare" in p  # la somma delle due rate
    assert rifiutata(dentro, "/scelti/abbina", documento="DOC-000999", scelti=["m:1"])
    assert manda(dentro, "/scelti/abbina", documento="DOC-000001", scelti=["m:1", "m:2"], ritorno="/controllare").headers["location"] == "/controllare"
    assert scelta(c) == ["DOC-000001"] * 2
    assert {(m["esito"], tuple(m["documenti"])) for m in acquisti.righe(c)} == {("documento", ("DOC-000001",))}
    assert "Armadio inventato" in dentro.get("/movimento/1").text and "Abbina a un altro documento" in dentro.get("/movimento/1").text


def test_modifica_piu_documenti_e_solo_i_campi_riempiti(c, dentro, doc, pl):  # noqa: F811
    for n in (1, 2):
        doc(n, importo=9000 + n, data=G, mittente="Ditta Inventata", titolo=f"Foglio {n}", da_verificare=True)
    voci = ["d:DOC-000001", "d:DOC-000002"]
    p = dentro.get("/scelti/modifica", params={"scelti": voci}).text
    assert "Modifica 2 documenti" in p and 'name="titolo:DOC-000002"' in p
    assert rifiutata(dentro, "/scelti/modifica", scelti=voci)  # niente da cambiare
    prima = [dict(stato(c, i[2:])) for i in voci]
    assert rifiutata(dentro, "/scelti/modifica", scelti=voci, pagato="si", quando="2026-02-03", fiscale="si", anno="1200")
    assert [dict(stato(c, i[2:])) for i in voci] == prima  # un campo sbagliato non lascia niente a metà
    campi = {"titolo:DOC-000001": "Foglio 1", "era_titolo:DOC-000001": "Foglio 1", "importo:DOC-000002": "8123.45", "era_importo:DOC-000002": "9002.00", "data:DOC-000001": "2026-01-05", "era_data:DOC-000001": G}
    r = manda(dentro, "/scelti/modifica", scelti=voci, mittente="Nome Corretto", collocazione="Casa|Lavori e manutenzione", costo="no", pagato="si", quando="2026-02-03", verificati="si", ritorno="/controllare", **campi)
    assert r.headers["location"] == "/controllare"
    a, b = (stato(c, i[2:]) for i in voci)
    assert (a["mittente"], b["mittente"], a["categoria"], b["area"], a["costo"], b["pagato"], a["pagato_si"]) == ("Nome Corretto", "Nome Corretto", "Lavori e manutenzione", "Casa", "no", "2026-02-03", 1)
    assert (a["data"], a["importo_cent"], a["titolo"], b["data"], b["importo_cent"], b["da_verificare"]) == ("2026-01-05", 900100, "Foglio 1", G, 812345, 0)
    assert a["fiscale_mano"] == 0 and a["persone_mano"] == 0 and a["da_inviare"] == 0
    assert "2 documenti modificati" in dentro.get("/controllare").text


def test_se_paperless_ne_rifiuta_uno_si_dice_quale(c, dentro, doc, pl, monkeypatch):  # noqa: F811
    from portale.archivio import Archivio
    for n in (1, 2):
        doc(n, importo=9000 + n, data=G, titolo=f"Foglio {n}", da_verificare=True)
    vera = Archivio.verificato

    def una_no(self, id_):
        if id_ == "DOC-000001":
            raise Rifiutato("prova")
        vera(self, id_)
    monkeypatch.setattr(Archivio, "verificato", una_no)
    manda(dentro, azione="verificati", scelti=["d:DOC-000001", "d:DOC-000002"])
    p = dentro.get("/controllare").text
    assert "Un documento" not in p and "1 documento segnato come verificato. Non riusciti: «Foglio 1»: prova." in p
    assert stato(c, "DOC-000001")["da_verificare"] and not stato(c, "DOC-000002")["da_verificare"]


def test_cestino_solo_con_la_conferma(c, dentro, doc):  # noqa: F811
    doc(1, data=G), doc(2, data=G)
    voci = ["d:DOC-000001", "d:DOC-000002"]
    assert rifiutata(dentro, "/scelti/modifica", scelti=voci, azione="cestino") and stato(c, "DOC-000001")["stato"] == "archiviato"
    manda(dentro, "/scelti/modifica", scelti=voci, azione="cestino", sicuro="si")
    assert {stato(c, i[2:])["stato"] for i in voci} == {"cestino"}
    assert "Ripristina" in dentro.get("/documenti?solo=cestino&scegli=1").text
    manda(dentro, azione="ripristina", scelti=voci)
    assert {stato(c, i[2:])["stato"] for i in voci} == {"archiviato"}


def test_doppioni_e_spese_fisse_insieme(c, dentro, doc):  # noqa: F811
    from portale import fissi
    for n in range(1, 5):
        doc(n, data=G)
    c.execute("UPDATE documento SET doppione_di='DOC-000001' WHERE id IN ('DOC-000002','DOC-000003')")
    c.execute("UPDATE documento SET doppione_di=NULL WHERE id='DOC-000004'")
    manda(dentro, azione="stesso", scelti=["c:DOC-000002", "c:DOC-000003"])
    assert stato(c, "DOC-000002")["stato"] == stato(c, "DOC-000003")["stato"] == "cestino"
    assert rifiutata(dentro, azione="stesso", scelti=["c:DOC-000004"]) and stato(c, "DOC-000004")["stato"] == "archiviato"
    for x in ("Uno", "Due", "Tre"):
        fissi.aggiungi(c, {"tipo": fissi.COSTI[0], "nome": f"Fissa {x}", "importo": "7100", "valuta": "CHF", "ogni": "1"})
    c.execute("UPDATE fisso SET controllato=0")
    c.execute("UPDATE fisso SET importo_cent=NULL WHERE id=2")
    assert "Fissa Tre" in dentro.get("/controllare").text
    manda(dentro, azione="giuste", scelti=["f:1", "f:2"])
    manda(dentro, azione="finite", scelti=["f:3"])
    assert [tuple(r) for r in c.execute("SELECT controllato, stato FROM fisso ORDER BY id")] == [(1, "attivo"), (0, "attivo"), (1, "finito")]


def test_serie_di_ordini_uguali(c, dentro):  # noqa: F811
    conto(c, *((f"2026-0{k}-25", "Ordine permanente", 7770) for k in (1, 2, 3)), (G, "Ordine permanente", 8880))
    p = dentro.get("/controllare").text
    assert 'value="s:ordini:777000:CHF"' in p
    manda(dentro, azione="conta", scelti=["s:ordini:777000:CHF"])
    assert scelta(c).count("conta") == 3


def test_senza_accesso_non_si_risponde(c, fuori):  # noqa: F811
    conto(c, (G, "Carlo Finti rata", 71000))
    assert fuori.get("/scelti/abbina?scelti=m:1").headers.get("location") == "/entra" and fuori.post("/scelti", data={"azione": "no", "scelti": "m:1"}).status_code in (303, 401, 403)
    assert scelta(c) == [None]


def test_liste_con_le_spunte(c, dentro, doc):  # noqa: F811
    doc(1, data=G)
    conto(c, (G, "Carlo Finti rata", 71000))
    for dove in ("/documenti", "/movimenti"):
        assert 'name="scelti"' not in dentro.get(dove).text and 'name="scelti"' in dentro.get(dove + "?scegli=1").text
    assert dentro.post("/scelti", data={"azione": "no", "scelti": "m:1"}).status_code == 403
    assert scelta(c) == [None]
