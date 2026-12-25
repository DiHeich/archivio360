import os, tempfile, json, sys
from pathlib import Path
import numpy as np, pymupdf, pytest
from PIL import Image
sys.path.insert(0, str(Path(__file__).parents[1]))
# Mai le cartelle vere, nemmeno se una prova dimentica di sostituirne una.
os.environ |= {"ARCHIVIO_CARTELLA": tempfile.mkdtemp(), "SCANSIONI_CARTELLA": tempfile.mkdtemp()}
import archivia as a
# Una famiglia inventata: mai i nomi veri, che stanno solo in famiglia.json e animali.json.
a.FILE_FAMIGLIA = Path(tempfile.mkdtemp()) / "famiglia.json"
a.FILE_FAMIGLIA.write_text(json.dumps({"membri": [
    {"nome": "Marco", "completo": "Marco Bianchi", "ruolo": "padre e marito", "riconosci": ["Marco"]},
    {"nome": "Rosa", "completo": "Rosa Lopes Bianchi", "ruolo": "madre e moglie", "riconosci": ["Lopes", "Rosa Bianchi", "Bianchi Rosa"]},
    {"nome": "Nico", "completo": "Nico Bianchi", "ruolo": "figlio", "riconosci": ["Nico"]}]}), "utf-8")
a.rileggi_famiglia()
a.elenco_animali = lambda: [{"nome": "Luna", "specie": "cane", "riconosci": ["Luna"]}, {"nome": "Bruno", "specie": "cane", "riconosci": ["Bruno", "380000000000002"]},
                            {"nome": "Felix", "specie": "gatto", "riconosci": ["Felix"]}]
a.animali_archiviati = lambda: []


@pytest.fixture(autouse=True)
def con_qwen(monkeypatch):
    monkeypatch.setattr(a, "lettore", lambda: "qwen")


def test_nome_pulito():
    assert a.pulisci('SES: "conto" 1/2?') == "SES conto 1 2"
    assert len(a.pulisci("parola " * 30, 40)) <= 40

def test_date():
    assert a.data_valida("2024-03-05") == "2024-03-05"
    assert a.data_valida("05.03.2024") is None and a.data_valida(None) is None and a.data_valida("0024-01-01") is None

@pytest.mark.parametrize("testo", ["Totale CHF 1'234.50", "Totale 1’234.50", "Total 1 234,50", "Totale 1234.50", "€ 1.234,50"])
def test_importo_trovato(testo):
    assert a.importo_nel_testo(1234.5, testo)

def test_importo_assente():
    assert not a.importo_nel_testo(234.5, "Totale 1'234.50")
    assert a.importo_nel_testo(80, "Fr. 80.-")

def test_qr_svizzero():
    r = ["SPC","0200","1","CH4431999123000889012","S","Azienda Elettrica","Via 1","","6500","Bellinzona","CH"] + [""]*7 + \
        ["199.95","CHF"] + [""]*7 + ["QRR","210000000003139471430009017","","EPD"]
    q = a.leggi_qr_fattura("\n".join(r))
    assert q == {"iban":"CH4431999123000889012","creditore":"Azienda Elettrica","importo":199.95,"valuta":"CHF","riferimento":"210000000003139471430009017"}
    assert a.leggi_qr_fattura("https://esempio.ch") is None

def test_gruppi():
    assert a.gruppi_da_separatori(["sep","vuota","pagina","vuota","pagina","sep","pagina","sep"]) == [[2,4],[6]]
    assert a.gruppi_da_inizi([0,2,9,-1], 4) == [[0,1],[2,3]]

def test_separatore_riconosciuto_anche_capovolto():
    a.separatore()
    with pymupdf.open(a.QUI / "foglio-separatore.pdf") as d:
        assert a.esamina(d[0])[0] == "sep"
        d[0].set_rotation(180)
        assert a.esamina(d[0])[0] == "sep"

def test_pagina_vuota_prudente():
    rng = np.random.default_rng(0)
    carta = np.clip(rng.normal(240, 4, (2200, 1650)), 0, 255).astype("uint8")
    assert a.e_vuota(Image.fromarray(carta))
    assert not a.e_vuota(Image.fromarray(255 - carta))  # una radiografia è scura, non vuota
    d = pymupdf.open(); p = d.new_page(); p.insert_text((80, 200), "Visto, D. P.", fontsize=11)
    assert not a.e_vuota(a.immagine(p, 200))

def test_deposito_e_spostamento(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ARCHIVIO", tmp_path / "arch")
    def m(): return dict(titolo="Conguaglio energia", mittente="SES", tipo="Fattura", area="Casa", categoria="Energia e acqua", data="2024-02-01",
        anno_riferimento=2023, da_verificare=True, motivi_verifica=["x"], parole_chiave=["luce"], sensibile=False, scadenza=None, persone=[],
        lingua="it", importo=10.0, valuta="CHF", pagine=1, riassunto="", origine={"sha256":"z"})
    for n in "ab":
        d = pymupdf.open(); d.new_page(); d.save(tmp_path / f"{n}.pdf")
    uno, due = a.deposita(tmp_path/"a.pdf", m()), a.deposita(tmp_path/"b.pdf", m())
    assert uno["percorso"] != due["percorso"] and (uno["id"], due["id"]) == ("DOC-000001","DOC-000002")
    nuova = a.ARCHIVIO / "07 Salute/Fatture mediche/2024"; nuova.mkdir(parents=True)
    (a.ARCHIVIO / uno["percorso"]).rename(nuova / "x.pdf")
    a.reindicizza()
    s = json.loads((a.ARCHIVIO / "_metadati/DOC-000001.json").read_text("utf-8"))
    assert (s["area"], s["categoria"], s["sensibile"], s["da_verificare"]) == ("Salute","Fatture mediche",True,False)
    assert (a.ARCHIVIO / "_indice/indice.csv").exists()

def test_modello_spento_lascia_il_file_in_ingresso(tmp_path, monkeypatch):
    import tempfile, urllib.error
    monkeypatch.setattr(a, "ARCHIVIO", tmp_path / "arch"); monkeypatch.setattr(a, "INGRESSO", tmp_path / "in"); monkeypatch.setattr(a, "ERRORI", tmp_path / "err")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "t")); (tmp_path / "t").mkdir(); (tmp_path / "in").mkdir()
    monkeypatch.setattr(a, "pronto", lambda f: True); monkeypatch.setattr(a.time, "sleep", lambda s: None)
    monkeypatch.setattr(a, "ocr", lambda e, u: __import__("shutil").copy(e, u))
    def spento(*x): raise urllib.error.URLError("spento")
    monkeypatch.setattr(a, "chiedi", spento)
    d = pymupdf.open(); d.new_page().insert_text((80, 200), "Testo di prova", fontsize=14); d.save(tmp_path / "in/x.pdf")
    a.giro()
    assert (tmp_path / "in/x.pdf").exists() and not (tmp_path / "err").exists()
    assert not list((tmp_path / "t").iterdir()) and not list((tmp_path / "arch").rglob("*.pdf"))


