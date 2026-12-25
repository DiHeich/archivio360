import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import myses  # noqa: E402
import myses_finto  # noqa: E402
import segreti_windows  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="gira sul PC di casa")
SCELTE = {"acceso": True, "ogni": 168, "cosa": ["fatture", "consumi"], "scollega": False}
BUONA = ("mario@prova.test", 'gi"us\\ta è')


def portale_finto(detto):
    """Risponde con le scelte di sempre e tiene il resto di quello che gli si dice."""
    return lambda: lambda via, dati: {"fonti": {"myses": SCELTE}} if via.endswith("/collegamenti") else detto.append(dati)


@pytest.fixture
def pc(tmp_path, monkeypatch):
    (tmp_path / "posta").mkdir()
    monkeypatch.setattr(myses, "POSTA", tmp_path / "posta")
    monkeypatch.setattr(myses, "DATI", tmp_path / "dati")
    return tmp_path


@pytest.fixture
def browser(monkeypatch):
    """Il programma vero, se è già stato scaricato: le prove non scaricano niente."""
    import os
    exe = Path(os.environ.get("AGENTE_BROWSER_PROVA", "manca"))
    if not exe.is_file() or not any(p.is_file() for p in myses.CHROME):
        pytest.skip("manca il programma del browser")
    monkeypatch.setattr(myses, "programma", lambda: exe)


def test_giro_intero(pc, browser):
    sito, visti, chiudi = myses_finto.avvia()
    arrivati = []
    manda = lambda dati, nome: arrivati.append((nome, dati))
    try:
        assert myses.giro(*BUONA, sito=sito, manda=manda, oggi=date(2031, 8, 5)) == "3 fatture nuove per lo scanner. Consumi aggiornati."
        lotto = pc / "posta" / "portale-ses-1"
        e = json.loads((lotto / "elenco.json").read_text("utf-8"))
        assert [d["oggetto"][-20:] for d in e["documenti"]] == ["fattura 900000000011", "fattura 900000000012", "fattura 900000000021"]
        assert all((lotto / d["file"]).read_bytes().startswith(b"%PDF") for d in e["documenti"]) and e["documenti"][1]["data_messaggio"].startswith("2031-07-19")
        assert [n for n, _ in arrivati] == ["ses-consumo-2031-07-01_2031-08-05.csv", "ses-immissione-2031-07-01_2031-08-05.csv"]
        assert arrivati[0][1].count(b"\n") == 35 * 96
        assert myses.giro(*BUONA, sito=sito, manda=manda, oggi=date(2031, 8, 12)).startswith("Nessuna fattura nuova")
        assert visti.count("PDF") == 3 and visti.count("POST") == 2 and visti.count("MODULO") == 2 and not (pc / "posta" / "portale-ses-2").exists()
    finally:
        chiudi()


@pytest.mark.parametrize("codice,chi,parole", [(False, ("mario@prova.test", "sbagliata-segreta"), "non ha accettato"), (True, BUONA, "forse chiede un codice")])
def test_ingresso_rifiutato_si_ferma(pc, browser, monkeypatch, capsys, codice, chi, parole):
    sito, visti, chiudi = myses_finto.avvia(codice)
    detto = []
    monkeypatch.setattr(myses, "SITO", sito)
    monkeypatch.setattr(myses.giro, "__defaults__", (sito, *myses.giro.__defaults__[1:]))
    monkeypatch.setattr(segreti_windows, "leggi", lambda n: chi)
    monkeypatch.setattr(myses.comune, "portale", portale_finto(detto))
    try:
        myses.prova()
        myses.prova()
        myses.prova(True)
        assert visti.count("POST") == 1  # un tentativo solo, anche se si preme «Aggiorna ora»
        assert len(detto) == 2 and all(parole in d["errore"] for d in detto)
        fuori = capsys.readouterr()
        assert chi[1] not in fuori.out + fuori.err + (pc / "dati" / "myses.json").read_text("utf-8") + json.dumps(detto)
    finally:
        chiudi()


def test_una_volta_alla_settimana(pc, monkeypatch):
    giri, detto = [], []
    monkeypatch.setattr(segreti_windows, "leggi", lambda n: BUONA)
    monkeypatch.setattr(myses, "giro", lambda *a, **k: giri.append(1) or "ok")
    monkeypatch.setattr(myses.comune, "portale", portale_finto(detto))
    myses.prova()
    myses.prova()
    assert len(giri) == 1
    myses.prova(True)
    assert len(giri) == 2 and detto[-1] == {"fonte": "myses", "esito": "ok"}
    monkeypatch.setattr(myses, "giro", lambda *a, **k: 1 / 0)
    assert "ZeroDivisionError" in myses.prova(True)["errore"] and not myses.stato().get("fermo")


