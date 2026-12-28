import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import scheda

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import comune
import letture
from portale import fissi as fissi_app
from test_fissi import voce
from test_pc import sinc  # noqa: F401
from test_web import PC, app, dentro, fuori, manda  # noqa: F401
from conftest import pdf


def data_valida(s):
    return s if s and s.startswith("20") and len(s) == 10 else None


MOV = {"data": "2025-03-04", "descrizione": "Negozio Prova", "importo": 12.5, "valuta": "CHF", "entrata": False}
TESTO = "Premio annuo CHF 1'200.00 polizza 12.345.678 Negozio 12.50 Glucosio 5.1 (3.9 - 5.6)"


@pytest.fixture
def giro(dentro, tmp_path):
    def portale(via, dati=None):
        r = dentro.get(via, headers=PC) if dati is None else dentro.post(via, headers=PC, json=dati)
        if r.status_code >= 400:
            raise OSError(f"HTTP {r.status_code}")
        return r.json()

    def f(**file):
        for nome, dati in file.items():
            (tmp_path / f"{nome.replace('__', '.').replace('_', '-')}.json").write_text(json.dumps(dati), "utf-8")
        return letture.invia(portale, lambda i: ({"data": "2025-03-01"}, [TESTO]), data_valida, tmp_path)
    f.portale, f.dove = portale, tmp_path
    return f


def test_polizza_estratto_ed_esami_arrivano_nel_portale(giro, dentro, app):
    c = app.state.c
    manda(dentro, scheda(1, testo="1", tipo="Polizza", area="Assicurazioni", categoria="Auto"), pdf("1"))
    manda(dentro, scheda(2, testo="2", tipo="Estratto conto", area="Finanze", categoria="Conti e carte"), pdf("2"))
    manda(dentro, scheda(3, testo="3", tipo="Referto", area="Salute", categoria="Esami di laboratorio"), pdf("3"))
    assert [n for n, *_ in letture.lavori(giro.portale)[0]] == ["DOC-000001.fissi", "DOC-000002.estratto", "DOC-000003.esami"]
    assert "2 documenti aspettano" in dentro.get("/fissi").text and "1 documento aspetta" in dentro.get("/salute").text
    esito = giro(DOC_000001__fissi={"voci": [voce()]}, DOC_000002__estratto={"movimenti": [MOV], "persona": None},
                 DOC_000003__esami={"data_prelievo": None, "valori": [{"nome": "Glucosio", "valore": 5.1, "unita": "mmol/L", "minimo": 3.9, "massimo": 5.6, "pagina": 1}]})
    assert len(esito) == 3 and all("inviato" in x for x in esito) and not list(giro.dove.glob("DOC-*.json")), esito
    assert c.execute("SELECT importo_cent FROM fisso").fetchone()[0] == 120000 and c.execute("SELECT importo_cent FROM movimento").fetchone()[0] == 1250
    assert tuple(c.execute("SELECT data, valore, stato FROM valore").fetchone()) == ("2025-03-01", 5.1, "proposto")
    assert not letture.lavori(giro.portale)[0] and "aspett" not in dentro.get("/fissi").text


def test_due_carte_dello_stesso_emittente(giro, dentro, app):
    """Chi emette le carte è lo stesso: se il titolo nomina un conto che c'è già, i movimenti vanno lì."""
    c = app.state.c
    for nome in ("Carta Finta", "Carta Finta Oro"):
        c.execute("INSERT INTO conto(nome) VALUES(?)", (nome,))
    manda(dentro, scheda(1, testo="1", tipo="Estratto conto", area="Finanze", categoria="Conti e carte", titolo="Carta Finta Oro marzo 2026", mittente="Emittente Finto SA"), pdf("1"))
    manda(dentro, scheda(2, testo="2", tipo="Estratto conto", area="Finanze", categoria="Conti e carte", titolo="Conteggio di marzo", mittente="Emittente Finto SA"), pdf("2"))
    giro(DOC_000001__estratto={"movimenti": [MOV], "persona": None}, DOC_000002__estratto={"movimenti": [MOV], "persona": None})
    assert {tuple(r) for r in c.execute("SELECT m.documento, k.nome FROM movimento m JOIN conto k ON k.id=m.conto")} == {("DOC-000001", "Carta Finta Oro"), ("DOC-000002", "Emittente Finto SA")}


def test_cifra_non_letta_va_riguardata_e_niente_parte(giro, dentro, app):
    manda(dentro, scheda(1, testo="1", tipo="Polizza"), pdf("1"))
    assert "riguarda l'immagine" in giro(DOC_000001__fissi={"voci": [voce(importo=1300)]})[0]
    assert app.state.c.execute("SELECT count(*) FROM fisso").fetchone()[0] == 0 and (giro.dove / "DOC-000001.fissi.json").exists()
    assert "inviato" in giro(DOC_000001__fissi={"voci": [voce(importo=1300)], "visti": [1300]})[0]


def test_la_fine_e_facoltativa(giro, dentro, app):
    """Una disdetta confermata porta l'ultimo giorno; una lettura senza «fine» non lo cancella."""
    c, oggi = app.state.c, date.today()
    fine = (oggi + timedelta(days=60)).isoformat()
    for n in (1, 2):
        manda(dentro, scheda(n, testo=str(n), tipo="Polizza"), pdf(str(n)))
    assert "inviato" in giro(DOC_000001__fissi={"voci": [voce(fine=fine)]})[0]
    r = c.execute("SELECT * FROM fisso").fetchone()
    assert (r["fine"], r["stato"]) == (fine, "attivo")
    assert "inviato" in giro(DOC_000002__fissi={"voci": [voce()]})[0]
    assert c.execute("SELECT fine FROM fisso").fetchall()[0][0] == fine
    fissi_app.chiudi_disdette(c, oggi + timedelta(days=61))
    assert c.execute("SELECT stato FROM fisso").fetchone()[0] == "finito"


