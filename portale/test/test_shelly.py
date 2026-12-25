"""La lettura diretta dai contatori Shelly, con contatori finti. Numeri tutti inventati."""
import hashlib
import re
import sys
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fogli_finti import consumi
from test_web import PC, app, csrf, dentro, fuori  # noqa: F401

from portale import casa, persone

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import shelly  # noqa: E402

PAROLA = "parola-finta"
ora = lambda *x: int(datetime(*x).timestamp())
H = lambda s: hashlib.sha256(s.encode()).hexdigest()


@pytest.fixture
def contatore(tmp_path, monkeypatch):
    """Un contatore che segna 1 Wh per fase ogni minuto, tranne quando è spento, e controlla davvero la password."""
    x = {"dal": ora(2031, 6, 1), "spento": (0, 0), "viste": [], "adesso": ora(2031, 8, 3)}

    class C(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _manda(self, corpo, codice=200, **capi):
            self.send_response(codice)
            for k, v in {"Content-Length": str(len(corpo)), **capi}.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            self.wfile.write(corpo.encode())

        def do_GET(self):
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/shelly":
                return self._manda('{"mac":"aabbccdd0011","app":"Pro3EM","profile":"triphase","auth_en":true,"name":null}')
            a = dict(re.findall(r'(\w+)="?([^",]+)"?', self.headers.get("Authorization", "")))
            giusto = a and a["response"] == H(f'{H(f"admin:prova:{PAROLA}")}:{a["nonce"]}:{a["nc"]}:{a["cnonce"]}:auth:{H("GET:" + self.path)}')
            if not giusto:
                return self._manda("", 401, WWW_Authenticate='Digest qop="auth", realm="prova", nonce="abc123", algorithm=SHA-256')
            x["viste"].append(u.path)
            if u.path == "/rpc/EMData.GetRecords":
                return self._manda('{"data_blocks":[{"ts":%d,"period":60,"records":9}]}' % x["dal"])
            da, a_ = max(int(q["ts"]), x["dal"]), min(int(q["end_ts"]), x["adesso"])
            righe = [f"{t},1,9,1,9,1,9" for t in range(da - da % 60, a_, 60) if t >= da and not x["spento"][0] <= t < x["spento"][1]]
            self._manda("\n".join(["timestamp,a_total_act_energy,a_fund_act_energy,b_total_act_energy,b_fund_act_energy,c_total_act_energy,c_fund_act_energy", *righe]))

    s = ThreadingHTTPServer(("127.0.0.1", 0), C)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    host = f"127.0.0.1:{s.server_port}"
    monkeypatch.setattr(shelly, "TRATTO", 86400)
    monkeypatch.setattr(shelly, "DATI", tmp_path / "dati")
    monkeypatch.setattr(shelly.segreti_windows, "leggi", lambda nome: None)
    monkeypatch.setattr(shelly, "password_di", lambda i: PAROLA)
    monkeypatch.setattr(shelly, "_chi", lambda h: {"id": shelly.chiedi(h, "/shelly").json()["mac"].upper()})
    shelly.stato({"contatori": {"AABBCCDD0011": {"host": host, "nome": "Shelly 0011"}}})
    yield x
    s.shutdown()


def test_storico_e_giri_dopo(contatore):
    mandati = []
    chiama = lambda via, dati: mandati.append((via, dati))
    contatore["spento"] = (ora(2031, 7, 10), ora(2031, 7, 11))
    assert shelly.giro(chiama, ora(2031, 8, 3)) == "1 contatore aggiornato"
    d = mandati[0][1]["dispositivi"][0]
    assert mandati[0][0] == "/api/pc/casa/shelly" and d["dal"] == "2031-06-01"
    assert d["mesi"] == pytest.approx({"2031-06": 30 * 1440 * .003, "2031-07": 30 * 1440 * .003, "2031-08": 2 * 1440 * .003}) and d["mancano"] == {"2031-06": 0, "2031-07": 96, "2031-08": 0}
    # il contatore ha buttato le misure vecchie: quelle già lette restano, e niente si conta due volte
    contatore.update(dal=ora(2031, 7, 20), adesso=ora(2031, 8, 4), viste=[])
    shelly.giro(chiama, ora(2031, 8, 4))
    d = mandati[1][1]["dispositivi"][0]
    assert d["mesi"] == pytest.approx({"2031-06": 129.6, "2031-07": 129.6, "2031-08": 3 * 4.32}) and contatore["viste"].count("/emdata/0/data.csv") == 1


def test_tre_insieme_e_uno_rotto(contatore):
    s = shelly.stato()
    buono = s["contatori"]["AABBCCDD0011"]
    s["contatori"]["ROTTO"] = {"host": buono["host"], "nome": "Shelly rotto", "dati": {"dal": ora(2031, 6, 1), "fino": ora(2031, 7, 1), "giorni": {"2031-06-01": [5000, 1440]}}}
    shelly.stato(s)
    mandati = []
    shelly_cerca, shelly.cerca = shelly.cerca, lambda: []
    try:
        detto = shelly.giro(lambda via, dati: mandati.append(dati), ora(2031, 8, 3))
    finally:
        shelly.cerca = shelly_cerca
    assert detto == "1 contatore aggiornato. Shelly rotto non risponde, forse è spento"
    assert {d["id"]: d["mesi"]["2031-06"] for d in mandati[0]["dispositivi"]} == pytest.approx({"AABBCCDD0011": 129.6, "ROTTO": 5})


@pytest.mark.skipif(sys.platform != "win32", reason="gira sul PC di casa")
def test_una_lettura_alla_volta(contatore, capsys, monkeypatch):
    monkeypatch.setattr(shelly.comune, "portale", lambda: None)
    primo = shelly.solo_uno()
    shelly.prova()
    assert "già leggendo" in capsys.readouterr().out and not contatore["viste"]
    primo.close()
    shelly.solo_uno().close()


class Nuvola:
    """Un cloud finto: 100 Wh all'ora dal 10 maggio 2031, con un buco se richiesto. Risponde solo alle due letture."""
    chiave, buco, viste = "chiave-finta", "", ()

    def __call__(self, metodo, url, params=None, data=None, **k):
        via, q = urlsplit(url).path, params or data
        assert (metodo, via) in (("POST", "/device/all_status"), ("GET", "/v2/statistics/power-consumption/em-3p")) and url.startswith("https://finto.shelly.cloud/")
        self.viste = (*self.viste, (via, q.get("id"), q.get("date_from")))
        if q["auth_key"] != self.chiave:
            return httpx.Response(200, json={"isok": False, "errors": {"invalid_token": "no"}})
        if via == "/device/all_status":
            return httpx.Response(200, json={"isok": True, "data": {"devices_status": {"aabbccdd0011": {"emdata:0": {}}, "aabbccdd0022": {"emdata:0": {}}, "aabbccdd0033": {"switch:0": {}}}}})
        g, righe = datetime.fromisoformat(q["date_from"]), []
        mese = g.month
        while g.month == mese:
            vuoto = f"{g:%Y-%m-%d}" == self.buco or g < datetime(2031, 5, 10) or g >= datetime(2031, 8, 3)
            righe.append({"datetime": f"{g:%Y-%m-%d %H:%M:%S}", **({"missing": True} if vuoto else {"consumption": 2400, "reversed": 0})})
            g += timedelta(days=1)
        return httpx.Response(200, json={"timezone": "Europe/Zurich", "sum": righe})


@pytest.fixture
def nuvola(contatore, monkeypatch):
    n = Nuvola()
    monkeypatch.setattr(shelly.httpx, "request", n)
    monkeypatch.setattr(shelly.time, "sleep", lambda s: None)
    monkeypatch.setattr(shelly.segreti_windows, "leggi", lambda nome: ("finto.shelly.cloud", "chiave-finta"))
    return n


def test_dal_cloud(contatore, nuvola):
    mandati = []
    chiama = lambda via, dati: mandati.append(dati)
    assert shelly.giro(chiama, ora(2031, 8, 3)) == "2 contatori aggiornati"
    d = {x["id"]: x for x in mandati[-1]["dispositivi"]}
    assert sorted(d) == ["AABBCCDD0011", "AABBCCDD0022"] and not contatore["viste"]  # il cloud basta: i contatori non si disturbano
    assert d["AABBCCDD0022"]["mesi"] == pytest.approx({"2031-05": 22 * 2.4, "2031-06": 72, "2031-07": 31 * 2.4, "2031-08": 4.8}) and d["AABBCCDD0022"]["dal"] == "2031-05-01"
    assert d["AABBCCDD0022"]["mancano"] == {"2031-05": 9 * 96, "2031-06": 0, "2031-07": 0, "2031-08": 0}
    nuvola.viste = ()
    shelly.giro(chiama, ora(2031, 8, 3, 1))
    assert {v[2] for v in nuvola.viste if v[1]} == {"2031-08-01 00:00:00", "2031-07-01 00:00:00"}  # i mesi chiusi non si rileggono
    assert "chiave-finta" not in (shelly.DATI / "shelly.json").read_text("utf-8")


def test_buco_del_cloud(contatore, nuvola):
    nuvola.buco = "2031-07-10"
    mandati = []
    shelly.giro(lambda via, dati: mandati.append(dati), ora(2031, 8, 3))
    d = {x["id"]: x for x in mandati[-1]["dispositivi"]}
    assert d["AABBCCDD0011"]["mesi"]["2031-07"] == pytest.approx(31 * 4.32) and d["AABBCCDD0011"]["mancano"]["2031-07"] == 0  # quel mese viene dal contatore
    assert d["AABBCCDD0011"]["mesi"]["2031-06"] == pytest.approx(72) and d["AABBCCDD0022"]["mancano"]["2031-07"] == 96


def test_chiave_del_cloud_sbagliata(contatore, nuvola):
    nuvola.chiave = "un'altra"
    detto = shelly.giro(lambda via, dati: None, ora(2031, 8, 3))
    assert "Collega Shelly cloud" in detto and "1 contatore aggiornato" in detto and "chiave-finta" not in detto
    n = len(nuvola.viste)
    shelly.giro(lambda via, dati: None, ora(2031, 8, 3, 1))
    assert len(nuvola.viste) == n  # non insiste con una chiave rifiutata


def test_cloud_solo_letture():
    with pytest.raises(KeyError):
        shelly.cloud("finto.shelly.cloud", "x", "/device/relay/control")
    with pytest.raises(ValueError):
        shelly.cloud("shelly.cloud.example.com", "x", "/device/all_status")


def test_scelta_gia_pronta(dentro):
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, consumi(mano=True), "e.xlsx")
    dentro.post("/api/pc/casa/shelly", headers=PC, json={"dispositivi": [{"id": "AA", "nome": "Shelly 0011", "dal": "2031-06-01", "mesi": {"2031-07": 100}, "mancano": {}}]})
    assert dentro.post("/api/pc/casa/proposte", headers=PC, json={"shelly": {"AA": "pompa"}}).json() == {"ok": True}
    assert dentro.post("/api/pc/casa/proposte", headers=PC, json={"shelly": {"AA": "inventato"}}).status_code == 422
    assert re.search(r'value="pompa" selected', dentro.get("/casa/dati").text) and not any(casa.letture(c, 2031)["pompa"])  # finché non la salva non conta
    assert dentro.post("/api/pc/casa/chiedi", headers=PC, json={"fonte": "shelly"}).json() == {"ok": True} and casa.da_fare(c) == ["shelly"]