def test_divisione_a_maggioranza(monkeypatch):
    # Confine 1: concordi su "nuovo". Confine 2: il terzo dà ragione al testo. Confine 3: il terzo lo smentisce.
    risposte = iter([False, False, True, False, True, True, False, False])
    monkeypatch.setattr(a, "chiedi", lambda *x, **k: {"stesso_documento": next(risposte)})
    assert a.trova_inizi(["testo"] * 4, ["x"] * 4) == ([1, 3], [3])


def test_file_del_portale_mai_diviso_e_mai_doppio(tmp_path, monkeypatch):
    for nome, dove in (("INGRESSO", "ingresso"), ("ORIGINALI", "originali"), ("ERRORI", "errori"), ("DOPPIONI", "doppioni"), ("ARCHIVIO", "archivio")):
        monkeypatch.setattr(a, nome, tmp_path / dove)
    (tmp_path / "ingresso").mkdir()
    d = a.pymupdf.open()
    for n in range(2):
        d.new_page().insert_textbox(a.pymupdf.Rect(60, 60, 500, 700), f"Pagina {n} con abbastanza testo da non sembrare vuota\n" * 20)
    f = tmp_path / "ingresso" / "ATT-0123456789ab.pdf"
    d.save(f)
    d.close()
    copia, impronta = f.read_bytes(), a.sha(f)
    monkeypatch.setattr(a, "ocr", lambda e, u: a.shutil.copy(e, u))
    monkeypatch.setattr(a, "trova_inizi", lambda *x: 1 / 0)
    monkeypatch.setattr(a, "scheda", lambda *x: {
        "titolo": "Prova", "riassunto": "", "tipo": "Lettera", "lingua": "it", "parole_chiave": [], "persone": [], "anno_riferimento": None,
        "importo": None, "mittente": "X", "area": "Casa", "categoria": "Affitto", "data": "2024-01-02", "scadenza": None, "valuta": None,
        "iban": None, "riferimento": None, "da_verificare": False, "motivi_verifica": [], "sensibile": False})
    a.elabora(f)
    (m,) = a.tutte_le_schede()
    assert m["pagine"] == 2 and m["origine"]["sha256"] == impronta
    f.write_bytes(copia)
    a.elabora(f)
    assert len(a.tutte_le_schede()) == 1 and not f.exists()
    d = json.loads((tmp_path / "doppioni" / "ATT-0123456789ab.json").read_text("utf-8"))
    assert d["doppione_di"] == m["id"] and d["origine"] == {"file": f.name, "sha256": impronta, "pagine": [1, 2]}
    assert (tmp_path / "doppioni" / d["file"]).exists()
    # l'utente dice che è diverso: il portale lo rimette in ingresso e si archivia senza controlli.
    n = f.with_name("NUOVO-ATT-0123456789ab.pdf")
    n.write_bytes(copia)
    a.elabora(n)
    assert len(a.tutte_le_schede()) == 2
    # Contenuto uguale in un file diverso: doppione certo, incerto o documento diverso secondo il confronto.
    for esito, archiviati, doppioni in ((True, 2, 2), (False, 3, 2)):
        with a.pymupdf.open("pdf", copia) as x:
            x.set_metadata({"title": str(esito)}); x.save(f)
        monkeypatch.setattr(a, "chiedi", lambda *x: {"stesso": esito, "differenze": ""})
        a.elabora(f)
        assert (len(a.tutte_le_schede()), len(list((tmp_path / "doppioni").glob("*.json")))) == (archiviati, doppioni)


