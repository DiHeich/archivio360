import json
import sys
import threading
from datetime import date, datetime
from pathlib import Path

import pytest
from conftest import pdf, scheda
from fogli_finti import consumi, spartisci, spese
from test_web import PC, app, csrf, dentro, fuori, manda  # noqa: F401

from portale import casa, db, persone
from portale.archivio import Archivio, Rifiutato

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import energia  # noqa: E402


@pytest.fixture
def k(c):
    persone.imposta(c, [{"nome": "Mario Prova"}])
    return c


def test_il_foglio_si_importa_uguale(k):
    casa.importa(k, consumi(), "Consumi.xlsx")
    e = casa.energia(k)[2024]
    assert e["totali"] == pytest.approx(spartisci(2520, 1200, 3600, 1800)) and sum(e["totali"]) == pytest.approx(1800)
    assert [sum(p.values()) for p in e["parti"]] == pytest.approx(e["totali"]) and e["avvisi"] == [] and e["corretto"] is None
    l = casa.letture(k, 2024)
    assert l["mio"] == [200] * 12 and l["pompa"][0] == 300 and sum(l["auto_mio"]) == 120 and l["sole"] == [None] * 12
    casa.importa(k, consumi(), "Consumi.xlsx")  # lo stesso foglio due volte non raddoppia niente
    assert casa.letture(k, 2024)["mio"] == [200] * 12 and sum(casa.energia(k)[2024]["totali"]) == pytest.approx(1800)


def test_gli_errori_del_foglio_si_dicono_e_non_si_correggono(k):
    casa.importa(k, consumi(mano=True, tardi=True), "x.xlsx")
    e = casa.energia(k)[2024]
    assert e["totali"] == pytest.approx(spartisci(2570, 1100.1, 3600, 1800))
    assert len(e["avvisi"]) == 2 and "99.9 kWh" in e["avvisi"][1] + e["avvisi"][0] and "50.0 kWh" in " ".join(e["avvisi"])
    assert e["corretto"] == pytest.approx(spartisci(2520, 1200, 3600, 1800))


def test_serve_sapere_chi_sei(c):
    persone.imposta(c, [{"nome": "Anna Altra"}])
    with pytest.raises(Rifiutato):
        casa.importa(c, consumi(), "x.xlsx")
    assert casa.energia(c) == {}


def test_spese_divise(k):
    assert "4 spese" in casa.importa(k, spese(), "spese.xlsx")
    voci, r = casa.registro(k)
    assert [(v["anno"], v["genere"]) for v in voci] == [(2022, "Energia elettrica"), (2024, "Acqua potabile"), (2024, "Assicurazione stabile"), (2024, "Fotovoltaico")]
    assert not any(v["dubbi"] for v in voci) and r["totale"] == {n: sum(v[n] for v in voci) for n in ("pago_altro", "sua", "pago_io", "mia")}
    assert casa.regole(voci)["Acqua potabile"] == {2024: [67]} and r["cambi"] == []
    assert "1 quote diverse" in casa.importa(k, spese((90, 100)), "spese2.xlsx")
    voci, r = casa.registro(k)
    assert "era 70.00, ora è 100.00" in r["cambi"][0] and "190.00 su 210.00" in voci[1]["dubbi"][0]
    casa.importa(k, spese((105, 105)), "spese3.xlsx")
    assert "la nota dice" in casa.registro(k)[0][1]["dubbi"][0]


SHELLY = "\ufeff\ufeff Fase A\n Ore, Wh \n  01/01/2026 00:00 , 1 \n \n Totale\n Ore, Wh \n  01/01/2026 00:00 , 5000.5 \n  01/02/2026 00:00 , 6000 \n \n Totale restituito\n Ore, Wh \n  01/01/2026 00:00 , 9 \n"


@pytest.mark.parametrize("testo,contatore,mesi", [
    (SHELLY, None, {"2026-01": 5.0005, "2026-02": 6}),
    ('\ufeffTime,Inv1 Produzione CA - Energia (WH)\n"01/01/26, 00:00",2000.0\n"01/02/26, 00:00",3000.0\n', "sole", {"2026-01": 2, "2026-02": 3}),
    ("Data;Consumi (kWh);Potenza (kW)\n31.01.2026 23:45;1.5;6\n01.02.2026 00:00;0.5;2\n01.02.2026 00:15;1;4\n", "rete", {"2026-01": 2, "2026-02": 1}),
    ('"Data (UTC)","Energia fornita (kWh)"\n"08/2026","0"\n"09/2026","31,250"\n', None, {"2026-08": 0, "2026-09": 31.25}),
    ("entity_id,state,last_changed\nsensor.x,10,2026-01-05T10:00:00.000Z\nsensor.x,unavailable,2026-01-06T10:00:00.000Z\nsensor.x,12,2026-01-20T10:00:00.000Z\nsensor.x,15,2026-02-20T10:00:00.000Z\n", None, {"2026-01": 2, "2026-02": 3})])
