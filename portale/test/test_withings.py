"""Bilancia e sensori dal cloud Withings, con un cloud finto. Persone e numeri tutti inventati."""
import json
import sys
import threading
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from test_clinica import MED, metti  # noqa: F401
from test_web import PC, app, csrf, dentro, fuori  # noqa: F401

from portale import corpo, db, persone, salute
from portale.archivio import Rifiutato

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import autorizza  # noqa: E402
import letture_corpo  # noqa: E402
import withings  # noqa: E402

ORA = int(datetime(2031, 8, 3, 12, tzinfo=timezone.utc).timestamp())
t = lambda *x: int(datetime(*x, tzinfo=timezone.utc).timestamp())


def gruppo(quando, attrib=0, **misure):
    codici = {"peso": 1, "grasso": 6, "temperatura": 71, "altezza": 4}
    return {"grpid": quando, "attrib": attrib, "category": 1, "date": quando, "measures": [{"type": codici[k], "value": int(v * 1000), "unit": -3} for k, v in misure.items()]}


def notte(giorno, da, a, ore, modello=32, **altro):
    return {"date": giorno, "startdate": da, "enddate": a, "model": modello, "data": {"total_sleep_time": int(ore * 3600)} | altro}


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    x = {"chi": 7, "viste": [], "permesso": "lungo-1", "esiti": {}, "gruppi": [gruppo(t(2031, 8, 1, 6), peso=241.4, grasso=62.5)], "notti": [notte("2031-08-02", t(2031, 8, 1, 21), t(2031, 8, 2, 5), 17.5, hr_average=158)], "pagina": 100}

    def post(via, data, headers, **k):
        x["viste"].append((data["action"], data))
        assert not k["follow_redirects"] and via.startswith("https://wbsapi.withings.net/")
        r = lambda d: httpx.Response(200, json=d, request=httpx.Request("POST", via))
        if esito := x["esiti"].get(data["action"]):
            return r({"status": esito, "body": {}})
        if data["action"] == "requesttoken":
            if data.get("refresh_token", x["permesso"]) != x["permesso"] or data["client_secret"] != "segreto-finto":
                return r({"status": 503, "body": {}, "error": "Invalid Params"})
            x["permesso"] = f"lungo-{int(x['permesso'][6:]) + 1}"
            return r({"status": 0, "body": {"userid": x["chi"], "access_token": "breve", "refresh_token": x["permesso"], "expires_in": 10800}})
        assert headers["Authorization"] == "Bearer breve" and x["permesso"] in {p for _, p in chiavi.values()}  # il permesso nuovo è già al sicuro
        nome, tutte = ("measuregrps", x["gruppi"]) if data["action"] == "getmeas" else ("series", x["notti"])
        da = int(data.get("offset", 0))
        return r({"status": 0, "body": {nome: tutte[da:da + x["pagina"]], "more": da + x["pagina"] < len(tutte), "offset": da + x["pagina"], "updatetime": ORA, "timezone": "Europe/Zurich"}})

    chiavi = {withings.QUI.app: ("id-finto", "segreto-finto"), withings.QUI.permesso("withings"): ("7", "lungo-1")}
    monkeypatch.setattr(withings.httpx, "post", post)
    monkeypatch.setattr(letture_corpo, "DATI", tmp_path / "dati")
    monkeypatch.setattr(withings.segreti_windows, "leggi", chiavi.get)
    monkeypatch.setattr(withings.segreti_windows, "conserva", lambda n, u, p: chiavi.__setitem__(n, (u, p)))
    monkeypatch.setattr(withings.segreti_windows, "togli", lambda n: chiavi.pop(n, None))
    x["chiavi"] = chiavi
    return x


@pytest.fixture
def c(app):  # noqa: F811
    c = app.state.c
    persone.imposta(c, [{"nome": "Ada Rossi", "breve": "Ada", "figlio": False}, {"nome": "Ugo Rossi", "breve": "Ugo", "figlio": False}])
    return c


