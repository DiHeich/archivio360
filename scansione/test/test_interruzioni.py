"""Un'interruzione in qualunque punto, un file rovinato o un documento buttato non devono mai lasciare qualcosa fuori dall'archivio."""
import json, shutil
import pymupdf, pytest
from test_archivia import a, con_qwen, vuoto

SCHEDA = {"titolo": "Prova", "riassunto": "", "tipo": "Lettera", "lingua": "it", "parole_chiave": [], "persone": [], "anno_riferimento": None, "importo": None,
          "mittente": "X", "area": "Casa", "categoria": "Affitto", "data": "2024-01-02", "scadenza": None, "valuta": None, "iban": None, "riferimento": None,
          "da_verificare": False, "motivi_verifica": [], "sensibile": False}
BOZZA = {k: v for k, v in SCHEDA.items() if k not in ("iban", "riferimento", "da_verificare")} | {
    "fiscale": False, "anno_fiscale": None, "voce_fiscale": None, "motivo_fiscale": "", "fiscale_da_confermare": False, "doppione": None,
    "pagato": None, "pagato_il": None, "animali": []}


class Spento(BaseException):
    """Come se si spegnesse il PC: nessun except la ferma."""


@pytest.fixture
def banco(tmp_path, monkeypatch, vuoto):
    for nome in ("INGRESSO", "ORIGINALI", "ERRORI", "DOPPIONI", "DA_LEGGERE"):
        monkeypatch.setattr(a, nome, tmp_path / nome.lower())
        (tmp_path / nome.lower()).mkdir()
    monkeypatch.setattr(a, "ocr", lambda e, u: shutil.copy(e, u))
    monkeypatch.setattr(a, "pronto", lambda f: True)
    monkeypatch.setattr(a, "aggiorna_cartelle", lambda: None)
    monkeypatch.setattr(a, "cerca_doppione", lambda *x: None)
    monkeypatch.setattr(a, "trova_inizi", lambda testi, immagini: (list(range(len(testi))), []))
    monkeypatch.setattr(a, "scheda", lambda testo, *x: SCHEDA | {"titolo": testo.split("\n")[0].strip(), "motivi_verifica": [], "parole_chiave": []})
    return tmp_path


def scansione(cartella, nome="lotto.pdf", pagine=3):
    d = pymupdf.open()
    for n in range(1, pagine + 1):
        d.new_page().insert_textbox(pymupdf.Rect(60, 60, 500, 700), f"Documento {n} del 02.01.2024\n" * 20)
    d.save(cartella / nome)
    d.close()
    return cartella / nome


def archiviati():
    return sorted((m["titolo"], m["origine"]["pagine"]) for m in a.tutte_le_schede() if a.in_archivio(m))


TRE = [(f"Documento {n} del 02.01.2024", [n]) for n in (1, 2, 3)]


def ferma_al(monkeypatch, nome, volta):
    vera, conta = getattr(a, nome), [0]
    def finta(*x):
        conta[0] += 1
        if conta[0] == volta:
            raise Spento
        return vera(*x)
    monkeypatch.setattr(a, nome, finta)
    return lambda: monkeypatch.setattr(a, nome, vera)


@pytest.mark.parametrize("funzione, volta", [("deposita", 1), ("deposita", 2), ("deposita", 3), ("scrivi_scheda", 2), ("sposta", 1)])
def test_elabora_riprende_le_pagine_che_mancano(banco, monkeypatch, funzione, volta):
    f = scansione(a.INGRESSO)
    riaccendi = ferma_al(monkeypatch, funzione, volta)
    with pytest.raises(Spento):
        a.giro()
    riaccendi()
    a.giro()
    assert archiviati() == TRE and not f.exists() and not list(a.DOPPIONI.iterdir())
    assert [x.name for x in a.ORIGINALI.iterdir()] == ["lotto.pdf"] and not list(a.ARCHIVIO.rglob("DOC-*.tmp"))


