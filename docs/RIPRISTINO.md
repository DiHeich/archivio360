# Ripartire su un altro PC

Se il PC si rompe, tutto si ricostruisce da tre posti:

| Dove | Che cosa contiene |
|---|---|
| **GitHub** | Il codice, le regole fiscali, queste istruzioni |
| **OneDrive** | I documenti, le copie cifrate del portale, le impostazioni di casa |
| **Il tuo gestore di password** | La password delle copie |

Senza la password delle copie si salvano i documenti, che in OneDrive sono normali PDF, ma non i dati del portale: correzioni, pagamenti, valori medici confermati, passkey registrate.

## Che cosa non sta su GitHub

| Che cosa | Dove si trova | Come torna |
|---|---|---|
| Documenti archiviati e schede | `OneDrive/Archivio360` | Con l'accesso a OneDrive |
| Database del portale, documenti di Paperless, passkey, chiavi dei servizi | `OneDrive/Portale Archivio360/copie`, cifrati | `deploy/ripristina.sh` |
| Password delle copie | Gestore di password | A mano, al passo 3 |
| `famiglia.json`, `animali.json`, `lettore.txt` | Nello zip più recente in `OneDrive/Portale Archivio360/programma` | Copia, al passo 4 |
| Modello locale, circa 34 GB | Internet | `motore/scarica.sh`, al passo 5 |
| Lingue dell'OCR | Internet | Comando al passo 4 |
| Scansioni originali (`scansione/originali`) | `OneDrive/Portale Archivio360/copie`, cifrate | `deploy/ripristina.sh` |
| Fogli non ancora archiviati (`ingresso`, `da_leggere`, `errori`) | **Solo sul PC** | Vanno scansionati di nuovo |

## Passi

Servono gli stessi programmi della [guida di installazione](INSTALLAZIONE.md#che-cosa-serve). I comandi vanno in Git Bash.

**1. OneDrive.** Accedi e aspetta che `Archivio360` e `Portale Archivio360` siano scaricate. Su tutte e due: tasto destro, «Mantieni sempre su questo dispositivo».

**2. Codice.** Se avevi scelto [nomi o cartelle diversi](INSTALLAZIONE.md#nomi-e-cartelle-diversi), reimposta prima le stesse variabili d'ambiente e apri una nuova finestra di Git Bash. Nei comandi qui sotto usa i nomi delle tue cartelle.

```sh
git clone https://github.com/DiHeich/archivio360.git
cd archivio360
```

**3. Portale.** Con Docker Desktop aperto, e **senza** lanciare prima `avvia.sh`, che creerebbe chiavi nuove:

```sh
cd portale
mkdir -p dati/copie segreti
cp -r "$OneDrive/Portale Archivio360/copie/." dati/copie/
```

Se in OneDrive ci sono più cartelle `copie-…`, usa quella con i file più recenti in `snapshots`.

Crea con il Blocco note il file `portale/segreti/copie` (senza `.txt`) e incollaci la password presa dal gestore di password, senza righe in più. Poi:

```sh
sh deploy/ripristina.sh
python -m venv .venv
.venv/Scripts/python -m pip install -r requisiti-pc.txt
```

Apri `http://portale.localhost:8411` ed entra con una delle passkey di sempre.

**4. Scansioni.** Segui il punto 2 dell'[installazione](INSTALLAZIONE.md#2-le-scansioni), ma al posto dei file di esempio rimetti i tuoi:

```sh
cd ../scansione
```

Prendi `famiglia.json`, `animali.json` e `lettore.txt` dallo zip più recente in `OneDrive/Portale Archivio360/programma`.

**5. Modello locale.** Serve per la pagina «Chiedi» e per leggere senza Claude: vedi [Il modello locale](INSTALLAZIONE.md#il-modello-locale).

**6. Avvio.** Nella cartella `portale`:

```sh
powershell -ExecutionPolicy Bypass -File pc/installa.ps1
```

Poi apri «Portale Archivio360» dal desktop. Nello scanner ricrea il lavoro «Archivio360»: colore, 300 dpi, fronte-retro, un PDF per lotto in `scansione/ingresso`, OCR ed eliminazione delle pagine bianche spenti.

## Controllo finale

- In «Documenti» il totale corrisponde alle righe di `Archivio360/_indice/indice.csv`.
- In «Panoramica» non c'è l'avviso sulle copie. Se c'è, lascia acceso il PC per un'ora e riguarda.
- Un foglio di prova messo nello scanner arriva nel portale.

## Che cosa è stato provato

- Il 22 dicembre 2026: ripristino completo del portale da una copia, con 500 documenti inventati.
- Il 23 dicembre 2026: ripristino delle scansioni originali, con file inventati.
- Il 23 dicembre 2026: programmi ricostruiti dalla sola copia pubblicata, in una cartella vuota dello stesso PC. Tutte le prove automatiche passano.
- Non ancora provato: l'intero percorso su un PC diverso.