def test_letture_dai_portali(testo, contatore, mesi):
    chi, m, _ = casa.leggi_letture(testo.encode())
    assert chi == contatore and m == pytest.approx(mesi)


@pytest.mark.parametrize("testo", ["", "a;b\n1;2\n", "Data;Consumi (kWh)\nieri;1\n", " Totale\n Ore, Wh \n 02/01/2026 00:00 , 5 \n"])
def test_file_sbagliati(k, testo):
    with pytest.raises(Rifiutato):
        casa.importa(k, testo.encode(), "x.csv", "mio")
    with pytest.raises(Rifiutato):
        casa.importa(k, SHELLY.encode(), "x.csv")  # il file Shelly non dice di quale contatore è


def test_anno_in_corso(k, metti):
    casa.importa(k, consumi(), "x.xlsx")
    for n, v in (("mio", 400), ("altro", 200), ("pompa", 300), ("rete", 1000)):
        casa.salva_letture(k, n, {"2026-01": v}, "casa")
    assert casa.in_corso(k, 2026)["conto"]["totali"] == [0, 0]  # nessuna bolletta ancora
    metti(1, data="2026-04-14", importo=240, parole_chiave=["luce", "800 kWh"])
    metti(2, data="2026-04-14", importo=99, parole_chiave=["100 kWh"], area="Altre persone", categoria="Carla Rossi", persone=["Carla Rossi"])
    x = casa.in_corso(k, 2026)
    assert x["fatturato"] == 240 and x["stima"] == pytest.approx(60) and x["conto"]["totali"] == pytest.approx(spartisci(400, 200, 300, 300))
    assert casa.in_corso(k, 2025)["mancano"] == ["mio", "altro", "pompa"]


@pytest.mark.parametrize("prima,dopo", [("Premio 2025 polizza n. 12.345.678", "Premio 2025"), ("Premio (polizza 12345678)", "Premio"), ("Fattura nr. 2024/00123 acqua", "Fattura acqua"), ("Acqua 01.01.2024 - 12.05.2024", "Acqua 01.01.2024 - 12.05.2024"), ("Canalizzazione 2024", "Canalizzazione 2024")])
def test_numeri_di_polizza(prima, dopo):
    assert casa.NUMERO.sub("", prima).strip() == dopo


def test_quota_diversa_tra_documento_e_foglio(k, metti):
    casa.importa(k, spese(), "s.xlsx")
    metti(1, data="2024-05-02", importo=1000, quota=500, area="Assicurazioni", categoria="Casa e responsabilità civile")
    metti(2, data="2024-05-02", importo=210, quota=140)
    x = casa.scostamenti(k, casa.registro(k)[0])
    assert list(x) == ["DOC-000001"] and (x["DOC-000001"]["quota"], x["DOC-000001"]["mia"]) == (50000, 40000)


@pytest.mark.parametrize("cent,dopo", [(73450 * .4, 29380), (10050 * .41, 4120), (20450 * .41, 8385), (1002.4, 1000), (0, 0)])
def test_ai_cinque_centesimi(cent, dopo):
    assert casa.ai_cinque(cent) == dopo


def test_da_dividere(k, metti):
    a = date.today().year
    casa.importa(k, spese(), "s.xlsx")
    metti(1, titolo="Premio assicurazione stabile", data=f"{a}-03-01", importo=734.5, area="Assicurazioni", categoria="Casa e responsabilità civile")
    metti(2, titolo="Energia elettrica primo trimestre", data=f"{a}-04-14", importo=240, parole_chiave=["luce", "800 kWh"])
    metti(3, titolo="Assicurazione dell'auto", data=f"{a}-04-14", importo=700, area="Assicurazioni", categoria="Casa e responsabilità civile")
    metti(4, titolo="Premio assicurazione stabile", data=f"{a}-03-01", importo=100, quota=40)
    p = {x["id"]: x for x in casa.da_dividere(k)}
    assert set(p) == {"DOC-000001", "DOC-000002"} and p["DOC-000001"]["parte"] == 29380 and p["DOC-000002"]["parte"] is None and "manca il foglio" in p["DOC-000002"]["perche"]
    casa.importa(k, consumi(a, mano=True), "c.xlsx")
    assert "da confermare" in casa.da_dividere(k)[0]["perche"] + casa.da_dividere(k)[1]["perche"]
    casa.importa(k, consumi(a), "c.xlsx")
    p = {x["id"]: x["parte"] for x in casa.da_dividere(k)}
    mia, sua = spartisci(2520, 1200, 3600, 1800)
    assert p["DOC-000002"] == pytest.approx(24000 * mia / (mia + sua), abs=3)
    with pytest.raises(Rifiutato):
        casa.metti_parte(k, "DOC-000001", 1)
    casa.metti_parte(k, "DOC-000001", 29380)
    assert "DOC-000001" not in {x["id"] for x in casa.da_dividere(k)} and k.execute("SELECT quota_cent FROM documento WHERE id='DOC-000001'").fetchone()[0] == 29380


