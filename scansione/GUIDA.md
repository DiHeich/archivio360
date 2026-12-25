# Guida alla scansione

## Adesso legge Claude

Per i primi lotti i documenti li legge Claude con il tuo abbonamento, non il modello sul PC (`lettore.txt` contiene `claude`). Le pagine vengono
inviate ad Anthropic.

1. Scansiona con «Archivio360» in PaperStream Capture. «Archivia documenti» non serve: se è aperto, prepara i fogli ma non li archivia.
2. A fine lotto scrivi «fatto» nella conversazione con Claude. Claude legge, divide, archivia e ti dice che cosa controllare.

Per tornare al modello sul PC, scrivi `qwen` in `lettore.txt`. Da lì in poi vale quanto segue.

## Prima di iniziare

Avvia `Avvia archiviazione.cmd` (c'è anche il collegamento «Archivia documenti» sul desktop) e lascia aperta la finestra.

## Per ogni lotto

1. Togli graffette e punti metallici, distendi gli angoli. Fino a circa 100 fogli per volta.
2. Metti i documenti uno dopo l'altro, con le pagine di ognuno in ordine. Non servono separatori.
3. In PaperStream Capture fai clic su «Archivio360». Parte subito e salva da solo quando i fogli sono finiti.
4. Il programma divide i documenti, li legge, dà il nome e li archivia in OneDrive, cartella `Archivio360`.

Per dividere, il programma confronta ogni pagina con la precedente, sia nel testo sia nell'aspetto. Se resta un dubbio, i
documenti interessati finiscono in `99 Da verificare` con il motivo nell'indice.

Il lavoro «Archivio360» usa colore, 300 dpi, fronte-retro e salva un PDF per lotto in `ingresso`. L'OCR di Ricoh e
l'eliminazione delle pagine bianche restano spenti apposta: li fa questo programma, che esamina ogni pagina.

## Cercare

Ogni PDF contiene il testo riconosciuto. Cerca una parola in Esplora file dentro `Archivio360`, oppure filtra
`_indice/indice.csv` in Excel per mittente, data, importo o scadenza.

## Cartelle nuove e imposte

- Se un documento non rientra in nessuna cartella, il programma ne crea una nuova e la riusa per i documenti simili.
- Ogni documento viene segnato come utile o no per le imposte, con anno e voce, secondo le regole ticinesi in `regole_fiscali`.
  Per le fatture conta quando le hai pagate, quindi l'anno resta da confermare.
- Le regole cambiano ogni anno: la procedura è in `regole_fiscali/aggiornamento-annuale.md`.

## Persone

Ogni documento viene assegnato a una persona, a più persone o a tutta la famiglia. Conta chi riguarda, non a chi è spedito.
Le cartelle non cambiano. I nomi sono quelli di «Chi c'è in famiglia» nel portale, copiati in `famiglia.json`.
Chi archivi nel portale tiene i suoi documenti e la sua cartella. Un documento nuovo che lo riguarda viene segnato da verificare.

I documenti di chi non è in famiglia vanno in `14 Altre persone`, in una cartella con il nome della persona.
Quelli degli animali di casa vanno in `13 Animali`, e nel portale puoi filtrarli per animale.

## Pagamenti

Quando paghi una fattura, firma e scrivi la data sulla ricevuta: il programma la registra come data del pagamento.

## Documenti già archiviati

Se scansioni di nuovo un foglio, il programma lo riconosce e non lo archivia due volte: la copia va in `doppioni`.
Se non è sicuro, lo mette in `99 Da verificare` e il portale ti chiede se è lo stesso documento.

## Dopo

- `99 Da verificare` contiene i documenti incerti. Spostali nella cartella giusta, poi avvia `Aggiorna indice.cmd`.
- Puoi spostare o rinominare qualsiasi PDF allo stesso modo.
- Le scansioni originali restano in `originali`, quelle non riuscite in `errori`. Non buttare la carta finché non hai controllato.
- Documenti da conservare anche su carta: atti notarili, contratti firmati, diplomi, atti di stato civile, testamenti.

## Il modello

Tutto gira su questo PC. Il motore è llama.cpp e il modello Qwen4-35B-A3B, nella cartella `motore`: non cancellarla (circa 34 GB).
Il programma lo accende da solo, e dopo 10 minuti senza documenti libera la scheda video. Dettagli in `MOTORE.md`.
