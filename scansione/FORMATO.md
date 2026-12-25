# Formato dell'archivio documenti

Versione dello schema: 1. Il portale legge l'archivio secondo questo file.
Stato: struttura approvata dall'utente il 22 dicembre 2026. Le cartelle qui sotto sono quelle di partenza (`BASE` in `archivia.py`): il programma ne aggiunge altre quando servono.

## Dove

`%OneDrive%\Archivio360\`

```
Archivio360/
  01 Persona e famiglia/     Documenti d'identità | Stato civile | Famiglia
  02 Casa/                   Proprietà e PPP | Ipoteca | Energia e acqua | Lavori e manutenzione | Tasse e contributi | Affitto
  03 Finanze/                Conti e carte | Investimenti | Prestiti | Fatture varie
  04 Imposte/                Dichiarazioni | Tassazioni e conguagli | Certificati fiscali
  05 Assicurazioni/          Cassa malati | Casa e responsabilità civile | Veicoli | Vita e infortuni | Altre
  06 Previdenza/             AVS AI | Cassa pensione | Terzo pilastro
  07 Salute/                 Referti e visite | Esami di laboratorio | Radiologia | Ricette e terapie | Vaccinazioni | Fatture mediche
  08 Lavoro e formazione/    Contratti | Salari | Certificati di lavoro | Diplomi e corsi
  09 Veicoli e mobilità/     Veicoli | Patente | Trasporti pubblici
  10 Acquisti e garanzie/    Scontrini e garanzie | Manuali | Telefonia e abbonamenti
  11 Legale e autorità/      Contratti e atti | Corrispondenza autorità | Procedimenti e multe
  12 Corrispondenza e ricordi/ Lettere | Ricordi | Altro
  13 Animali/                Veterinario | Cibo e accessori | Documenti e assicurazioni
  14 Altre persone/          una categoria per ogni persona fuori dalla famiglia, per esempio Elena Prova
  99 Da verificare/          documenti incerti, da spostare a mano
  _metadati/                 un file DOC-000001.json per documento
  _metadati/cartelle.json    elenco completo di aree e categorie, comprese quelle nuove
  _indice/indice.csv         tabella rigenerata, separatore punto e virgola, UTF-8 con BOM