def test_bollette_ancora_intere(dentro, pl):
    k = dentro.app.state.c
    persone.imposta(k, [{"nome": "Mario Prova"}])
    metti = lambda n, **x: Archivio(k, pl).importa(scheda(n, testo=str(n), **x), pdf(str(n)))
    metti(1, data="2026-04-14", importo=240, parole_chiave=["800 kWh"], anno_riferimento=2026)
    assert casa.ancora_intere(k) == {}  # nessuna casa divisa
    casa.importa(k, consumi(), "x.xlsx")
    metti(2, data="2026-07-14", importo=100, parole_chiave=["300 kWh"], anno_riferimento=2026)
    metti(3, data="2025-02-14", importo=100, parole_chiave=["300 kWh"], anno_riferimento=2024)  # il 2024 ha il suo foglio
    metti(4, data="2019-02-14", importo=100, parole_chiave=["300 kWh"], anno_riferimento=2019)
    k.execute("UPDATE documento SET quota_cent=5000 WHERE id='DOC-000002'")
    assert casa.ancora_intere(k) == {"DOC-000001": 2026}
    assert "ancora per intero" in dentro.get("/costi?anno=2026").text and "ancora per intero" in dentro.get("/costi?anno=2026&mese=4").text
    assert "ancora per intero" not in dentro.get("/costi?anno=2026&mese=5").text
    assert "conta per intero" in dentro.get("/documento/DOC-000001").text and "conta per intero" not in dentro.get("/documento/DOC-000002").text
    assert "per intero nelle Spese" in dentro.get("/casa/energia?anno=2026").text


def test_quale_lettura_vale(k):
    ora = date.today().isoformat()[:7]
    for fonte, v in (("foglio a", 1), ("foglio b", 2), ("file", 10), ("casa", 20)):
        casa.salva_letture(k, "mio", {"2025-03": v, ora: v}, fonte)
    assert casa.letture(k, 2025)["mio"][2] == 3 and casa.letture(k, int(ora[:4]))["mio"][int(ora[5:]) - 1] == 20


def test_salva_la_parte_dalla_pagina(dentro):
    c, a = dentro.app.state.c, date.today().year
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, spese(), "s.xlsx")
    manda(dentro, scheda(titolo="Premio assicurazione stabile", data=f"{a}-03-01", importo=734.5, area="Assicurazioni", categoria="Casa e responsabilità civile"), pdf())
    p = dentro.get("/casa/spese").text
    assert "La tua parte sarebbe CHF 293.80" in p and "1 fattura in comune conta" in dentro.get("/casa").text
    r = dentro.post("/casa/parte", data={"csrf": csrf(dentro), "documento": "DOC-000001", "parte": "29380"}, follow_redirects=True)
    assert "conta solo la tua parte" in r.text and "Da dividere" not in r.text


SEZIONI = ("/casa", "/casa/energia", "/casa/spese", "/casa/regole", "/casa/dati", "/casa/accesso")


def test_pagina(dentro):
    for p in SEZIONI:
        assert dentro.get(p).status_code == 200, p
    assert "Ancora nessuna divisione" in dentro.get("/casa").text
    persone.imposta(dentro.app.state.c, [{"nome": "Mario Prova"}])
    t = csrf(dentro)
    r = dentro.post("/casa", data={"csrf": t}, files=[("file", ("c.xlsx", consumi(mano=True))), ("file", ("s.xlsx", spese())), ("file", ("rotto.xlsx", b"PK rotto"))], follow_redirects=True)
    assert "Energia 2024 importata" in r.text and "4 spese divise" in r.text and "rotto.xlsx: Il file Excel non si apre" in r.text
    for p in SEZIONI:
        for a in ("", "?anno=2024", "?anno=1999", "?anno=2022"):
            assert dentro.get(p + a).status_code == 200, p + a
    p = dentro.get("/casa/energia?anno=2024").text
    assert "qualcosa non torna" in p and "Non ho cambiato niente" in p and p.count("<svg class=\"grafico") >= 2
    assert "Assicurazione stabili" in dentro.get("/casa/spese?anno=2024").text and "Assicurazione stabile" in dentro.get("/casa?anno=2024").text and "Il saldo tra voi due" in dentro.get("/casa").text
    assert "mancano ancora i consumi" in dentro.get(f"/casa/energia?anno={date.today().year}").text
    assert dentro.post("/casa", data={"csrf": "no"}, files={"file": ("c.xlsx", b"")}).status_code == 403


def test_senza_ingresso_niente(fuori):
    for p in SEZIONI:
        assert fuori.get(p, follow_redirects=False).headers["location"] == "/entra", p
    for via in ("statistiche", "letture", "errore", "file"):
        assert fuori.post(f"/api/pc/casa/{via}", json={}).status_code == 401


