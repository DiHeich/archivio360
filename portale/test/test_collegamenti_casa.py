"""I collegamenti della casa si mettono in pausa, si regolano e si tolgono dalle impostazioni. Nomi e numeri tutti inventati."""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fogli_finti import consumi
from test_casa import ha  # noqa: F401
from test_web import PC, app, csrf, dentro, fuori  # noqa: F401

from portale import casa, db, persone
from portale.archivio import Rifiutato

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import casa_comune  # noqa: E402
import energia  # noqa: E402
import myses  # noqa: E402
import segreti_windows  # noqa: E402
import servizio  # noqa: E402
import shelly  # noqa: E402
import wallbox  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="gira sul PC di casa")
TUTTE = ("myses", "shelly", "home_assistant", "wallbox")


@pytest.fixture
def c(dentro):  # noqa: F811
    persone.imposta(dentro.app.state.c, [{"nome": "Mario Prova"}])
    return dentro.app.state.c


@pytest.fixture
def pc(dentro, c, tmp_path, monkeypatch):  # noqa: F811
    """I programmi del PC parlano al portale di prova; credenziali e stato sono finti."""
    def chiama(via, dati=None):
        r = dentro.get(via, headers=PC) if dati is None else dentro.post(via, json=dati, headers=PC)
        if r.status_code >= 400:
            raise OSError(r.status_code)
        return r.json()

    chiavi = {}
    monkeypatch.setattr(casa_comune.comune, "portale", lambda: chiama)
    monkeypatch.setattr(segreti_windows, "leggi", chiavi.get)
    monkeypatch.setattr(segreti_windows, "conserva", lambda n, u, p: chiavi.__setitem__(n, (u, p)))
    monkeypatch.setattr(segreti_windows, "togli", lambda n: chiavi.pop(n, None))
    for x in (myses, shelly, wallbox):
        monkeypatch.setattr(x, "DATI", tmp_path / "dati")
    monkeypatch.setattr(energia, "SEGRETO", tmp_path / "home_assistant")
    monkeypatch.setattr(energia, "STATO", tmp_path / "dati" / "home_assistant.json")
    chiama.chiavi = chiavi
    return chiama


def salva(dentro, fonte, **k):  # noqa: F811
    r = dentro.post(f"/impostazioni/casa/{fonte}", data={"csrf": csrf(dentro)} | k, follow_redirects=True)
    assert r.status_code == 200
    return r.text.replace("&#39;", "'")


def accendi(c):
    for k in TUTTE:
        casa.collegato(c, k)


def test_chi_non_tocca_niente_resta_come_prima(c, pc):
    assert {k: (x["acceso"], x["ogni"], x["scollega"]) for k, x in casa.per_il_pc(c).items()} == {"myses": (True, 168, False), "shelly": (True, 1, False), "home_assistant": (True, 1, False), "wallbox": (True, 12, False)}
    assert casa.per_il_pc(c)["myses"]["cosa"] == ["fatture", "consumi"] and casa.giri(c)["wallbox"]["contatore"] == "auto_altro"
    # chi era già collegato prima di queste scelte lo resta
    db.scrivi_impostazione(c, "casa_giri", json.dumps({"myses": {"visto": "2031-08-01T10:00:00+00:00", "esito": "ok"}, "wallbox": {"errore": "Il cloud non risponde"}}))
    db.scrivi_impostazione(c, "casa_fonti", json.dumps({"visto": "2031-08-01T10:00:00+00:00", "scelte": {"mio": "sensor.x"}}))
    assert [k for k, x in casa.giri(c).items() if x["collegato"]] == ["myses", "home_assistant", "wallbox"]


def test_pausa_e_frequenza(dentro, c, pc):  # noqa: F811
    assert "Non collegato" in dentro.get("/impostazioni").text
    with pytest.raises(Rifiutato):
        casa.regola_giro(c, "shelly", True, 1)  # niente da regolare finché non è collegato
    accendi(c)
    assert "Salvato" in salva(dentro, "shelly", ogni="24")
    x = pc("/api/pc/casa/collegamenti", {})["fonti"]["shelly"]
    assert not x["acceso"] and x["ogni"] == 24 and "In pausa" in dentro.get("/impostazioni").text and "In pausa" in dentro.get("/casa/dati").text
    for via in ("/casa/aggiorna", "/impostazioni/casa/shelly"):
        dentro.post(via, data={"csrf": csrf(dentro), "fonte": "shelly", "azione": "aggiorna"})
    assert casa.da_fare(c) == []
    salva(dentro, "shelly", ogni="24", acceso="true")
    assert casa.da_fare(c) == ["shelly"]  # riacceso, legge subito
    salva(dentro, "shelly", ogni="6", acceso="true")
    assert casa.da_fare(c) == [] and "ogni 6 ore" in dentro.get("/casa/dati").text
    for fonte, troppo in (("shelly", 0), ("home_assistant", 0), ("wallbox", 1), ("myses", 6)):  # sotto il minimo di ogni servizio non si scende
        with pytest.raises(Rifiutato):
            casa.regola_giro(c, fonte, True, troppo, ["consumi"], "auto_mio")
        assert casa.DI_SOLITO[fonte] in casa.OGNI[fonte] and set(casa.OGNI[fonte]) <= set(casa.QUANDO)


