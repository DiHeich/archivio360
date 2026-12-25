"""Fogli Excel inventati con la forma di quelli veri: Mario abita sopra con un'altra persona, Carla sotto da sola."""
import io
import re
import zipfile
from datetime import datetime

from openpyxl import Workbook

MQ, PERSONE = (100, 80), (2, 1)


def salva(w, formule=None):
    b = io.BytesIO()
    w.save(b)
    if not formule:
        return b.getvalue()
    # openpyxl non calcola le formule: si aggiungono accanto al valore, come fa Excel.
    fuori = io.BytesIO()
    with zipfile.ZipFile(b) as z, zipfile.ZipFile(fuori, "w") as y:
        for n in z.namelist():
            t = z.read(n)
            if n == "xl/worksheets/sheet1.xml":
                for cella, f in formule.items():
                    t = re.sub(rf'(<c r="{cella}"[^>]*>)(<v)'.encode(), rf"\1<f>{f}</f>\2".encode(), t)
            y.writestr(n, t)
    return fuori.getvalue()


def spartisci(mio, altro, pompa, costo):
    a = mio + pompa / 3 * 2 / 3 + pompa * 2 / 3 * MQ[0] / sum(MQ)
    b = altro + pompa / 3 / 3 + pompa * 2 / 3 * MQ[1] / sum(MQ)
    return costo * a / (a + b), costo * b / (a + b)


def consumi(anno=2024, mano=False, tardi=False, costo=1800):
    """Ogni mese 200 kWh sopra, 100 sotto, 300 di termopompa. Con mano: gennaio in kWh accanto ai Wh. Con tardi: una lettura dell'anno dopo."""
    w = Workbook()
    t = w.active
    t.title = "Totale SES"
    auto = 120 + (50 if tardi else 0)
    mio, altro, pompa = 2400 + auto, (1100 + 100 / 1000 if mano else 1200), 3600
    a, b = spartisci(mio, altro, pompa, costo)
    for cella, v in {"A1": "Totale SES", "C1": 6000, "A2": "Costo totale", "C2": costo, "A4": "Parte consumo Mario (senza termopompa)", "E4": mio, "A5": "Parte consumo Carla (senza termopompa)", "E5": altro,
                     "A6": "Parte consumo Termopompa", "E6": pompa, "A7": "Metri quadri appartamento Carla", "E7": MQ[1], "A8": "Metri quadri appartamento Mario", "E8": MQ[0],
                     "A9": "Persone appartamento pian terreno", "E9": 1, "A10": "Persone appartamento secondo piano", "E10": 2, "D12": "Mario", "E12": a, "D13": "Carla", "E13": b}.items():
        t[cella] = v
    for nome, wh in (("Termopompa", 300_000), ("Contatore Sopra", 200_000), ("Contatore Sotto", 100_000)):
        f = w.create_sheet(nome)
        f.append([" Ore", " Wh ", "Colonna1"] if mano and nome.endswith("Sotto") else [" Ore", " Wh "])
        for m in range(1, 13):
            f.append([datetime(anno, m, 1), wh] + ([100] if mano and nome.endswith("Sotto") and m == 1 else []))
    f = w.create_sheet("Contatore Auto Sopra")
    f.append(["entity_id", "state", "last_changed"])
    for m in range(1, 13):
        f.append(["sensor.finto", 1000 + 10 * (m - 1), datetime(anno, m, 1)])
    f.append(["sensor.finto", 1120, datetime(anno, 12, 31)])
    if tardi:
        f.append(["sensor.finto", 1170, datetime(anno + 1, 4, 2)])
    return salva(w, {"E4": "SUM('Contatore Sopra'!B2:B13)", "E5": "SUM('Contatore Sotto'!B2:B13)"})


def spese(quota_acqua=(140, 70), nota="Suddiviso per persone 1/3"):
    w = Workbook()
    f = w.active
    f.append(["Fattura n.", "Data", "Scadenza pagamento", "Nome Cliente", "Importo", "Maggiorazione", "Totale pagato Carla", "Totale Pagato Mario", "Quota parte Carla Rossi", "Quota parte Mario Prova", "Data di pagamento", "In arretrato", None, "Carla", "Mario"])
    r = lambda rif, a, nome, imp, pc, pm, qc, qm, n="": f.append([rif, datetime(a, 5, 1), None, nome, imp, 0, pc, pm, qc, qm, None, 0, None, n, None])
    r("A1", 2023, "Fattura energia elettrica 2022", 900, 0, 900, 500, 400)
    f.append(["SPESE 2024"])
    r("B1", 2024, "Acqua potabile consumo", 210, 0, 210, quota_acqua[1], quota_acqua[0], nota)
    r("B2", 2024, "Assicurazione stabili premio 2025 polizza n. 12.345.678", 1000, 1000, 0, 600, 400)
    r("B3", 2024, "Sussidio fotovoltaico", 300, 150, 0, 0, 0)
    f.append(["TOTALE", None, None, None, 2410, 0, 1150, 1110, 1100 + quota_acqua[1], 800 + quota_acqua[0]])
    return salva(w)
