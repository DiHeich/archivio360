"""Clic veri, in un browser: quello che sembra cliccabile deve portare al dettaglio giusto."""
import re
import socket
import threading
import time
from datetime import date

import pytest
from conftest import pdf, scheda
from test_web import app, fuori  # noqa: F401

from portale import config, fissi, imposte, movimenti, panoramica, persone
from portale.archivio import Archivio

api = pytest.importorskip("playwright.sync_api")
ANNO = date.today().year


@pytest.fixture(params=[(1440, 900, False), (390, 844, True)], ids=["computer", "telefono"])
def vista(request, app, pl, monkeypatch):  # noqa: F811
    import uvicorn
    a = Archivio(app.state.c, pl)
    for i, (anno, mese, importo) in enumerate([(ANNO, m, 10 * m + 0.5) for m in range(1, 13) if m != 5] + [(ANNO, 3, 7), (ANNO, 2, 3), (ANNO, 2, 2), (ANNO - 1, 3, 900), (ANNO - 1, 5, 40)], 1):
        a.importa(scheda(i, testo=str(i), titolo=f"Spesa {i}", tipo="Scontrino", mittente=f"Ditta{i}", importo=importo, data=f"{anno}-{mese:02d}-0{1 + i % 9}"), pdf(str(i)))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    base = f"http://localhost:{porta}"
    monkeypatch.setattr(config, "PUBBLICO", base)
    app.dependency_overrides[app.state.utente] = lambda: "utente"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="error", lifespan="off"))
    filo = threading.Thread(target=server.run, daemon=True)
    filo.start()
    while not server.started:
        time.sleep(0.05)
    largo, alto, tocco = request.param
    with api.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--no-proxy-server"])
        except api.Error:
            try:
                b = p.chromium.launch(channel="chrome", args=["--no-proxy-server"])
            except api.Error:
                pytest.skip("manca un browser")
        g = b.new_context(viewport={"width": largo, "height": alto}, has_touch=tocco, base_url=base).new_page()
        g.premi = lambda x, **k: x.tap(**k) if tocco else x.click(**k)
        yield g
        b.close()
    server.should_exit = True
    filo.join(5)


def soldi(testo):
    return round(float(re.search(r"[\d’']+\.\d\d", testo)[0].replace("’", "").replace("'", "")) * 100)


def test_ogni_colonna_apre_il_suo_mese(vista):
    g = vista
    for n in range(1, 13):
        g.goto("/")
        colonna = g.locator(".grafico:visible a").nth(n - 1)
        nota, area = colonna.get_attribute("data-nota"), colonna.locator("rect").bounding_box()
        # In basso a sinistra, dove non c'è nessuna barra: conta tutta la colonna, nome del mese compreso.
        g.premi(colonna.locator("rect"), position={"x": 3, "y": 3 if n % 2 else area["height"] - 3})
        g.wait_for_url(re.compile(rf"/costi\?anno={ANNO}&mese={n}&"))
        atteso = soldi(nota) if n != 5 else 0
        assert soldi(g.locator(".somma strong").first.inner_text()) == atteso, nota
        assert g.locator("ul.elenco li").count() == {2: 3, 3: 2, 5: 0}.get(n, 1)
        assert g.evaluate("document.documentElement.scrollWidth") <= g.viewport_size["width"]
    g.premi(g.get_by_text("Torna a Panoramica"))
    g.wait_for_url(re.compile(r"/$"))


def test_dal_mese_al_documento_e_ritorno(vista):
    g = vista
    g.goto("/")
    marzo = g.locator(".grafico:visible a").nth(2)
    marzo.focus()
    g.keyboard.press("Enter")
    g.wait_for_url(re.compile("mese=3"))
    g.premi(g.locator("ul.elenco a").first)
    g.wait_for_url(re.compile("/documento/"))
    g.premi(g.get_by_text("Torna a Spese"))
    g.wait_for_url(re.compile("/costi.*mese=3"))
    g.premi(g.get_by_text(f"marzo {ANNO - 1}"))
    g.wait_for_url(re.compile(rf"anno={ANNO - 1}&mese=3"))
    assert soldi(g.locator(".somma strong").first.inner_text()) == 90000
    g.premi(g.get_by_text("Torna a Panoramica"))
    g.wait_for_url(re.compile(r"/$"))


