"""Il resoconto da scaricare: l'Excel con la forma del foglio di partenza, e il PDF."""
import io

import pytest
from conftest import pdf, scheda
from fogli_finti import consumi, salva
from fogli_finti import spese as senza_debito
from openpyxl import load_workbook
from test_resoconto import app, cambia, dentro, fuori, riga  # noqa: F401

from portale import casa, impostazioni, persone, resoconto, resoconto_file
from portale.archivio import Archivio, Rifiutato


def spese():
    """Con le formule in fondo, come nel foglio vero."""
    w = load_workbook(io.BytesIO(senza_debito()))
    f = w.active
    f.append([])
    f.append(["Totale Debito", "=G7-I7"])
    return salva(w, {f"{x}7": f"SUM({x}2:{x}6)" for x in "EFGHIJ"})


@pytest.fixture
def r(c):
    persone.imposta(c, [{"nome": "Mario Prova"}])
    impostazioni.cambia(c, "casa_quota", "60")
    casa.importa(c, spese(), "s.xlsx")
    return c


def fogli(dati):
    return [load_workbook(io.BytesIO(dati), data_only=v).worksheets[0] for v in (False, True)]


def righe(f):
    return [[x.value for x in y] for y in f.iter_rows()]


def test_excel_senza_modifiche_e_il_foglio_di_partenza(r):  # noqa: F811
    casa.importa(r, consumi(), "e.xlsx")
    prima, dopo = fogli(spese())[0], fogli(resoconto_file.excel(r))[0]
    assert dopo["P1"].value == "Regola" and "Per persone, 67 / 33" in [x.value for x in dopo["P"]]
    assert righe(prima) == [x[:15] for x in righe(dopo)]
    assert {k: x.width for k, x in prima.column_dimensions.items()} == {k: x.width for k, x in dopo.column_dimensions.items() if k != "P"}
    assert [x.number_format for y in prima.iter_rows() for x in y] == [x.number_format for y in dopo.iter_rows(max_col=15) for x in y]


def test_excel_con_le_modifiche(r):  # noqa: F811
    n = riga(r, "Acqua")
    cambia(r, "Acqua", "pagata", "altro")
    f, valori = fogli(resoconto_file.excel(r))
    k = casa.leggi_foglio(r, spese())[1]["colonne"]
    y = next(y for y in f.iter_rows() if "Acqua" in str(y[k["nome"]].value))
    assert (y[k["pago_io"]].value, y[k["pago_altro"]].value) == (0, 210) and "210.00" in y[k["pago_io"]].comment.text
    assert n["mia"] / 100 == y[k["mia"]].value and not y[k["mia"]].comment
    debito = next(y for y in valori.iter_rows() if str(y[0].value).lower().startswith("totale debito"))
    assert round(debito[1].value * 100) == resoconto.leggi(r)["saldo"]
    assert righe(fogli(r.execute("SELECT dati FROM casa_foglio").fetchone()[0])[0]) == righe(fogli(spese())[0])  # quello caricato resta com'è


def test_excel_con_le_fatture_nuove(r, pl):  # noqa: F811
    r.execute("UPDATE casa_voce SET anno=2024")
    Archivio(r, pl).importa(scheda(71, testo="71", titolo="Pulizia camino", data="2025-03-01", tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=200, scadenza=None), pdf("71"))
    cambia(r, "camino", "pagata", "altro")
    cambia(r, "camino", "mia", "40%")
    f, valori = fogli(resoconto_file.excel(r))
    ultima = [x for x in righe(valori) if x[0]][-1]
    assert ultima[0] == "Con queste fatture" and round(ultima[1] * 100) == resoconto.leggi(r)["saldo"] + resoconto.leggi(r)["aperto"]
    assert any(x[0] == "NON ANCORA NEL SALDO" for x in righe(f))


def test_excel_con_una_spesa_spostata(r):  # noqa: F811
    prima = resoconto.leggi(r)["saldo"]
    cambia(r, "Acqua", "anno", "2026")
    cambia(r, "Assicurazione", "anno", "2026")
    f, valori = fogli(resoconto_file.excel(r))
    nomi = [str(x) for y in righe(f) for x in y if x]
    assert sum("Acqua" in x for x in nomi) == 1 and sum("Assicurazione" in x for x in nomi) == 1
    assert round(next(y for y in righe(valori) if str(y[0]) == "Totale Debito")[1] * 100) == prima
    assert any("Nel foglio di partenza: anno" in x.comment.text for y in f.iter_rows() for x in y if x.comment)


def test_excel_senza_la_voce_tolta(r):  # noqa: F811
    n = riga(r, "Acqua")
    resoconto.togli(r, n["chiave"])
    f, valori = fogli(resoconto_file.excel(r))
    assert not any("Acqua" in str(x) for y in righe(f) for x in y) and len(righe(f)) == len(righe(fogli(spese())[0])) - 1
    assert round(next(y for y in righe(valori) if str(y[0]) == "Totale Debito")[1] * 100) == resoconto.leggi(r)["saldo"]


