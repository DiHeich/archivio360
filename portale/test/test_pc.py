import json
import shutil
import sys
from pathlib import Path

import pytest
from conftest import pdf, scheda
from test_web import PC, app, csrf, dentro, fuori  # noqa: F401

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
from copie import cartella, preleva  # noqa: E402
from sincronizza import Sincronia  # noqa: E402

from portale.archivio import sha  # noqa: E402
from portale.paperless import ErrorePaperless, Paperless, RifiutoPaperless  # noqa: E402


class Cliente:
    def __init__(self, t):
        self.get = lambda via: t.get(via, headers=PC)
        self.post = lambda via, **k: t.post(via, headers=PC, **k)


@pytest.fixture
def sinc(tmp_path, dentro):  # noqa: F811
    a = tmp_path / "Archivio"
    (a / "_metadati").mkdir(parents=True)

    def reindicizza():
        for f in (a / "_metadati").glob("DOC-*.json"):
            m = json.loads(f.read_text("utf-8"))
            for p in a.rglob(f"{m['id']}*.pdf"):
                m["percorso"] = p.relative_to(a).as_posix()
                if m["percorso"][:2].isdigit():
                    m |= {"area": m["percorso"].split("/")[0][3:], "categoria": m["percorso"].split("/")[1]}
                    m["sensibile"] = m["area"] == "Salute"
            f.write_text(json.dumps(m), "utf-8")

    def metti(n, **k):
        m = scheda(n, testo=str(n), **k)
        m["percorso"] = f"02 Casa/{m['categoria']}/2025/{m['id']}.pdf"
        p = a / m["percorso"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(pdf(str(n)))
        (a / "_metadati" / f"{m['id']}.json").write_text(json.dumps(m), "utf-8")
        return p

    (a / "03 Finanze").mkdir()
    s = Sincronia(a, tmp_path / "scansione", Cliente(dentro), tmp_path / "ricordi.json", reindicizza)
    s.metti, s.INSIEME = metti, 1
    return s


def test_invia_solo_le_novita(sinc):
    sinc.metti(1), sinc.metti(2)
    assert sinc.giro()["nuovi"] == 2
    assert sinc.giro() == {"spostati": 0, "scaricati": 0, "nuovi": 0, "aggiornati": 0, "errori": 0, "mancanti": 0}


def test_pdf_modificato_sparito_e_tornato(sinc, app):  # noqa: F811
    p = [sinc.metti(n) for n in (1, 2, 3)][0]
    sinc.giro()
    p.write_bytes(pdf("versione nuova"))
    assert sinc.giro()["aggiornati"] == 1
    p.rename(p.with_suffix(".via"))
    assert sinc.giro()["mancanti"] == 1
    p.with_suffix(".via").rename(p)
    assert sinc.giro()["aggiornati"] == 1
    assert app.state.c.execute("SELECT stato FROM documento WHERE id='DOC-000001'").fetchone()[0] == "archiviato"


def test_onedrive_scollegato_non_segnala_tutto(sinc, app):  # noqa: F811
    p = [sinc.metti(n) for n in (1, 2, 3)]
    sinc.giro()
    for x in p[:2]:
        x.unlink()
    assert "mancanti" not in sinc.giro()
    shutil.rmtree(sinc.a / "_metadati")
    assert sinc.giro() == {}
    assert app.state.c.execute("SELECT count(*) FROM documento WHERE stato='archiviato'").fetchone()[0] == 3


def test_sposta_cestina_ripristina(sinc, dentro):  # noqa: F811
    sinc.metti(1)
    sinc.giro()
    t = csrf(dentro)
    dentro.post("/documento/DOC-000001/sposta", data={"csrf": t, "collocazione": "Finanze|Prestiti"})
    assert sinc.giro()["spostati"] == 1
    assert (sinc.a / "03 Finanze/Prestiti/2025/DOC-000001.pdf").is_file()
    dentro.post("/documento/DOC-000001/cestina", data={"csrf": t})
    sinc.giro()
    assert (sinc.a / "_cestino/DOC-000001.pdf").is_file() and dentro.get("/api/pc/stato", headers=PC).json()["DOC-000001"]["stato"] == "cestino"
    dentro.post("/documento/DOC-000001/ripristina", data={"csrf": t})
    sinc.giro()
    assert (sinc.a / "03 Finanze/Prestiti/2025/DOC-000001.pdf").is_file()
    assert dentro.get("/api/pc/stato", headers=PC).json()["DOC-000001"]["stato"] == "archiviato"


def test_file_aggiunto_dal_portale(sinc, dentro, pl):  # noqa: F811
    foto = b"\xff\xd8\xfffoto"
    pl.originale = lambda i: foto
    dentro.post("/aggiungi", data={"csrf": csrf(dentro)}, files=[("documenti", ("a.jpg", foto))])
    assert sinc.giro()["scaricati"] == 1 and sinc.giro()["scaricati"] == 0
    f, = (sinc.lavoro / "ingresso").glob("*.jpg")
    (sinc.lavoro / "errori").mkdir()
    f.rename(sinc.lavoro / "errori" / f.name)
    sinc.giro()
    assert "non è riuscito a leggere" in dentro.get(f"/documento/{f.stem}").text
    sinc.metti(5, origine={"file": f.name, "sha256": sha(foto), "pagine": [1], "separazione": "unico"})
    assert sinc.giro()["nuovi"] == 1
    assert list(dentro.get("/api/pc/stato", headers=PC).json()) == ["DOC-000005"] and dentro.get(f"/documento/{f.stem}").status_code == 404


def test_copie_solo_in_aggiunta(tmp_path):
    da, a = tmp_path / "nas", tmp_path / "pc"
    for n in ("config", "data/aa/1", "snapshots/s1", "locks/l"):
        (da / n).parent.mkdir(parents=True, exist_ok=True)
        (da / n).write_text("x")
    assert preleva(da, a) == (3, []) and preleva(da, a) == (0, [])
    (da / "data/aa/1").write_text("rovinato")
    (da / "snapshots/s1").unlink()
    assert preleva(da, a) == (0, [str(Path("data/aa/1"))])
    assert (a / "data/aa/1").read_text() == "x" and (a / "snapshots/s1").exists() and not (a / "locks").exists()


def test_paperless_fermo_riprende(sinc, pl):  # noqa: F811
    for n in range(1, 6):
        sinc.metti(n)
    vera, chiamate = pl.carica, []

    def carica(*a, **k):
        chiamate.append(a[0])
        if len(chiamate) in guasti:
            raise ErrorePaperless("Paperless non risponde")
        return vera(*a, **k)

    pl.carica, sinc.PAUSE, guasti = carica, (0, 0), {2}
    assert sinc.giro()["nuovi"] == 5
    for n in range(6, 9):
        sinc.metti(n)
    guasti = range(7, 100)
    assert sinc.giro() == {"spostati": 0, "scaricati": 0, "nuovi": 0, "aggiornati": 0, "errori": 1} and len(chiamate) == 9


def test_caricamento_a_meta_non_crea_doppioni(sinc, pl, app):  # noqa: F811
    sinc.metti(1)
    pl.orfani["DOC-000001.pdf"] = pl.carica("DOC-000001.pdf", b"", "x")
    assert sinc.giro()["nuovi"] == 1 and pl.caricati == 1
    assert app.state.c.execute("SELECT paperless_id FROM documento").fetchone()[0] == 1


def test_valori_esami_solo_se_scritti():
    from esami import valori
    pagina = "Laboratorio\n12.03.2025\nGlucosio 5,4 mmol/L 3.9 - 5.6\nLeucociti 1'200 /uL\n" + "riga\n" * 10

    def v(nome, valore, minimo=None, massimo=None):
        return {"nome": nome, "valore": valore, "unita": "u", "minimo": minimo, "massimo": massimo}

    chieste = []

    def chiedi(i, testo, s):
        chieste.append(testo)
        if len(chieste) == 1:
            raise ValueError("risposta troncata")
        return {"data_prelievo": "2025-03-12", "valori": [v("Glucosio", 5.4, 3.9, 9.9), v("Leucociti", 1200), v("Inventato", 77)]}

    r = valori(["", pagina], "2025-01-01", chiedi, lambda d: d)
    assert [(x["nome"], x["minimo"], x["massimo"], x["pagina"], x["data"]) for x in r] == [
        ("Glucosio", 3.9, None, 2, "2025-03-12"), ("Leucociti", None, None, 2, "2025-03-12")]
    assert len(chieste) == 3 and "12.03.2025" in chieste[2]


def test_programma_salvato_solo_se_cambia_e_senza_chiavi(tmp_path):
    import subprocess
    import zipfile

    from copie import programma
    p = tmp_path / "portale"
    (p / "segreti").mkdir(parents=True)
    (p / "segreti" / "x").write_text("segreto")
    (p / ".gitignore").write_text("segreti/")
    (p / "a.py").write_text("1")
    (tmp_path / "scansione" / "motore").mkdir(parents=True)
    (tmp_path / "scansione" / "archivia.py").write_text("2")
    (tmp_path / "scansione" / "regole_fiscali").mkdir()
    for n in (".motore.json", "famiglia.json", "animali.json", "lettore.txt", "motore/scarica.sh", "motore/modello.gguf", "regole_fiscali/2025.json"):
        (tmp_path / "scansione" / n).write_text("x")
    subprocess.run(["git", "init", "-q", str(p)], check=True)
    d = tmp_path / "od"
    assert programma(d, p) and not programma(d, p)
    assert zipfile.ZipFile(next(d.glob("*.zip"))).namelist() == ["portale/.gitignore", "portale/a.py", "scansione/animali.json", "scansione/archivia.py", "scansione/famiglia.json",
                                                                   "scansione/lettore.txt", "scansione/motore/scarica.sh", "scansione/regole_fiscali/2025.json"]
    (p / "a.py").write_text("3")
    assert programma(d, p) and len(list(d.glob("*.zip"))) == 2


def test_un_rifiuto_non_ferma_gli_altri(sinc, pl):  # noqa: F811
    for n in (1, 2, 3):
        sinc.metti(n)
    vera = pl.carica

    def carica(nome, *a, **k):
        if nome == "DOC-000001.pdf":
            raise RifiutoPaperless("no")
        return vera(nome, *a, **k)

    pl.carica, sinc.PAUSE = carica, (9999,)
    assert {k: v for k, v in sinc.giro().items() if k in ("nuovi", "errori")} == {"nuovi": 2, "errori": 1}


def test_indice_rotto_non_ferma_i_documenti(sinc, app):  # noqa: F811
    import subprocess
    p = [sinc.metti(n) for n in (1, 2, 3)]
    (sinc.a / "rovinato.pdf").write_bytes(b"")

    def rotto():
        raise subprocess.CalledProcessError(1, "x")

    sinc.reindicizza = rotto
    assert sinc.giro()["nuovi"] == 3
    p[0].unlink()
    assert sinc.giro()["mancanti"] == 1


def test_spostamento_con_indice_in_ritardo(sinc, dentro, app):  # noqa: F811
    for n in (1, 2, 3):
        sinc.metti(n)
    sinc.giro()
    vero, sinc.reindicizza, t = sinc.reindicizza, lambda: None, csrf(dentro)

    def stato():
        return app.state.c.execute("SELECT stato FROM documento WHERE id='DOC-000001'").fetchone()[0], app.state.c.execute(
            "SELECT count(*) FROM richiesta WHERE stato='aperta'").fetchone()[0]

    dentro.post("/documento/DOC-000001/sposta", data={"csrf": t, "collocazione": "Finanze|Prestiti"})
    assert sinc.giro()["mancanti"] == 0 and stato() == ("archiviato", 1)
    dentro.post("/documento/DOC-000001/sposta", data={"csrf": t, "collocazione": "Finanze|Investimenti"})
    assert sinc.giro()["mancanti"] == 0 and stato() == ("archiviato", 1)
    assert (sinc.a / "03 Finanze/Investimenti/2025/DOC-000001.pdf").is_file()
    sinc.reindicizza = vero
    sinc.giro()
    assert stato() == ("archiviato", 0) and sinc.ricordi["mossi"] == {}
    assert app.state.c.execute("SELECT categoria FROM documento WHERE id='DOC-000001'").fetchone()[0] == "Investimenti"
    # Spostato a mano mentre l'indice è occupato: non è sparito.
    sinc.reindicizza = lambda: None
    (sinc.a / "02 Casa/Energia e acqua/2025/DOC-000002.pdf").rename(sinc.a / "03 Finanze/DOC-000002.pdf")
    assert sinc.giro()["mancanti"] == 0


def test_copie_di_archivi_diversi_non_si_mescolano(tmp_path):
    a = tmp_path / "od"
    for n in "12":
        (tmp_path / n).mkdir()
        (tmp_path / n / "config").write_text(n)
    assert cartella(tmp_path / "1", a) == a / "copie"
    preleva(tmp_path / "1", a / "copie")
    assert cartella(tmp_path / "1", a) == a / "copie" and cartella(tmp_path / "2", a).name.startswith("copie-")


def test_solo_le_scansioni_vere_fanno_aspettare(tmp_path):
    from comune import in_lavorazione
    for n in ("desktop.ini", "a.docx", "ATT-1.parziale"):
        (tmp_path / n).write_text("x")
    assert not in_lavorazione(tmp_path)
    (tmp_path / "S.PDF").write_text("x")
    assert in_lavorazione(tmp_path)


def test_rifiuti_e_guasti_di_paperless():
    import httpx
    codice = [400]
    p = Paperless("x", "http://p", httpx.MockTransport(lambda r: httpx.Response(codice[0], json={})))
    with pytest.raises(RifiutoPaperless):
        p.documento(1)
    codice[0] = 503
    with pytest.raises(ErrorePaperless) as e:
        p.documento(1)
    assert not isinstance(e.value, RifiutoPaperless)
    p._nomi = {g: {} for g in ("correspondents", "document_types", "tags", "custom_fields")}
    vuota = dict.fromkeys(("titolo", "data", "mittente", "tipo", "importo_cent", "valuta", "scadenza", "anno_riferimento", "iban", "riferimento", "riassunto",
                           "area", "categoria", "id"))
    assert "created" not in p.corpo(vuota | {"parole": "[]"})


def test_una_scheda_rovinata_non_ferma_le_altre(sinc, dentro):  # noqa: F811
    for n in (1, 2, 3):
        sinc.metti(n)
    sinc.giro()
    cartella_ = sinc.a / "_metadati"
    (cartella_ / "DOC-000002.json").write_bytes(b"\0" * 50)
    (cartella_ / "DOC-000001-PC2.json").write_text("{}")
    sinc.metti(4)
    sinc.reindicizza = lambda: None
    assert sinc.giro()["nuovi"] == 1 and sinc.rovinate == {"DOC-000002"}
    assert {x["stato"] for x in dentro.get("/api/pc/stato", headers=PC).json().values()} == {"archiviato"}
    assert "DOC-000002" in dentro.get("/").text


def test_percorsi_solo_dentro_l_archivio():
    from comune import nel_posto
    assert nel_posto("02 Casa/Energia e acqua/2025/x.pdf") and nel_posto("_cestino/x.pdf")
    assert not any(map(nel_posto, ("../segreti/x.pdf", "C:/x.pdf", "/x.pdf", "a\\..\\x.pdf", "a/chiave", None)))


def test_copia_rovinata_si_rifa(tmp_path):
    import hashlib
    da, a, nome = tmp_path / "1", tmp_path / "2", hashlib.sha256(b"dati").hexdigest()
    (da / "data").mkdir(parents=True)
    (da / "config").write_text("x")
    (da / "data" / nome).write_bytes(b"dati")
    preleva(da, a)
    (a / "data" / nome).write_bytes(b"\0" * 4)
    assert preleva(da, a) == (1, []) and (a / "data" / nome).read_bytes() == b"dati"


def test_copia_senza_controlli_riusciti_non_e_buona(tmp_path, monkeypatch):
    import os

    import copie
    da = tmp_path / "copie"
    (da / "snapshots").mkdir(parents=True)
    (da / "config").write_text("x")
    (da / "snapshots" / "s").write_text("x")
    monkeypatch.setattr(sys, "argv", ["copie.py", str(da), str(tmp_path / "od")])
    monkeypatch.setattr(copie.httpx, "post", lambda *a, **k: pytest.fail("non doveva dire che è riuscita"))
    with pytest.raises(SystemExit, match="controlli"):
        copie.main()
    (da / ".ultima").write_text("x")
    os.utime(da / ".ultima", (0, 0))
    with pytest.raises(SystemExit, match="controlli"):
        copie.main()


def test_programma_anche_senza_git(tmp_path):
    from copie import sorgenti
    for n in ("a.py", "segreti/x", "dati/y", ".venv/z", "test/b.py", "p.db"):
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text("x")
    assert sorted(p.name for p in sorgenti(tmp_path)) == ["a.py", "b.py"]


def test_confronto_legge_soltanto(sinc, dentro, app):  # noqa: F811
    for n in (1, 2, 3):
        sinc.metti(n)
    sinc.giro()
    c = app.state.c
    c.execute("UPDATE documento SET titolo='Mio' WHERE id='DOC-000002'")
    c.execute("UPDATE documento SET scheda=NULL WHERE id='DOC-000003'")
    prima = [tuple(r) for r in c.execute("SELECT * FROM documento")]
    r = dentro.post("/api/pc/confronto", headers=PC, json={"schede": [scheda(n, titolo="Altro") for n in (1, 2, 3, 4)]}).json()
    assert {i: list(x) for i, x in r.items()} == {"DOC-000001": ["da_applicare"], "DOC-000002": ["corretti_a_mano"], "DOC-000003": ["dubbi"], "DOC-000004": ["manca"]}
    assert r["DOC-000002"]["corretti_a_mano"] == {"titolo": {"portale": "Mio", "scheda": "Altro"}}
    assert [tuple(r) for r in c.execute("SELECT * FROM documento")] == prima