@pytest.mark.parametrize("dove", ["/costi", "/costi?mese=3", "/costi?rif=true"])
def test_ogni_barra_apre_la_sua_voce(vista, dove):
    g = vista
    g.goto(dove)
    righe = g.locator("table.barre tr:has(svg)")
    assert righe.count() > 2
    for i in range(righe.count()):
        g.goto(dove)
        r = righe.nth(i)
        atteso = soldi(r.locator("td.n").inner_text())
        # Il collegamento copre tutta la riga: si preme nel punto dove c'è la barra.
        g.premi(r.locator("svg.barra"), force=True)
        g.wait_for_url(re.compile("(categoria|mittente)="))
        assert soldi(g.locator(".somma strong").first.inner_text()) == atteso
        assert g.locator("ul.elenco li").count() >= 1 and ("mese=3" in dove) == ("mese=3" in g.url)
        assert g.evaluate("document.documentElement.scrollWidth") <= g.viewport_size["width"]
    g.goto(dove)
    righe.last.scroll_into_view_if_needed()
    g.premi(righe.last.locator("svg.barra"), force=True)
    g.wait_for_url(re.compile("(categoria|mittente)="))
    y = float(g.evaluate("sessionStorage.getItem('barre')"))  # il punto in cui si è premuto davvero
    g.premi(g.get_by_text("Tutte le spese", exact=False))
    g.wait_for_url(lambda u: "mittente=" not in u and "categoria=" not in u)
    g.wait_for_timeout(300)
    assert abs(g.evaluate("scrollY") - y) < 5


def test_altri_apre_le_voci_rimaste(vista):
    g = vista
    g.goto("/costi")
    righe = g.locator("#per-mittente tr")
    n, resto = righe.count(), soldi(righe.last.locator("td.n").inner_text())
    assert n == 13
    g.premi(righe.last.locator("td.n"), force=True)
    g.wait_for_url(re.compile("elenco=mittente"))
    g.wait_for_timeout(300)
    assert righe.count() > n and sum(soldi(x) for x in righe.locator("td.n").all_inner_texts()[12:]) == resto
    g.premi(righe.last.locator("svg.barra"), force=True)
    g.wait_for_url(re.compile("[?&]mittente="))
    g.premi(g.get_by_text("Tutte le spese", exact=False))
    g.wait_for_url(lambda u: "&mittente=" not in u)
    assert righe.count() > n


def voci(g, sezione):
    return g.locator(f"section:has(>h2:text-is('{sezione}')) li:not(.esito)")


