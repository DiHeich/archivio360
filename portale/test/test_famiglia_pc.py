import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "pc"))
import famiglia
from portale import persone
from test_pc import sinc  # noqa: F401
from test_web import app, dentro, fuori  # noqa: F401

MARIO = {"nome": "Mario", "completo": "Mario Prova", "ruolo": "padre e marito", "riconosci": ["Mario"]}
LINA = {"nome": "Lina", "completo": "Lina Bianchi Prova", "ruolo": "madre e moglie", "riconosci": ["Bianchi", "Lina Prova", "Prova Lina"]}


def f(nome, breve=None, figlio=False):
    return {"nome": nome, "breve": breve or nome.split()[0], "figlio": figlio}


@pytest.fixture
def file(tmp_path):
    p = tmp_path / "famiglia.json"
    p.write_text(json.dumps({"nota": "resta", "membri": [MARIO, LINA]}), "utf-8")
    return p


def agg(file, fam):
    return famiglia.aggiorna(file, fam, file.with_name("prima.json"))


def test_uguale_non_riscrive(file):
    prima = file.stat().st_mtime_ns
    assert not agg(file, [f("Mario Prova"), f("Lina Bianchi Prova")]) and not agg(file, []) and file.stat().st_mtime_ns == prima


def test_nuovo_rinominato_e_tolto(file):
    vecchio = file.read_bytes()
    assert agg(file, [f("Lina Bianchi"), f("Rosa Maria Prova", figlio=True)])
    d = json.loads(file.read_text("utf-8"))
    assert d["nota"] == "resta" and d["membri"][0] == LINA | {"completo": "Lina Bianchi"}
    assert d["membri"][1] == {"nome": "Rosa", "completo": "Rosa Maria Prova", "ruolo": "figlio o figlia", "riconosci": ["Rosa Maria Prova", "Maria Prova Rosa", "Prova Rosa Maria"]}
    assert file.with_name("prima.json").read_bytes() == vecchio and not list(file.parent.glob("*.nuovo"))
    assert not agg(file, [f("Lina Bianchi"), f("Rosa Maria Prova", figlio=True)])


def test_cognome_cambiato_tiene_il_ruolo_e_aggiunge_il_nome(file):
    agg(file, [f("Mario Prova"), f("Lina Verdi", "Lina")])
    m = json.loads(file.read_text("utf-8"))["membri"][1]
    assert m["ruolo"] == LINA["ruolo"] and m["riconosci"] == [*LINA["riconosci"], "Lina Verdi", "Verdi Lina"]


def test_nomi_riservati_o_uguali_usano_nome_e_cognome():
    m = famiglia.unisci([MARIO], [f("Mario Prova"), f("Mario Neri", "mario"), f("Ugo Neri", "Famiglia")])
    assert [x["nome"] for x in m] == ["Mario", "Mario Neri", "Ugo Neri"] and m[0] == MARIO


@pytest.mark.parametrize("rotto", ["{", "{}", '{"membri": []}', '{"membri": [{"nome": "X"}]}'])
def test_file_rotto_resta_com_e(file, rotto):
    file.write_text(rotto)
    with pytest.raises((ValueError, KeyError)):
        agg(file, [f("Mario Prova")])
    assert file.read_text() == rotto


def test_se_la_sostituzione_fallisce_resta_il_vecchio(file, monkeypatch):
    prima = file.read_bytes()
    monkeypatch.setattr(Path, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("in uso")))
    with pytest.raises(PermissionError):
        agg(file, [f("Mario Prova")])
    assert file.read_bytes() == prima and not list(file.parent.glob("*.nuovo"))


def test_dal_portale_al_file(sinc, app):  # noqa: F811
    sinc.lavoro.mkdir(exist_ok=True)
    file = sinc.lavoro / "famiglia.json"
    sinc.metti(1)
    assert sinc.giro()["nuovi"] == 1 and not file.exists()  # senza file: avvisa e continua
    file.write_text(json.dumps({"membri": [MARIO]}), "utf-8")
    sinc.giro()
    assert json.loads(file.read_text("utf-8"))["membri"] == [MARIO]  # il portale non ha ancora una famiglia
    persone.imposta(app.state.c, [{"nome": "Mario Prova"}, {"nome": "Ivo Prova", "figlio": "si"}])
    sinc.giro()
    assert [m["completo"] for m in json.loads(file.read_text("utf-8"))["membri"]] == ["Mario Prova", "Ivo Prova"]