def test_quando_tocca():
    x = {"acceso": True, "ogni": 6}
    assert not casa_comune.tocca(x, False, 0, 5 * 3600) and casa_comune.tocca(x, False, 0, 6 * 3600) and casa_comune.tocca(x, True, 0, 60)
    assert not casa_comune.tocca(x, False, 0, 6 * 3600, 24)
    assert not casa_comune.tocca(x | {"acceso": False}, True, 0, 9e9)


def test_in_pausa_nessun_programma_legge(c, pc, monkeypatch):
    accendi(c)
    for k in TUTTE:
        casa.regola_giro(c, k, False, casa.DI_SOLITO[k], ["fatture"], "auto_altro")
    pc.chiavi |= {myses.CREDENZIALE: ("io", "finta"), wallbox.CREDENZIALE: ("io", "finta"), f"{shelly.CREDENZIALE} cloud": ("x.shelly.cloud", "finta")}
    wallbox.stato({"colonnina": {"id": 7, "nome": "Garage"}})
    shelly.stato({"contatori": {}})
    energia.SEGRETO.write_bytes(b"cifrato")
    letti = []
    for x, nome in ((myses, "giro"), (shelly, "giro"), (wallbox, "giro"), (energia, "apri")):
        monkeypatch.setattr(x, nome, lambda *a, **k: letti.append(1))
    for subito in (False, True):
        for x in (myses, shelly, wallbox, energia):
            x.prova(subito)
    assert not letti and len(pc.chiavi) == 3 and energia.SEGRETO.is_file()  # la pausa non cancella niente


def test_ogni_programma_segue_la_frequenza(c, pc, monkeypatch):
    accendi(c)
    letti, adesso = [], int(time.time())
    pc.chiavi |= {myses.CREDENZIALE: ("io", "finta"), wallbox.CREDENZIALE: ("io", "finta")}
    monkeypatch.setattr(myses, "giro", lambda *a, **k: letti.append(("myses", k["cosa"])) or "ok")
    monkeypatch.setattr(shelly, "giro", lambda *a: letti.append("shelly") or "ok")
    monkeypatch.setattr(wallbox, "entra", lambda *a: "gettone")
    monkeypatch.setattr(wallbox, "aggiorna", lambda s, *a: letti.append("wallbox") or s.update(ricariche={"a": [adesso, 5]}))
    monkeypatch.setattr(wallbox, "mesi", lambda r: {"2031-07": 5})

    def tutti():
        letti.clear()
        shelly.stato({"provato": adesso - 2 * 3600})
        wallbox.stato({"colonnina": {"id": 7, "nome": "Garage"}, "provato": adesso - 13 * 3600})
        myses.stato({"ultimo": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()})
        for x in (myses, shelly, wallbox):
            x.prova()
            x.prova()  # subito dopo non è più il momento
        return letti

    assert tutti() == ["shelly", "wallbox"]
    casa.regola_giro(c, "shelly", True, 6)
    casa.regola_giro(c, "wallbox", True, 24, contatore="auto_altro")
    casa.regola_giro(c, "myses", True, 24, ["consumi"])
    assert tutti() == [("myses", ["consumi"])]


def test_myses_scarica_solo_quello_scelto(tmp_path, monkeypatch):
    fatti = []
    monkeypatch.setattr(myses, "DATI", tmp_path)
    monkeypatch.setattr(myses, "apri", lambda *a: (type("B", (), {"chiudi": lambda s: None})(), "1"))
    monkeypatch.setattr(myses, "fatture", lambda *a: fatti.append("fatture"))
    monkeypatch.setattr(myses, "consegna", lambda n: 0)
    monkeypatch.setattr(myses, "consumi", lambda *a: fatti.append("consumi") or b"")
    assert myses.giro("io", "finta", manda=lambda *a: None, cosa=["fatture"]) == "Nessuna fattura nuova." and fatti == ["fatture"]
    fatti.clear()
    assert myses.giro("io", "finta", manda=lambda *a: None, cosa=["consumi"]) == "Consumi aggiornati." and fatti == ["consumi", "consumi"]