def test_ogni_risposta_toglie_la_sua_voce(vista, app, pl):  # noqa: F811
    """Negli elenchi di «Da controllare» e di Spese una risposta fa sparire la voce, che non torna, e la conferma non copre niente."""
    g, a = vista, Archivio(app.state.c, pl)
    nuovo = lambda n, **k: a.importa(scheda(n, testo=str(n), scadenza=None, riassunto="", valuta="CHF", **{"importo": 33, "data": f"{ANNO}-01-02", "mittente": "Negozio Finto"} | k), pdf(str(n)))
    for n in (101, 102, 103):
        nuovo(n, tipo="Scontrino", titolo=f"Acquisto {'abc'[n - 101]}")
    nuovo(104, tipo="Decisione", titolo="Decisione uno", mittente="Ufficio A"), nuovo(105, tipo="Decisione", titolo="Decisione due", mittente="Ufficio B")
    nuovo(106, tipo="Richiamo", titolo="Sollecito solo", mittente="Palestra Finta"), nuovo(107, tipo="Richiamo", titolo="Altro sollecito", mittente="Scuola Finta")
    def rispondi(sezione, bottone, prima, dopo):
        righe = voci(g, sezione)
        assert righe.count() == prima, sezione
        with g.expect_navigation():
            g.premi(righe.first.get_by_role("button", name=bottone, exact=True))
        g.wait_for_timeout(300)
        assert voci(g, sezione).count() == dopo, (sezione, bottone)
        copre = g.evaluate("""() => { const a = document.querySelector('.avviso[role=status]'), r = a.getBoundingClientRect();
            return [...document.querySelectorAll('main h2,main h3,main li:not(.esito),main button,main p:not(.avviso)')].filter(x => x.checkVisibility() && !a.contains(x) && !x.contains(a)).filter(x => { const q = x.getBoundingClientRect(); return q.width && q.top < r.bottom - 1 && q.bottom > r.top + 1 && q.left < r.right && q.right > r.left; }).map(x => x.tagName + ' ' + x.textContent.slice(0, 60)); }""")
        assert not copre, (sezione, copre)
        g.reload()
        assert voci(g, sezione).count() == dopo, "dopo aver ricaricato"
    g.goto(f"/costi?anno={ANNO}")
    rispondi("Forse la stessa spesa", "È una spesa a sé", 3, 2)
    rispondi("Forse la stessa spesa", "È una spesa a sé", 2, 0)
    rispondi("Da confermare", "Conta", 2, 1)
    rispondi("Da confermare", "Non contare", 1, 0)
    rispondi("Solleciti", "No", 2, 1)
    rispondi("Solleciti", "Sì, conta come spesa", 1, 0)


