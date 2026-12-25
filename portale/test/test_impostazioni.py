"""La pagina Impostazioni: ogni voce deve avere un effetto, e quello che riduce la protezione chiede conferma."""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import famiglia
from portale import chat, db, impostazioni, panoramica, permessi, persone
from portale.archivio import Archivio, Rifiutato
from conftest import pdf, scheda
from test_pc import sinc  # noqa: F401
from test_web import PC, app, dentro, fuori  # noqa: F401

VET = {"area": "Animali", "categoria": "Veterinario", "tipo": "Fattura", "persone": []}


@pytest.fixture
def c(app):  # noqa: F811
    c = app.state.c
    persone.imposta(c, [{"nome": "Mario Prova"}, {"nome": "Lina Bianchi Prova"}])
    persone.ricevi_animali(c, {"animali": [{"nome": "Fido", "specie": "cane"}]})
    return c


@pytest.fixture
def manda(c, dentro):  # noqa: F811
    k = re.search(r'name="csrf" value="([^"]+)', dentro.get("/impostazioni").text)[1]
    return lambda dove, **d: dentro.post("/impostazioni/" + dove, data={"csrf": k} | d)


def nota(c):
    return c.execute("SELECT chi, azione FROM registro ORDER BY id DESC").fetchone()


def test_ogni_voce_si_vede_e_si_salva(c, dentro, manda):  # noqa: F811
    t = dentro.get("/impostazioni").text
    for k, v in impostazioni.VOCI.items():
        assert f'id="{k}"' in t and (v.scelte is None or v.base in v.scelte and set(v.avvisi) <= set(v.scelte))
        for valore in v.scelte or (["37"] if v.percento else ["Archivio di prova"]):
            manda(k, valore=valore, conferma="true")
            assert impostazioni.scelto(c, k) == valore
    assert manda("tema", valore="viola").status_code == 303 and impostazioni.leggi(c, "tema") == "scuro"
    assert manda("inventata", valore="si").status_code == 303 and db.leggi_impostazione(c, "inventata") is None


def test_le_scelte_rischiose_chiedono_conferma_e_finiscono_nel_registro(c, dentro, manda):  # noqa: F811
    r = manda("copie_ore", valore="no")
    assert impostazioni.leggi(c, "copie_ore") == "1" and "conferma=copie_ore" in r.headers["location"]
    assert "Se il PC si rompe perdi il portale" in dentro.get(r.headers["location"]).text
    manda("copie_ore", valore="no", conferma="true")
    assert impostazioni.per_il_pc(c)["copie_ore"] is None and tuple(nota(c)) == ("Tu", "impostazione «Portare le copie di sicurezza su OneDrive»: da «Ogni ora» a «Mai»")
    manda("copie_ore", valore="6")  # più copie di prima: nessuna domanda
    assert impostazioni.per_il_pc(c)["copie_ore"] == 6
    db.scrivi_impostazione(c, "lettore", "claude")
    assert "ancora in misura" in dentro.get(manda("lettore", valore="qwen").headers["location"]).text and impostazioni.scelto(c, "lettore") == "claude"
    assert 'role="alert"' not in dentro.get("/impostazioni?conferma=copie_ore&valore=boh").text


def test_solo_chi_e_entrato(fuori):  # noqa: F811
    assert fuori.get("/impostazioni").headers["location"] == "/entra" and fuori.post("/impostazioni/tema", data={"valore": "scuro"}).headers["location"] == "/entra"
    assert fuori.post("/api/pc/impostazioni", json={}).status_code == 401


def test_nome_e_colori(c, dentro, manda):  # noqa: F811
    assert "<title>Impostazioni - Archivio personale</title>" in dentro.get("/impostazioni").text and "data-tema" not in dentro.get("/").text
    manda("tema", valore="scuro"), manda("nome_archivio", valore="  Archivio   <b> ")
    t = dentro.get("/").text
    assert 'data-tema="scuro"' in t and "Archivio &lt;b&gt;" in t and "<b>" not in t


def test_agenti_spenti_non_leggono(c, manda):
    chiave = permessi.crea_agente(c, "A")
    permessi.attiva(c, 1, ["Casa"], "8 ore", modifica=True)
    assert permessi.accesso(c, chiave).modifica
    manda("agenti_modifica", valore="no")
    assert not permessi.accesso(c, chiave).modifica
    manda("agenti", valore="no")
    assert permessi.accesso(c, chiave) is None
    with pytest.raises(Rifiutato):
        permessi.attiva(c, 1, ["Casa"], "1 ora")
    manda("agenti", valore="si")
    assert impostazioni.leggi(c, "agenti") == "no"  # senza conferma non si riaccende
    manda("agenti", valore="si", conferma="true")
    assert permessi.accesso(c, chiave) is None  # il permesso di prima non torna da solo
    manda("agenti_durata", valore="1 ora")
    with pytest.raises(Rifiutato):
        permessi.attiva(c, 1, ["Casa"], "8 ore")
    permessi.attiva(c, 1, ["Casa"], "1 ora")


