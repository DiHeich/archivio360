"""Le ricariche dal cloud Wallbox, con un cloud finto. Numeri tutti inventati."""
import json
import sys
from base64 import b64encode
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from fogli_finti import consumi
from test_web import PC, app, csrf, dentro, fuori  # noqa: F401

from portale import casa, persone

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import wallbox  # noqa: E402

ORA = int(datetime(2031, 8, 3, 12).timestamp())
t = lambda *x: int(datetime(*x).timestamp())


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    x = {"password": "parola-finta", "viste": [], "colonnine": [{"id": 7, "name": "Garage"}], "codice": 200, "limite": 1000, "conta": True, "unita": "kWh", "inizio": "start",
         "ricariche": {"a": (t(2030, 11, 30, 23), 12.5), "b": (t(2031, 1, 5), 20), "c": (t(2031, 3, 2), 8), "d": (t(2031, 3, 9), 4.25)}}

    def get(via, params=None, headers=None, auth=None, **k):
        x["viste"].append((via, params))
        r = lambda codice, corpo=None: httpx.Response(codice, json=corpo, request=httpx.Request("GET", via))
        assert not k["follow_redirects"] and via.startswith("https://")
        if via == wallbox.ACCESSO:
            giusta = b64encode(f"io@esempio.test:{x['password']}".encode()).decode()
            chiesta = next(auth.auth_flow(httpx.Request("GET", via))).headers["Authorization"]
            return r(200, {"data": {"attributes": {"token": "gettone-finto"}}}) if chiesta == f"Basic {giusta}" else r(401)
        assert headers["Authorization"] == "Bearer gettone-finto"
        if x["codice"] != 200:
            return r(x["codice"])
        if via == wallbox.COLONNINE:
            return r(200, {"result": {"groups": [{"chargers": x["colonnine"]}]}})
        dentro_ = [(k, v) for k, v in x["ricariche"].items() if params["start_date"] <= v[0] <= params["end_date"]]
        return r(200, {"meta": {"count": min(len(dentro_), x["limite"]) if x["conta"] == "pagina" else len(dentro_)} if x["conta"] else {}, "data": [{"id": k, "attributes": {x["inizio"]: a, "energy": e * (1000 if x["unita"] == "Wh" else 1), "energy_unit": x["unita"], "user_email": "segreta@esempio.test"}} for k, (a, e) in dentro_[:x["limite"]]]})

    chiavi = {}
    monkeypatch.setattr(wallbox.httpx, "get", get)
    monkeypatch.setattr(wallbox, "DATI", tmp_path / "dati")
    monkeypatch.setattr(wallbox, "PAUSA", 0)
    monkeypatch.setattr(wallbox.segreti_windows, "leggi", chiavi.get)
    monkeypatch.setattr(wallbox.segreti_windows, "conserva", lambda n, u, p: chiavi.__setitem__(n, (u, p)))
    monkeypatch.setattr(wallbox.segreti_windows, "togli", lambda n: chiavi.pop(n, None))
    return x | {"chiavi": chiavi, "x": x}


def collegata(cloud):
    cloud["chiavi"][wallbox.CREDENZIALE] = ("io@esempio.test", "parola-finta")
    wallbox.stato({"colonnina": {"id": 7, "nome": "Garage"}})


def test_mesi_e_un_anno_letto_una_volta(cloud):
    collegata(cloud)
    inviati = []
    assert wallbox.giro(lambda via, d: inviati.append((via, d)), adesso=ORA) == "4 ricariche lette"
    via, d = inviati[0]
    assert via == "/api/pc/casa/wallbox" and d["mesi"] == {"2030-11": 12.5, "2031-01": 20, "2031-03": 12.25}
    assert wallbox.giro(None, adesso=ORA + 3600) is None  # non sono passate dodici ore
    cloud["viste"].clear()
    wallbox.giro(lambda *a: None, adesso=ORA + wallbox.OGNI)
    assert [v for v, _ in cloud["viste"]] == [wallbox.ACCESSO, wallbox.RICARICHE]
    salvato = (wallbox.DATI / "wallbox.json").read_text("utf-8")
    assert not any(s in salvato for s in ("segreta", "parola-finta", "gettone", "io@"))