# ---------- Home Assistant finto ----------
@pytest.fixture
def ha():
    from websockets.sync.server import serve
    visti = []

    def casa_finta(ws):
        ws.send(json.dumps({"type": "auth_required"}))
        if json.loads(ws.recv())["access_token"] != "buono":
            return ws.send(json.dumps({"type": "auth_invalid"}))
        ws.send(json.dumps({"type": "auth_ok"}))
        for r in ws:
            m = json.loads(r)
            visti.append(m)
            if m["type"].endswith("statistic_ids"):
                x = [{"statistic_id": "sensor.sopra", "name": "Contatore sopra", "unit_class": "energy"}, {"statistic_id": "sensor.gas", "unit_class": "volume", "statistics_unit_of_measurement": "m³"},
                     {"statistic_id": "sensor.pompa", "statistics_unit_of_measurement": "Wh"}]
            else:
                x = {i: [{"start": datetime(2026, 1, 1).timestamp() * 1000, "change": 12.5}, {"start": datetime(2026, 2, 1).timestamp() * 1000, "change": None}] for i in m["statistic_ids"]}
            ws.send(json.dumps({"id": m["id"], "type": "result", "success": True, "result": x}))
    s = serve(casa_finta, "127.0.0.1", 0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.socket.getsockname()[1]}", visti
    s.shutdown()


def test_home_assistant(dentro, ha):
    chiama = lambda via, dati: dentro.post(via, json=dati, headers=PC).json()
    x = energia.Casa(ha[0], "buono")
    assert "manca la scelta" in energia.giro(chiama, x)
    c = dentro.app.state.c
    casa.scegli_fonti(c, {"mio": "sensor.sopra", "altro": "", "csrf": "x"})
    assert "1 letture" in energia.giro(chiama, x) and casa.letture(c, 2026)["mio"][0] == 12.5
    assert ha[1][-1]["start_time"].startswith(f"{date.today().year - 1}-01-01")
    energia.giro(chiama, x)
    assert not ha[1][-1]["start_time"].startswith(f"{date.today().year - 1}-01-01")  # dalla seconda volta si chiedono solo gli ultimi mesi
    assert {m["type"] for m in ha[1]} <= energia.LETTURA
    with pytest.raises(ValueError):
        x.chiedi("call_service", domain="light")
    with pytest.raises(Rifiutato):
        casa.scegli_fonti(c, {"mio": "sensor.sopra", "altro": "sensor.sopra"})
    casa.scegli_fonti(c, {"mio": "sensor.pompa"})
    assert casa.letture(c, 2026)["mio"][0] is None  # cambiato contatore, le letture vecchie spariscono
    x.chiudi()
    with pytest.raises(PermissionError):
        energia.Casa(ha[0], "sbagliato")


@pytest.mark.skipif(sys.platform != "win32", reason="cifratura di Windows")
def test_token_cifrato(tmp_path):
    f = tmp_path / "home_assistant"
    energia.conserva("http://casa.test", "segretissimo", f)
    assert b"segretissimo" not in f.read_bytes() and energia.apri(f)["token"] == "segretissimo"


def test_letture_non_valide(dentro):
    for m in ({"2026-13": 1}, {"2026-01": -50}, {"2026-01": 1e9}):
        assert dentro.post("/api/pc/casa/letture", json={"letture": {"mio": m}}, headers=PC).status_code >= 400
    assert db.leggi_impostazione(dentro.app.state.c, "casa_parti") is None and pdf and scheda and manda


def test_valori_corretti_solo_se_scelti(k):
    casa.importa(k, consumi(mano=True), "x.xlsx")
    k.execute("INSERT INTO casa_voce(anno,rif,nome,genere,importo,pago_io,pago_altro,mia,sua) VALUES(2024,'E','Fatture energia elettrica','Energia elettrica',180000,180000,0,130000,50000)")
    prima, giusto = casa.energia(k)[2024], spartisci(2520, 1200, 3600, 1800)
    assert "stima" not in prima["avvisi"][0]  # accanto c'è la misura
    assert prima["correggibile"] and prima["foglio"] is None and prima["totali"][0] > giusto[0] + 10
    assert prima["corretto"] == pytest.approx(giusto) and casa.condivisi(k)["energia"]["2024"]["da_confermare"]
    casa.usa_corretti(k, 2024, True)
    e, v = casa.energia(k)[2024], casa.registro(k)[0][0]
    assert e["totali"] == pytest.approx(giusto) and e["foglio"] == prima["totali"] and sum(sum(p.values()) for p in e["parti"]) == pytest.approx(1800)
    assert (v["mia"], v["sua"]) == (round(giusto[0] * 100), 180000 - round(giusto[0] * 100)) and v["foglio"] == [130000, 50000]
    assert not casa.condivisi(k)["energia"]["2024"]["da_confermare"]
    x = casa.condivisi(k)["energia"]["2024"]
    assert x["prima"] == pytest.approx(prima["totali"]) and x["stimati"] == 0
    casa.usa_corretti(k, 2024, False)
    assert casa.condivisi(k)["energia"]["2024"]["prima"] is None
    assert casa.energia(k)[2024]["totali"] == prima["totali"] and casa.registro(k)[0][0]["mia"] == 130000
    casa.importa(k, consumi(2025), "y.xlsx")
    with pytest.raises(Rifiutato):
        casa.usa_corretti(k, 2025, True)