def test_stesso_file_due_volte_e_documento_buttato(banco):
    f = scansione(a.INGRESSO)
    copia = f.read_bytes()
    a.giro()
    f.write_bytes(copia)
    a.giro()
    (d,) = a.DOPPIONI.glob("*.json")
    assert archiviati() == TRE and json.loads(d.read_text("utf-8"))["origine"]["pagine"] == [1, 2, 3]
    # L'utente butta il documento 2 e rimette lo stesso file: torna solo quello.
    for x in a.DOPPIONI.iterdir():
        x.unlink()
    due = next(m for m in a.tutte_le_schede() if m["origine"]["pagine"] == [2])
    (a.ARCHIVIO / due["percorso"]).unlink()
    f.write_bytes(copia)
    a.giro()
    assert archiviati() == TRE and len(a.tutte_le_schede()) == 4


def test_deposito_interrotto(banco, monkeypatch):
    def pdf():
        return scansione(banco, "x.pdf", 1)
    def m():
        return SCHEDA | {"origine": {"file": "x.pdf", "sha256": "z", "pagine": [1]}}
    # Prima della scheda: niente di visibile, e il provvisorio sparisce.
    riaccendi = ferma_al(monkeypatch, "scrivi_scheda", 1)
    with pytest.raises(Spento):
        a.deposita(pdf(), m())
    riaccendi()
    assert not list(a.ARCHIVIO.rglob("*.pdf"))
    a.completa_depositi()
    assert not list(a.ARCHIVIO.rglob("DOC-*.tmp"))
    # Dopo la scheda: il PDF prende il suo nome.
    vera = a.os.rename
    def spegni_alla_fine(da, dove):
        if str(da).endswith(".tmp"):
            raise Spento
        return vera(da, dove)
    monkeypatch.setattr(a.os, "rename", spegni_alla_fine)
    with pytest.raises(Spento):
        a.deposita(pdf(), m())
    monkeypatch.setattr(a.os, "rename", vera)
    a.completa_depositi()
    (s,) = a.tutte_le_schede()
    assert a.in_archivio(s) and a.sha(a.ARCHIVIO / s["percorso"]) == s["sha256"]


def lotto_di_claude(banco, monkeypatch, *bozze, nome="lotto.pdf"):
    monkeypatch.setattr(a, "lettore", lambda: "claude")
    scansione(a.INGRESSO, nome, len(bozze))
    a.giro()
    (lotto,) = a.DA_LEGGERE.iterdir()
    (lotto / "decisioni.json").write_text(json.dumps([BOZZA | {"pagine": [n], "titolo": f"Documento {n} del 02.01.2024"} | b for n, b in enumerate(bozze, 1)]), "utf-8")
    return lotto


@pytest.mark.parametrize("nome", ["lotto.pdf", "NUOVO-lotto.pdf"])
@pytest.mark.parametrize("funzione, volta", [("deposita", 1), ("scrivi_scheda", 1), ("sposta", 1)])
def test_applica_riprende(banco, monkeypatch, funzione, volta, nome):
    lotto = lotto_di_claude(banco, monkeypatch, {}, nome=nome)
    riaccendi = ferma_al(monkeypatch, funzione, volta)
    with pytest.raises(Spento):
        a.giro()
    riaccendi()
    a.giro()
    assert archiviati() == TRE[:1] and not lotto.exists() and [x.name for x in a.ORIGINALI.iterdir()] == [nome]


def test_applica_interrotto_dopo_lo_spostamento(banco, monkeypatch):
    lotto = lotto_di_claude(banco, monkeypatch, {}, {})
    vera = a.sposta
    monkeypatch.setattr(a, "sposta", lambda *x: (vera(*x), (_ for _ in ()).throw(Spento())))
    with pytest.raises(Spento):
        a.giro()
    monkeypatch.setattr(a, "sposta", vera)
    a.giro()
    assert archiviati() == TRE[:2] and not lotto.exists() and len(list(a.ORIGINALI.iterdir())) == 1