def test_gli_altri_elenchi(vista, app, pl):  # noqa: F811
    """«Manca la tua parte», «Contati due volte», movimenti, valori medici, spese fisse e doppioni: ogni risposta chiude la sua voce."""
    g, c = vista, app.state.c
    a = Archivio(c, pl)
    nuovo = lambda n, **k: a.importa(scheda(n, testo=str(n), scadenza=None, riassunto="", valuta="CHF", **{"importo": 40 + n / 10, "data": f"{ANNO}-01-02", "tipo": "Fattura", "titolo": f"Voce {n}", "mittente": f"Fornitore{n} Finto"} | k), pdf(str(n)))
    aspetta = lambda: {dove: len(k) for k, _, _, dove in panoramica.da_controllare(c)}

    def premi(dove, nome):
        with g.expect_navigation():
            g.premi(dove.get_by_role("button", name=nome, exact=True).first)

    nuovo(901), nuovo(902)
    c.execute("UPDATE documento SET divisa=1 WHERE id IN ('DOC-000901','DOC-000902')")
    g.goto(f"/costi?anno={ANNO}")
    assert voci(g, "Manca la tua parte").count() == 2
    premi(voci(g, "Manca la tua parte").first, "Non contare")
    assert voci(g, "Manca la tua parte").count() == 1
    with g.expect_navigation():
        g.premi(voci(g, "Manca la tua parte").first.get_by_role("link"))
    g.get_by_label("La tua parte").fill("20")
    with g.expect_navigation():
        g.premi(g.locator("form.quota").get_by_role("button", name="Salva"))
    g.goto(f"/costi?anno={ANNO}")
    assert voci(g, "Manca la tua parte").count() == 0

    nuovo(911, mittente="Palestra Finta", importo=55), nuovo(912, tipo="Richiamo", mittente="Palestra Finta", importo=55, data=f"{ANNO}-02-02")
    c.execute("UPDATE documento SET costo='si' WHERE id='DOC-000912'")
    g.goto(f"/costi?anno={ANNO}")
    assert voci(g, "Contati due volte").count() == 1
    premi(voci(g, "Contati due volte").first, "Non contare il sollecito")
    g.reload()
    assert voci(g, "Contati due volte").count() == 0

    nuovo(921, tipo="Scontrino", mittente="Elettro Finta", importo=118, data=f"{ANNO}-01-10")
    movimenti.importa(c, "Conto Finto", "", [(f"{ANNO}-01-10", "elettro finta", 9500, "CHF"), (f"{ANNO}-01-11", "Affitti Inventati", 90000, "CHF"), (f"{ANNO}-01-20", "Affitti Inventati", -25000, "CHF")])
    g.goto("/controllare")
    assert voci(g, "Movimenti da abbinare").count() == 2
    premi(voci(g, "Movimenti da abbinare").filter(has_text="Affitti"), "Sì, è un rimborso")
    premi(voci(g, "Movimenti da abbinare").first, "Sì, è questa")
    g.goto(f"/costi?anno={ANNO}")
    assert voci(g, "Movimenti da abbinare").count() == 0 and aspetta()["/controllare#movimenti"] == 0
    g.goto(f"/movimenti?anno={ANNO}")
    with g.expect_navigation():
        g.premi(g.get_by_role("link", name="elettro finta", exact=True))
    premi(g.locator("main"), "È un'altra spesa, conta anche questa")
    premi(g.locator("main"), "Non contare")
    premi(g.locator("main"), "Lascia decidere al portale")
    assert aspetta()["/controllare#movimenti"] == 1

    c.executemany("INSERT INTO valore(documento,data,nome,valore,unita) VALUES('DOC-000901',?,?,5,'mmol/l')", [(f"{ANNO}-01-02", x) for x in ("Esame uno", "Esame due", "Esame tre", "Esame quattro")])
    g.goto("/salute?sezione=confermare")
    premi(g.locator("form.conferma").first, "Conferma")
    premi(g.locator("form.conferma").first, "Scarta")
    assert g.locator("form.conferma").count() == 2
    premi(g.locator("#confermare"), "Conferma tutti i 2 valori così come sono")
    assert g.locator("form.conferma").count() == 0 and sum(len(k) for k, _, _, dove in panoramica.da_controllare(c) if dove == "/salute?sezione=confermare") == 0

    for x in ("Uno", "Due", "Tre"):
        fissi.aggiungi(c, {"tipo": fissi.COSTI[0], "nome": f"Fissa {x}", "importo": "10", "valuta": "CHF", "ogni": "1"})
    c.execute("UPDATE fisso SET controllato=0")
    g.goto("/fissi")
    with g.expect_navigation():
        g.premi(g.get_by_role("link", name="Fissa Uno", exact=True))
    premi(g.locator("main"), "È corretta, salva")
    assert aspetta()["/fissi"] == 2
    g.goto("/fissi")
    premi(g.locator("main"), "Sono tutte giuste")
    assert aspetta()["/fissi"] == 0

    nuovo(931), nuovo(932), nuovo(933), nuovo(934)
    c.execute("UPDATE documento SET doppione_di='DOC-000931' WHERE id='DOC-000932'")
    c.execute("UPDATE documento SET doppione_di='DOC-000933' WHERE id='DOC-000934'")
    g.goto("/controllare")
    assert g.locator(".coppia").count() == 2
    premi(g.locator(".coppia").first, "È lo stesso")
    premi(g.locator(".coppia").first, "Sono diversi")
    assert g.locator(".coppia").count() == 0 and aspetta()["/controllare#doppi"] == 0