def test_excel_scrive_i_titoli_come_testo(r, pl):  # noqa: F811
    titoli = ["=1+1", "+1", "-1", "@SUM(A1)"]
    for i, t in enumerate(titoli, 981):
        Archivio(r, pl).importa(scheda(i, testo=str(i), titolo=t, data="2025-03-01", tipo="Fattura", area="Casa", categoria="Lavori e manutenzione", importo=200, scadenza=None), pdf(str(i)))
        resoconto.cambia(r, f"DOC-000{i}", "regola", "meta")
    cambia(r, "Acqua", "nome", '=HYPERLINK("http://esempio.test")')
    dati = resoconto_file.excel(r)
    f = fogli(dati)[0]
    visti = {x.value: x.data_type for y in f.iter_rows() for x in y if x.value in titoli or "HYPERLINK" in str(x.value)}
    assert len(visti) == 5
    import re
    import zipfile
    formule = re.findall(rb"<f>([^<]*)</f>", zipfile.ZipFile(io.BytesIO(dati)).read("xl/worksheets/sheet1.xml"))
    assert formule and not any(b"HYPERLINK" in x or x in (b"1+1", b"1", b"SUM(A1)") for x in formule)


def test_excel_acqua_calda(r):  # noqa: F811
    casa.importa(r, consumi(), "e.xlsx")
    dati, e = resoconto_file.excel(r), casa.termopompa(r)[0]
    f, valori = (load_workbook(io.BytesIO(dati), data_only=v)["Acqua calda"] for v in (False, True))
    assert f["B9"].value.startswith("=") and [round(valori[x].value, 6) for x in ("B9", "B10", "B16", "B17")] == [round(x, 6) for x in e["acqua"] + e["caldo"]]
    assert casa.importa(r, dati, "di ritorno.xlsx").startswith("4 spese")


def test_righe_aggiunte_spostano_titoli_e_formule():
    from openpyxl import Workbook
    f = Workbook().active
    for x in (["a", 1], ["SPESE 2024"], ["b", 2], ["TOTALE", "=SUM(B1:B3)"], ["Debito", "=B4-B1"]):
        f.append(x)
    f.merge_cells("A2:B2")
    f.row_dimensions[4].height = 33
    resoconto_file._inserisci(f, 2, 1)
    f["B2"] = 5
    assert str(f.merged_cells.ranges[0] if isinstance(f.merged_cells.ranges, list) else next(iter(f.merged_cells.ranges))) == "A3:B3"
    assert f["B5"].value == "=SUM(B1:B4)" and f["B6"].value == "=B5-B1" and f.row_dimensions[5].height == 33 and f.row_dimensions[4].height is None
    assert resoconto_file._calcola(f, f["B5"].value) == 8 and resoconto_file._calcola(f, f["B6"].value) == 7


def test_pdf(r):  # noqa: F811
    pymupdf = pytest.importorskip("pymupdf")
    leggi = lambda x: "\n".join(p.get_text() for p in pymupdf.open(stream=x, filetype="pdf"))
    cambia(r, "Acqua", "pagata", "altro")
    casa.importa(r, consumi(), "e.xlsx")
    tutto = leggi(resoconto_file.pdf(r))
    saldo = f"{abs(resoconto.leggi(r)['saldo']) / 100:,.2f}".replace(",", "'")
    assert saldo == "190.00" and saldo in tutto and "Acqua potabile consumo" in tutto and "Per persone, 67 / 33" in tutto and "Acqua calda del boiler" in tutto
    n = riga(r, "Acqua")
    una = leggi(resoconto_file.pdf(r, chiavi=[n["chiave"], "non esiste"]))
    assert "solo le righe scelte" in una and "Totale righe scelte" in una and una.count("Acqua potabile consumo") == 1 and saldo in una
    with pytest.raises(Rifiutato):
        resoconto_file.pdf(r, chiavi=[])


def test_si_scaricano_solo_dal_portale(dentro, app):  # noqa: F811
    persone.imposta(app.state.c, [{"nome": "Mario Prova"}])
    casa.importa(app.state.c, spese(), "s.xlsx")
    assert dentro.get("/casa/resoconto/excel").content[:2] == b"PK" and dentro.get("/casa/resoconto/pdf").content[:4] == b"%PDF"
    assert dentro.post("/casa/resoconto/pdf", data={"chiavi": "[]"}, follow_redirects=False).status_code != 200  # senza il gettone
    pagina = dentro.get("/casa/resoconto").text
    assert "/casa/resoconto/excel" in pagina and "data-pdf" in pagina
