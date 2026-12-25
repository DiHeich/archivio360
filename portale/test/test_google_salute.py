"""Fitbit e orologi Google dalla Google Health API, con un servizio finto. Persone e numeri tutti inventati."""
import json
from datetime import date, timedelta

import httpx
import pytest
from test_web import app, csrf, dentro, fuori  # noqa: F401
from test_withings import ORA, c, giro, pc  # noqa: F401

import google_salute as g
import letture_corpo
from portale import corpo

D = lambda x: {"year": x.year, "month": x.month, "day": x.day}


def notte(giorno, ore, inizio="22:00:00", durata=8, **altro):
    a = f"{giorno - timedelta(1)}T{inizio}Z"
    fine = {"22:00:00": f"{giorno}T06:00:00Z", "23:30:00": f"{giorno - timedelta(1)}T23:50:00Z"}[inizio]
    return {"dataPointName": "x", "sleep": {"interval": {"startTime": a, "endTime": fine, "endUtcOffset": "7200s"}, "type": "STAGES", "metadata": {"mainSleep": True},
                                            "summary": {"minutesAsleep": str(int(ore * 60)), "stagesSummary": [{"type": "DEEP", "minutes": "570", "count": "4"}, {"type": "AWAKE", "minutes": "20", "count": "31"}]}} | altro}


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    x = {"chi": "111", "viste": [], "errore": None, "token": {}, "ambiti": " ".join(g.AMBITI), "notti": [notte(date(2031, 8, 2), 17)], "passi": {date(2031, 8, 1): 88430, date(2031, 7, 31): 0, date(2030, 6, 1): 75000},
         "giorni": {"daily-resting-heart-rate": [{"dailyRestingHeartRate": {"date": D(date(2031, 8, 1)), "beatsPerMinute": "157"}}], "daily-respiratory-rate": [{"dailyRespiratoryRate": {"date": D(date(2031, 8, 1)), "breathsPerMinute": 44.2}}]}}
    chiavi = {g.QUI.app: ("id-finto", "segreto-finto"), g.QUI.permesso("google"): ("111", "lungo-finto")}

    def request(metodo, via, **k):
        x["viste"].append((metodo, via, k))
        r = lambda codice, d: httpx.Response(codice, json=d, request=httpx.Request(metodo, via))
        assert not k["follow_redirects"]
        if via == g.GETTONE:
            return r(400 if "error" in x["token"] else 200, x["token"] or {"access_token": "breve", "refresh_token": "lungo-finto", "scope": x["ambiti"], "expires_in": 3599})
        if via == g.IDENTITA:
            return r(200, {"name": "users/me/identity", "healthUserId": x["chi"]})
        assert via.startswith("https://health.googleapis.com/v4/users/me/dataTypes/") and k["headers"]["Authorization"] == "Bearer breve"
        if x["errore"]:
            return r(x["errore"][0], {"error": {"details": [{"reason": x["errore"][1]}]}})
        tipo = via.split("/dataTypes/")[1].split("/")[0]
        if metodo == "POST":
            assert k["json"]["dataSourceFamily"] == g.APPARECCHI
            da, a = (date(**k["json"]["range"][n]["date"]) for n in ("start", "end"))
            assert 0 < (a - da).days <= 90
            campo = {"steps": ("steps", "countSum", 1), "distance": ("distance", "millimetersSum", 700)}[tipo]
            return r(200, {"rollupDataPoints": [{"civilStartTime": {"date": D(q), "time": {}}, campo[0]: {campo[1]: str(n * campo[2])}} for q, n in x["passi"].items() if da <= q < a]})
        assert k["params"]["dataSourceFamily"] == g.APPARECCHI
        if tipo != "sleep":
            return r(200, {"dataPoints": x["giorni"].get(tipo, [])})
        n = int(k["params"].get("pageToken", 0))
        return r(200, {"dataPoints": x["notti"][n:n + 1]} | ({"nextPageToken": str(n + 1)} if n + 1 < len(x["notti"]) else {}))

    monkeypatch.setattr(g.httpx, "request", request)
    monkeypatch.setattr(g, "PAUSA", 0)
    monkeypatch.setattr(letture_corpo, "DATI", tmp_path / "dati")
    monkeypatch.setattr(g.segreti_windows, "leggi", chiavi.get)
    monkeypatch.setattr(g.segreti_windows, "conserva", lambda n, u, p: chiavi.__setitem__(n, (u, p)))
    monkeypatch.setattr(g.segreti_windows, "togli", lambda n: chiavi.pop(n, None))
    x["chiavi"] = chiavi
    return x