@pytest.fixture
def pc(dentro, c):  # noqa: F811
    def chiama(via, dati=None):
        r = dentro.get(via, headers=PC) if dati is None else dentro.post(via, json=dati, headers=PC)
        if r.status_code >= 400:
            raise urllib.error.HTTPError(via, r.status_code, r.text, {}, None)
        return r.json()
    return chiama


def giro(qui, pc, chiave=None, **k):
    chiave = chiave or qui.fonte
    return qui.giro(pc, chiave, pc("/api/pc/salute")["fonti"][chiave], **k)


def acceso(c):
    corpo.collegato(c, "withings", "Ada Rossi")


def test_dal_cloud_alla_pagina(cloud, pc, dentro, c):  # noqa: F811
    acceso(c)
    cloud["gruppi"] += [gruppo(t(2031, 7, 30, 22, 30), peso=242), gruppo(t(2031, 7, 30, 7), attrib=1, peso=255), gruppo(t(2020, 1, 1), attrib=4, peso=270), gruppo(t(2031, 7, 29), temperatura=46.8)]
    cloud["pagina"] = 2
    assert giro(withings.QUI, pc, adesso=ORA) == "Lettura riuscita"
    m = corpo.misure(c, "Ada Rossi")
    assert m["peso"]["withings"] == [("2031-07-31", 242), ("2031-08-01", 241.4)]  # 22:30 in UTC è già il giorno dopo
    assert m["temperatura"]["withings"] == [("2031-07-29", 46.8)] and m["sonno"]["withings"] == [("2031-08-02", 17.5)]
    assert not corpo.misure(c, "Ugo Rossi") and corpo.ci_sono(c) == {"Ada Rossi"}
    pagina = dentro.get("/salute?persona=Ada&sezione=corpo&periodo=tutto").text
    assert "241.4" in pagina and "non esami medici" in pagina and "Una misura può essere di un’altra persona" in pagina
    ugo = dentro.get("/salute?persona=Ugo&sezione=corpo").text
    assert "241.4" not in ugo and "Peso, sonno e attività" not in ugo


def test_nei_file_non_restano_misure_ne_permessi(cloud, pc, c):
    acceso(c)
    giro(withings.QUI, pc, adesso=ORA)
    scritto = "".join(f.read_text("utf-8") for f in letture_corpo.DATI.rglob("*") if f.is_file())
    assert set(json.loads(scritto)) == {"provato", "fermo", "fino", "gruppi", "tutto"} and "lungo" not in scritto and "241" not in scritto.replace(str(ORA), "")


def test_quando_legge(cloud, pc, c):
    assert giro(withings.QUI, pc, adesso=ORA) is None and not cloud["viste"]  # spento: nessuna richiesta
    acceso(c)
    giro(withings.QUI, pc, adesso=ORA)
    corpo.esito_giro(c, "withings", "ok")
    assert giro(withings.QUI, pc, adesso=ORA + 3600) is None
    cloud["viste"].clear()
    assert giro(withings.QUI, pc, adesso=ORA + 6 * 3600)
    assert [a for a, _ in cloud["viste"]] == ["requesttoken", "getmeas", "getsummary"]
    assert cloud["viste"][1][1]["lastupdate"] == ORA - 86400 and cloud["viste"][2][1]["startdateymd"] == "2031-07-20"
    corpo.chiedi(c, "withings")
    assert giro(withings.QUI, pc, adesso=ORA + 6 * 3600 + 60)