def test_documento_di_una_voce(k, metti):
    casa.importa(k, spese(), "s.xlsx")
    k.execute("UPDATE casa_voce SET rif='77123/2024' WHERE nome LIKE 'Acqua%'")
    metti(1, titolo="Acqua, fattura 77123/2024", data="2024-12-06", importo=199)  # il numero basta, anche con un altro importo
    metti(2, titolo="Premio", data="2024-05-02", importo=1000, area="Assicurazioni", categoria="Casa e responsabilità civile")
    metti(3, titolo="Premio di un altro anno", data="2022-05-02", importo=1000, area="Assicurazioni", categoria="Casa e responsabilità civile")
    metti(4, titolo="Divano", data="2024-05-02", importo=210, area="Acquisti e garanzie", categoria="Scontrini e garanzie")
    voci = casa.registro(k)[0]
    trovati = {v["nome"][:5]: [d["id"] for d in casa.documenti_di(k, voci)[v["id"]]] for v in voci if v["anno"] == 2024}
    assert trovati["Acqua"] == ["DOC-000001"] and trovati["Assic"] == ["DOC-000002"] and trovati["Sussi"] == []
    p = {x["id"]: x for x in casa.da_dividere(k)}  # una fattura vecchia che sta nel foglio: la parte è quella
    assert p["DOC-000002"]["parte"] == 40000 and "DOC-000001" not in p and "DOC-000003" not in p


def test_voci_che_si_aprono(dentro):
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, spese(), "s.xlsx")
    casa.importa(c, consumi(mano=True), "x.xlsx")
    manda(dentro, scheda(titolo="Premio stabile", data="2024-05-02", importo=1000, quota=500, area="Assicurazioni", categoria="Casa e responsabilità civile"), pdf())
    n = next(v["id"] for v in casa.registro(c)[0] if v["nome"].startswith("Assic"))
    assert f'href="/casa/voce/{n}' in dentro.get("/casa?anno=2024").text
    elenco = dentro.get("/casa/spese?anno=2024").text
    assert f'href="/casa/voce/{n}' in elenco and "Apri la fattura" in elenco and 'href="/documento/DOC-000001?' in elenco
    assert "Acqua potabile consumo" not in dentro.get("/casa/spese?anno=2024&tipo=Assicurazione+stabile").text
    p = dentro.get(f"/casa/voce/{n}?ritorno=/casa/spese%3Fanno%3D2024").text
    assert "Torna a Spese divise" in p and "Premio stabile" in p and "600.00" in p and "Usa CHF 400.00" in p
    assert "Dettaglio della spesa" in dentro.get(f"/documento/DOC-000001?ritorno=/casa/voce/{n}").text
    c.execute("UPDATE documento SET altro_cent=12345 WHERE id='DOC-000001'")
    dentro.post("/casa/parte", data={"csrf": csrf(dentro), "documento": "DOC-000001", "parte": "40000"})
    assert "Pagata da tutti e due: CHF 123.45" in dentro.get("/documento/DOC-000001").text
    assert c.execute("SELECT quota_cent FROM documento").fetchone()[0] == 40000 and "Usa CHF" not in dentro.get(f"/casa/voce/{n}").text
    assert dentro.get("/casa/voce/999").status_code == 404
    assert "Usa i valori corretti" in dentro.get("/casa/energia?anno=2024").text
    r = dentro.post("/casa/energia/valori", data={"csrf": csrf(dentro), "anno": "2024", "valori": "corretti"}, follow_redirects=True).text
    assert "Valgono i valori corretti" in r and "Che cosa è stato corretto" in r and "Torna ai valori del foglio" in r and "Da confermare" not in r


def test_numeri_a_mano_senza_misura_sono_una_stima():
    q = lambda m: datetime(2024, m, 1)
    mesi, a_mano, persi, stima = casa._contatore([("Ore", "Wh", "Colonna1"), (q(1), 0, 310), (q(2), 90_000, 150), (q(3), 120_400, 120)])
    assert mesi == {"2024-01": 310, "2024-02": 150, "2024-03": 120.4} and a_mano == 580 and stima == 460
    assert persi == pytest.approx(580.4 - .58)