def test_ogni_voce_dei_riepiloghi_si_apre(vista, app, pl):  # noqa: F811
    """Categorie, assicurazioni, conti, pagamenti, fatture e animali: un clic porta al dettaglio, con lo stesso importo."""
    g, c = vista, app.state.c
    a = Archivio(c, pl)
    def vai(x, dove, **k):
        with g.expect_navigation():
            g.premi(x, **k)
        assert re.search(dove, g.url), g.url

    g.goto("/")
    voce = g.locator(".voci-soldi li").first
    atteso = soldi(voce.locator(".n").inner_text())
    vai(voce.get_by_role("link"), "/costi.*categoria=")
    assert soldi(g.locator(".somma strong").first.inner_text()) == atteso
    vai(g.locator("ul.elenco a").first, "/documento/DOC-")

    n = fissi.aggiungi(c, {"tipo": fissi.ASSICURAZIONI[0], "nome": "Polizza Finta", "importo": "10", "valuta": "CHF", "ogni": "1"})
    n = n if isinstance(n, int) else c.execute("SELECT id FROM fisso WHERE nome='Polizza Finta'").fetchone()[0]
    g.goto("/")
    vai(g.get_by_role("link", name=fissi.ASSICURAZIONI[0], exact=True), f"/fissi/{n}")

    a.importa(scheda(971, testo="301", titolo="Lampada", tipo="Scontrino", mittente="Luci Finte", importo=95, data=f"{ANNO}-01-10", scadenza=None), pdf("301"))
    movimenti.importa(c, "Conto Uno", "", [(f"{ANNO}-01-10", "luci finte", 9500, "CHF"), (f"{ANNO}-01-11", "Bottega Inventata", 1200, "CHF")])
    movimenti.importa(c, "Conto Due", "", [(f"{ANNO}-01-12", "Altra Inventata", 700, "CHF")])
    c.execute("UPDATE movimento SET fisso=? WHERE descrizione='Bottega Inventata'", (n,))
    g.goto(f"/fissi/{n}")
    vai(g.get_by_role("link", name="Bottega Inventata"), "/movimento/")
    g.goto(f"/movimenti?anno={ANNO}")
    riga = g.locator(".lista-movimenti tr").filter(has=g.locator("td.n", has_text="95.00"))
    vai(riga.get_by_role("link", name="Apri il documento").locator("visible=true"), "/documento/DOC-000971")
    g.goto(f"/movimenti?anno={ANNO}")
    vai(riga.locator("td.n"), "/movimento/", force=True)  # tutta la riga è cliccabile
    g.goto(f"/movimenti?anno={ANNO}")
    vai(g.locator("#carica").get_by_role("link", name="Conto Due"), "conto=")
    assert g.locator(".lista-movimenti td.n").count() == 1

    g.goto(f"/costi?anno={ANNO}")
    g.premi(g.get_by_role("link", name="movimenti di carte e conti senza documento"))
    g.wait_for_timeout(200)
    assert g.locator("ul.elenco a", has_text="Bottega Inventata").is_visible()  # l'elenco chiuso si apre da solo
    assert g.evaluate("document.documentElement.scrollWidth") <= g.viewport_size["width"]

    persone.ricevi_animali(c, {"animali": [{"nome": "Fido", "specie": "cane", "sesso": "maschio", "riconosci": ["Fido"]}]})
    vet = {"area": "Animali", "categoria": "Veterinario", "tipo": "Fattura", "persone": [], "scadenza": None, "data": f"{ANNO}-01-05"}
    a.importa(scheda(981, testo="311", titolo="Visita di Fido", animali=["Fido"], importo=61, **vet), pdf("311"))
    a.importa(scheda(982, testo="312", titolo="Crocchette", importo=13, **vet), pdf("312"))
    for i, quanto, titolo in ((0, 6100, "Visita di Fido"), (1, 1300, "Crocchette")):
        g.goto(f"/animali?anno={ANNO}")
        vai(g.locator(".bestia").nth(i).locator("dd a").first, "spese=")
        assert [soldi(x) for x in g.locator("#documenti .quanto").all_inner_texts()] == [quanto]
        vai(g.locator("#documenti ul a", has_text=titolo), "/documento/")
    g.goto(f"/animali?anno={ANNO}")
    vai(g.locator("main p a", has_text="74.00"), "persona=animali")
    assert soldi(g.locator(".somma strong").first.inner_text()) == 7400

    imposte.ricevi_regole(c, {"anno": ANNO - 1, "versione": 1, "voci": [{"nome": "Spese di prova, altro", "atteso": True, "spiegazione": "Spiegazione inventata"}]})
    g.goto("/")
    vai(g.get_by_role("link", name="Spese di prova, altro"), "#voce-spese-di-prova-altro")
    assert g.get_by_text("Spiegazione inventata").locator("visible=true").count()