def test_applica_doppione_nello_stesso_lotto(banco, monkeypatch):
    """Ripreso un lotto a metà, il doppione porta la data di pagamento alla scheda già scritta senza rovinarla."""
    doppio = {"doppione": {"di": "p1", "certo": True, "motivo": "uguale"}, "pagato": True, "pagato_il": "2024-02-01"}
    lotto_di_claude(banco, monkeypatch, {}, doppio)
    riaccendi = ferma_al(monkeypatch, "registra_doppione", 1)
    with pytest.raises(Spento):
        a.giro()
    riaccendi()
    a.giro()
    a.reindicizza()
    (m,) = a.tutte_le_schede()
    assert a.in_archivio(m) and m["sha256"] and m["pagato_il"] == "2024-02-01" and len(list(a.DOPPIONI.glob("*.json"))) == 1


def test_applica_non_salta_un_documento_nel_cestino(banco, monkeypatch):
    lotto_di_claude(banco, monkeypatch, {})
    a.giro()
    (m,) = a.tutte_le_schede()
    (a.ARCHIVIO / "_cestino").mkdir()
    a.os.rename(a.ARCHIVIO / m["percorso"], a.ARCHIVIO / "_cestino/x.pdf")
    a.scrivi_scheda(m | {"percorso": "_cestino/x.pdf"})
    (a.ORIGINALI / "lotto.pdf").replace(a.INGRESSO / "lotto.pdf")
    a.giro()
    (lotto,) = a.DA_LEGGERE.iterdir()
    (lotto / "decisioni.json").write_text(json.dumps([BOZZA | {"pagine": [1], "titolo": "Di nuovo"}]), "utf-8")
    a.giro()
    assert archiviati() == [("Di nuovo", [1])]


def test_numeri_e_copie_di_onedrive(banco):
    meta = a.ARCHIVIO / "_metadati"
    meta.mkdir(parents=True, exist_ok=True)
    (meta / "DOC-000007.json").write_text("{}", "utf-8")
    (meta / "DOC-000007-PC2.json").write_text("rotto", "utf-8")
    (meta / "ultimo_id.txt").write_text("", "utf-8")
    assert a.nuovo_id() == "DOC-000008" and a.nuovo_id() == "DOC-000009" and a.tutte_le_schede() == [{}]


def test_reindicizza_pdf_rovinato_segno_sensibile_e_formule(banco):
    m = a.deposita(scansione(banco, "x.pdf", 1), SCHEDA | {"titolo": "=1+1", "sensibile": True, "da_verificare": True, "origine": {"file": "x.pdf", "sha256": "z", "pagine": [1]}})
    casa = a.ARCHIVIO / "02 Casa/Affitto/2024"
    casa.mkdir(parents=True)
    a.os.rename(a.ARCHIVIO / m["percorso"], casa / "x.pdf")
    (a.ARCHIVIO / "02 Casa/rotto.pdf").write_bytes(b"non sono un pdf")
    a.reindicizza()
    (s,) = a.tutte_le_schede()
    assert s["percorso"] == "02 Casa/Affitto/2024/x.pdf" and s["sensibile"] and not s["da_verificare"]
    assert ";'=1+1;" in (a.ARCHIVIO / "_indice/indice.csv").read_text("utf-8-sig")


def polizza(importo):
    return a.leggi_qr_fattura("\n".join(["SPC", "0200", "1", "CH44", "S", "Ditta"] + [""] * 12 + [importo, "CHF"] + [""] * 7 + ["QRR", "21", "", "EPD"]))