def test_primo_mese_a_meta_resta_fuori(contatore):
    contatore["dal"] = ora(2031, 6, 15)
    mandati = []
    shelly.giro(lambda via, dati: mandati.append(dati), ora(2031, 8, 3))
    assert sorted(mandati[0]["dispositivi"][0]["mesi"]) == ["2031-07", "2031-08"]


def test_password_sbagliata_si_ferma(contatore, monkeypatch):
    monkeypatch.setattr(shelly, "password_di", lambda i: "sbagliata")
    for _ in range(2):
        with pytest.raises(shelly.Fermo, match="Collega Shelly"):
            shelly.giro(None, ora(2031, 8, 3))
    assert not contatore["viste"] and "sbagliata" not in (shelly.DATI / "shelly.json").read_text("utf-8")


def test_solo_letture():
    for via in ("/rpc/Switch.Set", "/rpc/Shelly.Reboot", "/rpc/EMData.DeleteAllData"):
        with pytest.raises(ValueError):
            shelly.chiedi("192.0.2.1", via)


def test_nel_portale(dentro):
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, consumi(mano=True), "e.xlsx")
    assert "Collega Shelly" in dentro.get("/casa/dati").text
    manda = lambda mesi, buchi: dentro.post("/api/pc/casa/shelly", headers=PC, json={"dispositivi": [{"id": "AA", "nome": "Shelly 0011", "dal": "2031-06-01", "mesi": mesi, "mancano": buchi}]})
    assert manda({"2031-07": 100, "2031-08": 50}, {"2031-07": 0, "2031-08": 96}).json() == {"salvate": 0} and not any(casa.letture(c, 2031)["mio"])
    r = dentro.get("/casa/dati").text
    assert "Shelly 0011" in r and "luglio 100, agosto 50" in r
    dentro.post("/casa/shelly", data={"csrf": csrf(dentro), "AA": "mio"})
    casa.salva_letture(c, "mio", {"2031-07": 90, "2031-08": 70}, "casa")
    assert casa.letture(c, 2031)["mio"][6:8] == [100, 70]  # una fonte sola per mese; dove allo Shelly mancano misure vale chi ne ha di più
    manda({"2031-08": 80}, {"2031-08": 0})  # il contatore si è azzerato: luglio resta
    assert casa.letture(c, 2031)["mio"][6:8] == [100, 80]
    manda({"2031-07": 3}, {"2031-07": 2000})
    assert casa.letture(c, 2031)["mio"][6:8] == [100, 80]
    manda({"2031-08": 85}, {"2031-08": 10})  # il mese cresce anche se adesso manca qualche misura
    assert casa.letture(c, 2031)["mio"][7] == 85
    casa.salva_letture(c, "mio", {"2031-07": 101}, "file")
    assert casa.letture(c, 2031)["mio"][6] == 101
    # si rompe: quello nuovo prende il suo posto e i mesi del vecchio restano
    dentro.post("/api/pc/casa/shelly", headers=PC, json={"dispositivi": [{"id": "BB", "nome": "Shelly nuovo", "dal": "2031-08-20", "mesi": {"2031-08": 10, "2031-09": 60}, "mancano": {}}]})
    dentro.post("/casa/shelly", data={"csrf": csrf(dentro), "AA": "mio", "BB": "mio"})
    assert casa.letture(c, 2031)["mio"][7:9] == [95, 60]
    dentro.post("/casa/shelly", data={"csrf": csrf(dentro), "AA": "altro", "BB": ""})
    assert casa.letture(c, 2031)["mio"][6:9] == [101, 70, None] and casa.letture(c, 2031)["altro"][6] == 100
    assert manda({"2031-07": "x"}, {}).status_code == 422