def test_ho_pagato_fa_scegliere_la_data(vista, app, pl):  # noqa: F811
    from datetime import timedelta
    g, c, oggi = vista, app.state.c, date.today()
    for i in (401, 402, 403):
        Archivio(c, pl).importa(scheda(i, testo=str(i), titolo=f"Bolletta {i}", tipo="Fattura", mittente=f"Bottega {i}", importo=i, data=oggi.isoformat(), scadenza=(oggi + timedelta(days=3)).isoformat(), pagato=None), pdf(str(i)))
    stato = lambda i: tuple(c.execute("SELECT pagato, pagato_si FROM documento WHERE id=?", (f"DOC-000{i}",)).fetchone())
    ieri = (oggi - timedelta(days=1)).isoformat()
    for i, atteso in ((401, (ieri, 1)), (402, (None, 1)), (403, (oggi.isoformat(), 1))):
        g.goto("/scadenze")
        g.premi(g.get_by_role("link", name=f"Ho pagato, scegli la data: Bolletta {i}"))
        g.wait_for_url(f"**/documento/DOC-000{i}?*#pagamento")
        assert stato(i) == (None, 0) and g.get_by_label("Data del pagamento").input_value() == ""
        assert g.evaluate("document.documentElement.scrollWidth") <= g.viewport_size["width"]
        if i == 401:
            g.get_by_label("Data del pagamento").fill(ieri)
        g.premi(g.get_by_role("button", name={401: "Salva", 402: "Non ricordo la data", 403: "Pagata oggi"}[i], exact=True).first if i != 401 else g.locator("#pagamento").get_by_role("button", name="Salva"))
        g.wait_for_url("**/scadenze*")
        assert stato(i) == atteso


def test_resoconto_si_corregge_si_filtra_e_si_ordina(vista, app):  # noqa: F811
    from fogli_finti import spese
    from portale import casa
    persone.imposta(app.state.c, [{"nome": "Mario Prova"}])
    casa.importa(app.state.c, spese(), "s.xlsx")
    g = vista
    g.goto("/casa/resoconto")
    viste = lambda k: g.evaluate("k => [...document.querySelectorAll('.foglio tr[data-chiave]')].filter(r => r.offsetParent).map(r => JSON.parse(r.dataset.numeri)[k])", k)
    saldo, tutte = g.locator(".cifra").inner_text(), viste("nome")
    if g.locator("[data-mostra-filtri]").is_visible():
        g.premi(g.locator("[data-mostra-filtri]"))
    colonna = lambda k: g.locator(f'th[data-colonna="{k}"]')
    g.premi(colonna("importo").locator("button"))
    assert viste("importo") == sorted(viste("importo"), reverse=True)
    colonna("nome").locator("input").fill("acqua")
    assert viste("nome") == ["Acqua potabile consumo"] and "1 riga su" in g.locator(".filtri-foglio").inner_text() and "210.00" in g.locator("#somma-visibile").inner_text()
    with g.expect_download() as d:
        g.premi(g.locator("[data-pdf]"))
    assert d.value.suggested_filename == "Spese della casa, righe scelte.pdf"
    g.premi(g.locator('[data-campo="pagata"]:visible'))
    g.locator(".scrive select").select_option("altro")
    g.locator(".scrive").wait_for(state="detached")
    assert g.locator(".cifra").inner_text() != saldo and viste("chi") == ["altro"]
    g.premi(g.locator('[data-campo="sua"]:visible'))
    g.locator(".scrive input").fill("troppo")
    g.keyboard.press("Enter")
    assert "40%" in g.locator(".perche").inner_text()
    g.keyboard.press("Escape")
    g.premi(g.locator('[data-azione="annulla"]'))
    g.locator(".mossa").wait_for(state="detached")
    g.premi(g.locator("[data-pulisci]"))
    assert g.locator(".cifra").inner_text() == saldo and viste("nome") == tutte
    g.premi(g.locator('tr:has(.testo:text-is("Acqua potabile consumo")) [data-campo="anno"]'))
    assert "La data resta" in g.locator(".avvisa").inner_text()
    g.locator(".scrive input").fill("2020")
    g.keyboard.press("Enter")
    g.locator('#anno-2020 [data-campo="anno"].mossa').wait_for()
    assert g.locator(".cifra").inner_text() == saldo