def test_qr_con_rate_o_senza_un_numero():
    assert all(polizza(x)["importo"] is None for x in ("nan", "inf", "-5", ""))
    uno, due = polizza("100.00"), polizza("150.00")
    assert a.qr_del_documento([]) is None and a.qr_del_documento([uno, uno])["importo"] == 100
    insieme = a.qr_del_documento([uno, due])
    assert insieme["importo"] is None and [bool(a.fuori_dai_qr(x, insieme)) for x in (100, 150, 250, 120, None)] == [False, False, False, True, True]
    assert a.fuori_dai_qr(120, uno) is None


@pytest.mark.parametrize("testo, atteso", [
    ("Pagabile entro 30 giorni", "2024-01-31"), ("Pagabile 10 giorni 2%, 30 giorni netto", None), ("Zahlbar 10 Tage mit Skonto", None),
    ("Pagamento entro 30 giorni\nLa merce si può rendere entro 14 giorni", "2024-01-31"), ("Pagabile a 10 giorni o a 30 giorni", None)])
def test_scadenza_con_piu_termini(testo, atteso):
    assert a.scadenza_pagamento("2024-01-01", testo) == atteso


def test_importo_dentro_una_data():
    assert not a.importo_nel_testo(20, "Bellinzona, 20.12.2026") and not a.importo_nel_testo(20.12, "Bellinzona, 20.12.26")
    assert a.importo_nel_testo(20, "Bellinzona, 20.12.2026 Totale 20.-") and a.importo_nel_testo(1234.5, "CHF 1.234,50")
    assert a.importo_nel_testo(318.4, "207.35\n318.40\n96.00")  # una colonna di cifre, non le migliaia


def test_persone_lette_da_claude_restano(banco, monkeypatch):
    a.deposita(scansione(banco, "x.pdf", 1), SCHEDA | {"persone": ["Marco Bianchi"], "modello": "Claude", "origine": {"file": "x.pdf", "sha256": "z", "pagine": [1]}})
    monkeypatch.setattr(a, "assegna", lambda *x: 1 / 0)
    a.rivaluta_persone()
    assert a.tutte_le_schede()[0]["persone"] == ["Marco Bianchi"]


def test_doppione_diverso_solo_a_meta_o_per_la_persona(monkeypatch):
    base = SCHEDA | {"importo": 10.0, "titolo": "Polizza"}
    testo = "Polizza numero 12345 premio annuo 10.00 franchi del 02.01.2024"
    monkeypatch.setattr(a, "chiedi", lambda i, d, s, coppia: {"stesso": coppia[0] == coppia[1], "differenze": ""})
    def prova(m, pagine, vecchie):
        r = a.cerca_doppione(m, testo, pagine, [(base, lambda immagini: (testo, vecchie))])
        return r and r[1]
    assert prova(base, ["1", "2", "3"], ["1", "2", "3"]) is True
    assert not prova(base, ["1", "x", "3"], ["1", "2", "3"])
    assert prova(base | {"persone": ["Rosa Lopes Bianchi"]}, ["1"], ["1"]) is False


def test_file_occupato_per_un_attimo(tmp_path, monkeypatch):
    """OneDrive tiene aperto il file per un momento: la sostituzione riprova, e se resta chiuso l'errore si vede."""
    tmp, f, volte = tmp_path / "x.tmp", tmp_path / "x.txt", []
    tmp.write_text("nuovo"); f.write_text("vecchio")
    vera = type(tmp).replace
    def occupato(self, dove):
        volte.append(1)
        if len(volte) < 4:
            raise PermissionError(5, "Accesso negato")
        return vera(self, dove)
    monkeypatch.setattr(a.time, "sleep", lambda s: None)
    monkeypatch.setattr(type(tmp), "replace", occupato)
    a.sostituisci(tmp, f)
    assert f.read_text() == "nuovo" and len(volte) == 4
    def sempre(self, dove):
        raise PermissionError(5, "Accesso negato")
    monkeypatch.setattr(type(tmp), "replace", sempre)
    try:
        a.sostituisci(tmp, f)
    except PermissionError:
        return
    raise AssertionError("l'errore deve restare visibile")
