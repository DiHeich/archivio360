"""Prova la divisione automatica con il modello vero su lotti finti e difficili: stesso mittente, allegati, pagine senza numero."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); sys.stdout.reconfigure(encoding="utf-8")
import archivia as a, pymupdf
def disegna(t):
    p = pymupdf.open().new_page(width=595, height=842)
    p.insert_textbox(pymupdf.Rect(60, 60, 540, 780), t, fontsize=12)
    return a.png(p, 50)
def luce(mese, nr, kwh, tot): return f"Azienda Elettrica Prova SA\nVia Luce 1, 6500 Bellinzona\nMario Prova\n6999 Valprova\nBellinzona, 05.{mese:02d}.2025\nFATTURA N. {nr}\nEnergia elettrica, mese precedente\nConsumo {kwh} kWh\nTotale da pagare CHF {tot}\nPagabile entro 30 giorni"
def paga(mese, netto): return f"Ditta Finta SA, Lugano\nConteggio salario {mese} 2024\nCollaboratore: Mario Prova\nSalario lordo 6'000.00\nAVS 5.3% -318.00\nCassa pensione -310.00\nNetto versato CHF {netto}"
# Ogni lotto è un elenco di documenti, ogni documento un elenco di pagine.
LOTTI = {
 "bollette dello stesso mittente": [[luce(3, 70011, 410, "118.20")], [luce(4, 70544, 388, "112.35")], [luce(5, 71102, 301, "90.10")]],
 "buste paga consecutive": [[paga("gennaio", "5'372.00")], [paga("febbraio", "5'372.00")]],
 "contratto senza numeri di pagina": [[
  "CONTRATTO DI LOCAZIONE\nTra Immobiliare Prova SA, locatrice, e Mario Prova, conduttore\n1. Oggetto\nAppartamento di 3.5 locali al secondo piano, Valprova.\n2. Durata\nIl contratto inizia il 01.04.2019 ed è di durata indeterminata.\n3. Pigione\nLa pigione mensile è di CHF 1'350.00 oltre a",
  "CHF 180.00 di acconto per spese accessorie.\n4. Deposito\nIl conduttore versa un deposito di garanzia di tre mensilità.\n5. Disdetta\nCon preavviso di tre mesi per fine marzo o fine settembre.\n6. Animali\nSono ammessi solo con il consenso scritto della locatrice.",
  "7. Foro\nBellinzona.\nValprova, 12.03.2019\nLa locatrice                Il conduttore\nImmobiliare Prova SA        Mario Prova"],
  ["Immobiliare Prova SA\nValprova, 28.03.2019\nVerbale di consegna dell'appartamento\nConduttore: Mario Prova\nCucina: buono stato\nBagno: rubinetto da sostituire\nChiavi consegnate: 4"]],
 "lettera con allegato e fattura": [[
  "Assicurazione Finta SA\nLugano, 02.12.2024\nPolizza 12.345.678\nGentile signor Prova,\nin allegato riceve la nuova polizza e la fattura del premio.\nCordiali saluti\nAllegati: polizza, polizza di versamento",
  "Assicurazione Finta SA\nPolizza 12.345.678\nEconomia domestica e responsabilità civile\nStipulante Mario Prova\nSomma assicurata CHF 80'000\nPremio annuo CHF 312.00",
  "Polizza 12.345.678\nFattura premio 2025\nRicevuta   Sezione pagamento\nConto / Pagabile a Assicurazione Finta SA\nCHF 312.00\nPagabile da Mario Prova"],
  ["Assicurazione Finta SA\nLugano, 14.01.2025\nSinistro 2025-0091 del 08.01.2025, danno d'acqua\nGentile signor Prova,\nabbiamo ricevuto il suo annuncio e incaricato un perito."]],
 "condizioni generali sul retro": [[
  "Telecom Finta AG\nZurigo, 03.02.2024\nContratto di abbonamento Mobile L\nCliente Mario Prova\nCanone CHF 49.90 al mese\nFirma del cliente",
  "Condizioni generali\n1. Campo di applicazione\nLe presenti condizioni regolano la fornitura dei servizi.\n2. Fatturazione\nLe fatture sono pagabili entro 30 giorni.\n3. Responsabilità\nLa responsabilità è esclusa nei limiti di legge."],
  ["Garage Prova Sagl\nProvetta, 11.02.2024\nFattura 2207\nCambio olio e filtri, targa TI 000000\nTotale CHF 286.40"]],
 "estratti conto di due mesi": [[
  "Banca Finta\nEstratto conto 01.06.2024 - 30.06.2024\nConto 11-222-3 Mario Prova\nSaldo iniziale 4'210.00\n03.06 Bancomat -200.00\n10.06 Assicurazione -312.00\nRiporto 3'698.00\nPagina 1/2",
  "Banca Finta\nConto 11-222-3 Mario Prova\nRiporto 3'698.00\n25.06 Salario 5'372.00\nSaldo finale 9'070.00\nPagina 2/2"],
  ["Banca Finta\nEstratto conto 01.07.2024 - 31.07.2024\nConto 11-222-3 Mario Prova\nSaldo iniziale 9'070.00\n02.07 Affitto -1'530.00\nSaldo finale 7'540.00\nPagina 1/1"]],
 "due analisi dello stesso paziente": [
  ["Laboratorio Analisi Finto\nReferto del 04.05.2024\nPaziente Mario Prova\nEmoglobina 146 g/L\nGlucosio 5.4 mmol/L"],
  ["Laboratorio Analisi Finto\nReferto del 11.11.2024\nPaziente Mario Prova\nColesterolo totale 5.1 mmol/L\nHDL 1.3 mmol/L\nPagina 1 di 2",
   "Laboratorio Analisi Finto\nReferto del 11.11.2024\nPaziente Mario Prova\nVitamina D 41 nmol/L\nFerritina 96 ug/L\nPagina 2 di 2"]],
}
t0 = time.time(); giuste = totali = 0
for nome, documenti in [*LOTTI.items(), ("tutto insieme", [d for l in LOTTI.values() for d in l])]:
    pagine = [p for d in documenti for p in d]
    attesi, n = [], 0
    for d in documenti[:-1]:
        n += len(d); attesi.append(n)
    inizi, dubbi = a.trova_inizi(pagine, [disegna(p) for p in pagine])
    sbagli = sorted(set(inizi) ^ set(attesi)); giuste += len(pagine) - 1 - len(sbagli); totali += len(pagine) - 1
    print("OK " if not sbagli else "NO ", nome, "| inizi", inizi, "attesi", attesi, "| sbagliati", sbagli, "| dubbi", dubbi)
print(f"{giuste}/{totali} confini giusti, {time.time() - t0:.0f} s")
