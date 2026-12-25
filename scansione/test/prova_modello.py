"""Prova il riconoscimento con il modello vero su testi finti: collocazione attesa e divisione delle pagine."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); sys.stdout.reconfigure(encoding="utf-8")
import archivia as a
from crea_scansione import DOC
a.FAMIGLIA[:] = [{"nome": "Mario", "completo": "Mario Prova", "ruolo": "padre", "riconosci": ["Mario"]}]
ALTRI = {
 "Imposte / Certificati fiscali": "Certificato di salario - Lohnausweis\nAnno 2023\nDatore di lavoro: Ditta Finta SA, Lugano\nMario Prova\n1. Salario 78'000.-\n11. Salario netto 66'420.-\nLugano, 25.01.2024",
 "Imposte / Tassazioni e conguagli": "Repubblica e Cantone Ticino\nDivisione delle contribuzioni\nBellinzona, 12.09.2023\nDecisione di tassazione 2022\nMario Prova\nReddito imponibile 61'200\nImposta cantonale dovuta CHF 3'812.40",
 "Salute / Esami di laboratorio": "Laboratorio Analisi Finto\nReferto del 04.05.2024\nPaziente Mario Prova\nEmoglobina 146 g/L (135-175)\nGlucosio 5.4 mmol/L (3.9-5.6)\nColesterolo totale 5.1 mmol/L",
 "Salute / Fatture mediche": "Studio dentistico Finto\nBellinzona, 02.03.2024\nFattura no. 551\nMario Prova\nIgiene dentale 145.00\nControllo 60.00\nTotale CHF 205.00\nPagabile entro 30 giorni",
 "Assicurazioni / Veicoli": "Assicurazione Finta SA\nPolizza veicoli a motore\nTarga TI 000000\nResponsabilità civile e casco parziale\nPremio annuo CHF 742.10\nLugano, 01.12.2023",
 "Veicoli e mobilità / Veicoli": "Sezione della circolazione\nCamorino, 05.01.2024\nImposta di circolazione 2024\nTarga TI 000000\nImporto CHF 512.00",
 "Casa / Tasse e contributi": "Comune di Prova\nTassa rifiuti e canalizzazione 2023\n10.11.2023\nMario Prova\nTassa base rifiuti 95.00\nTassa uso canalizzazione 180.00\nTotale CHF 275.00",
 "Previdenza / Cassa pensione": "Pensionskasse Muster\nVorsorgeausweis per 01.01.2024\nMario Prova\nAltersguthaben CHF 84'210.55\nVersicherter Lohn CHF 52'000.00",
 "Acquisti e garanzie / Telefonia e abbonamenti": "Telecom Finta AG\nFacture du 03.02.2024\nAbonnement mobile et internet\nMario Prova\nTotal CHF 89.90",
}
CASI = {"Casa / Energia e acqua": DOC["energia"][0], "Salute / Referti e visite": "\n".join(DOC["referto"]),
        "Assicurazioni / Cassa malati": DOC["cassa"][0], "Acquisti e garanzie / Scontrini e garanzie": DOC["scontrino"][0], **ALTRI}
t0 = time.time(); ok = 0
for attesa, testo in CASI.items():
    m = a.scheda(testo, [], None); c = f"{m['area']} / {m['categoria']}"; ok += c == attesa
    print("OK " if c == attesa else "NO ", attesa, "->", c, "|", m["tipo"], m["mittente"], m["data"], m["anno_riferimento"], m["importo"], m["valuta"], m["motivi_verifica"])
pagine = [DOC["scontrino"][0], *DOC["referto"], ALTRI["Salute / Fatture mediche"], ALTRI["Casa / Tasse e contributi"]]
print(f"{ok}/{len(CASI)}  inizi {a.trova_inizi(pagine)[0]} attesi [1, 3, 4]  {time.time() - t0:.0f} s")
