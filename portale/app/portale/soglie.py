"""Soglie indicative per gli esami che nel documento non hanno l'intervallo del laboratorio.

Sono intervalli generali per adulti, presi com'erano pubblicati il 24.12.2026 da due laboratori di ospedali pubblici inglesi e, per le percentuali dei globuli bianchi, dalla biblioteca medica degli Stati Uniti. Ogni laboratorio
ha i suoi: valgono solo come indicazione, solo se l'unità è scritta, e se dipendono dal sesso solo quando è noto.
Mancano apposta: colesterolo e HbA1c (sono obiettivi, non intervalli), glicemia (dipende dal digiuno), PSA, vitamine e anticorpi (la fonte non dà un intervallo in questa unità)."""
import re

GLOS = ("Gloucestershire Hospitals NHS, ematologia", "https://www.gloshospitals.nhs.uk/our-services/services-we-offer/pathology/haematology/haematology-reference-ranges/")
_CUH = "https://www.cuh.nhs.uk/our-services/pathology/pathology-tests/pathology-tests-a-to-z/biochemistry-tests/"
CUH = lambda pagina: ("Cambridge University Hospitals NHS, biochimica", _CUH + pagina + "/")
AC, DK, LQ, RZ = CUH("biochemistry-tests-a-c"), CUH("blood-test-d-k"), CUH("blood-tests-l-q"), CUH("blood-test-r-z")

NIH = ("MedlinePlus, National Library of Medicine", "https://medlineplus.gov/ency/article/003657.htm")

# nomi, unità, (minimo, massimo) oppure {sesso: (minimo, massimo)}, fonte
TABELLA = [
    ("emoglobina", "g/l", {"m": (130, 180), "f": (115, 165)}, GLOS),
    ("ematocrito", "l/l", {"m": (0.40, 0.54), "f": (0.37, 0.47)}, GLOS),
    ("eritrociti", "10^12/l", {"m": (4.5, 6.5), "f": (3.8, 5.8)}, GLOS),
    ("leucociti", "10^9/l", (3.6, 11), GLOS),
    ("neutrofili", "10^9/l", (1.8, 7.5), GLOS),
    ("linfociti", "10^9/l", (1, 4), GLOS),
    ("monociti", "10^9/l", (0.2, 0.8), GLOS),
    ("neutrofili percentuale", "%", (40, 60), NIH),
    ("linfociti percentuale", "%", (20, 40), NIH),
    ("monociti percentuale", "%", (2, 8), NIH),
    ("trombociti|piastrine", "10^9/l", (140, 400), GLOS),
    ("mcv", "fl", (80, 100), GLOS),
    ("mch", "pg", (27, 32), GLOS),
    ("ferritina", "µg/l", {"m": (24, 340), "f": (11, 310)}, GLOS),
    ("crp|proteina c reattiva", "mg/l", (0, 6), AC),
    ("sgpt|alt|alat", "u/l", (7, 40), AC),
    ("sgot|ast|asat", "u/l", (13, 40), AC),
    ("fosfatasi alcalina", "u/l", (30, 130), AC),
    ("creatinina", "µmol/l", {"m": (62, 115), "f": (44, 97)}, AC),
    ("gamma gt|ggt", "u/l", {"m": (0, 72), "f": (0, 37)}, DK),
    ("potassio", "mmol/l", (3.5, 5.3), LQ),
    ("sodio", "mmol/l", (133, 146), RZ),
    ("urea", "mmol/l", (2.5, 7.8), RZ),
    ("acido urico", "µmol/l", {"m": (200, 430), "f": (140, 360)}, RZ),
    ("trigliceridi", "mmol/l", (0.3, 1.8), RZ),
    ("tsh", "mu/l", (0.35, 5.5), RZ),
]


def _unita(u):
    """Lo stesso modo di scrivere per la stessa unità. Non converte niente."""
    u = re.sub(r"\s+", "", (u or "").casefold()).replace("\u03bc", "µ").replace("ug/", "µg/").replace("umol/", "µmol/")
    u = re.sub(r"^[x×*·]", "", u).replace("³", "^3")
    return {"g/l*": "g/l", "miu/l": "mu/l", "iu/l": "u/l", "ui/l": "u/l", "g/lt": "g/l", "10e9/l": "10^9/l", "10e12/l": "10^12/l", "10⁹/l": "10^9/l", "10¹²/l": "10^12/l"}.get(u, u)


def trova(nome, unita, sesso=None, eta=None):
    """La soglia indicativa di un esame, oppure None. Un'età sotto i 18 anni non ne ha."""
    if not unita or (eta is not None and eta < 18):
        return None
    nome = " ".join(re.findall(r"\w+", (nome or "").casefold()))
    # Il gigalitro è il modo svizzero di scrivere 10^9/L: va letto prima di togliere le maiuscole.
    u = {"G/l": "10^9/l", "G/L": "10^9/l", "T/l": "10^12/l", "T/L": "10^12/l"}.get(unita.strip()) or _unita(unita)
    for nomi, misura, limiti, (fonte, indirizzo) in TABELLA:
        if nome in nomi.split("|") and u == misura:
            limiti = limiti.get(sesso) if isinstance(limiti, dict) else limiti
            return limiti and {"minimo": limiti[0], "massimo": limiti[1], "fonte": fonte, "indirizzo": indirizzo}
    return None
