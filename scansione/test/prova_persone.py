"""Prova con il modello vero: a chi si riferiscono documenti inventati, con una famiglia inventata."""
import json, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); sys.stdout.reconfigure(encoding="utf-8")
import importlib
a = importlib.import_module(os.environ.get("MODULO", "archivia"))
# Una famiglia inventata: mai i nomi veri, che stanno solo in famiglia.json e animali.json.
a.FILE_FAMIGLIA = Path(tempfile.mkdtemp()) / "famiglia.json"
a.FILE_FAMIGLIA.write_text(json.dumps({"membri": [
    {"nome": "Marco", "completo": "Marco Bianchi", "ruolo": "padre e marito", "riconosci": ["Marco"]},
    {"nome": "Rosa", "completo": "Rosa Lopes Bianchi", "ruolo": "madre e moglie", "riconosci": ["Lopes", "Rosa Bianchi", "Bianchi Rosa"]},
    {"nome": "Nico", "completo": "Nico Bianchi", "ruolo": "figlio", "riconosci": ["Nico"]}]}), "utf-8")
a.rileggi_famiglia()
D, V, O, T, X = "Marco", "Rosa", "Nico", a.TUTTI, a.ESTRANEO
CASI = [  # atteso, tipo, area, categoria, testo
 ([O], "Fattura", "Salute", "Fatture mediche", "Studio pediatrico Finto\nSignor Marco Bianchi\n6999 Valprova\n12.03.2025\nFattura 311\nPaziente: Bianchi Nico\nVisita di controllo CHF 95.00"),
 ([V], "Fattura", "Salute", "Fatture mediche", "Studio dentistico Finto\nSignora Rosa Lopes Bianchi\nValprova\n02.05.2025\nIgiene dentale CHF 145.00"),
 ([D], "Certificato", "Imposte", "Certificati fiscali", "Certificato di salario 2025\nDitta Finta SA\nBianchi Marco\nSalario netto 71'200"),
 ([V], "Certificato", "Imposte", "Certificati fiscali", "Certificato di salario 2025\nNegozio Finto Sagl\nLopes Bianchi Rosa\nSalario netto 31'900"),
 ([T], "Fattura", "Casa", "Energia e acqua", "Azienda Elettrica Finta\nSignor Marco Bianchi\n05.02.2025\nEnergia elettrica, Valprova\nTotale CHF 210.40"),
 ([D, V, O], "Conteggio prestazioni", "Assicurazioni", "Cassa malati", "Cassa malati Finta\nSignor Marco Bianchi\nPremi gennaio 2025\nBianchi Marco CHF 390.00\nBianchi Rosa CHF 385.00\nBianchi Nico CHF 98.00\nTotale CHF 873.00"),
 ([D, V], "Contratto", "Casa", "Ipoteca", "Banca Finta\nContratto di ipoteca\nDebitori solidali: Marco Bianchi e Rosa Lopes Bianchi\nCapitale CHF 420'000\n20.05.2022"),
 ([V], "Attestato", "Previdenza", "Terzo pilastro", "Banca Finta\nAttestazione previdenza pilastro 3a, 2025\nBianchi-Lopes Rosa\nVersamenti CHF 7'258.00"),
 ([O], "Lettera", "Persona e famiglia", "Famiglia", "Scuola elementare Finta\nAi genitori di Nico Bianchi\nSignori Marco e Rosa Bianchi\nPagella primo semestre\nItaliano 5.5"),
 ([T], "Scontrino", "Acquisti e garanzie", "Scontrini e garanzie", "Elettroshop Finto\n23.11.2025\nLavatrice\nCHF 899.00\nGaranzia 2 anni"),
 ([D], "Polizza", "Assicurazioni", "Vita e infortuni", "Vita Sicura Finta SA\nAssicurazione sulla vita\nContraente e assicurato: Marco Bianchi\nBeneficiaria: Rosa Lopes Bianchi\nPremio annuo CHF 1'200.00"),
 ([X], "Fattura", "Salute", "Fatture mediche", "Studio medico Finto\nSignora Elena Bianchi\nLugano\n03.04.2025\nVisita CHF 120.00"),
 ([D], "Certificato", "Veicoli e mobilità", "Veicoli", "Licenza di circolazione\nDetentore: Bianchi Marco\nTarga TI 000000\nAuto Finta"),
 ([T], "Decisione", "Imposte", "Tassazioni e conguagli", "Ufficio di tassazione Finto\nDecisione di tassazione 2023\nBianchi Marco e Lopes Bianchi Rosa\nImposta cantonale CHF 3'812.40"),
 (None, "Fattura", "Salute", "Fatture mediche", "Laboratorio Finto\nFam. Bianchi, Valprova\n10.10.2025\nAnalisi del sangue CHF 64.00"),
]
t0 = time.time(); ok = 0
for atteso, tipo, area, cat, t in CASI:
    r, dubbio = a.a_chi(t, {"tipo": tipo, "area": area, "categoria": cat, "riassunto": "", "persone": []})
    giusto = bool(dubbio) if atteso is None else r == atteso or set(atteso) == {D, V, O} and r == [T]
    ok += giusto; print("OK" if giusto else "NO", "|", " / ".join(t.splitlines()[:3])[:90], "->", r, dubbio or "")
print(f"{ok}/{len(CASI)}, {time.time() - t0:.0f} s")