def curva(anno, mesi, kwh, notte=True, vuoti=()):
    """Un file di mySES inventato: ogni quarto d'ora la stessa energia, di notte zero se è energia venduta."""
    from datetime import timedelta
    q, righe = datetime(anno, mesi[0], 1), ["Data;Consumi (kWh);Potenza (kW)"]
    fine = datetime(anno + mesi[1] // 12, mesi[1] % 12 + 1, 1)
    while q < fine:
        f = q + timedelta(minutes=15)
        v = 0 if not notte and not 8 <= q.hour < 18 else kwh
        righe.append(f"{f:%d.%m.%Y %H:%M};" + ("" if q in vuoti else f"{v:.3f}") + ";1")
        q = f
    return "\n".join(righe).encode()


def test_curva_ses(k):
    vuoti = [datetime(2024, 3, 31, 23, x) for x in (0, 15, 30, 45)] + [datetime(2024, 1, 5, 10, 0)]
    chi, mesi, mancano = casa.leggi_letture(curva(2024, (1, 3), .25, vuoti=vuoti))
    assert chi == "rete" and mancano == {"2024-01": 1, "2024-02": 0, "2024-03": 0}  # a marzo quelle quattro non sono mai esistite
    assert mesi["2024-02"] == pytest.approx(29 * 24) and mesi["2024-01"] == pytest.approx(31 * 24 - .25)
    assert casa.leggi_letture(curva(2024, (1, 1), .25, notte=False))[0] == "immessa"
    casa.importa(k, curva(2024, (1, 1), .25), "tutto.csv")
    meta = b"\n".join(curva(2024, (1, 1), .5).splitlines()[:900])
    assert "più complete" in casa.importa(k, meta, "a-meta.csv") and casa.letture(k, 2024)["rete"][0] == pytest.approx(744)
    assert [casa.quanto_manca(n) for n in (3, 4, 68, 1152)] == ["45 minuti", "1 ora", "17 ore", "12 giorni"]


def test_tutto_lo_stabile(k, metti):
    assert casa.stabile(k, 2024) is None
    casa.importa(k, consumi(), "x.xlsx")  # ogni mese i contatori interni fanno 610 kWh
    casa.importa(k, curva(2024, (1, 3), .25), "rete.csv")
    casa.importa(k, curva(2024, (1, 3), .1, notte=False), "venduta.csv")
    casa.salva_letture(k, "sole", {"2024-01": 40, "2024-02": 100, "2024-03": 100}, "file")
    metti(1, titolo="Luce", data="2024-04-14", importo=600, parole_chiave=["2184 kWh"], riassunto="2184 kWh dal 01.01.2024 al 31.03.2024")
    s = casa.stabile(k, 2024)
    assert s["totali"]["rete"] == pytest.approx(91 * 24) and s["mesi"][0]["casa"] == pytest.approx(744 + 40 - 31 * 40 * .1)
    assert s["confrontati"] == 3 and s["foglio"] == 6000 and not s["mesi"][5]["casa"]
    assert [(f["id"], round(f["contatore"])) for f in s["fatture"]] == [("DOC-000001", 2184)]
    casa.salva_letture(k, "sole", {"2024-01": 0}, "file")
    casa.salva_letture(k, "auto_altro", {"2024-01": 500}, "foglio x")
    assert "Nel mese di gennaio" in casa.stabile(k, 2024)["avvisi"][0]


def test_acconto_e_solo_una_stima(k, metti):
    casa.importa(k, consumi(), "x.xlsx")
    casa.salva_letture(k, "rete", {"2026-01": 1000}, "file")
    metti(1, data="2026-04-14", importo=240, parole_chiave=["800 kWh"])
    x, (a, b) = casa.in_corso(k, 2026), spartisci(2520, 1200, 3600, 300)
    assert x["conto"] is None and x["stima_kwh"] == 200 and x["acconto"] == {"come": 2024, "totali": pytest.approx([a, b])}
    assert casa.condivisi(k)["corso"][str(date.today().year)]["acconto"] if date.today().year == 2026 else True
    assert all(d["parte"] is None for d in casa.da_dividere(k))  # l'acconto non diventa mai una quota


def test_giri(dentro):
    c, t = dentro.app.state.c, csrf(dentro)
    assert "Collega mySES" in dentro.get("/casa/dati").text
    dentro.post("/api/pc/casa/giro", json={"fonte": "myses", "esito": "1 fattura nuova."}, headers=PC)
    dentro.post("/casa/aggiorna", data={"csrf": t, "fonte": "myses"})
    r = dentro.get("/casa/dati").text
    assert "1 fattura nuova." in r and "Richiesto" in r and "Aggiorna ora" in r
    assert dentro.post("/api/pc/casa/da_fare", json={}, headers=PC).json() == {"fonti": ["myses"]}
    assert dentro.post("/api/pc/casa/da_fare", json={}, headers=PC).json() == {"fonti": []}  # una volta sola
    dentro.post("/api/pc/casa/giro", json={"fonte": "myses", "errore": "Password rifiutata"}, headers=PC)
    r = dentro.get("/casa/dati").text
    assert "Password rifiutata" in r and "Ultimo aggiornamento riuscito" in r
    dentro.post("/casa/aggiorna", data={"csrf": t, "fonte": "altro"})
    assert dentro.post("/api/pc/casa/da_fare", json={}, headers=PC).json() == {"fonti": []}
    casa.ricevi_statistiche(c, {"elenco": [{"id": f"sensor.{n}", "nome": n} for n in ("contatore_sopra_total", "contatore_sopra_phase_a", "contatore_auto_sopra", "contatore_sotto_1", "contatore_sotto_2", "termopompa")]})
    assert casa.proponi(casa.fonti(c)["elenco"]) == {"mio": "sensor.contatore_sopra_total", "auto_mio": "sensor.contatore_auto_sopra", "pompa": "sensor.termopompa"}
    assert "Ho già scelto" in dentro.get("/casa/dati").text and not casa.fonti(c).get("scelte")


def test_energia_venduta(dentro):
    from portale import impostazioni, movimenti
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, spese(), "s.xlsx")
    prima = casa.registro(c)[0]
    c.execute("INSERT INTO casa_voce(anno,rif,nome,genere,importo,pago_io,pago_altro,mia,sua) VALUES(2032,'SPF - Credito','Remunerazione energie rinnovabili','Altro',10000,0,6000,0,0)")
    movimenti.importa(c, "Conto prova", "", [(g, "Pagamento in entrata: Solare Prova Finta", -x, "CHF") for g, x in
                                            (("2032-03-18", 1000), ("2032-10-14", 6000), ("2033-04-07", 4000), ("2033-06-19", 2000))])
    assert casa.accrediti(c) == {} and casa.registro(c)[0][-1]["id"] > 0  # finché non si dice chi la compra non si indovina
    impostazioni.cambia(c, "casa_solare", "Solare prova finta")
    impostazioni.cambia(c, "casa_quota", "60")
    for no in ("0", "100", "abc", "5.5"):
        with pytest.raises(Rifiutato):
            impostazioni.cambia(c, "casa_quota", no)
    assert casa.accrediti(c) == {2031: 1000, 2032: 10000, 2033: 2000}  # il pagamento di primavera è dell'ultimo trimestre
    voci = casa.registro(c)[0]
    nuove = {v["anno"]: (v["importo"], v["pago_altro"], v["mia"], v["sua"]) for v in voci if v["id"] < 0}
    assert nuove == {2031: (1000, 600, 0, 0), 2033: (2000, 1200, 0, 0)}  # il 2032 è già nel foglio: non si conta due volte
    assert [v for v in voci if v["id"] > 0 and v["anno"] != 2032] == prima
    r = dentro.get("/casa/resoconto").text
    assert "Energia solare venduta che nel foglio manca</dt><dd>+18.00" in r
    assert "60% a Carla, 40% a" in dentro.get("/casa/voce/-2033").text and "Accreditati a Carla 12.00" in dentro.get("/casa/spese?anno=2033").text