def test_indirizzo_e_chiave_incollati():
    for x in ("finto-1-eu.shelly.cloud", "Server: https://finto-1-eu.shelly.cloud", " HTTPS://finto-1-eu.shelly.cloud/ ", "https://finto-1-eu.shelly.cloud:6022/jrpc"):
        assert shelly.pulisci_server(x) == "finto-1-eu.shelly.cloud"
    for x in ("", "shelly.cloud", "https://finto.shelly.cloud.example.com", "https://finto.shelly.cloud@example.com", "https://example.com"):
        assert not shelly.pulisci_server(x)
    assert {shelly.pulisci_chiave(x) for x in ("abcFINTA12", "Key: abcFINTA12 ", ' "abcFINTA12"')} == {"abcFINTA12"} and shelly.pulisci_chiave(" ") == ""


def test_collega_cloud_richiede_i_dati(contatore, nuvola, monkeypatch, capsys):
    salvate, server, chiavi = [], iter(["non so", "Server: https://finto.shelly.cloud"]), iter(["sbagliata", "Key: chiave-finta"])
    monkeypatch.setattr("builtins.input", lambda d: next(server))
    monkeypatch.setattr(shelly.getpass, "getpass", lambda d: next(chiavi))
    monkeypatch.setattr(shelly.segreti_windows, "conserva", lambda *a: salvate.append(a))
    monkeypatch.setattr(shelly.comune, "portale", lambda: lambda via, dati: {})
    shelly.collega_cloud()
    detto = capsys.readouterr().out
    assert salvate == [("Portale Archivio360 - Shelly cloud", "finto.shelly.cloud", "chiave-finta")]
    assert "Collegato: 2 contatori" in detto and "non accetta la chiave" in detto and "sbagliata" not in detto and "chiave-finta" not in detto