def test_dal_cloud_alla_pagina(cloud, pc, dentro, c):  # noqa: F811
    corpo.collegato(c, "google", "Ada Rossi")
    cloud["notti"].append(notte(date(2031, 8, 2), .25, "23:30:00"))  # dentro la notte lunga: non si somma
    assert giro(g.QUI, pc, adesso=ORA) == "Lettura riuscita"
    m = {k: v["google"] for k, v in corpo.misure(c, "Ada Rossi").items()}
    assert m["sonno"] == [("2031-08-02", 17)] and m["sonno_profondo"] == [("2031-08-02", 9.5)] and m["risvegli"] == [("2031-08-02", 31)]
    assert m["passi"] == [("2030-06-01", 75000), ("2031-08-01", 88430)]  # zero passi: orologio nel cassetto, il giorno resta vuoto
    assert m["distanza"][-1] == ("2031-08-01", 61.901) and m["battito_riposo"] == [("2031-08-01", 157)] and m["respiro_sonno"] == [("2031-08-01", 44.2)]
    assert "88’430" in dentro.get("/salute?persona=Ada&sezione=corpo").text


def test_ogni_giro_rilegge_due_settimane(cloud, pc, c):  # noqa: F811
    corpo.collegato(c, "google", "Ada Rossi")
    giro(g.QUI, pc, adesso=ORA)
    corpo.esito_giro(c, "google", "ok")
    cloud["viste"].clear()
    giro(g.QUI, pc, adesso=ORA + 6 * 3600)
    filtri = [k["params"]["filter"] for m, _, k in cloud["viste"] if m == "GET"]
    assert filtri[0] == 'sleep.interval.civil_end_time >= "2031-07-20"' and filtri[1] == 'daily_resting_heart_rate.date >= "2031-07-20"'
    assert [k["json"]["range"]["start"] for m, _, k in cloud["viste"] if "json" in k] == [{"date": D(date(2031, 7, 20))}] * 2
    assert len(corpo.misure(c, "Ada Rossi")["passi"]["google"]) == 2  # la storia resta


@pytest.mark.parametrize("codice,motivo,detto,rinnova", [(400, "ACCOUNT_NOT_LINKED", "app Google Health", False), (403, "SERVICE_DISABLED", "attivala", False), (403, "MISSING_OAUTH_SCOPE", "sul PC apri", True), (401, "", "sul PC apri", True), (429, "", "troppe richieste", False), (500, "", "errore 500", False)])
def test_gli_errori_dicono_che_cosa_fare(cloud, pc, c, monkeypatch, codice, motivo, detto, rinnova):  # noqa: F811
    corpo.collegato(c, "google", "Ada Rossi")
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    cloud["errore"] = codice, motivo
    g.QUI.prova(True)
    x = corpo.collegamenti(c)["google"]
    assert detto in x["errore"] and x["rinnova"] is rinnova


def test_permesso_scaduto(cloud, pc, c):  # noqa: F811
    corpo.collegato(c, "google", "Ada Rossi")
    cloud["token"] = {"error": "invalid_grant"}
    with pytest.raises(letture_corpo.Fermo, match="Collega Google Health"):
        giro(g.QUI, pc, adesso=ORA)


def test_collega(cloud, pc, c, monkeypatch, capsys):  # noqa: F811
    risposte = iter(["1", ""] * 3)
    monkeypatch.setattr("builtins.input", lambda _: next(risposte))
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    monkeypatch.setattr(letture_corpo.autorizza, "codice", lambda *a, **k: "codice-finto")
    cloud["ambiti"] = g.AMBITI[0]
    with pytest.raises(SystemExit, match="tutte le caselle"):
        g.collega()
    assert not corpo.collegamenti(c)["google"]["acceso"]
    cloud["ambiti"] = " ".join(g.AMBITI)
    g.collega()
    assert corpo.misure(c, "Ada Rossi")["sonno"] and "sette giorni" not in capsys.readouterr().out
    assert "lungo" not in "".join(f.read_text("utf-8") for f in letture_corpo.DATI.glob("*.json"))
    cloud["token"] = {"access_token": "breve", "refresh_token": "lungo-2", "scope": cloud["ambiti"], "refresh_token_expires_in": 604799}
    g.collega()
    assert "crea un progetto «Personale»" in capsys.readouterr().out