@pytest.mark.parametrize("conta,inizio", [(True, "start"), (False, "start_time"), ("pagina", "start")])
def test_risposta_tagliata(cloud, conta, inizio):
    cloud["x"] |= {"inizio": inizio, "limite": 10, "conta": conta, "unita": "Wh", "ricariche": {str(i): (t(2031, 1 + i // 28, 1 + i % 28, 9), 1) for i in range(60)}}
    collegata(cloud)
    inviati = []
    wallbox.giro(lambda via, d: inviati.append(d), adesso=ORA)
    assert sum(inviati[0]["mesi"].values()) == 60


def test_password_sbagliata_non_si_riprova(cloud):
    collegata(cloud)
    cloud["x"]["password"] = "cambiata"
    with pytest.raises(wallbox.Fermo, match="Collega Wallbox"):
        wallbox.giro(None, adesso=ORA)
    cloud["viste"].clear()
    assert wallbox.giro(None, adesso=ORA + 9 * wallbox.OGNI) is None and not cloud["viste"]
    with pytest.raises(wallbox.Fermo):
        wallbox.giro(None, True, ORA)
    assert not cloud["viste"]


def test_guasti(cloud, monkeypatch):
    collegata(cloud)
    for codice, detto in ((429, "aspettare"), (403, "non può vedere"), (500, "errore")):
        cloud["x"]["codice"] = codice
        with pytest.raises(wallbox.Guasto, match=detto):
            wallbox.giro(None, True, ORA)
    cloud["x"] |= {"codice": 200, "ricariche": {}}
    with pytest.raises(wallbox.Guasto, match="nessuna ricarica"):
        wallbox.giro(None, True, ORA)
    cloud["x"] |= {"ricariche": {"z": (t(2031, 1, 1), 1)}, "unita": "pinte"}
    with pytest.raises(wallbox.Guasto, match="forma nuova"):
        wallbox.giro(None, True, ORA)
    f = (wallbox.DATI / "wallbox_forma.txt").read_text("utf-8")
    assert ".data[].attributes.user_email: str" in f and "segreta" not in f


def test_solo_letture():
    with pytest.raises(ValueError):
        wallbox.leggi("https://api.wall-box.com/v3/chargers/7/remote-action")
    codice = (Path(wallbox.__file__)).read_text("utf-8")
    assert not any(x in codice for x in ("httpx.post", "httpx.put", "httpx.request", "remote-action"))


def test_collega(cloud, monkeypatch, capsys):
    scritti, parole = iter(["io@esempio.test", "io@esempio.test", "2"]), iter(["sbagliata", "parola-finta"])
    monkeypatch.setattr("builtins.input", lambda *a: next(scritti))
    monkeypatch.setattr(wallbox.getpass, "getpass", lambda *a: next(parole))
    monkeypatch.setattr(wallbox.comune, "portale", lambda: lambda *a: None)
    cloud["x"]["colonnine"] = [{"id": 7, "name": "Garage"}, {"id": 8, "name": "Cortile"}]
    wallbox.collega()
    detto = capsys.readouterr().out
    assert "non accetta" in detto and "Collegata: Cortile" in detto and "parola-finta" not in detto
    assert wallbox.stato()["colonnina"]["id"] == 8 and cloud["chiavi"][wallbox.CREDENZIALE] == ("io@esempio.test", "parola-finta")


def test_nel_portale_conta_solo_se_scelta(dentro):  # noqa: F811
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, consumi(), "e.xlsx")
    assert "Collega Wallbox" in dentro.get("/casa/dati").text
    casa.salva_letture(c, "auto_altro", {"2025-06": 90, "2025-07": 30}, "casa")
    dati = {"nome": "Garage", "mesi": {"2025-06": 50, "2025-07": 30, "2025-08": 11}}
    assert dentro.post("/api/pc/casa/wallbox", headers=PC, json=dati).json() == {"salvate": 3}
    assert casa.letture(c, 2025)["auto_altro"][5:8] == [90, 30, None]
    p = dentro.get("/casa/dati").text
    assert "−40" in p and "checked" not in p
    dentro.post("/casa/wallbox", data={"csrf": csrf(dentro), "mesi": ["2025-06", "1999-01"]})
    assert casa.letture(c, 2025)["auto_altro"][5:8] == [50, 30, None] and casa.mesi_wallbox(c) == ["2025-06"]  # solo il mese scelto
    assert "checked" in dentro.get("/casa/dati").text and ("2025-06", 90, 50) in casa.confronta_wallbox(c)
    casa.salva_letture(c, "auto_altro", {"2025-09": 5}, "casa")
    assert casa.letture(c, 2025)["auto_altro"][8] == 5 and ("2025-09", 5, None) in casa.confronta_wallbox(c)  # un mese senza ricariche non diventa uno zero
    assert "Nessuna" in dentro.get("/casa/dati").text
    dentro.post("/casa/wallbox", data={"csrf": csrf(dentro)})
    assert casa.letture(c, 2025)["auto_altro"][5] == 90
    assert dentro.post("/api/pc/casa/wallbox", headers=PC, json={"mesi": {"x": 1}}).status_code == 422 and json.dumps(casa.giri(c)["wallbox"])