def test_fattura_gia_consegnata(pc):
    (pc / "posta" / "portale-ses-4").mkdir()
    (pc / "posta" / "portale-ses-4" / "elenco.json").write_text('{"documenti": [{"oggetto": "Fattura energia elettrica, fattura 900000000011"}]}', "utf-8")
    nuove = [("9000000001", "19.04.2031 x", "a", myses_finto._pdf("900000000011")), ("9000000001", "19.07.2031 x", "b", myses_finto._pdf("900000000012"))]
    assert myses.consegna(nuove) == 1 and (pc / "posta" / "portale-ses-5" / "NOTE.md").is_file()
    assert myses.riga("9", "19.07.2031 900000000012 Aperta") == myses.riga("9", "19.07.2031 900000000012 Saldata")


def test_programma_cambiato_non_parte(pc):
    f = pc / "dati" / "strumenti" / f"agent-browser-{myses.VERSIONE}.exe"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"MZ altro")
    with pytest.raises(myses.Guasto):
        myses.programma()


def test_gestione_credenziali():
    n = "Prova portale, si toglie da sola"
    try:
        segreti_windows.conserva(n, *BUONA)
        assert segreti_windows.leggi(n) == BUONA
    finally:
        segreti_windows.togli(n)
    assert segreti_windows.leggi(n) is None


def test_aggiorna_ora_parte_dal_pc(monkeypatch):
    import servizio
    monkeypatch.setattr(servizio.comune, "portale", lambda: lambda via, dati: {"fonti": ["myses"]})
    assert servizio.chieste() == ["myses"]
    monkeypatch.setattr(servizio.comune, "portale", lambda: (_ for _ in ()).throw(OSError()))
    assert servizio.chieste() == []


def test_cerca_home_assistant(monkeypatch):
    import energia
    monkeypatch.setattr(energia, "_aperta", lambda h: h.endswith((".7", ".9")))
    monkeypatch.setattr(energia, "_risponde", lambda h: h.endswith(".9"))
    assert energia.cerca().endswith(".9:8123")
    monkeypatch.setattr(energia, "_risponde", lambda h: False)
    assert energia.cerca() == "http://homeassistant.local:8123"


def test_pagina_che_non_si_apre_si_riprova(pc, monkeypatch):
    """Prima della password si riprova con un browser nuovo; dopo, un tentativo solo."""
    chiusi, volte = [], []

    class Finto:
        motivo = "scaduto"

        def __init__(self, *a):
            pass

        def chiudi(self):
            chiusi.append(1)

    monkeypatch.setattr(myses, "Browser", Finto)
    monkeypatch.setattr(myses.time, "sleep", lambda s: None)

    def entra(b, *a):
        volte.append(1)
        if len(volte) < 3:
            raise myses.NonAperto("scaduto")
        return "777"

    monkeypatch.setattr(myses, "entra", entra)
    assert myses.apri(*BUONA)[1] == "777" and len(chiusi) == 2
    volte.clear()
    monkeypatch.setattr(myses, "entra", lambda b, *a: volte.append(1) or (_ for _ in ()).throw(myses.Fermo("no")))
    with pytest.raises(myses.Fermo):
        myses.apri(*BUONA)
    assert len(volte) == 1
    monkeypatch.setattr(myses, "entra", lambda b, *a: (_ for _ in ()).throw(myses.NonAperto("scaduto")))
    monkeypatch.setattr(segreti_windows, "leggi", lambda n: BUONA)
    detto = []
    monkeypatch.setattr(myses.comune, "portale", portale_finto(detto))
    assert "Riprovo domani" in myses.prova(True)["errore"] and not myses.stato().get("fermo") and "scaduto" in detto[0]["errore"]


def test_controlla_senza_credenziali(pc, browser):
    sito, visti, chiudi = myses_finto.avvia()
    try:
        assert myses.controlla(sito) and "POST" not in visti
    finally:
        chiudi()


def test_un_passo_che_non_riesce_non_ferma_gli_altri(pc, browser):
    """Senza l'elenco degli impianti restano le fatture di quello già scelto e i consumi, e la forma della pagina si segna senza dati."""
    sito, visti, chiudi = myses_finto.avvia(elenco=False)
    arrivati = []
    try:
        with pytest.raises(myses.Guasto, match="2 fatture nuove per lo scanner. Nella pagina delle fatture non trovo l'elenco"):
            myses.giro(*BUONA, sito=sito, manda=lambda d, n: arrivati.append(n), oggi=date(2031, 8, 5))
        assert len(arrivati) == 2 and visti.count("PDF") == 2 and len(myses.stato()["viste"]) == 2
        segnato = (pc / "dati" / "myses_pagina.txt").read_text("utf-8")
        assert "P120_CONTRACT_NUM_lov_btn" in segnato and "9000000001" not in segnato and "Finta" not in segnato and BUONA[0] not in segnato
    finally:
        chiudi()