def test_un_account_per_persona(cloud, pc, c, monkeypatch):  # noqa: F811
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    monkeypatch.setattr(letture_corpo.autorizza, "codice", lambda *a, **k: "codice-finto")
    for numero, chi in ((1, "111"), (2, "111"), (2, "222")):
        risposte = iter([str(numero), ""])
        monkeypatch.setattr("builtins.input", lambda _, r=risposte: next(r))
        cloud["chi"] = chi
        if (numero, chi) == (2, "111"):
            with pytest.raises(SystemExit, match="profilo di Ada Rossi"):
                g.collega()
        else:
            g.collega()
    assert corpo.collegamenti(c)["google-2"]["persona"] == "Ugo Rossi" and cloud["chiavi"]["Portale - Google Health (2)"][0] == "222"


def test_ognuno_con_i_suoi_codici(cloud, pc, c, monkeypatch, capsys):  # noqa: F811
    """Un progetto «Personale» vale solo per chi lo crea: i codici di uno non toccano quelli dell'altro."""
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    monkeypatch.setattr(letture_corpo.autorizza, "codice", lambda *a, **k: "codice-finto")
    monkeypatch.setattr(letture_corpo.getpass, "getpass", lambda _: "segreto-nuovo")
    chiavi, app = cloud["chiavi"], "Portale - Google Health app"

    def apri(chi, *risposte):
        r = iter(risposte)
        monkeypatch.setattr("builtins.input", lambda _: next(r))
        cloud["chi"] = chi
        g.collega()

    def usati():
        cloud["viste"].clear()
        g.QUI.prova(True)
        return [k["data"]["client_id"] for _, via, k in cloud["viste"] if via == g.GETTONE]
    apri("111", "1", "")
    comune_ = chiavi[app]
    capsys.readouterr()
    apri("222", "2", "n", "id-di-ugo")
    detto = capsys.readouterr().out
    assert "scrivi N e metti i codici del progetto di Ugo Rossi" in detto and "overview/personal" in detto
    assert chiavi[app] == comune_ and chiavi["Portale - Google Health (2) app"] == ("id-di-ugo", "segreto-nuovo")
    assert usati() == ["id-finto", "id-di-ugo"]
    apri("222", "2", "")  # Invio: restano i suoi
    assert usati() == ["id-finto", "id-di-ugo"]
    # Ugo passa ai codici comuni, poi Ada li cambia: Ugo resta con quelli con cui è stato autorizzato.
    chiavi.pop("Portale - Google Health (2) app")
    apri("222", "2", "")
    assert usati() == ["id-finto", "id-finto"]
    apri("111", "1", "n", "id-di-ada")
    assert chiavi[app][0] == "id-di-ada" and usati() == ["id-di-ada", "id-finto"]
    corpo.togli(c, "google-2")
    g.QUI.prova()
    assert set(chiavi) == {app, "Portale - Google Health"} and usati() == ["id-di-ada"]


def test_un_permesso_di_prima_resta_valido(cloud, pc, c):  # noqa: F811
    corpo.collegato(c, "google", "Ada Rossi")
    cloud["chiavi"]["Portale - Google Health"] = ("google", "lungo-finto")  # la prima versione non sapeva di chi fosse
    assert giro(g.QUI, pc, adesso=ORA) == "Lettura riuscita"
    assert cloud["chiavi"]["Portale - Google Health"] == ("111", "lungo-finto")


