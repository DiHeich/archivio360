"""Prova con il modello vero: temi nuovi creano una cartella sensata e riusata, temi già coperti no."""
import os, sys, tempfile
from pathlib import Path
os.environ["ARCHIVIO_CARTELLA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).parents[1])); sys.stdout.reconfigure(encoding="utf-8")
import archivia as a
a.aggiorna_cartelle()
a.FAMIGLIA[:] = [{"nome": "Mario", "completo": "Mario Prova", "ruolo": "padre", "riconosci": ["Mario"]}]
NUOVI = [
 "Società di tiro Finta\nProva, 03.04.2024\nQuota sociale 2024\nMario Prova\nCHF 80.00",
 "Polizia cantonale, Servizio armi\nCamorino, 12.02.2024\nPermesso di acquisto di armi\nTitolare Mario Prova\nPistola calibro 9 mm",
 "Scuola di musica Finta\nLocarno, 01.09.2024\nLezioni di pianoforte, semestre autunnale\nAllievo: Mario Prova, corso per adulti\nCHF 620.00",
 "Scuola di musica Finta\nLocarno, 01.02.2025\nLezioni di pianoforte, semestre primaverile\nAllievo: Mario Prova, corso per adulti\nCHF 620.00"]
COPERTI = {
 "Casa / Energia e acqua": "Azienda Acqua Potabile Prova\n12.03.2024\nConsumo acqua 2023: 94 m3\nTotale CHF 188.00\nMario Prova",
 "Salute / Ricette e terapie": "Farmacia Finta\n04.02.2024\nRicetta medica\nMario Prova\nCetirizina 10 mg, 1 compressa la sera",
 "Veicoli e mobilità / Trasporti pubblici": "Ferrovie Finte\nAbbonamento metà prezzo\nMario Prova\nValido dal 01.05.2024 al 30.04.2025\nCHF 190.00",
 "Previdenza / AVS AI": "Cassa di compensazione Prova\nEstratto del conto individuale AVS\n15.03.2024\nMario Prova\nPeriodi contributivi 2005-2023",
 "Casa / Lavori e manutenzione": "Giardiniere Finto Sagl\n22.05.2024\nTaglio siepe e potatura del giardino\nTotale CHF 430.00\nMario Prova",
}
for t in NUOVI:
    m = a.scheda(t, [], None); print("nuovo  ", t.splitlines()[2][:45], "->", m["area"], "/", m["categoria"], m["motivi_verifica"])
ok = 0
for attesa, t in COPERTI.items():
    m = a.scheda(t, [], None); c = f"{m['area']} / {m['categoria']}"; ok += c == attesa; print("OK     " if c == attesa else "NO     ", attesa, "->", c, m["motivi_verifica"])
print(f"{ok}/{len(COPERTI)} coperti; aggiunte:", list(a.AGGIUNTE))
