"""Aggiunge a un archivio inventato polizze, contratti e un estratto conto.  python fissi_finti.py <cartella>   Scrive anche <cartella>/../carta.csv"""
import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pymupdf

A = Path(sys.argv[1])
CASA = "Mario Prova, Via Esempio 2, 6500 Bellinzona"
DOC = [
    ("05 Assicurazioni", "Veicoli", "Polizza", "Prova Assicurazioni SA", "Polizza auto", "2026-01-05", ["Mario Prova"], f"""{CASA}
Assicurazione veicoli a motore, polizza n. 12.345.678
Veicolo: Skoda Octavia, targa TI 123456. Conducente principale: Mario Prova
Responsabilità civile CHF 100'000'000, casco totale, parcheggio
Franchigia casco collisione CHF 1'000
Premio annuo lordo CHF 1'184.60, pagamento annuale
Inizio 01.01.2026, scadenza contratto 31.12.2028. Disdetta: 3 mesi prima della scadenza."""),
    ("05 Assicurazioni", "Veicoli", "Polizza", "Prova Assicurazioni SA", "Polizza moto", "2026-03-02", ["Anna Prova"], """Anna Prova, Via Esempio 2, 6500 Bellinzona
Assicurazione motoveicoli, polizza n. 12.999.111
Veicolo: Yamaha MT-07, targa TI 9988. Conducente: Anna Prova
Responsabilità civile e casco parziale. Franchigia casco parziale CHF 200
Premio annuo CHF 412.30. Contratto fino al 28.02.2027, preavviso di disdetta 3 mesi."""),
    ("05 Assicurazioni", "Casa e responsabilità civile", "Polizza", "La Finta Mobiliare", "Polizza economia domestica", "2025-06-10", ["Mario Prova"], f"""{CASA}
Assicurazione economia domestica, polizza G-2233-4455
Mobilia domestica: incendio, furto, acqua. Somma assicurata CHF 120'000, franchigia CHF 200. Premio annuo CHF 286.40
Responsabilità civile privata famiglia: somma CHF 5'000'000, franchigia CHF 100. Premio annuo CHF 138.10
Totale annuo CHF 424.50
Durata fino al 30.06.2027, rinnovo tacito di anno in anno, disdetta 3 mesi prima."""),
    ("05 Assicurazioni", "Cassa malati", "Polizza", "Muster Krankenversicherung", "Policen 2027", "2026-10-15", ["Mario Prova", "Anna Prova"], """Familie Prova, Via Esempio 2, 6500 Bellinzona
Versicherungspolice gültig ab 01.01.2027
Mario Prova, geb. 01.01.1980, Obligatorische Krankenpflegeversicherung KVG, Franchise CHF 2'500, Monatsprämie CHF 318.45
Anna Prova, geb. 02.02.1982, Obligatorische Krankenpflegeversicherung KVG, Franchise CHF 300, Monatsprämie CHF 441.90
Anna Prova, Zusatzversicherung Spital halbprivat VVG, Monatsprämie CHF 62.00
Kündigung der Grundversicherung bis 30.11.2027 auf Jahresende."""),
    ("05 Assicurazioni", "Altre", "Fattura", "Giuridica Inventata SA", "Premio protezione giuridica", "2026-09-01", ["Mario Prova"], f"""{CASA}
Fattura premio protezione giuridica privata e circolazione, polizza 778899
Periodo 01.10.2026 - 30.09.2027. Premio annuo CHF 249.00, da pagare entro 30.09.2026"""),
    ("10 Acquisti e garanzie", "Telefonia e abbonamenti", "Fattura", "Telefonia Finta", "Fattura mobile", "2026-11-03", ["Anna Prova"], """Anna Prova, Via Esempio 2, 6500 Bellinzona
Fattura novembre 2026, abbonamento mobile Swiss L, periodo 01.11.2026 - 30.11.2026
Totale CHF 49.90, da pagare entro 03.12.2026"""),
    ("03 Finanze", "Fatture varie", "Fattura", "Falegnameria Esempio", "Armadio su misura", "2026-05-11", ["Mario Prova"], f"""{CASA}
Fattura per armadio su misura, consegna e montaggio. Totale CHF 3'480.00, pagamento a 30 giorni"""),
    ("03 Finanze", "Conti e carte", "Estratto conto", "Banca Inventata", "Estratto conto privato", "2026-12-01", ["Mario Prova"], f"""{CASA}
Estratto conto privato, periodo 01.09.2026 - 30.11.2026, valuta CHF
Data        Testo                                   Addebito    Accredito    Saldo
01.09.2026  Saldo riportato                                                  8'200.00
25.09.2026  Stipendio Ditta Esempio                             6'100.00    14'300.00
28.09.2026  Ordine permanente Amministrazione PPP    420.00                 13'880.00
30.09.2026  Ipoteca interessi Banca Inventata      1'050.00                 12'830.00
28.10.2026  Ordine permanente Amministrazione PPP    420.00                 12'410.00
09.11.2026  Prelievo bancomat Bellinzona             200.00                 12'210.00
28.11.2026  Ordine permanente Amministrazione PPP    420.00                 11'790.00
Saldo finale 11'790.00"""),
]
for n, (cartella, cat, tipo, mitt, titolo, g, persone, testo) in enumerate(DOC, 700):
    id_ = f"DOC-{n:06d}"
    d = pymupdf.open()
    d.new_page().insert_textbox(pymupdf.Rect(40, 60, 570, 780), f"{mitt}\n{date.fromisoformat(g):%d.%m.%Y}\n{titolo}\n\n{testo}", fontsize=9, fontname="cour")
    d.set_metadata({"title": titolo, "author": mitt, "keywords": id_})
    rel = f"{cartella}/{cat}/{g[:4]}/{g}_{mitt.replace(' ', '-')}_{tipo.replace(' ', '-')}_{id_}.pdf"
    p = A / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    d.save(p, deflate=True)
    m = {"schema": 1, "id": id_, "percorso": rel, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "titolo": titolo, "riassunto": f"{titolo}, documento inventato.",
         "data": g, "anno_riferimento": None, "scadenza": None, "mittente": mitt, "persone": persone, "tipo": tipo, "area": cartella[3:], "categoria": cat, "lingua": "it",
         "importo": None, "valuta": None, "iban": None, "riferimento": None, "parole_chiave": [], "sensibile": False, "pagine": 1, "da_verificare": False, "motivi_verifica": [],
         "origine": {"file": f"f{n}.pdf", "sha256": hashlib.sha256(id_.encode()).hexdigest(), "pagine": [1], "separazione": "fogli"},
         "archiviato_il": "2026-12-22T01:00:00+01:00", "modello": "finto"}
    (A / "_metadati" / f"{id_}.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), "utf-8")
righe = []
for mese in range(1, 13):
    righe += [(date(2026, mese, 4), "NETFLIX.COM 866-579-7172", 18.90), (date(2026, mese, 12), "PAYPAL *SPOTIFY 35314369001", 23.95 if mese > 6 else 20.95),
              (date(2026, mese, 6), "TELEFONIA FINTA AG ZUERICH", 49.90), (date(2026, mese, 9) + timedelta(days=mese % 4), "COOP-1234 BELLINZONA", 40 + mese * 7.35),
              (date(2026, mese, 20) - timedelta(days=mese % 5), "COOP-1234 BELLINZONA", 95 - mese * 3.1)]
righe += [(date(2025, 12, 15), "TCS SEZIONE TICINO", 99.0), (date(2026, 12, 14), "TCS SEZIONE TICINO", 104.0), (date(2026, 3, 3), "PALESTRA VECCHIA LUGANO", 59.0),
          (date(2026, 1, 3), "PALESTRA VECCHIA LUGANO", 59.0), (date(2026, 2, 3), "PALESTRA VECCHIA LUGANO", 59.0), (date(2026, 7, 8), "ZALANDO RESO", -79.9)]
(A.parent / "carta.csv").write_text("Conto carta;5555 44XX XXXX 1234\n\nData transazione;Descrizione;Importo;Valuta\n" + "\n".join(
    f"{g:%d.%m.%Y};{t};{i:.2f};CHF" for g, t, i in sorted(righe)), "cp1252")