def test_ogni_settimana_spariscono_le_misure_tolte(cloud, pc, c):
    acceso(c)
    cloud["gruppi"].append(gruppo(t(2031, 7, 20), peso=299))
    giro(withings.QUI, pc, adesso=ORA)
    corpo.esito_giro(c, "withings", "ok")
    cloud["gruppi"].pop()
    giro(withings.QUI, pc, adesso=ORA + 7 * 3600)
    assert len(corpo.misure(c, "Ada Rossi")["peso"]["withings"]) == 2
    giro(withings.QUI, pc, adesso=ORA + 8 * 86400)
    assert len(corpo.misure(c, "Ada Rossi")["peso"]["withings"]) == 1
    corpo.ricevi(c, "withings", [], True)  # una risposta vuota non cancella la storia
    assert corpo.misure(c, "Ada Rossi")["peso"]


def test_permesso_scaduto(cloud, pc, dentro, c, monkeypatch):  # noqa: F811
    acceso(c)
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    cloud["permesso"] = "lungo-9"
    withings.QUI.prova(True)
    assert corpo.da_rinnovare(c) == ["withings"] and "sul PC apri «Collega Withings»" in dentro.get("/impostazioni").text
    assert "collegamento:withings" in pc("/api/pc/avvisi")["chiavi"] and "collegamento da autorizzare di nuovo" in dentro.get("/controllare").text
    n = len(cloud["viste"])
    withings.QUI.prova()
    assert len(cloud["viste"]) == n  # non insiste
    acceso(c)
    assert not corpo.da_rinnovare(c)


def test_un_guasto_non_chiede_di_ricollegare(cloud, pc, c, monkeypatch):
    acceso(c)
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    cloud["esiti"]["getmeas"] = 601
    withings.QUI.prova(True)
    x = corpo.collegamenti(c)["withings"]
    assert "troppe richieste" in x["errore"] and not x["rinnova"] and not x["visto"]
    cloud["esiti"].clear()
    withings.QUI.prova(True)
    assert corpo.collegamenti(c)["withings"]["visto"] and not corpo.collegamenti(c)["withings"]["errore"]


def test_senza_il_permesso_del_sonno_il_peso_arriva_lo_stesso(cloud, pc, dentro, c, monkeypatch):  # noqa: F811
    acceso(c)
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    cloud["esiti"]["getsummary"] = 403
    withings.QUI.prova(True)
    x = corpo.collegamenti(c)["withings"]
    assert corpo.misure(c, "Ada Rossi")["peso"] and "Manca il permesso di leggere il sonno" in x["errore"] and x["rinnova"]
    pagina = dentro.get("/salute?persona=Ada&sezione=corpo").text
    assert pagina.count("Manca il permesso di leggere il sonno") == 1 and "prima lettura arriva" not in pagina
    corpo.chiedi(c, "withings")
    withings.QUI.prova()  # il peso continua ad aggiornarsi
    assert not withings.QUI.stato("withings")["fermo"] and "user.activity" in withings.AMBITI


def test_solo_letture():
    with pytest.raises(ValueError):
        withings.chiedi(withings.MISURE, "delete", {})


def test_due_apparecchi_la_stessa_notte_non_si_sommano():
    s = [notte("2031-08-02", 1000, 30000, 17, modello=16, hr_average=160), notte("2031-08-02", 900, 31000, 17.5, hr_average=156), notte("2031-08-02", 50000, 54000, 1, hr_average=170)]
    x = {k: v for k, _, _, v, _ in withings.dal_sonno(s)}
    assert x == {"sonno": 18.5, "battito_sonno": 156}
    assert withings.dal_sonno([notte("2031-08-03", 1, 2, 0)]) == []  # una notte senza dati non è una notte a zero


def test_un_battito_a_zero_non_e_una_misura():
    assert {k for k, *_ in withings.dal_sonno([notte("2031-08-02", 1000, 30000, 17, hr_average=0, rr_average=0, wakeupcount=0)])} == {"sonno", "risvegli"}