def test_un_contratto_che_deve_cominciare(giro, dentro, app):
    """Con «inizio» nel futuro la voce si vede ma non conta ancora."""
    c, inizio = app.state.c, (date.today() + timedelta(days=60)).isoformat()
    manda(dentro, scheda(1, testo="1", tipo="Polizza"), pdf("1"))
    assert "inviato" in giro(DOC_000001__fissi={"voci": [voce(inizio=inizio)]})[0]
    r = c.execute("SELECT * FROM fisso").fetchone()
    assert (r["inizio"], r["stato"]) == (inizio, "attivo") and fissi_app.futura(r)


@pytest.mark.parametrize("genere,dati,errore", [
    ("fissi", {"voci": [voce(inizio="01.03.2030")]}, "data valida"),
    ("fissi", {"voci": [voce(fine="01.03.2030")]}, "data valida"),
    ("fissi", {"voci": [voce(ogni=None)]}, "senza periodo"), ("fissi", {"voci": [voce(tipo="Barca")]}, "non è tra"), ("fissi", {"voci": [voce(rinnovo="31.12.2025")]}, "data valida"),
    ("fissi", {"voci": [voce(), voce(nome="Altra")]}, "vale per 2 voci"), ("fissi", {"voci": [{"nome": "x"}]}, "campi mancanti"), ("fissi", [], "deve essere object"),
    ("estratto", {"movimenti": [MOV | {"data": None}], "persona": None}, "servono una data"), ("estratto", {"movimenti": [MOV | {"importo": "12.5"}], "persona": None}, "deve essere number"),
    ("esami", {"data_prelievo": None, "valori": [{"nome": "G", "valore": 5.1, "unita": "", "minimo": None, "massimo": None, "pagina": 2}]}, "pagina 2 su 1")])
def test_errori_detti_prima_di_inviare(genere, dati, errore):
    from portale import fissi
    assert errore in " ".join(letture.controlla(genere, dati, [], TESTO, 1, fissi.TIPI, data_valida))


def test_file_rotto_o_illeggibile_non_ferma_gli_altri(giro, dentro):
    for n in (1, 2):
        manda(dentro, scheda(n, testo=str(n), tipo="Contratto"), pdf(str(n)))
    (giro.dove / "DOC-000001.fissi.json").write_text("{")
    esito = giro(DOC_000002__fissi={"errore": True}, DOC_000009__fissi={"voci": []})
    assert "non inviato" in esito[0] and "inviato" in esito[1] and "non è tra le letture" in esito[2]


def test_interruttore(tmp_path):
    f = tmp_path / "lettore.txt"
    assert comune.lettore(tmp_path) == "qwen"
    for testo, chi in (("claude\n", "claude"), (" Qwen ", "qwen"), ("qualcosa", "claude")):
        f.write_text(testo)
        assert comune.lettore(tmp_path) == chi
    (tmp_path / "_metadati").mkdir()
    (tmp_path / "_metadati" / "DOC-000001.json").write_text('{"modello": "Claude"}')
    assert comune.letto_da_claude(tmp_path, "DOC-000001") and not comune.letto_da_claude(tmp_path, "DOC-000002")


def test_con_claude_il_modello_locale_non_parte(monkeypatch, tmp_path):
    import esami
    import fissi
    (tmp_path / "segreti").mkdir()
    (tmp_path / "segreti" / "chiave_pc").write_text("chiave-di-prova")
    for x in (esami, fissi):
        monkeypatch.setattr(x, "QUI", tmp_path / "pc")
        monkeypatch.setattr(x, "lettore", lambda d: "claude")
        monkeypatch.setattr(comune, "portale", lambda: lambda *a, **k: pytest.fail("non deve chiedere nulla"))
        x.main()


def test_file_dal_portale_in_attesa(sinc, dentro, app):  # noqa: F811
    sinc.lavoro.mkdir(exist_ok=True)
    (sinc.lavoro / "lettore.txt").write_text("claude")
    app.state.c.execute("UPDATE documento SET stato='attesa'")
    sinc.metti(1), sinc.giro()
    app.state.c.execute("UPDATE documento SET stato='attesa'")
    t = dentro.get("/documenti?solo=attesa").text
    assert "1 in attesa di lettura" in t and "legge Claude" in t and "In attesa di lettura. Lo legge Claude" in dentro.get("/documento/DOC-000001").text


def test_estratto_di_un_prestito_non_da_movimenti(giro, dentro):
    manda(dentro, scheda(1, testo="1", tipo="Estratto conto", area="Finanze", categoria="Prestiti"), pdf("1"))
    manda(dentro, scheda(2, testo="2", tipo="Estratto conto", area="Finanze", categoria="Conti e carte"), pdf("2"))
    assert [n for n, *_ in letture.lavori(giro.portale)[0]] == ["DOC-000002.estratto"]


def test_nota_di_credito_non_e_una_spesa(dentro, app):
    from portale import costi
    manda(dentro, scheda(1, testo="1", tipo="Altro", area="Casa", categoria="Energia e acqua", importo=84.35), pdf("1"))
    assert costi.conta(app.state.c.execute("SELECT * FROM documento").fetchone()) == "no"