def test_scelta_di_myses(dentro, c, pc):  # noqa: F811
    accendi(c)
    with pytest.raises(Rifiutato, match="almeno una cosa"):
        casa.regola_giro(c, "myses", True, 168)
    salva(dentro, "myses", acceso="true", ogni="720", cosa="fatture")
    assert pc("/api/pc/casa/collegamenti", {})["fonti"]["myses"] == {"acceso": True, "ogni": 720, "cosa": ["fatture"], "scollega": False}
    assert "Fatture nuove, una volta al mese" in dentro.get("/casa/dati").text


def test_la_wallbox_segue_l_auto_scelta(dentro, c, pc):  # noqa: F811
    casa.importa(c, consumi(), "e.xlsx")
    casa.salva_letture(c, "auto_mio", {"2025-06": 70}, "casa")
    casa.salva_letture(c, "auto_altro", {"2025-06": 90}, "casa")
    pc("/api/pc/casa/wallbox", {"mesi": {"2025-06": 50}})
    casa.scegli_wallbox(c, ["2025-06"])
    assert casa.letture(c, 2025)["auto_altro"][5] == 50 and casa.letture(c, 2025)["auto_mio"][5] == 70
    assert "passate all'altra auto" in salva(dentro, "wallbox", acceso="true", ogni="12", contatore="auto_mio")
    pc("/api/pc/casa/wallbox", {"mesi": {"2025-06": 51, "2025-07": 9}})
    assert casa.letture(c, 2025)["auto_mio"][5] == 51 and casa.letture(c, 2025)["auto_altro"][5] == 90
    assert [r[0] for r in c.execute("SELECT DISTINCT contatore FROM casa_lettura WHERE fonte='wallbox'")] == ["auto_mio"] and ("2025-06", 70, 51) in casa.confronta_wallbox(c)
    with pytest.raises(Rifiutato):
        casa.regola_giro(c, "wallbox", True, 12, contatore="pompa")


def test_scollega_toglie_e_controlla(dentro, c, pc, monkeypatch, capsys):  # noqa: F811
    accendi(c)
    casa.ricevi_statistiche(c, {"elenco": [{"id": "sensor.x"}]})
    casa.scegli_fonti(c, {"mio": "sensor.x"})
    casa.salva_letture(c, "mio", {"2025-06": 70}, "casa")
    pc.chiavi |= {myses.CREDENZIALE: ("io", "finta"), wallbox.CREDENZIALE: ("io", "finta"), f"{shelly.CREDENZIALE} cloud": ("x", "finta"), f"{shelly.CREDENZIALE} AA": ("admin", "finta")}
    myses.stato({"ultimo": datetime.now(timezone.utc).isoformat(), "viste": ["a"]})
    wallbox.stato({"colonnina": {"id": 7, "nome": "Garage"}})
    shelly.stato({"contatori": {"AA": {}}})
    energia.SEGRETO.write_bytes(b"cifrato")
    assert servizio.da_scollegare() == []
    for k in TUTTE:
        assert "il PC toglie la credenziale" in salva(dentro, k, azione="scollega")
    assert not any(x["acceso"] for x in casa.per_il_pc(c).values()) and set(servizio.da_scollegare()) == set(servizio.CASA.values())
    monkeypatch.setattr(sys, "argv", ["myses.py", "scollega"])
    myses.main()
    wallbox.scollega(), shelly.scollega(), energia.scollega()
    assert not pc.chiavi and not energia.SEGRETO.exists() and "ho controllato" in capsys.readouterr().out
    assert servizio.da_scollegare() == [] and not any(x["collegato"] for x in casa.giri(c).values())
    assert myses.stato()["viste"] == ["a"]  # ricollegando, le fatture già consegnate non tornano
    assert casa.fonti(c)["scelte"] == {"mio": "sensor.x"} and casa.letture(c, 2025)["mio"][5] == 70  # i dati e le scelte restano
    casa.collegato(c, "home_assistant", True)
    assert casa.per_il_pc(c)["home_assistant"]["acceso"] and casa.da_fare(c) == ["home_assistant"]