```

Percorso: `area/categoria/anno/AAAA-MM-GG_Mittente_Tipo_Titolo.pdf`.
L'anno è quello di riferimento (`anno_riferimento`), altrimenti quello della data; senza nessuno dei due, `Senza data`.

## Regole

- **La cartella comanda.** Se l'utente sposta un PDF, `archivia.py reindicizza` ritrova il documento dall'ID dentro il PDF e aggiorna area, categoria e percorso.
- L'ID (`DOC-000001`) non cambia mai e non viene riutilizzato. È nel nome del JSON e nelle parole chiave del PDF.
- Il PDF è ricercabile e ha titolo, mittente e ID nei suoi metadati.
- `importo` è un numero, `valuta` è un campo separato (ISO 4217).
- Un file `ATT-<12 hex>.<pdf|jpg|png|tif>` in `ingresso` viene dal portale: è sempre un documento solo. `origine.sha256` è l'impronta del file ricevuto.
- Doppioni certi (stesso file, oppure stesso contenuto anche se riscansionato) non si archiviano: `scansione/doppioni/<nome>.pdf` (o l'estensione originale) e
  `<nome>.json`, scritto per ultimo, con `schema, file, doppione_di, motivo, titolo, data, mittente, origine {file, sha256, pagine}, trovato_il`.
- Doppioni dubbi: archiviati in `99 Da verificare` con il motivo e `doppione_di`. Ciò che sta in `_cestino` non conta come già archiviato.
- I file `NUOVO-*` in `ingresso` sono un documento solo e saltano ogni controllo dei doppioni.
- In `errori` il nome resta, al massimo con data e ora aggiunte in fondo; accanto, un `.txt` con il motivo.
- Il portale non scrive in questo albero e non ci punta mai la cartella di importazione di Paperless, che cancella i sorgenti: solo copie.

## Cartelle nuove

- Se nessuna categoria è adatta, il programma ne crea una, dentro un'area esistente o in un'area nuova con il numero seguente (15, 16...).
  Ci vogliono due pareri su tre a favore. Ciò che riguarda la salute resta sempre nell'area Salute.
- Anche una cartella creata a mano dall'utente (`13 Nome/Categoria`, o una categoria nuova in un'area) entra nell'elenco. Una cartella
  aggiunta che non esiste più sparisce dall'elenco.
- L'elenco valido è `_metadati/cartelle.json`: `{schema, aree: [{cartella, nome, categorie: [{nome, spiegazione, origine, creata_il}]}]}`,
  con `origine` `base`, `automatica` o `manuale`. Chi legge l'archivio usa questo file, non un elenco fisso.

## Campi del JSON

| Campo | Tipo | Note |
|---|---|---|
| `schema` | intero | 1 |
| `id` | testo | `DOC-000001` |
| `percorso` | testo | relativo ad `Archivio360`, con `/` |
| `sha256` | testo | del PDF archiviato, per riconoscere modifiche e duplicati |
| `titolo`, `riassunto` | testo | in italiano |
| `data` | AAAA-MM-GG o null | data scritta sul documento |
| `anno_riferimento` | intero o null | per esempio l'anno fiscale |
| `scadenza` | AAAA-MM-GG o null | pagamento, disdetta o validità |
| `mittente` | testo o null | chi ha emesso il documento |
| `persone` | lista di testi | di chi è il documento, non a chi è spedito: i nomi completi di `scansione/famiglia.json`. Vuota o con più familiari: cosa comune. Un nome esterno, o `Altra persona`: fuori dalla famiglia. Con un dubbio, `da_verificare` e il motivo |
| `tipo` | testo | Fattura, Contratto, Referto, Polizza... (elenco in `archivia.py`) |
| `area`, `categoria` | testo | come le cartelle, senza numero iniziale |
| `lingua` | it, de, fr, en, altra | |
| `importo`, `valuta` | numero o null, testo o null | totale da pagare o pagato; canone, premio o capitale nei contratti; null per saldi e salari annui. Riletto anche dall'immagine: se le letture differiscono, `motivi_verifica` lo dice |
| `iban`, `riferimento` | testo o null | solo dal codice QR della fattura svizzera |
| `parole_chiave` | lista di testi | |
| `sensibile` | booleano | sempre vero per Salute, per i documenti di salute di altre persone e per ciò che contiene codici o password |
| `animali` | lista di testi | nomi di `scansione/animali.json`, solo nell'area Animali. Lì `persone` è vuota e `fiscale` falso. Vuota se non si capisce quale animale |
| `pagato` | vero o null | vero se accanto alla firma c'è la data del pagamento, o se lo ha detto l'utente. null: non si sa, non «non pagato» |
| `pagato_il` | AAAA-MM-GG o null | la data scritta a mano accanto alla firma |
| `quota` | numero o null, facoltativo | spesa in comune con chi non è in famiglia: la parte dell'utente. `importo` resta il totale del documento. Solo se risulta da un documento, da una mail o dall'utente, mai ricavata dai millesimi. 0: la spesa è tutta di un altro |
| `paga_altro` | booleano, facoltativo | vero se la fattura la paga un'altra persona. Una scelta fatta nel portale vince su questi due campi |
| `rimborso` | oggetto o lista, facoltativo | nel conteggio di un'assicurazione che ridà soldi: `{"importo": 100.0, "fatture": ["DOC-000001"]}`. Se la fattura non è in archivio: `{"importo": 100.0, "spesa": 150.0}`, dove `spesa` è il totale della fattura. Più fatture con importi diversi: una lista di questi oggetti. Solo se la fattura rimborsata è certa. Il portale toglie il rimborso dalle spese solo se quella fattura è contata, mai più del suo importo. Non si mette se la fattura ha già `quota` 0 |
| `immagini_mediche` | lista di oggetti, facoltativo | solo documenti di salute: `[{"esame": "radiografia", "contiene": "immagini", "zona": "torace", "data": "2024-01-31"}]`. `esame`: `radiografia`, `TAC`, `risonanza`, `ecografia`, `altro`. `contiene`: `immagini` (si vedono le immagini vere), `referto` (il risultato scritto dell'esame, senza immagini), `citata` (un altro documento che ne parla soltanto). Se ci sono immagini e referto, due voci. `zona` e `data` (dell'esame) solo se si sanno |
| `clinica` | oggetto, facoltativo | solo documenti di salute, solo ciò che è scritto nel documento: `medici`, `diagnosi`, `allergie`, `dubbi` (liste di testi), `farmaci` (`nome`, `dose`, `data`), `misure` (`nome`, `valore`, `unita`, `data`: peso, altezza, pressione). Una misura può avere anche: `originale` (il nome o la cifra come sta sul foglio, se scritti diversamente), `minimo` e `massimo` (l'intervallo stampato sullo stesso foglio), `pagina`, `unita_dedotta` (il foglio non la scrive, ma è certa da altri referti dello stesso esame; mai insieme a `unita`), `verificato` (chi l'ha riletta sul foglio originale, per esempio `Claude`), `dubbio` (che cosa non si legge bene; mai insieme a `verificato`), `ripete` (id del documento da cui questo foglio ricopia la misura: in un grafico conta una volta sola). Le liste vuote mancano. In `dubbi` ciò che non si legge bene, mai indovinato. Allergie assenti dal campo: non si sa, non «nessuna». I valori di laboratorio stanno negli esami del portale |
| `pagine` | intero | |
| `da_verificare` | booleano | |
| `motivi_verifica` | lista di testi | |
| `modello` | testo | chi ha letto il documento: il nome del modello locale, oppure `Claude` (allora `origine.separazione` è `claude`) |
| `doppione_di` | testo o null | id del documento a cui somiglia, solo per i doppioni dubbi |
| `origine` | oggetto | `file`, `sha256`, `pagine` della scansione, `separazione` (`fogli`, `automatica`, `unico`) |
| `archiviato_il` | data e ora ISO | |
| `fiscale` | booleano o null | serve per la dichiarazione d'imposta; null se il modello non sa |
| `anno_fiscale` | intero o null | periodo fiscale a cui si riferisce, non l'anno di emissione |
| `altri_anni_fiscali` | lista di interi, facoltativo | altri anni per cui lo stesso documento serve. Manca se non ce ne sono |
| `voce_fiscale` | testo o null | una voce di `regole_fiscali/AAAA.json` |
| `voci_fiscali` | lista di oggetti, facoltativo | solo se il documento serve per più voci, per esempio l'attestato di una cassa malati: `[{"voce": "Premi assicurativi", "importo": 1234.5}, {"voce": "Spese mediche", "importo": 67.85}]`. Ogni voce una volta sola, con i nomi delle regole dell'anno. Con `anno` (intero, facoltativo, sempre con il suo importo) la cifra vale solo per quell'anno e la voce può tornare una volta per anno; negli altri anni della scheda l'importo resta da verificare. `voce_fiscale` è una di queste. L'importo è nella valuta del documento; null: vale quello del documento |
| `genere_fiscale` | testo, facoltativo | `entrata` (salario, rendita, contributo, sussidio, rimborso), `prova` (dimostra un pagamento già contato con la sua fattura) o `spesa`. Le entrate non si sommano alle spese della voce, le prove non contano |
| `motivo_fiscale` | testo | una frase |
| `fiscale_da_confermare` | booleano | dipende da qualcosa che il documento non dice, oppure manca l'anno |
| `regole_fiscali` | testo | regole usate, per esempio `2025 v1` |

I campi fiscali possono mancare nelle schede vecchie. Sono una proposta: le correzioni dell'utente stanno nel portale e vincono.

## Regole fiscali

Si marca ogni documento utile a una dichiarazione, qualunque sia l'anno. Con la voce «Valore dell'immobile» il portale richiama il
documento anche negli anni dopo, finché non ne arriva uno più recente dello stesso tipo e fondo: titolo o `parole_chiave` devono
contenere «fondo NUMERO».

Un file per periodo fiscale, `scansione/regole_fiscali/AAAA.json`: `{anno, versione, nota, voci: [{nome, spiegazione}]}`; altre chiavi
vengono ignorate. Un documento usa le regole del suo anno, o dell'anno più vicino se il file manca. Dopo una modifica si alza `versione`
e si avvia `archivia.py imposte`, che rivaluta solo i documenti interessati.