def test_i_fondi_del_terzo_pilastro_cambiano_la_stima(vista, app, pl):  # noqa: F811
    """Il collegamento di una riga deve coprire solo la sua riga, non il resto della pagina."""
    from test_pilastro import carte, voce
    from portale import pilastro
    g, c, a = vista, app.state.c, Archivio(app.state.c, pl)
    for n, k in enumerate(carte(), 903):
        a.importa(scheda(n, testo=str(n), **k), pdf(str(n)))
    fissi.dal_documento(c, a.prendi("DOC-000904"), [voce("333444", "2042-07-01", 200)])
    pilastro.salva(c, pilastro.polizze(c)[0]["id"], dict(inizio="2022-07-01", garantito="45000", tasso="0.6", parte="7000", parte_data="2025-12-31", nei_fondi="300"))
    g.goto("/pilastro")
    for r in (0, 4, 2):
        g.premi(g.get_by_role("link", name=f"Fondi al {r}%"))
        g.wait_for_url(re.compile(rf"/pilastro\?fondi={r}"))
        assert g.locator(".schede [aria-current]").inner_text() == f"Fondi al {r}%"
    g.wait_for_timeout(600)  # finito il passaggio animato da una pagina all'altra
    g.premi(g.locator(".storico tr").filter(has_text="Vale oggi").locator("td").first, force=True)
    g.wait_for_url(re.compile(r"/documento/DOC-000907"))


def test_piu_voci_scelte_una_risposta_sola(vista, app):  # noqa: F811
    from portale import db, impostazioni
    g, c = vista, app.state.c
    db.scrivi_impostazione(c, "movimenti_spese", impostazioni.SI)
    movimenti.importa(c, "Conto Finto", "", [("2025-03-10", f"{x} Finti rata", 700000 + n, "CHF") for n, x in enumerate(("Anna", "Carlo", "Dario", "Elena"))])
    g.goto("/movimenti?anno=2025&scegli=1")
    barra, voci = g.locator("[data-barra]"), g.locator("input[name=scelti]")
    assert barra.is_hidden() and voci.count() == 4
    voci.nth(0).click()
    voci.nth(2).click(modifiers=["Shift"])  # con Maiusc si prendono anche quelle in mezzo
    assert g.locator(".quante").inner_text() == "3 voci scelte" and barra.is_visible()
    assert g.get_by_role("button", name="Sono i documenti proposti").is_hidden()  # non vale per nessuna
    g.premi(g.get_by_role("button", name="Non contare"))
    g.get_by_text("Ultima risposta: 3 voci").wait_for()
    assert [r[0] for r in c.execute("SELECT count(*) FROM movimento WHERE scelta='no'")] == [3]
    assert g.evaluate("document.documentElement.scrollWidth") <= g.viewport_size["width"]
    g.wait_for_timeout(600)
    g.premi(g.get_by_role("button", name="Annulla"))
    g.get_by_text("Ultima risposta").wait_for(state="detached")
    assert not c.execute("SELECT 1 FROM movimento WHERE scelta IS NOT NULL").fetchone()
    g.goto("/documenti?scegli=1")
    g.get_by_label("Scegli tutti quelli in questa pagina").check()
    assert voci.evaluate_all("x => x.every(v => v.checked)")
    g.premi(g.get_by_role("button", name="Togli le spunte"))
    assert barra.is_hidden()