def test_medie_e_giorni_vuoti(c):
    acceso(c)
    lun = date(2031, 7, 7)
    quando = lambda g, h=6: int(datetime(g.year, g.month, g.day, h).timestamp())
    corpo.ricevi(c, "withings", [["peso", quando(lun), lun.isoformat(), 280, False], ["peso", quando(lun, 7), lun.isoformat(), 282, False], ["peso", quando(lun + timedelta(2)), (lun + timedelta(2)).isoformat(), 284, False]])
    assert corpo.medie(corpo.misure(c, "Ada Rossi")["peso"]["withings"], "settimana") == [(date(2031, 7, 10), 282.5, 2)]  # giorni pesati uguali, e i cinque vuoti non contano
    v = corpo.vista(c, "Ada Rossi", oggi=date(2031, 8, 3))
    assert v["passo"] == "settimana" and len(v["gruppi"][0]["voci"][0]["serie"]) == 1


def test_accanto_agli_esami_solo_medie_mensili(cloud, pc, dentro, c, metti):  # noqa: F811
    metti(1, **MED | {"persone": ["Ada"]})
    salute.proponi(c, "DOC-000001", [{"data": "2030-02-03", "nome": "Rame", "valore": 2, "unita": "u", "minimo": 1, "massimo": 5}])
    salute.conferma_referto(c, "DOC-000001")
    acceso(c)
    giro(withings.QUI, pc, adesso=ORA)
    x = dict(corpo.nel_tempo(c, "Ada Rossi"))
    assert x["peso"][0]["valore"] == 241.4 and x["peso"][0]["origine"] == "nessuna" and "stima dell'apparecchio" in x["peso"][0]["nota"]
    tutto = dentro.get("/salute?persona=Ada&sezione=valori").text
    assert "Da bilancia, sensori e orologi" in tutto and tutto.count('class="punto medio"') == 3 and ">2031<" in tutto
    assert "Da bilancia" not in dentro.get("/salute?persona=Ada&sezione=valori&stato=ok").text  # con un filtro sugli esami restano solo gli esami
    assert "Da bilancia" not in dentro.get("/salute?persona=Ada&sezione=valori&a=2030").text


def test_impostazioni(dentro, c):  # noqa: F811
    assert "Non collegato" in dentro.get("/impostazioni").text
    acceso(c)
    d = {"csrf": csrf(dentro), "acceso": "true", "persona": "Ugo Rossi", "gruppi": ["Sonno"], "ogni": "24"}
    assert dentro.post("/impostazioni/salute/withings", data=d, follow_redirects=False).status_code == 303
    x = corpo.collegamenti(c)["withings"]
    assert (x["persona"], x["gruppi"], x["ogni"], x["chiesto"]) == ("Ugo Rossi", ["Sonno"], 24, True)
    assert corpo.ricevi(c, "withings", [["peso", 1, "2031-01-01", 280, False]]) == 0  # un gruppo spento non entra
    dentro.post("/impostazioni/salute/withings", data=d | {"acceso": ""}, follow_redirects=False)
    with pytest.raises(Rifiutato):
        corpo.ricevi(c, "withings", [])
    corpo.collegato(c, "withings", "Ugo Rossi")
    corpo.ricevi(c, "withings", [["sonno", 1, "2031-01-01", 17, False]])
    dentro.post("/impostazioni/salute/withings", data={"csrf": d["csrf"], "azione": "cancella"}, follow_redirects=False)
    assert not c.execute("SELECT count(*) FROM corpo_misura").fetchone()[0] and not corpo.collegamenti(c)["withings"]["acceso"]


def test_due_fonti_una_sola_vale(c, monkeypatch):
    monkeypatch.setitem(corpo.FONTI, "altra", {"nome": "Altra", "programma": "Collega Altra", "gruppi": ("Peso e corpo",)})
    acceso(c)
    corpo.collegato(c, "altra", "Ada Rossi")
    for f, v in (("withings", 280), ("altra", 290)):
        corpo.ricevi(c, f, [["peso", 1, "2031-08-01", v, False]])
    voce = lambda: corpo.vista(c, "Ada Rossi", oggi=date(2031, 8, 3))["gruppi"][0]["voci"][0]
    assert voce()["ultimo"] == "280.0"
    corpo.scegli_fonte(c, "Ugo Rossi", "Peso e corpo", "altra")
    assert voce()["ultimo"] == "280.0"  # la scelta di uno non cambia la pagina di un altro
    corpo.scegli_fonte(c, "Ada Rossi", "Peso e corpo", "altra")
    assert voce()["ultimo"] == "290.0" and voce()["fonte"] == "Altra"


