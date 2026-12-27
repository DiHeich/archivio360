# Archivio360

Metti nello scanner una pila di fogli. Archivio360 li divide, li legge, dà loro un nome e li mette nella cartella giusta. Poi ti dice che cosa scade, quanto spendi e che cosa serve per le imposte. Gira sul tuo PC Windows.

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/immagini/apertura-scuro-fermo.svg">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/immagini/apertura-fermo.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/apertura-scuro.svg">
  <img src="docs/immagini/apertura.svg" width="100%" alt="Dallo scanner escono una bolletta, un referto e una dichiarazione. Ciascun foglio prende un nome e va nella cartella Casa, Salute o Imposte.">
</picture>

[Come funziona](#dalla-pila-di-fogli-ai-pdf) | [Il portale](#nel-portale) | [Privacy](#sicurezza-e-privacy) | [Installazione](docs/INSTALLAZIONE.md) | [Ripristino](docs/RIPRISTINO.md)

## Dalla pila di fogli ai PDF

1. **Metti i fogli nello scanner.** Puoi mescolare i documenti senza inserire separatori. Archivio360 raddrizza le pagine e separa i documenti. L'OCR riconosce il testo in italiano, tedesco, francese e inglese. Sulle fatture svizzere Archivio360 legge anche il codice QR.
2. **Il modello legge il documento.** Individua titolo, mittente, data, importo, scadenza, persona e categoria. Puoi usare Qwen4 sul PC oppure scegliere Claude. Con Claude le pagine vengono inviate ad Anthropic.
3. **Ritrovi il PDF in OneDrive.** Ogni file ha un nome leggibile e il testo si può cercare. Archivio360 crea le cartelle che mancano e riconosce i doppioni. I casi incerti finiscono in **Da verificare**. Decidi tu dove archiviarli.

### Dove finisce la bolletta della luce?

La fattura di Azienda Elettrica Prova è intestata a Mario Prova. Il PDF va nella cartella **Casa**. Nel portale, alla voce **Scadenze**, Mario vede che deve pagare CHF 487.35 entro il 16.03.2025.

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/immagini/percorso-scuro-fermo.svg">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/immagini/percorso-fermo.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/percorso-scuro.svg">
  <img src="docs/immagini/percorso.svg" width="100%" alt="La lettura evidenzia mittente, intestatario, importo e scadenza sulla fattura. Il PDF viene archiviato in Casa e la scadenza compare nel portale.">
</picture>

*I dati nelle immagini sono inventati.*

## Nel portale

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/schermata-panoramica-scuro.png">
  <img src="docs/immagini/schermata-panoramica.png" width="100%" alt="Panoramica del portale: speso nell'anno, spese fisse al mese, fatture in ritardo, prossime scadenze e cose da controllare">
</picture>

| Sezione | A che cosa serve |
| --- | --- |
| **Documenti** | Cercare per parole, persona, area e anno. |
| **Da controllare** | Decidere i casi incerti: possibili doppioni, letture dubbie, scansioni non riuscite. Puoi scegliere più voci e rispondere, o modificarle, una volta sola. |
| **Scadenze** | Vedere fatture da pagare, disdette e documenti che scadono nei prossimi dodici mesi, programmare un pagamento e aggiungere promemoria. |
| **Spese** | Confrontare mesi, categorie e mittenti con l'anno prima. Di una spesa in comune conta solo la tua parte. |
| **Spese fisse** | Tenere insieme assicurazioni, contratti e abbonamenti, con il costo annuo e il termine di disdetta. |
| **Terzo pilastro** | Vedere quanto si è versato, quanto vale e quanto può valere anno per anno. La somma garantita è distinta dalla stima sui fondi. |
| **Spese della casa** | Dividere energia e spese comuni tra due appartamenti, dai fogli Excel e dai contatori. I consumi possono arrivare dai contatori Shelly, da Home Assistant, da mySES e da una colonnina Wallbox, in sola lettura. Il resoconto si corregge sul posto e si scarica in Excel o PDF. |
| **Movimenti** | Caricare gli estratti di carte e conti (CSV, Excel, camt.053). Un acquisto senza fattura conta da qui, una volta sola. Il portale non si collega mai alla banca. |
| **Persone e animali** | Separare documenti e spese per ogni membro della famiglia, animali compresi. |
| **Salute** | Leggere in cima alla pagina un quadro in breve scritto da Claude, con i documenti e le fonti di ogni frase. Seguire i valori di laboratorio in un solo grafico nel tempo, con filtri per anno, gruppo ed esame. Dove manca l'intervallo del laboratorio compare una soglia indicativa con la sua fonte pubblica: non è una diagnosi. Filtrare radiografie, TAC, risonanze ed ecografie, distinguendo le immagini dai referti e dalle semplici citazioni. Ritrovare farmaci, allergie, diagnosi e misure, ciascuno con il documento che lo riporta. Se vuoi, aggiungere peso, sonno, passi e battito dagli apparecchi Withings, da Fitbit e dagli orologi Google, in sola lettura e separati dagli esami medici. |
| **Imposte** | Raccogliere i documenti per anno e voce, e vedere che cosa manca. Regole del Canton Ticino. |
| **Chiedi a Qwen4** | Fare domande sui propri documenti. Risponde il modello sul PC, con il link alle fonti. |
| **Impostazioni** | Gestire persone e animali, colori, avvisi, chi legge le scansioni, collegamenti, agenti e copie. Le scelte che riducono la protezione chiedono conferma. |

<details>
<summary><b>Guarda le altre pagine</b></summary>

**Documenti**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/schermata-documenti-scuro.png">
  <img src="docs/immagini/schermata-documenti.png" width="100%" alt="Pagina Documenti con ricerca, filtri per persona e area ed elenco dal più recente">
</picture>

**Spese**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/schermata-spese-scuro.png">
  <img src="docs/immagini/schermata-spese.png" width="100%" alt="Pagina Spese con il totale dell'anno, il grafico mese per mese e i totali per categoria e mittente">
</picture>

**Imposte**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/schermata-imposte-scuro.png">
  <img src="docs/immagini/schermata-imposte.png" width="100%" alt="Pagina Imposte 2025 con le voci complete, quelle da completare e i documenti che mancano">
</picture>

**Chiedi a Qwen4**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/schermata-chiedi-scuro.png">
  <img src="docs/immagini/schermata-chiedi.png" width="100%" alt="Conversazione: alla domanda Quanto spendo di assicurazioni il modello risponde con il totale annuo e il dettaglio">
</picture>

**Impostazioni**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/schermata-impostazioni-scuro.png">
  <img src="docs/immagini/schermata-impostazioni.png" width="100%" alt="Pagina Impostazioni con l'elenco delle persone e degli animali e le altre aree da regolare">
</picture>

</details>

*Persone, ditte e importi nelle schermate sono inventati.*

## Agenti e permessi

Gli agenti MCP sono disattivati per impostazione predefinita. In **Agenti** il proprietario sceglie per ciascuno le aree accessibili e la durata del permesso. Le opzioni sono **1 ora, 8 ore o 30 giorni**. Per i dati medici e le imposte il massimo è **8 ore**.

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/immagini/agenti-scuro-fermo.svg">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/immagini/agenti-fermo.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/immagini/agenti-scuro.svg">
  <img src="docs/immagini/agenti.svg" width="100%" alt="Un agente può leggere la bolletta in Casa per un'ora. Il referto in Salute resta chiuso. Allo scadere dell'ora entrambe le aree sono chiuse.">
</picture>

Nell'esempio l'agente può leggere la bolletta in Casa per un'ora. Il referto in Salute resta chiuso. Allo scadere dell'ora l'agente perde anche l'accesso a Casa.

Ogni lettura compare nel **Registro**. Un agente non vede mai un documento ancora da verificare.

## Sicurezza e privacy

| Dove | Che cosa succede |
| --- | --- |
| Il tuo PC | I servizi ascoltano solo su `127.0.0.1`. Nel portale si entra solo con una passkey tramite Pocket ID, per esempio con una YubiKey. Non ci sono password. |
| Sito per l'altro appartamento | È un servizio separato e parte spento. Mostra in sola lettura le spese in comune, non i documenti. Si entra su invito, con password e codice di un'app di autenticazione. |
| Scheda video del PC | Con il modello locale, llama.cpp esegue Qwen4-35B-A3B. Le pagine non vengono inviate a nessun servizio di lettura. Anche le risposte di «Chiedi» nascono qui. |
| Anthropic | Se il proprietario sceglie Claude per la lettura, le pagine escono dal PC e vengono inviate ad Anthropic. |
| Agenti esterni | Il testo dei documenti che un agente legge arriva al fornitore del suo modello. Per questo l'accesso è spento, a tempo e diviso per area. |
| OneDrive | I PDF stanno in cartelle normali, non cifrate da Archivio360, anche quando la lettura è locale. Il database e le chiavi ci arrivano solo dentro copie cifrate con restic, una al giorno. |

Il ripristino è stato provato con documenti inventati, sullo stesso PC. La [guida al ripristino](docs/RIPRISTINO.md) descrive la procedura.

## Architettura

```mermaid
flowchart LR
    scanner([Scanner]) --> arch

    subgraph pc [Programmi sul PC]
        arch["archivia.py<br>divide, legge, archivia"]
        llama["llama.cpp<br>Qwen4 sulla scheda video"]
        serv["servizio.py<br>allinea, risponde, avvisa"]
        arch <--> llama
        serv <--> llama
    end

    subgraph docker [Docker, solo su 127.0.0.1]
        caddy[Caddy]
        portale["Portale<br>FastAPI e SQLite"]
        mcp["Server MCP"]
        id["Pocket ID<br>passkey"]
        paper["Paperless-ngx<br>PostgreSQL e Valkey"]
        backup["restic<br>copie cifrate"]
        caddy --> portale & mcp & id & paper
        portale --> paper
        mcp --> paper
    end

    subgraph onedrive [OneDrive]
        pdf[("PDF in cartelle normali")]
        copie[("Copie cifrate")]
    end

    claude["Claude<br>solo se lo scegli"]
    agenti([Agenti con permesso a tempo])

    arch -.-> claude
    arch --> pdf
    pdf --> serv
    serv --> caddy
    agenti --> caddy
    backup --> copie
```

## Requisiti

- Un PC Windows, uno scanner, Docker Desktop, Python 3.13, Tesseract e OneDrive.
- Una passkey per accedere al portale.
- Per il modello locale, una scheda NVIDIA con circa 16 GB di memoria video e 34 GB di spazio su disco.

## Inizio rapido

1. Segui la [guida all'installazione](docs/INSTALLAZIONE.md) e scegli come leggere i documenti.
2. Scansiona una fattura di prova. Controlla il PDF in OneDrive e la scadenza nel portale.
3. Prova a [ripristinare una copia](docs/RIPRISTINO.md) prima di affidare all'archivio i documenti di famiglia.

## Limiti

Archivio360 è un progetto personale. Funziona solo su Windows e l'interfaccia è in italiano. Le regole fiscali aiutano a raccogliere i documenti per il Canton Ticino e non sostituiscono una consulenza fiscale.

## Licenza

[GNU Affero General Public License 3.0](LICENSE). I caratteri [DM Sans](https://github.com/googlefonts/dm-fonts) e [Young Serif](https://github.com/noirblancrouge/YoungSerif) hanno la licenza SIL Open Font 1.1, il cui testo è in [docs/licenze](docs/licenze).

## Riconoscimenti

- Il portale usa [Python](https://www.python.org/), [FastAPI](https://fastapi.tiangolo.com/), [Paperless-ngx](https://docs.paperless-ngx.com/), [PostgreSQL](https://www.postgresql.org/) e [Valkey](https://valkey.io/).
- Per l'OCR ci sono [OCRmyPDF](https://ocrmypdf.readthedocs.io/), [Tesseract](https://github.com/tesseract-ocr/tesseract) e [PyMuPDF](https://pymupdf.readthedocs.io/).
- La lettura usa [Qwen](https://github.com/QwenLM) con [llama.cpp](https://github.com/ggml-org/llama.cpp) oppure [Claude](https://www.anthropic.com/claude). Gli agenti usano il [Model Context Protocol](https://modelcontextprotocol.io/).
- Per i servizi, l'accesso e le copie di sicurezza il progetto usa [Docker](https://www.docker.com/), [Caddy](https://caddyserver.com/), [Pocket ID](https://pocket-id.org/), [restic](https://restic.net/) e [OneDrive](https://www.microsoft.com/microsoft-365/onedrive/online-cloud-storage).