def test_accesso_piu_corto_vale_subito(c, manda):
    c.execute("INSERT INTO sessione VALUES('x',?)", ("2099-01-01T00:00:00+00:00",))
    manda("ingresso_ore", valore="1")
    fine = c.execute("SELECT fine FROM sessione WHERE id='x'").fetchone()[0]
    assert fine < "2099"
    manda("ingresso_ore", valore="24")
    assert impostazioni.leggi(c, "ingresso_ore") == "1"
    manda("ingresso_ore", valore="24", conferma="true")
    assert c.execute("SELECT fine FROM sessione WHERE id='x'").fetchone()[0] == fine


def test_letture_notifiche_e_scadenze(c, dentro, manda, pl):  # noqa: F811
    from datetime import date, timedelta
    Archivio(c, pl).importa(scheda(1, testo="1", area="Salute", categoria="Esami di laboratorio", scadenza=(date.today() + timedelta(days=60)).isoformat(), tipo="Fattura", pagato=None), pdf("1"))
    api = lambda x: dentro.get("/api/pc/" + x, headers=PC).json()
    assert api("esami") == ["DOC-000001"] and "spente" not in api("avvisi") and len(panoramica.agenda(c)) == 1
    for k in ("leggi_esami", "leggi_fissi", "notifiche", "assistente"):
        manda(k, valore="no")
    manda("anticipo", valore="30")
    assert api("esami") == [] and api("fissi")["documenti"] == [] and api("avvisi")["spente"] and not panoramica.agenda(c)
    with pytest.raises(Rifiutato):
        chat.chiedi(c, "Ciao")
    assert "sono spente" in dentro.get("/chiedi").text


def test_persona_archiviata_non_perde_niente(c, dentro, manda, pl):  # noqa: F811
    metti = lambda n, **k: Archivio(c, pl).importa(scheda(n, testo=str(n), **k), pdf(str(n)))
    metti(1, titolo="Carta di Lina", persone=["Lina Bianchi Prova"])
    righe = lambda: [tuple(r) for r in c.execute("SELECT id, persone, area, stato FROM documento")]
    prima = righe()
    assert "1 documento" in dentro.get("/impostazioni").text
    manda("persone/archivia", nome="Lina Bianchi Prova")
    assert righe() == prima and [f["nome"] for f in persone.attivi(persone.famiglia(c))] == ["Mario Prova"]
    assert "Carta di Lina" in dentro.get("/documenti?persona=Lina").text and persone.nostro(c)(c.execute("SELECT * FROM documento").fetchone())
    manda("persone/elimina", nome="Lina Bianchi Prova"), manda("persone/archivia", nome="Mario Prova")
    assert len(persone.famiglia(c)) == 2 and len(persone.attivi(persone.famiglia(c))) == 1  # con documenti non si elimina, e uno resta
    manda("persone/ripristina", nome="Lina Bianchi Prova")
    manda("persone", prima="Lina Bianchi Prova", nome="Lina Verdi", breve="Lina")
    metti(2, titolo="Nuova", persone=["Lina Bianchi Prova"])  # le schede portano ancora il nome di prima
    assert [json.loads(r[0]) for r in c.execute("SELECT persone FROM documento")] == [["Lina Verdi"]] * 2
    manda("persone", nome="Ugo Prova"), manda("persone", nome="Ugo Prova")
    assert [f["nome"] for f in persone.famiglia(c)].count("Ugo Prova") == 1
    manda("persone/archivia", nome="Ugo Prova"), manda("persone/elimina", nome="Ugo Prova")
    assert "Ugo Prova" not in {f["nome"] for f in persone.famiglia(c)}


def test_animale_rinominato_archiviato_eliminato(c, dentro, manda, pl):  # noqa: F811
    a = Archivio(c, pl)
    a.importa(scheda(1, testo="1", titolo="Visita", animali=["Fido"], **VET), pdf("1"))
    manda("animali", prima="Fido", nome="Rex", specie="Cane", razza="beagle", sesso="maschio")
    a.importa(scheda(2, testo="2", titolo="Vaccino", animali=["Fido"], **VET), pdf("2"))
    assert [json.loads(r[0]) for r in c.execute("SELECT animali FROM documento")] == [["Rex"]] * 2
    persone.ricevi_animali(c, {"animali": [{"nome": "Fido", "specie": "cane"}]})  # il file ha ancora il nome vecchio
    assert [x["nome"] for x in persone.animali(c)] == ["Rex"] and persone.animali(c)[0]["specie"] == "cane"
    manda("animali/archivia", nome="Rex")
    assert "Visita" in dentro.get("/animali?animale=Rex").text and "Rex" in dentro.get("/animali").text
    manda("animali", nome="Birba", specie="gatto"), manda("animali/archivia", nome="Birba"), manda("animali/elimina", nome="Birba"), manda("animali/elimina", nome="Rex")
    persone.ricevi_animali(c, {"animali": [{"nome": "Birba", "specie": "gatto"}]})
    assert [x["nome"] for x in persone.animali(c)] == ["Rex"]
    manda("animali", nome="Fido", specie="cane")  # un altro cane con il nome che Rex aveva prima
    assert persone.nomi_animali(c, ["Fido"]) == ["Fido"]
    manda("animali", nome="Birba", specie="gatto")
    assert [x["nome"] for x in persone.animali(c)] == ["Rex", "Fido", "Birba"]