def test_le_misure_non_entrano_nelle_spese_della_casa(cloud, pc, c):
    acceso(c)
    giro(withings.QUI, pc, adesso=ORA)
    assert "withings" not in (db.leggi_impostazione(c, "casa_giri") or "") and "withings" not in pc("/api/pc/casa/da_fare", {})["fonti"]


def test_senza_chiave_del_pc(fuori):  # noqa: F811
    assert fuori.get("/api/pc/salute").status_code in (401, 403) and fuori.post("/api/pc/salute/withings/misure", json={}).status_code in (401, 403)


def test_autorizzazione_solo_con_il_segno_giusto():
    ritorno, viste = "http://localhost:18989/prova", []

    def browser(indirizzo):
        def va():
            q = {k: v[0] for k, v in parse_qs(urlsplit(indirizzo).query).items()}
            assert q["redirect_uri"] == ritorno and q["scope"] == "x" and len(q["state"]) > 30
            for coda in ("prova?code=falso&state=altro", "altrove?code=falso&state=" + q["state"], "prova?code=buono&state=" + q["state"]):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:18989/" + coda, timeout=10) as r:
                        viste.append(r.status)
                except urllib.error.HTTPError as e:
                    viste.append(e.code)
        threading.Thread(target=va).start()

    assert autorizza.codice("https://esempio.test/entra", {"scope": "x"}, ritorno, 15, browser) == "buono"
    with pytest.raises(autorizza.Negata, match="tempo"):
        autorizza.codice("https://esempio.test/entra", {}, ritorno, 0, lambda _: None)
    assert viste[:2] == [404, 404]


def test_collega_dall_inizio(cloud, pc, c, monkeypatch, capsys):
    cloud["chiavi"].clear()
    risposte = iter(["2", "id-finto"])
    monkeypatch.setattr("builtins.input", lambda _: next(risposte))
    monkeypatch.setattr(letture_corpo.getpass, "getpass", lambda _: "segreto-finto")
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    monkeypatch.setattr(letture_corpo.autorizza, "codice", lambda *a, **k: "codice-finto")
    withings.collega()
    detto = capsys.readouterr().out
    assert corpo.collegamenti(c)["withings"]["persona"] == "Ugo Rossi" and corpo.misure(c, "Ugo Rossi")["peso"]
    assert withings.RITORNO in detto and "segreto-finto" not in detto and "lungo" not in detto
    withings.QUI.scollega()
    assert not cloud["chiavi"] and not (letture_corpo.DATI / "withings.json").exists()


def test_due_letture_insieme_no(tmp_path):
    with autorizza.uno_alla_volta(tmp_path / "x") as primo, autorizza.uno_alla_volta(tmp_path / "x") as secondo:
        assert primo and not secondo


@pytest.fixture
def finestra(cloud, pc, monkeypatch):
    """Apre «Collega Withings» e autorizza: (numero della persona, chi è per Withings, altre risposte)."""
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    monkeypatch.setattr(letture_corpo.autorizza, "codice", lambda *a, **k: "codice-finto")

    def apri(numero, chi, *altre):
        risposte = iter([str(numero), "", *altre])
        monkeypatch.setattr("builtins.input", lambda _: next(risposte))
        cloud["chi"] = chi
        withings.collega()
    return apri