@pytest.fixture
def vuoto(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ARCHIVIO", tmp_path / "arch")
    a.aggiorna_cartelle()
    yield a.ARCHIVIO
    monkeypatch.undo()
    a.AREE.clear(); a.AREE.update({k: list(v) for k, v in a.BASE.items()}); a.AGGIUNTE.clear()


def proposta(area, categoria, salute=False, esistente="nessuna"):
    return dict(area=area, categoria=categoria, spiegazione="prova", riguarda_la_salute=salute, esistente=esistente)


def test_cartella_nuova_senza_doppioni(vuoto):
    assert a.cartella_nuova(proposta("Tempo libero", "barca")) == "Tempo libero / Barca"
    assert "15 Tempo libero" in a.AREE
    assert a.cartella_nuova(proposta("13 tempo libero", "Barche")) == "Tempo libero / Barca"
    assert a.cartella_nuova(proposta("Sport e corpo", "Fisioterapia", salute=True)) == "Salute / Fisioterapia"
    assert a.cartella_nuova(proposta("Casa", "../../x/Giardino")).startswith("Casa / ") and not any("/" in c for c in a.AREE["02 Casa"])
    assert a.cartella_nuova(proposta("Casa", "")) is None


def test_elenco_cartelle_segue_il_disco(vuoto):
    a.cartella_nuova(proposta("Tempo libero", "Barca"))
    (vuoto / "15 Tempo libero/Barca/2024").mkdir(parents=True)
    (vuoto / "02 Casa/Giardino").mkdir(parents=True)
    a.scrivi_cartelle()
    a.aggiorna_cartelle(); a.scrivi_cartelle()
    voci = {(x["cartella"], c["nome"]): c for x in json.loads((vuoto / "_metadati/cartelle.json").read_text("utf-8"))["aree"] for c in x["categorie"]}
    assert voci["15 Tempo libero", "Barca"]["origine"] == "automatica" and voci["15 Tempo libero", "Barca"]["spiegazione"] == "prova"
    assert voci["02 Casa", "Giardino"]["origine"] == "manuale" and voci["02 Casa", "Ipoteca"]["origine"] == "base"
    (vuoto / "15 Tempo libero").rename(vuoto / "13 Svago")
    a.aggiorna_cartelle()
    assert "15 Tempo libero" not in a.AREE and a.AREE["13 Svago"] == ["Barca"] and "Barca" in a.elenco()


@pytest.mark.parametrize("prima, voto, terzo, esito, dubbio", [
    ("Casa / Ipoteca", "Casa / Ipoteca", None, "Casa / Ipoteca", False),
    ("Casa / Ipoteca", "Casa / Affitto", None, "Casa / Ipoteca", True),
    (a.NUOVA, a.NUOVA, "nessuna", "Tempo libero / Barca", False),
    (a.NUOVA, "Casa / Affitto", "Casa / Affitto", "Casa / Affitto", False),
    (a.NUOVA, "Casa / Affitto", "nessuna", "Tempo libero / Barca", False),
    (a.NUOVA, a.NUOVA, "Casa / Affitto", "Casa / Affitto", True)])
def test_colloca(vuoto, monkeypatch, prima, voto, terzo, esito, dubbio):
    risposte = iter([{"collocazione": voto}, proposta("Tempo libero", "Barca", esistente=terzo)])
    monkeypatch.setattr(a, "chiedi", lambda *x, **k: next(risposte))
    c, d = a.colloca(prima, "testo")
    assert c == esito and bool(d) == dubbio


def test_scadenza_calcolata():
    assert a.scadenza_pagamento("2024-03-02", "Totale CHF 205.00\nPagabile entro 30 giorni") == "2024-04-01"
    assert a.scadenza_pagamento("2024-03-02", "Zahlbar innert 10 Tagen") == "2024-03-12"
    assert a.scadenza_pagamento("2024-03-02", "Reclamo entro 30 giorni") is None and a.scadenza_pagamento(None, "Pagabile entro 30 giorni") is None


def risposta_f(**x):
    return dict(utile=True, voce="Donazioni", anno=2024, pagamento_visibile=True, da_confermare=False, motivo="x") | x


SCHEDA_F = dict(tipo="Lettera", area="Casa", categoria="Affitto", data="2025-01-02", riassunto="", anno_riferimento=None)


@pytest.mark.parametrize("r, utile, anno, conferma", [
    (risposta_f(), True, 2024, False), (risposta_f(anno=None), True, None, True),
    (risposta_f(voce="Nessuna"), None, None, True), (risposta_f(utile=False, voce="Nessuna", da_confermare=True), False, None, False)])
def test_valutazione_fiscale(monkeypatch, r, utile, anno, conferma):
    monkeypatch.setattr(a, "chiedi", lambda *x, **k: r)
    f = a.valuta_fiscale("testo", SCHEDA_F)
    assert (f["fiscale"], f["anno_fiscale"], f["fiscale_da_confermare"]) == (utile, anno, conferma)


def test_regole_dell_anno_del_documento(tmp_path, monkeypatch):
    (tmp_path / "regole_fiscali").mkdir()
    for anno in (2023, 2025):
        (tmp_path / f"regole_fiscali/{anno}.json").write_text(json.dumps({"anno": anno, "versione": 3, "voci": [{"nome": "Donazioni", "spiegazione": ""}]}))
    monkeypatch.setattr(a, "QUI", tmp_path)
    assert a.regole_fiscali(2020)["anno"] == 2023 and a.regole_fiscali(2024)["anno"] == 2025 and a.regole_fiscali(2030)["anno"] == 2025
    viste = []
    monkeypatch.setattr(a, "chiedi", lambda i, t, s: viste.append(t[:45]) or risposta_f(anno=2023))
    assert a.valuta_fiscale("testo", SCHEDA_F)["regole_fiscali"] == "2023 v3" and len(viste) == 2


def test_fattura_medica_anno_da_confermare(tmp_path, monkeypatch):
    (tmp_path / "regole_fiscali").mkdir()
    voce = {"nome": "Spese mediche", "spiegazione": "", "regola_anno": "Anno in cui la spesa è stata pagata", "per": "famiglia"}
    (tmp_path / "regole_fiscali/2025.json").write_text(json.dumps({"anno": 2025, "versione": 1, "voci": [voce], "non_fiscali": ["Multe"]}))
    monkeypatch.setattr(a, "QUI", tmp_path)
    viste = []
    monkeypatch.setattr(a, "chiedi", lambda i, t, s: viste.append(i) or risposta_f(voce="Spese mediche", anno=2025))
    assert a.valuta_fiscale("t", SCHEDA_F | {"tipo": "Fattura"})["fiscale_da_confermare"]
    assert not a.valuta_fiscale("t", SCHEDA_F | {"tipo": "Attestato"})["fiscale_da_confermare"]
    monkeypatch.setattr(a, "chiedi", lambda i, t, s: risposta_f(voce="Spese mediche", anno=2025, pagamento_visibile=False))
    assert a.valuta_fiscale("t", SCHEDA_F | {"tipo": "Conteggio prestazioni"})["fiscale_da_confermare"]
    assert "- Multe" in viste[0] and "stata pagata" in viste[0]


def test_importo_riletto_dall_immagine(monkeypatch):
    def con(righe, importo): monkeypatch.setattr(a, "chiedi", lambda *x: {"righe": righe, "importo": importo})
    con("Imposta dovuta CHF 3'812.40", 3812.4)
    assert a.rileggi_importo(3312.4, "CHF 3'312.40", ["x"]) == (3812.4, "importo letto in due modi: 3312.4 e 3812.4")
    assert a.rileggi_importo(3812.4, "CHF 3'8l2.40", ["x"]) == (3812.4, None)
    con("Canone 1'350.00\nAcconto 180.00\nTotale 1'530.00", 1530.0)
    assert a.rileggi_importo(1350.0, "", ["x"]) == (1350.0, None)
    con("Igiene 145.00", 145.0)
    assert a.rileggi_importo(205.0, "Totale 205.00", ["x"]) == (205.0, "importo letto in due modi: 205.0 e 145.0")
    con("", None)
    assert a.rileggi_importo(99.0, "nulla", ["x"])[1]


def test_scheda_minima_ha_gli_stessi_campi(monkeypatch):
    base = {"titolo": "t", "riassunto": "", "tipo": "Altro", "lingua": "it", "parole_chiave": [], "persone": [], "anno_riferimento": None, "importo": None,
            "mittente": "", "data": None, "scadenza": None, "valuta": None, "collocazione": "Casa / Ipoteca"}
    monkeypatch.setattr(a, "chiedi", lambda *x: base)
    monkeypatch.setattr(a, "colloca", lambda c, *x: (c, None))
    monkeypatch.setattr(a, "a_chi", lambda t, m: ([], None))
    monkeypatch.setattr(a, "valuta_fiscale", lambda t, m: dict.fromkeys(("fiscale", "anno_fiscale", "voce_fiscale", "motivo_fiscale", "fiscale_da_confermare", "regole_fiscali")))
    assert set(a.scheda_minima()) == set(a.scheda("x" * 50, [], None))
    assert "Corrispondenza e ricordi / Altro" in a.collocazioni() and "Altro" in a.TIPI


BOLLETTA = "Azienda Elettrica Prova SA\nFattura N. {}\nBellinzona, {}\nEnergia elettrica Mario Prova\nConsumo {} kWh\nTotale da pagare CHF {}\nPagabile entro 30 giorni"


def scheda_d(data, importo):
    return {"id": "DOC-000001", "data": data, "importo": importo, "riferimento": None, "mittente": "Azienda Elettrica Prova SA"}


@pytest.mark.parametrize("testo, data, importo, stesso, atteso", [
    (BOLLETTA.format(70011, "09.03.2025", 410, "118.20"), "2025-03-09", 118.2, True, True),
    (BOLLETTA.format(70011, "09.03.2025", 410, "118.20"), "2025-03-09", 118.2, False, False),   # testo identico ma pagine giudicate diverse: decide l'utente
    (BOLLETTA.format(70544, "05.04.2025", 388, "112.35"), "2025-04-05", 112.35, True, None),   # mese dopo: nemmeno si confronta
    (BOLLETTA.format(70011, "09.03.2025", 410, "118.20"), "2025-03-09", None, True, False),    # importo non letto: da verificare
    (BOLLETTA.format(70011, "09.03.2025", 410, "118.20"), "2025-08-09", 118.2, True, False)])
def test_cerca_doppione(monkeypatch, testo, data, importo, stesso, atteso):
    monkeypatch.setattr(a, "chiedi", lambda *x: {"stesso": stesso, "differenze": ""})
    vecchio = BOLLETTA.format(70011, "09.03.2025", 410, "118.20")
    r = a.cerca_doppione(scheda_d(data, importo), testo, ["p"], [(scheda_d("2025-03-09", 118.2), lambda immagini: (vecchio, ["p"]))])
    assert (r and r[1]) is atteso


def test_somiglianza_unisce_i_numeri_spezzati():
    assert a.somiglianza("Totale 6 040.00", "Totale 6'040.00") == (1, 1)


@pytest.mark.parametrize("tipo, testo, pagato, anno", [
    ("Conteggio prestazioni", "Conteggio del 20.01.2025, nato il 03.04.1990\nCura del 12.11.2024", False, None),
    ("Conteggio prestazioni", "Conteggio del 20.01.2025\nCura 12.11.24", False, None),
    ("Fattura", "20 gennaio 2025\nVisita di novembre 2024", False, None),
    ("Conteggio prestazioni", "Conteggio del 20.01.2025\nCura del 12.11.2024\nPagato il 28.01.2025", True, 2025),
    ("Conteggio prestazioni", "Conteggio del 20.06.2025, nato il 03.04.1990\nCura del 12.05.2025", False, 2025),
    ("Attestato", "20.01.2025\nCosti a carico dal 01.01.2024 al 31.12.2024", False, 2025)])
def test_anno_vuoto_se_cure_e_conteggio_sono_di_anni_diversi(monkeypatch, tipo, testo, pagato, anno):
    regole = {"anno": 2025, "versione": 5, "voci": [{"nome": "Spese mediche", "spiegazione": "", "conta_il_pagamento": True}]}
    monkeypatch.setattr(a, "regole_fiscali", lambda x: regole)
    monkeypatch.setattr(a, "chiedi", lambda *x: risposta_f(voce="Spese mediche", anno=2025, pagamento_visibile=pagato))
    r = a.valuta_fiscale(testo, SCHEDA_F | {"tipo": tipo, "data": "2025-01-20"})
    assert (r["fiscale"], r["anno_fiscale"], r["fiscale_da_confermare"]) == (True, anno, not pagato)


def test_un_file_rotto_non_ferma_gli_altri(tmp_path, monkeypatch):
    for nome, dove in (("INGRESSO", "ingresso"), ("ORIGINALI", "originali"), ("ERRORI", "errori"), ("DOPPIONI", "doppioni"), ("ARCHIVIO", "archivio")):
        monkeypatch.setattr(a, nome, tmp_path / dove)
    (tmp_path / "ingresso").mkdir()
    for n in ("a.pdf", "b.pdf", "c.jpg", "d.pdf"):
        (tmp_path / "ingresso" / n).write_bytes(b"%PDF-1.7 rotto")
    monkeypatch.setattr(a, "pronto", lambda f: True)
    monkeypatch.setattr(a.time, "sleep", lambda s: None)
    vera, visti = a.elabora, []
    monkeypatch.setattr(a, "elabora", lambda f: visti.append(f.name) or (None if f.name == "d.pdf" else vera(f)))
    with open(tmp_path / "ingresso" / "b.pdf", "rb"):  # b resta bloccato da un altro programma
        assert a.giro() == 4 and visti == ["a.pdf", "b.pdf", "c.jpg", "d.pdf"]
        assert sorted(x.name for x in (tmp_path / "errori").iterdir()) == ["a.pdf", "a.txt", "c.jpg", "c.txt"]
        a.giro()
    assert visti[4:] == ["d.pdf"]


def test_nomi_della_famiglia():
    assert a.nominati("Polizza vita, assicurato BIANCHI\nMARCO") == ["Marco"]
    assert a.nominati("Bianchi Lopes Rosa") == a.nominati("Rosa Bianchi") == ["Rosa"]
    assert a.nominati("assicurazione rosa") == []
    assert a.nomi_completi(["Bianchi Marco", "Bianchi Lopes Rosa", "Nico", "Marco Bianchi", "Dr. Rossi"]) == [
        "Marco Bianchi", "Rosa Lopes Bianchi", "Nico Bianchi", "Dr. Rossi"]


@pytest.mark.parametrize("scelti, incerto, testo, attesi, dubbio", [
    (["Nico"], False, "Paziente Nico Bianchi", ["Nico"], False),
    (["Rosa", "Marco"], False, "Marco Bianchi e Rosa Lopes Bianchi", ["Marco", "Rosa"], False),
    (["Marco", "Rosa", "Nico"], False, "x", ["Famiglia"], False),
    (["Nico"], False, "Signor Bianchi", ["Nico"], True),       # nome che non si legge
    (["Marco"], True, "Marco Bianchi", ["Marco"], True),
    (["Altra persona"], False, "Elena Bianchi", ["Altra persona"], True)])
def test_a_chi(monkeypatch, scelti, incerto, testo, attesi, dubbio):
    monkeypatch.setattr(a, "chiedi", lambda *x: {"motivo": "", "riguarda": scelti, "incerto": incerto})
    r = a.a_chi(testo, {"tipo": "Lettera", "area": "Casa", "categoria": "Affitto", "riassunto": "", "persone": []})
    assert r[0] == attesi and bool(r[1]) is dubbio


@pytest.mark.parametrize("scelti, trovate, attese", [
    (["Nico"], ["Bianchi Marco", "Nico"], ["Nico Bianchi"]),
    (["Famiglia"], ["Bianchi Marco"], []),
    (["Famiglia"], ["Bianchi Marco", "Lopes Bianchi Rosa"], ["Marco Bianchi", "Rosa Lopes Bianchi"]),
    (["Marco", "Rosa"], [], ["Marco Bianchi", "Rosa Lopes Bianchi"]),
    (["Altra persona"], ["Elena Bianchi"], ["Elena Bianchi"]), (["Altra persona"], [], ["Altra persona"]), ([], ["Nico"], ["Nico Bianchi"])])
def test_assegna(monkeypatch, scelti, trovate, attese):
    monkeypatch.setattr(a, "a_chi", lambda t, m: (scelti, "x"))
    m = {"persone": trovate}
    assert a.assegna("", m) == "x" and m["persone"] == attese


def test_famiglia_riletta_quando_cambia(tmp_path, monkeypatch):
    f = tmp_path / "famiglia.json"
    monkeypatch.setattr(a, "FILE_FAMIGLIA", f)
    monkeypatch.setattr(a, "FAMIGLIA", list(a.FAMIGLIA))
    monkeypatch.setattr(a, "LETTA", {"quando": None})
    monkeypatch.setattr(a, "a_chi", lambda t, m: (["Nina"] if "Nina" in [p["nome"] for p in a.FAMIGLIA] else ["Nico"], None))
    nina = {"nome": "Nina", "completo": "Nina Bianchi", "ruolo": "figlio", "riconosci": ["Nina Bianchi", "Bianchi Nina"]}
    m = {"persone": []}
    for n, (testo, attesa) in enumerate([("rotto", "Nico Bianchi"), ('{"membri": []}', "Nico Bianchi"), (json.dumps({"membri": [nina, nina]}), "Nico Bianchi"),
                                         (json.dumps({"membri": [nina]}), "Nina Bianchi"), ("rotto", "Nina Bianchi")]):
        f.write_text(testo, "utf-8")
        os.utime(f, (n + 1, n + 1))
        a.assegna("", m)
        assert m["persone"] == [attesa]
    f.unlink()
    a.assegna("", m)
    assert m["persone"] == ["Nina Bianchi"]


def test_lotto_letto_da_claude(tmp_path, monkeypatch, vuoto):
    for nome, dove in (("INGRESSO", "ingresso"), ("ORIGINALI", "originali"), ("ERRORI", "errori"), ("DOPPIONI", "doppioni"), ("DA_LEGGERE", "da_leggere")):
        monkeypatch.setattr(a, nome, tmp_path / dove)
    (tmp_path / "ingresso").mkdir()
    d = a.pymupdf.open()
    for t in ("Lettera uno del 02.01.2024 a Marco Bianchi", "Seconda pagina della lettera", "", "Fattura del 09.03.2025 Totale CHF 118.20"):
        d.new_page().insert_textbox(a.pymupdf.Rect(60, 60, 500, 700), (t + "\n") * 20 if t else "")
    f = tmp_path / "ingresso" / "lotto.pdf"
    d.save(f)
    d.close()
    copia = f.read_bytes()
    monkeypatch.setattr(a, "ocr", lambda e, u: a.shutil.copy(e, u))
    monkeypatch.setattr(a, "pronto", lambda f: True)
    monkeypatch.setattr(a, "lettore", lambda: "claude")
    monkeypatch.setattr(a, "chiedi", lambda *x: 1 / 0)  # il modello locale non va mai interrogato
    a.giro()
    (lotto,) = (tmp_path / "da_leggere").iterdir()
    assert sorted(x.name for x in lotto.glob("p*.png")) == ["p001.png", "p002.png", "p004.png"] and not a.tutte_le_schede() and not f.exists()
    base = {"riassunto": "", "lingua": "it", "parole_chiave": [], "persone": [], "scadenza": None, "anno_riferimento": None, "fiscale": False, "anno_fiscale": None,
            "voce_fiscale": None, "motivo_fiscale": "", "fiscale_da_confermare": False, "motivi_verifica": [], "doppione": None, "pagato": None, "pagato_il": None, "animali": [], "sensibile": False}
    uno = base | {"pagine": [1, 2], "titolo": "Lettera", "tipo": "Lettera", "mittente": "X", "data": "2024-01-02", "importo": None, "valuta": None, "area": "Casa",
                  "categoria": "Affitto", "persone": ["Marco Bianchi"]}
    due = base | {"pagine": [4], "titolo": "Luce", "tipo": "Fattura", "mittente": "Y", "data": "2025-03-09", "importo": 118.2, "valuta": "CHF", "area": "Casa", "categoria": "Energia e acqua"}
    def scrivi(*x, nome="bozza.json"): (lotto / nome).write_text(json.dumps(x), "utf-8")
    scrivi(uno)
    assert "pagine mancanti [4]" in a.controlla(lotto)[1][0]
    scrivi(uno, due | {"categoria": "Inesistente", "tipo": "Boh", "data": "2025-13-40"})
    assert len(a.controlla(lotto)[1]) == 3
    scrivi(uno, {"pagine": [4], "vuota": True})
    assert "contengono testo: [4]" in a.controlla(lotto)[1][0]
    scrivi(uno, due | {"importo": 119.2})
    assert a.controlla(lotto)[1] == [] and "119.2 non trovato" in a.controlla(lotto)[2][0]
    # Spesa in comune: la propria parte non supera l'importo, e serve un importo.
    for parte in (118.21, -1, "50", True):
        scrivi(uno, due | {"quota": parte})
        assert "quota" in a.controlla(lotto)[1][0]
    scrivi(uno | {"quota": 10}, due)
    assert "quota" in a.controlla(lotto)[1][0]
    scrivi(uno, due | {"paga_altro": "sì"})
    assert "paga_altro" in a.controlla(lotto)[1][0]
    # Il rimborso di un'assicurazione: importo e fattura certa, in archivio o con il suo totale.
    with monkeypatch.context() as mp:
        mp.setattr(a, "tutte_le_schede", lambda: [{"id": "DOC-000001"}])
        conteggio = due | {"tipo": "Conteggio prestazioni"}
        for torna in (None, [], {}, "x", {"importo": 5}, {"importo": 0, "spesa": 9}, {"importo": True, "spesa": 9}, {"importo": 10, "spesa": 9}, {"importo": 5, "fatture": []},
                      {"importo": 5, "fatture": "DOC-000001"}, {"importo": 5, "fatture": ["DOC-000009"]}, {"importo": 5, "fatture": [1]}, {"importo": 5, "spesa": 9, "boh": 1}):
            scrivi(uno, conteggio | {"rimborso": torna})
            assert "rimborso" in a.controlla(lotto)[1][0], torna
        scrivi(uno, due | {"tipo": "Fattura", "rimborso": {"importo": 5, "spesa": 9}})
        assert "rimborso" in a.controlla(lotto)[1][0]
        torna = [{"importo": 5, "fatture": ["DOC-000001"]}, {"importo": 9.5, "spesa": 9.5}]
        scrivi(uno, conteggio | {"rimborso": torna})
        schede, errori, _ = a.controlla(lotto)
        assert errori == [] and schede[1][0]["rimborso"] == torna and "rimborso" not in schede[0][0]
    # Esami con immagini e dati clinici: solo nei documenti di salute, con i valori previsti.
    visita = due | {"area": "Salute", "categoria": "Referti e visite", "tipo": "Referto"}
    lastra = {"esame": "radiografia", "contiene": "immagini"}
    for x in (None, [], lastra, ["x"], [{"esame": "radiografia"}], [lastra | {"esame": "boh"}], [lastra | {"contiene": "boh"}], [lastra | {"zona": ""}], [lastra | {"data": "2024-13-01"}], [lastra | {"boh": 1}]):
        scrivi(uno, visita | {"immagini_mediche": x})
        assert "immagini_mediche" in a.controlla(lotto)[1][0], x
    for x in (None, {}, [], {"boh": ["x"]}, {"diagnosi": []}, {"diagnosi": "x"}, {"farmaci": ["x"]}, {"farmaci": [{"dose": "1"}]}, {"misure": [{"nome": "peso"}]}, {"misure": [{"nome": "peso", "valore": True}]},
              {"misure": [{"nome": "peso", "valore": 70, "data": "ieri"}]},
              *({"misure": [{"nome": "Provina", "valore": 7} | x]} for x in ({"boh": "x"}, {"minimo": "1"}, {"massimo": True}, {"pagina": 0}, {"pagina": 1.5}, {"verificato": ""}, {"ripete": "DOC-1"},
                                                                              {"verificato": "Claude", "dubbio": "forse 1"}, {"unita": "kg", "unita_dedotta": "kg"}))):
        scrivi(uno, visita | {"clinica": x})
        assert "clinica" in a.controlla(lotto)[1][0], x
    scrivi(uno, due | {"immagini_mediche": [lastra]})
    assert "immagini_mediche" in a.controlla(lotto)[1][0]
    salute = {"immagini_mediche": [lastra | {"zona": "mignolo", "data": "2024-01-31"}], "clinica": {"diagnosi": ["prova"], "farmaci": [{"nome": "Provax", "dose": "5 mg"}], "misure": [{"nome": "peso", "valore": 70.5, "unita": "kg"},
              {"nome": "Provina", "originale": "Prv.", "valore": 7, "unita_dedotta": "g", "data": "2024-01-31", "minimo": 5, "massimo": 9.5, "pagina": 1, "verificato": "Claude", "ripete": "DOC-000001"},
              {"nome": "Provina", "valore": "illeggibile", "dubbio": "forse 1"}]}}
    scrivi(uno, visita | salute)
    schede, errori, _ = a.controlla(lotto)
    assert errori == [] and all(schede[1][0][k] == v for k, v in salute.items()) and "clinica" not in schede[0][0]
    # Un attestato può servire per più voci fiscali, ognuna una volta sola e con il suo importo.
    att = due | {"fiscale": True, "anno_fiscale": 2025, "voce_fiscale": "Premi assicurativi"}
    premi, cure = {"voce": "Premi assicurativi", "importo": 118.2}, {"voce": "Spese mediche", "importo": None}
    for voci in ([cure], [premi, premi], [premi, {"voce": "Boh", "importo": 1}], [premi, cure | {"importo": "5"}], [premi, cure | {"importo": True}], [premi, {"voce": "Spese mediche"}], [premi, "x"], "x"):
        scrivi(uno, att | {"voci_fiscali": voci})
        assert "voci_fiscali" in a.controlla(lotto)[1][0]
    scrivi(uno, due | {"voci_fiscali": [premi]})
    assert "voci_fiscali" in a.controlla(lotto)[1][0]
    scrivi(uno, att | {"voci_fiscali": [premi, cure]})
    # Un importo per anno: solo anni della scheda, ognuno una volta e con la sua cifra.
    per_anno = lambda *x: att | {"altri_anni_fiscali": [2024], "voci_fiscali": [{"voce": "Premi assicurativi", "importo": i} | y for i, y in x]}
    for cosa in (((5, {"anno": 2023}),), ((None, {"anno": 2025}),), ((5, {"anno": "2025"}),), ((5, {"anno": 2025}), (6, {"anno": 2025})), ((5, {"anno": 2025}), (6, {}))):
        scrivi(uno, per_anno(*cosa))
        assert "voci_fiscali" in a.controlla(lotto)[1][0]
    scrivi(uno, per_anno((5, {"anno": 2025}), (6, {"anno": 2024})))
    assert a.controlla(lotto)[1] == []
    for cosa in (att | {"genere_fiscale": "boh"}, att | {"genere_fiscale": None}, due | {"genere_fiscale": "entrata"}):
        scrivi(uno, cosa)
        assert "genere_fiscale" in a.controlla(lotto)[1][0]
    scrivi(uno, att | {"voci_fiscali": [premi, cure], "genere_fiscale": "prova"})
    schede, errori, _ = a.controlla(lotto)
    assert schede[1][0]["genere_fiscale"] == "prova" and "genere_fiscale" not in schede[0][0]
    assert errori == [] and schede[1][0]["voci_fiscali"] == [premi, cure] and "voci_fiscali" not in schede[0][0]
    # Chi è archiviato nel portale non riceve documenti nuovi senza un motivo di verifica.
    monkeypatch.setattr(a, "animali_archiviati", lambda: [{"nome": "Micia", "specie": "gatto", "riconosci": ["Micia"]}])
    monkeypatch.setattr(a, "ARCHIVIATI", [{"nome": "Zoe", "completo": "Zoe Bianchi", "ruolo": "figlia", "riconosci": ["Zoe Bianchi"]}])
    for suo in ({"persone": ["Zoe Bianchi"]}, {"area": "Animali", "categoria": "Veterinario", "animali": ["Micia"]}):
        scrivi(uno, due | suo)
        assert any("archiviati" in x for x in a.controlla(lotto)[1])
        scrivi(uno, due | suo | {"motivi_verifica": ["riguarda chi è archiviato"]})
        assert a.controlla(lotto)[1] == []
    due |= {"quota": 0, "paga_altro": True}
    # Interrotto dopo il primo documento: riprende senza ripeterlo.
    scrivi(uno, due, nome="decisioni.json")
    vera = a.deposita
    monkeypatch.setattr(a, "deposita", lambda p, m: vera(p, m) if m["titolo"] == "Lettera" else 1 / 0)
    a.giro()
    assert len(a.tutte_le_schede()) == 1 and (lotto / "bozza.json").exists()
    monkeypatch.setattr(a, "deposita", vera)
    (lotto / "bozza.json").replace(lotto / "decisioni.json")
    a.giro()
    x, y = a.tutte_le_schede()
    assert (x["pagine"], y["pagine"], y["modello"], y["importo"]) == (2, 1, "Claude", 118.2) and not lotto.exists()
    assert (y["quota"], y["paga_altro"]) == (0, True) and "quota" not in x
    assert [z.name for z in (tmp_path / "originali").iterdir()] == ["lotto.pdf"]
    # Lo stesso foglio in un altro file: avviso, poi doppione certo.
    with a.pymupdf.open("pdf", copia) as z:
        z.select([3]); z.save(f)
    a.giro()
    (lotto,) = (tmp_path / "da_leggere").iterdir()
    due["pagine"] = [1]
    scrivi(due)
    assert f"somiglia a {y['id']}" in a.controlla(lotto)[2][0]
    scrivi(due | {"doppione": {"di": y["id"], "certo": True, "motivo": "uguale"}}, nome="decisioni.json")
    a.giro()
    assert len(a.tutte_le_schede()) == 2 and len(list((tmp_path / "doppioni").glob("*.json"))) == 1 and not lotto.exists()


def test_persona_archiviata(tmp_path, monkeypatch):
    f = tmp_path / "famiglia.json"
    monkeypatch.setattr(a, "FILE_FAMIGLIA", f)
    prima = list(a.FAMIGLIA)
    zoe = {"nome": "Zoe", "completo": "Zoe Bianchi", "ruolo": "figlia", "riconosci": ["Zoe Bianchi", "Bianchi Zoe"]}
    f.write_text(json.dumps({"nota": "x", "membri": prima, "archiviati": [zoe]}), "utf-8")
    try:
        a.LETTA["quando"] = None
        a.rileggi_famiglia()
        assert [p["nome"] for p in a.FAMIGLIA] == ["Marco", "Rosa", "Nico"] and a.nominati("Zoe Bianchi") == []
        for scelti, lette, testo, attese in ((["Altra persona"], ["BIANCHI ZOE"], "Zoe Bianchi", ["Zoe Bianchi"]), (["Altra persona"], [], "per Zoe Bianchi", ["Zoe Bianchi"]),
                                             (["Nico"], ["Nico", "Zoe Bianchi"], "", ["Nico Bianchi"])):
            monkeypatch.setattr(a, "a_chi", lambda t, m: (scelti, None))
            m = {"persone": lette}
            assert "archiviati" in a.assegna(testo, m) and m["persone"] == attese
        assert a.fuori_famiglia("Zoe Bianchi", {"persone": ["Zoe Bianchi"]}) is None  # niente cartella nuova in «Altre persone»
        monkeypatch.setattr(a, "a_chi", lambda t, m: (["Nico"], None))
        assert a.assegna("Nico Bianchi", {"persone": ["Nico"]}) is None
    finally:
        a.FAMIGLIA[:], a.ARCHIVIATI[:], a.LETTA["quando"] = prima, [], None


def test_animale_archiviato(monkeypatch):
    monkeypatch.setattr(a, "animali_archiviati", lambda: [{"nome": "Micia", "specie": "gatto", "riconosci": ["Micia"]}])
    m = {"area": "Animali", "categoria": "Veterinario", "titolo": "Visita", "riassunto": ""}
    assert a.quali_animali("Micia, vaccino per il gatto", m) == []  # non passa a Felix, l'unico gatto rimasto
    assert a.quali_animali("vaccino per il gatto", m) == ["Felix"]
    assert "Micia" in a.archiviato(a.animali_nominati("Micia, vaccino", m, a.animali_archiviati())) and a.archiviato([]) is None


def test_file_degli_animali_con_archiviati(tmp_path, monkeypatch):
    import importlib.util
    s = importlib.util.spec_from_file_location("archivia_pulita", a.__file__)
    pulita = importlib.util.module_from_spec(s)
    s.loader.exec_module(pulita)
    monkeypatch.setattr(pulita, "QUI", tmp_path)
    (tmp_path / "animali.json").write_text(json.dumps({"animali": [{"nome": "Luna"}], "archiviati": [{"nome": "Micia"}]}), "utf-8")
    assert [x["nome"] for x in pulita.elenco_animali()] == ["Luna"] and [x["nome"] for x in pulita.animali_archiviati()] == ["Micia"]
    (tmp_path / "animali.json").write_text(json.dumps({"animali": []}), "utf-8")
    assert pulita.elenco_animali() == pulita.animali_archiviati() == []


def test_data_a_mano():
    assert a.data_a_mano("18.12.24", "2024-12-01") == "2024-12-18" and a.data_a_mano("8.7. 2024", None) == "2024-07-08"
    assert a.data_a_mano("31.2.24", None) is None and a.data_a_mano("1.1.99", None) is None and a.data_a_mano("18.12.2", None) is None
    assert a.data_a_mano("5.1.24", "2024-12-01") is None  # pagata undici mesi prima della fattura: letta male


def test_firma_e_data_vogliono_dire_pagato(monkeypatch):
    r = {}
    monkeypatch.setattr(a, "chiedi", lambda *x: r)
    r |= {"firma": True, "data_a_mano": "18.12.24"}
    assert a.leggi_pagamento([["x", "y"]], "2024-12-01") == ({"pagato": True, "pagato_il": "2024-12-18"}, None)
    r["firma"] = False
    assert a.leggi_pagamento([["x", "y"]], "2024-12-01")[0]["pagato"] is None and a.leggi_pagamento([["x", "y"]], "2024-12-01")[1]
    r["data_a_mano"] = None
    assert a.leggi_pagamento([["x", "y"]], None) == ({"pagato": None, "pagato_il": None}, None)


def test_animali():
    m = {"area": "Animali", "categoria": "Veterinario", "titolo": "Visita", "riassunto": ""}
    assert a.quali_animali("Paziente: LUNA, beagle", m) == ["Luna"]
    assert a.quali_animali("Luna e Bruno, vaccino", m) == ["Luna", "Bruno"]
    assert a.quali_animali("vaccino per il gatto", m) == ["Felix"]
    assert a.quali_animali("vaccino per il cane", m) == []  # quale dei due non si sa
    assert a.quali_animali("Chip-Nr. 380000000000002, Hund", m) == ["Bruno"]
    assert a.quali_animali("Sac Dog 2 x 10 kg", m | {"categoria": "Cibo e accessori"}) == ["Luna", "Bruno"]
    assert a.quali_animali("Dr. Bruno Rossi", m | {"area": "Salute"}) == []


def test_stessa_visita_per_due_animali_non_e_un_doppione():
    m = {"data": "2023-03-14", "importo": 90.0, "riferimento": None, "mittente": "Clinica", "animali": ["Luna"]}
    t = "Clinica veterinaria, visita e vaccino del 14.03.2023, totale CHF 90.00"
    assert a.candidato(m, t, [(m | {"animali": ["Bruno"]}, lambda i: (t, []))]) is None
    assert a.candidato(m, t, [(dict(m), lambda i: (t, []))])


def test_fuori_famiglia(monkeypatch):
    monkeypatch.setitem(a.AREE, "14 Altre persone", ["Anna Prova"])
    assert a.fuori_famiglia("Gentile Signora", {"persone": ["PROVA ANNA"]}) == "Anna Prova"
    assert a.fuori_famiglia("Gentile Signora", {"persone": ["LUCA ESEMPIO"]}) == "Luca Esempio"
    assert a.fuori_famiglia("Signora Anna Prova\nc/o Marco Bianchi\nVia Esempio 1", {"persone": ["Anna Prova"]}) == "Anna Prova"
    assert a.fuori_famiglia("per Marco Bianchi", {"persone": ["Anna Prova"]}) is None and a.fuori_famiglia("", {"persone": ["Prova"]}) is None
    assert "Altre persone / Anna Prova" not in a.collocazioni()


def test_due_letture_diverse_della_data_vanno_verificate(monkeypatch):
    date = iter(["18.10.24", "18.12.24"])
    monkeypatch.setattr(a, "chiedi", lambda *x: {"firma": True, "data_a_mano": next(date)})
    campi, dubbio = a.leggi_pagamento([["x", "y"]], "2024-10-01")
    assert campi["pagato_il"] is None and dubbio


def test_verso():
    conta = lambda punti: lambda img, g=0: punti[g]
    assert a.verso(None, conta({0: 900})) == 0  # si legge bene: gli altri versi non si provano
    assert a.verso(None, conta({0: 26, 90: 3, 180: 604, 270: 0})) == 180
    assert a.verso(None, conta({0: 5, 90: 80, 180: 7, 270: 0})) == 90
    assert a.verso(None, conta({0: 0, 90: 0, 180: 0, 270: 0})) is None
    assert a.verso(None, conta({0: 40, 90: 0, 180: 35, 270: 0})) is None


def test_raddrizza_ogni_pagina_per_conto_suo(tmp_path):
    testo = "Fattura del Comune di Esempio" + chr(10) + "Importo totale da pagare entro trenta giorni" + chr(10) + "Grazie per il pagamento puntuale"
    f = tmp_path / "x.pdf"
    with a.pymupdf.open() as d:
        for g in (0, 90, 180, 270):
            p = d.new_page()
            p.insert_text((60, 120), testo, fontsize=18)
            p.set_rotation(g)
        d.new_page().draw_rect((100, 100, 300, 300))
        d.save(f)
    assert a.raddrizza(f) == [4]
    with a.pymupdf.open(f) as d:
        assert [p.rotation for p in d] == [0] * 5


def test_simili_sceglie_documenti_dello_stesso_genere(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ARCHIVIO", tmp_path)
    schede = []
    for i, (testo, modello) in enumerate([("bolletta energia elettrica consumo chilowattora", "Claude"), ("referto veterinario vaccino cane", "Claude"),
                                          ("bolletta energia elettrica consumo contatore", "Qwen4"), ("bolletta energia elettrica rete contatore", "Claude")]):
        with a.pymupdf.open() as d:
            d.new_page().insert_text((50, 50), testo)
            d.save(tmp_path / f"{i}.pdf")
        schede.append({"id": str(i), "sha256": str(i), "percorso": f"{i}.pdf", "modello": modello, "da_verificare": False, "mittente": f"M{i}", "tipo": "Fattura", "categoria": "x"})
    monkeypatch.setattr(a, "tutte_le_schede", lambda: schede)
    trovati = [m["id"] for _, m in a.simili("bolletta energia elettrica consumo")]
    assert trovati == ["0", "3"]  # il veterinario non c'entra, quello letto da Qwen non fa da esempio
    assert [m["id"] for _, m in a.simili("bolletta energia elettrica consumo", "0")] == ["3"]
    assert a.simili("") == [] and a.come_esempi([], ["tipo"]) == ""
