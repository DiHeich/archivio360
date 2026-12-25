from datetime import timedelta

import pytest

from portale import db, permessi
from portale.archivio import Rifiutato


@pytest.fixture
def agente(c):
    return permessi.crea_agente(c, "Claude")


def test_chiave_senza_permesso_non_apre(c, agente):
    assert permessi.accesso(c, agente) is None
    assert permessi.accesso(c, "") is None and permessi.accesso(c, None) is None


def test_scaduto_spento_revocato(c, agente):
    permessi.attiva(c, 1, ["Casa"], "1 ora")
    assert permessi.accesso(c, agente).aree == {"Casa"}
    assert permessi.accesso(c, agente, db.adesso() + timedelta(minutes=61)) is None
    permessi.spegni(c, 1)
    assert permessi.accesso(c, agente) is None
    permessi.attiva(c, 1, ["Casa"], "1 ora")
    permessi.revoca_agente(c, 1)
    assert permessi.accesso(c, agente) is None
    with pytest.raises(Rifiutato):
        permessi.attiva(c, 1, ["Casa"], "1 ora")


def test_medici_al_massimo_8_ore(c, agente):
    with pytest.raises(Rifiutato):
        permessi.attiva(c, 1, ["Casa"], "30 giorni", medici=True)
    permessi.attiva(c, 1, [], "8 ore", medici=True)


def test_il_nuovo_permesso_sostituisce_il_vecchio(c, agente):
    permessi.attiva(c, 1, ["Casa", "Finanze"], "30 giorni", modifica=True)
    permessi.attiva(c, 1, ["Casa"], "1 ora")
    p = permessi.accesso(c, agente)
    assert p.aree == {"Casa"} and not p.modifica
    assert c.execute("SELECT count(*) FROM permesso WHERE spento IS NULL").fetchone()[0] == 1


def test_salute_tra_le_aree_non_basta(c, agente, metti):
    d = metti(area="Salute", categoria="Radiologia", sensibile=True)
    permessi.attiva(c, 1, ["Casa", "Salute"], "30 giorni")
    assert not permessi.puo_vedere(permessi.accesso(c, agente), d)


def test_cosa_vede(c, agente, metti):
    casa, finanze = metti(1), metti(2, area="Finanze", categoria="Prestiti")
    dubbio, cassa = metti(3, da_verificare=True), metti(4, tipo="Conteggio prestazioni", area="Assicurazioni", categoria="Cassa malati")
    permessi.attiva(c, 1, ["Casa", "Assicurazioni"], "1 ora")
    p = permessi.accesso(c, agente)
    assert [permessi.puo_vedere(p, d) for d in (casa, finanze, dubbio, cassa, None)] == [True, False, False, False, False]
    permessi.attiva(c, 1, [], "1 ora", medici=True)
    p = permessi.accesso(c, agente)
    assert [permessi.puo_vedere(p, d) for d in (casa, cassa)] == [False, True]


def test_la_chiave_non_e_salvata(c, agente):
    assert agente not in "".join(str(tuple(r)) for r in c.execute("SELECT * FROM agente"))