def test_due_persone_con_la_stessa_app(cloud, pc, dentro, c, finestra):  # noqa: F811
    finestra(1, 7)
    primo = cloud["chiavi"]["Portale - Withings"]
    cloud["gruppi"] = [gruppo(t(2031, 8, 1, 7), peso=261.3)]
    finestra(2, 8)
    assert corpo.misure(c, "Ada Rossi")["peso"]["withings"] == [("2031-08-01", 241.4)] and corpo.misure(c, "Ugo Rossi")["peso"]["withings"] == [("2031-08-01", 261.3)]
    assert cloud["chiavi"]["Portale - Withings"] == primo and cloud["chiavi"]["Portale - Withings (2)"][0] == "8" and len(cloud["chiavi"]) == 3
    ada, ugo = (dentro.get(f"/salute?persona={n}&sezione=corpo&periodo=tutto").text for n in ("Ada", "Ugo"))
    assert "241.4" in ada and "261.3" not in ada and "261.3" in ugo and "241.4" not in ugo
    pagina = dentro.get("/impostazioni").text
    assert "Withings, Ada Rossi" in pagina and "Withings, Ugo Rossi" in pagina
    # Dati, pausa e frequenza sono di ognuno.
    dentro.post("/impostazioni/salute/withings-2", data={"csrf": csrf(dentro), "persona": "Ugo Rossi", "gruppi": ["Sonno"], "ogni": "24"}, follow_redirects=False)
    x = corpo.collegamenti(c)
    assert x["withings"]["acceso"] and x["withings"]["ogni"] == 6 and not x["withings-2"]["acceso"] and x["withings-2"]["ogni"] == 24


def test_lo_stesso_profilo_non_vale_per_due(cloud, pc, c, finestra):
    finestra(1, 7)
    with pytest.raises(SystemExit, match="profilo di Ada Rossi"):
        finestra(2, 7)
    assert list(corpo.collegamenti(c)) == ["withings", "google"] and not corpo.misure(c, "Ugo Rossi")
    withings.QUI.prova(True)  # Ada continua con il permesso più nuovo
    assert not corpo.collegamenti(c)["withings"]["errore"]


def test_cambiare_profilo_chiede_prima(cloud, pc, c, finestra):
    finestra(1, 7)
    with pytest.raises(SystemExit, match="Non ho cambiato"):
        finestra(1, 9, "")
    assert cloud["chiavi"]["Portale - Withings"][0] == "7"
    cloud["gruppi"] = [gruppo(t(2031, 8, 1, 7), peso=270)]
    cloud["permesso"] = cloud["chiavi"]["Portale - Withings"][1]
    finestra(1, 9, "SI")
    assert corpo.misure(c, "Ada Rossi")["peso"]["withings"] == [("2031-08-01", 270)]


def test_scollegare_uno_lascia_gli_altri(cloud, pc, dentro, c, finestra):  # noqa: F811
    finestra(1, 7)
    finestra(2, 8)
    dentro.post("/impostazioni/salute/withings", data={"csrf": csrf(dentro), "azione": "cancella"}, follow_redirects=False)
    assert not corpo.misure(c, "Ada Rossi") and corpo.misure(c, "Ugo Rossi")["peso"]
    withings.QUI.prova()
    assert "Portale - Withings" not in cloud["chiavi"] and "Portale - Withings (2)" in cloud["chiavi"] and not (letture_corpo.DATI / "withings.json").exists()
    finestra(1, 7)
    assert {x["persona"] for x in corpo.collegamenti(c).values()} == {"Ada Rossi", "Ugo Rossi", ""} and corpo.misure(c, "Ugo Rossi")["peso"]
    withings.QUI.scollega()
    assert not cloud["chiavi"]


def test_una_persona_una_volta_sola(c):
    acceso(c)
    assert corpo.collegato(c, "withings", "Ada Rossi") == "withings" and corpo.collegato(c, "withings", "Ugo Rossi") == "withings-2"
    with pytest.raises(Rifiutato, match="già collegato"):
        corpo.regola(c, "withings-2", True, "Ada Rossi", ["Sonno"], 6)