def test_file_degli_animali(tmp_path):
    f = tmp_path / "animali.json"
    fido = {"nome": "Fido", "specie": "cane", "razza": None, "sesso": "maschio", "riconosci": ["Fido", "756000"]}
    f.write_text(json.dumps({"nota": "resta", "animali": [fido, fido | {"nome": "Birba", "riconosci": ["Birba"]}]}), "utf-8")
    agg, leggi = lambda e: famiglia.aggiorna_animali(f, e, tmp_path / "prima.json"), lambda: json.loads(f.read_text("utf-8"))
    x, b = {"nome": "Fido", "specie": "cane", "razza": "", "sesso": "maschio"}, {"nome": "Birba", "specie": "cane", "razza": "", "sesso": "maschio"}
    assert not agg([x, b]) and not agg([])
    assert agg([x | {"nome": "Rex", "noti": ["Fido"]}, b | {"archiviato": True}])
    assert leggi() == {"nota": "resta", "animali": [fido | {"nome": "Rex", "riconosci": ["Fido", "756000", "Rex"]}], "archiviati": [fido | {"nome": "Birba", "riconosci": ["Birba"]}]}
    assert agg([x | {"nome": "Rex", "noti": ["Fido"]}, b]) and [a["nome"] for a in leggi()["animali"]] == ["Rex", "Birba"] and "archiviati" not in leggi()
    assert agg([x | {"nome": "Rex", "noti": ["Fido"]}, b | {"eliminato": True}, {"nome": "Micio", "specie": "gatto", "razza": "", "sesso": ""}])
    assert [(a["nome"], a["riconosci"]) for a in leggi()["animali"]] == [("Rex", ["Fido", "756000", "Rex"]), ("Micio", ["Micio"])]


def test_persona_archiviata_ritrova_il_suo_ruolo(tmp_path):
    f = tmp_path / "famiglia.json"
    m = lambda n: {"nome": n, "completo": f"{n} Prova", "ruolo": "ruolo di " + n, "riconosci": [n]}
    f.write_text(json.dumps({"membri": [m("Mario"), m("Lina")]}), "utf-8")
    fam = lambda si: [{"nome": "Mario Prova", "breve": "Mario", "figlio": False}, {"nome": "Lina Prova", "breve": "Lina", "figlio": False, "archiviato": si}]
    prima = json.loads(f.read_text("utf-8"))
    assert famiglia.aggiorna(f, fam(True), tmp_path / "p.json") and [x["nome"] for x in json.loads(f.read_text("utf-8"))["membri"]] == ["Mario"]
    assert famiglia.aggiorna(f, fam(False), tmp_path / "p.json") and json.loads(f.read_text("utf-8")) == prima


def test_il_cambio_di_lettore_aspetta_la_lettura_in_corso(sinc, app, dentro):  # noqa: F811
    c, l = app.state.c, sinc.lavoro
    (l / "ingresso").mkdir(parents=True), (l / "da_leggere" / "lotto").mkdir(parents=True)
    (l / "lettore.txt").write_text("claude"), (l / "ingresso" / "a.pdf").write_bytes(b"x")
    sinc.giro()
    impostazioni.cambia(c, "lettore", "qwen")
    sinc.giro()
    assert (l / "lettore.txt").read_text() == "claude" and "In attesa." in dentro.get("/impostazioni").text
    (l / "ingresso" / "a.pdf").unlink()
    sinc.giro()
    assert (l / "lettore.txt").read_text() == "claude"  # un lotto aspetta ancora Claude
    (l / "da_leggere" / "lotto").rmdir()
    sinc.giro()
    assert (l / "lettore.txt").read_text() == "qwen\n" and impostazioni.leggi(c, "lettore") == "qwen" and "In attesa." not in dentro.get("/impostazioni").text
    (l / "lettore.txt").write_text("claude")  # cambiato a mano sul PC: vale quello
    sinc.giro()
    assert (l / "lettore.txt").read_text() == "claude" and impostazioni.scelto(c, "lettore") == "claude"