def test_app_in_prova_avvisa_un_giorno_prima_e_si_rinnova_con_un_invio(cloud, pc, dentro, c, monkeypatch):  # noqa: F811
    monkeypatch.setattr(letture_corpo.comune, "portale", lambda: pc)
    monkeypatch.setattr(letture_corpo.autorizza, "codice", lambda *a, **k: "codice-finto")
    risposte = iter(["1", "", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(risposte))
    dura = lambda s: cloud.update(token={"access_token": "breve", "refresh_token": "lungo-2", "scope": cloud["ambiti"], "refresh_token_expires_in": s})
    dura(604799)
    g.collega()
    assert not corpo.da_rinnovare(c) and "Da autorizzare di nuovo entro" in dentro.get("/impostazioni").text
    s = g.QUI.stato("google")
    g.QUI.stato("google", s | {"scade": int(letture_corpo.time.time()) + 20 * 3600})
    g.QUI.prova(True)
    assert corpo.da_rinnovare(c) == ["google"] and not corpo.collegamenti(c)["google"]["errore"]  # legge ancora, ma avvisa
    prima = [k for k in pc("/api/pc/avvisi")["chiavi"] if k.startswith("collegamento:google:")]
    assert prima and "premi Invio" in dentro.get("/impostazioni").text and "premi Invio" in dentro.get("/salute?persona=Ada&sezione=corpo").text
    cloud["passi"][date.today() - timedelta(20)] = 74321  # un giorno saltato mentre il permesso era scaduto
    g.collega()  # un solo Invio: né codici né persona
    assert not corpo.da_rinnovare(c) and 74321 in [v for _, v in corpo.misure(c, "Ada Rossi")["passi"]["google"]]


def test_solo_letture():
    with pytest.raises(ValueError):
        g.chiedi("x", "sleep", "batchDelete")
    assert all(a.endswith(".readonly") for a in g.AMBITI)


def test_google_riempie_solo_le_notti_vuote(cloud, pc, dentro, c):  # noqa: F811
    for f in ("google", "withings"):
        corpo.collegato(c, f, "Ada Rossi")
    notte_ = lambda f, giorno, ore, **k: corpo.ricevi(c, f, [[t, date.fromisoformat(giorno).toordinal(), giorno, v, dubbia] for dubbia in [k.pop("dubbia", False)] for t, v in ({"sonno": ore} | k).items()])
    notte_("withings", "2031-08-01", 18.1, russare=941)
    for n, ore in (("01", 11.1), ("02", 12.2), ("03", 13.3)):
        notte_("google", f"2031-08-{n}", ore, respiro_sonno=61)
    notte_("withings", "2031-08-03", 18.3, dubbia=True)  # di un'altra persona: la notte resta vuota
    corpo.ricevi(c, "google", [["respiro_sonno", 4, "2031-08-04", 62, False]])

    def sonno(tipo="sonno"):
        g_ = next(x for x in corpo.vista(c, "Ada Rossi", "3", oggi=date(2031, 8, 9))["gruppi"] if x["nome"] == "Sonno")
        v = next(x for x in g_["voci"] if x["tipo"] == tipo)
        return [(d.day, x) for d, x, _ in v["serie"]], g_, v
    punti, gruppo, voce = sonno()
    assert punti == [(1, 18.1), (2, 12.2), (3, 13.3)] and gruppo["fonte"] == "withings+" and gruppo["giorni"] == [("Withings", 1), ("Google Health", 3)]
    assert voce["fonte"] == "Google Health" and not voce["cambio"]  # tra due apparecchi la differenza non si calcola
    assert sonno("respiro_sonno")[0] == [(2, 61), (3, 61), (4, 62)]  # la notte del primo è tutta di Withings
    notte_("withings", "2031-08-02", 18.2)  # arrivata dopo quella di Google
    assert sonno()[0] == [(1, 18.1), (2, 18.2), (3, 13.3)]
    assert "Withings e Google Health, stima" in dict(corpo.nel_tempo(c, "Ada Rossi"))["sonno"][0]["nota"]
    for f, n in (("withings", "11"), ("withings", "12"), ("google", "13")):  # nel passato: la pagina non disegna i giorni che devono venire
        notte_(f, f"2001-08-{n}", 19)
    pagina = dentro.get("/salute?persona=Ada&sezione=corpo&periodo=tutto").text
    assert "Withings, poi Google Health" in pagina and "Solo Google Health" in pagina and "2 notti da Withings, 1 notte da Google Health" in pagina
    for scelta, atteso in (("google+", [(1, 11.1), (2, 12.2), (3, 13.3)]), ("withings", [(1, 18.1), (2, 18.2)]), ("withings+", [(1, 18.1), (2, 18.2), (3, 13.3)])):
        dentro.post("/salute/corpo/fonte", data={"csrf": csrf(dentro), "gruppo": "Sonno", "fonte": scelta, "persona": "Ada"}, follow_redirects=False)
        assert sonno()[0] == atteso and sonno()[1]["fonte"] == scelta


def test_si_sceglie_la_fonte_del_sonno(cloud, pc, dentro, c):  # noqa: F811
    corpo.collegato(c, "google", "Ada Rossi")
    corpo.collegato(c, "withings", "Ada Rossi")
    giro(g.QUI, pc, adesso=ORA)
    corpo.ricevi(c, "withings", [["sonno", 1, "2031-08-02", 18.4, False]])
    pagina = dentro.get("/salute?persona=Ada&sezione=corpo&periodo=tutto").text
    assert "<strong>18.4</strong>" in pagina and "<strong>17.0</strong>" not in pagina and "Usa questa" in pagina
    dentro.post("/salute/corpo/fonte", data={"csrf": csrf(dentro), "gruppo": "Sonno", "fonte": "google", "persona": "Ada"}, follow_redirects=False)
    assert "<strong>17.0</strong>" in dentro.get("/salute?persona=Ada&sezione=corpo&periodo=tutto").text
    assert json.loads(c.execute("SELECT valore FROM impostazione WHERE chiave='corpo_collegamenti'").fetchone()[0])["google"]["acceso"]