def test_pagina_da_esportare(dentro):
    """Un file solo, che non chiede niente alla rete e non contiene quello che l'altro appartamento non deve vedere."""
    import re as _re
    c = dentro.app.state.c
    assert "attachment" not in dentro.get("/casa/esporta").headers.get("content-disposition", "")
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, consumi(mano=True), "Segreto-consumi.xlsx")
    casa.importa(c, spese(), "Segreto-prestito.xlsx")
    c.execute("INSERT INTO casa_voce(anno,gruppo,rif,nome,genere,importo,pago_io,pago_altro,mia,sua,nota) VALUES(2024,'','RIF-77','Prestito segreto','Altro',500000,0,500000,500000,0,'nota segreta')")
    r = dentro.get("/casa/esporta")
    assert r.headers["content-disposition"].startswith('attachment; filename="spese-casa-20')
    testo = _re.sub(r"base64,[\w+/=]+", "", r.text).lower()  # nei caratteri, scritti in base64, una parola può capitare per caso
    for parola in ("segret", "prestito", "RIF-77", "saldo", "ha pagato", "Pagata da", "Accreditat", "/documento", "/casa/", "csrf", "non torna"):
        assert parola.lower() not in testo, parola
    fuori_dal_file = [x for x in _re.findall(r'(?:href|src)="([^"]*)"|url\(([^)]*)\)', r.text) if not (x[0] or x[1]).startswith(("#", "data:"))]
    assert not fuori_dal_file and "<form" not in r.text
    segni = set(_re.findall(r' id="([^"]+)"', r.text))
    assert set(_re.findall(r'href="#([^"]+)"', r.text)) <= segni and "Dati del " in r.text and r.text.count("vista prima") == 1
    assert "Scarica la pagina" in dentro.get("/casa/accesso").text