def test_scollega_che_non_riesce_si_vede(c, pc, monkeypatch):
    accendi(c)
    pc.chiavi[wallbox.CREDENZIALE] = ("io", "finta")
    monkeypatch.setattr(segreti_windows, "togli", lambda n: False)
    casa.chiedi_scollega(c, "wallbox")
    with pytest.raises(SystemExit, match="ancora su questo PC"):
        wallbox.scollega()
    x = casa.giri(c)["wallbox"]
    assert x["collegato"] and not x["scollega"] and "ancora su questo PC" in x["errore"]
    casa.chiedi_scollega(c, "home_assistant")
    casa.scollegato(c, "home_assistant", "ancora su questo PC")
    assert not casa.giri(c)["home_assistant"]["scollega"] and casa.giri(c)["home_assistant"]["errore"]


def test_autorizzazione_scaduta(dentro, c, pc, ha, monkeypatch):  # noqa: F811
    accendi(c)
    assert not casa.da_rinnovare(c)
    pc.chiavi |= {myses.CREDENZIALE: ("io", "finta"), wallbox.CREDENZIALE: ("io", "finta"), f"{shelly.CREDENZIALE} cloud": ("x", "finta")}
    wallbox.stato({"colonnina": {"id": 7, "nome": "Garage"}})
    shelly.stato({"contatori": {}, "cloud_fermo": True, "cloud": {"AA": {"nome": "Finto", "mesi": {"2031-07": [5, 0]}}}})
    energia.SEGRETO.write_bytes(b"cifrato")
    prove = []

    def ferma(errore):
        def f(*a, **k):
            raise errore
        return f

    monkeypatch.setattr(energia, "apri", lambda: prove.append(1) or {"indirizzo": ha[0], "token": "scaduto"})
    monkeypatch.setattr(myses, "giro", ferma(myses.Fermo("mySES non ha accettato la password")))
    monkeypatch.setattr(wallbox, "entra", ferma(wallbox.Fermo("Wallbox non accetta la password")))
    for x in (myses, shelly, wallbox, energia):
        x.prova()
    assert set(casa.da_rinnovare(c)) == set(TUTTE)
    assert {f"collegamento:{k}" for k in TUTTE} <= set(pc("/api/pc/avvisi")["chiavi"])  # da qui nasce la notifica di Windows
    assert "collegamenti della casa da autorizzare di nuovo" in dentro.get("/controllare").text and "Va autorizzato di nuovo" in dentro.get("/impostazioni").text
    energia.stato({"provato": int(time.time()) - 2 * 3600, "fermo": True})
    energia.prova()
    assert len(prove) == 1  # un token rifiutato si riprova una volta al giorno, non ogni ora
    casa.regola_giro(c, "wallbox", False, 12, contatore="auto_altro")
    assert "wallbox" not in casa.da_rinnovare(c)  # in pausa non chiede niente
    casa.collegato(c, "myses")
    casa.ricevi_statistiche(c, {"elenco": []})
    assert casa.da_rinnovare(c) == ["shelly"]


def test_un_guasto_non_chiede_di_ricollegare(c, pc, monkeypatch):
    accendi(c)
    energia.SEGRETO.write_bytes(b"cifrato")
    monkeypatch.setattr(energia, "apri", lambda: {"indirizzo": "http://127.0.0.1:9", "token": "finto"})
    energia.prova()
    assert "non si raggiunge" in casa.giri(c)["home_assistant"]["errore"] and not casa.da_rinnovare(c)


def test_il_menu_senza_la_casa(dentro, c):  # noqa: F811
    voce = '<a href="/casa"'
    casa.salva_letture(c, "mio", {"2025-06": 70}, "casa")
    assert voce in dentro.get("/").text
    dentro.post("/impostazioni/casa_menu", data={"csrf": csrf(dentro), "valore": "no"})
    assert voce not in dentro.get("/").text and dentro.get("/casa").status_code == 200 and casa.letture(c, 2025)["mio"][5] == 70
    dentro.post("/impostazioni/casa_menu", data={"csrf": csrf(dentro), "valore": "si"})
    assert voce in dentro.get("/").text


def test_solo_il_pc_e_chi_e_entrato(fuori):  # noqa: F811
    for via in ("collegamenti", "collegato", "scollegato"):
        assert fuori.post(f"/api/pc/casa/{via}", json={}).status_code == 401
    assert fuori.post("/impostazioni/casa/myses", data={"azione": "scollega"}, follow_redirects=False).status_code in (303, 401, 403)
