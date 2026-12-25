"""Soglie indicative: solo con l'unità giusta, e mai per i minori."""
from portale import soglie


def test_serve_l_unita_giusta():
    assert soglie.trova("Leucociti", "10^9/L")["massimo"] == 11 and soglie.trova("leucociti", "G/l")["minimo"] == 3.6
    assert soglie.trova("Leucociti", "") is None and soglie.trova("Leucociti", "%") is None and soglie.trova("urina, leucociti", "10^9/L") is None
    assert soglie.trova("TSH", "mU/l")["massimo"] == 5.5 and soglie.trova("Inventato", "mg/L") is None
    assert soglie.trova("emoglobina", "g/L", "m") and soglie.trova("emoglobina", "G/L", "m") is None  # grammi e giga non sono la stessa cosa


def test_sesso_ed_eta():
    assert soglie.trova("Emoglobina", "g/L") is None and soglie.trova("Emoglobina", "g/L", "f")["minimo"] == 115 and soglie.trova("Emoglobina", "g/L", "m")["minimo"] == 130
    assert soglie.trova("CRP", "mg/L", eta=12) is None and soglie.trova("CRP", "mg/L", eta=40)["fonte"]


def test_ogni_soglia_dice_da_dove_viene():
    for nomi, unita, limiti, (fonte, indirizzo) in soglie.TABELLA:
        assert fonte and indirizzo.startswith("https://") and all(a < b for a, b in (limiti.values() if isinstance(limiti, dict) else [limiti])), nomi