def test_chi_ha_pagato_le_bollette(k, metti):
    from portale import movimenti
    casa.importa(k, consumi(), "e.xlsx")
    casa.importa(k, spese(), "s.xlsx")
    luce = lambda n, data, importo, **x: metti(n, data=data, importo=importo, parole_chiave=["luce", "800 kWh"], mittente="Elettrica Finta SA", **x)
    luce(1, "2032-04-14", 300), luce(2, "2032-07-14", 200), luce(3, "2032-10-14", 100)
    metti(4, data="2032-07-14", importo=50, titolo="Energia venduta", mittente="Elettrica Finta SA", parole_chiave=[], tipo="Altro")
    movimenti.importa(k, "Conto prova", "", [("2032-08-01", "Pagamento a favore di: Elettrica Finta SA", 15000, "CHF"), ("2032-11-01", "Altro negozio", 10000, "CHF")])
    p = casa.pagamenti(k, {"anno": 2032, "genere": "Energia elettrica", "pago_io": 25000, "pago_altro": 30000}, "Carla")
    assert [p[f"DOC-00000{n}"][:32] for n in (1, 2, 3)] == ["Pagata da Carla, dice il foglio", "Pagata dal tuo conto il 01.08.20", "Pagata da te, dice il foglio. Il"]


def test_bolletta_pagata_dall_altro(dentro, pl):
    """Fuori dal saldo finché il foglio di quell'anno non c'è, ma scritta. La propria parte si propone lo stesso quando il foglio arriva."""
    c, anno = dentro.app.state.c, date.today().year
    persone.imposta(c, [{"nome": "Mario Prova"}])
    casa.importa(c, consumi(), "e.xlsx")
    casa.importa(c, spese(), "s.xlsx")
    Archivio(c, pl).importa(scheda(1, testo="1", data=f"{anno}-04-14", importo=300, parole_chiave=["luce", "800 kWh"], anno_riferimento=anno), pdf("1"))
    c.execute("UPDATE documento SET paga_altro=1, paga_nome='Carla Prova', quota_mano=1 WHERE id='DOC-000001'")
    assert casa.da_dividere(c)[0]["paga"] == "Carla Prova" and "DOC-000001" not in casa.ancora_intere(c)
    r = dentro.get("/casa/resoconto").text
    assert "Non ancora nel saldo" in r and "ancora per intero" not in dentro.get("/casa").text
    assert "pagata da Carla Prova" in dentro.get(f"/casa/energia?anno={anno}").text
    assert "Carla Prova" not in dentro.get("/casa/esporta").text


def test_anni_a_confronto(dentro):
    """Il consumo di ognuno comprende la sua parte di termopompa, e un mese senza lettura manca: non è zero."""
    c = dentro.app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}])
    assert casa.confronto(c) == {} and 'id="confronto"' not in dentro.get("/casa/energia").text
    casa.importa(c, consumi(), "e.xlsx")
    for k, m in {"mio": {"2025-01": 100, "2025-02": 0}, "altro": {"2025-01": 50, "2025-02": 60}, "auto_mio": {"2025-01": 30}, "pompa": {"2025-01": 300, "2025-02": 90}, "sole": {"2025-01": 40}, "immessa": {"2025-01": 0}}.items():
        casa.salva_letture(c, k, m, "file")
    x = casa.confronto(c)
    assert list(x) == [2025, 2024]
    due = x[2025]
    assert due["mia"][0] + due["sua"][0] == pytest.approx(450) and due["mia"][0] > 100 and due["auto-mia"][:2] == [30, None] and due["mia"][1] is None and due["sua"][1] > 60
    assert due["prodotta"][:2] == [40, None] and due["venduta"][:2] == [0, None]
    r = dentro.get("/casa/energia?anno=2024").text
    assert "<h3>2025</h3>" in r and "<h3>2024</h3>" in r and "Prodotta 40 kWh" in r and "Prodotta manca" in r
    r = dentro.get("/casa/energia?anno=2024&confronto=2025").text
    assert "<h3>2025</h3>" in r and "<h3>2024</h3>" not in r and "/casa/energia?anno=2024#confronto" in r  # aggiungere l'altro vuol dire tutti
    assert "<h3>2024</h3>" in dentro.get("/casa/energia?confronto=1999").text


def test_contatore_sostituito_in_home_assistant(dentro):
    c = dentro.app.state.c
    casa.ricevi_statistiche(c, {"elenco": [{"id": "vecchio"}, {"id": "nuovo"}]})
    casa.scegli_fonti(c, {"sole": "vecchio"})
    dentro.post("/api/pc/casa/proposte", headers=PC, json={"home_assistant": {"sole+": "nuovo"}})
    assert "ho aggiunto quello nuovo" in dentro.get("/casa/dati").text and casa.fonti(c)["scelte"] == {"sole": "vecchio"}
    casa.scegli_fonti(c, {"sole": "vecchio", "sole+": "nuovo"})
    assert dentro.post("/api/pc/casa/letture", headers=PC, json={"letture": {"sole": {"2026-03": 50, "2026-04": 5}, "sole+": {"2026-04": 7, "2026-05": 9}}}).json() == {"salvate": 3}
    assert casa.letture(c, 2026)["sole"][2:5] == [50, 12, 9]
