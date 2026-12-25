# Installazione

Per partire da zero, con un archivio vuoto. Se hai già un archivio e vuoi portarlo su un altro PC, segui [RIPRISTINO.md](RIPRISTINO.md).

## Che cosa serve

| Programma | A che cosa serve |
|---|---|
| Windows 11 | I programmi del PC usano funzioni di Windows |
| [Docker Desktop](https://www.docker.com/products/docker-desktop/) | Fa girare il portale |
| [Git per Windows](https://git-scm.com/download/win) | Scarica il codice e fornisce Git Bash |
| [Python 3.13](https://www.python.org/downloads/) | Scansioni e programmi del PC |
| [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) in `C:\Program Files\Tesseract-OCR` | OCR |
| OneDrive attivo su questo PC | Contiene l'archivio e le copie |
| Una passkey, per esempio due YubiKey | Unico modo di entrare nel portale |
| Scheda NVIDIA con circa 16 GB, 34 GB di disco | Solo per il modello locale |

Lo scanner può essere qualunque: basta che salvi un PDF nella cartella `scansione/ingresso`.

I comandi seguenti vanno scritti in **Git Bash**, nella cartella del progetto.

## 1. Il codice

```sh
git clone https://github.com/DiHeich/archivio360.git
cd archivio360
```

## 2. Le scansioni

```sh
cd scansione
python -m venv .venv
.venv/Scripts/python -m pip install -r requisiti.txt
cp famiglia.esempio.json famiglia.json
cp animali.esempio.json animali.json
echo qwen > lettore.txt
mkdir -p tessdata
for l in ita deu fra eng osd; do
  curl -fL -o tessdata/$l.traineddata https://github.com/tesseract-ocr/tessdata_best/raw/main/$l.traineddata
done
cp -r "/c/Program Files/Tesseract-OCR/tessdata/configs" "/c/Program Files/Tesseract-OCR/tessdata/pdf.ttf" tessdata/
```

Scrivi i nomi della tua famiglia in `famiglia.json` e quelli degli animali in `animali.json` (senza animali: `{"animali": []}`).
I due file restano sul PC, Git li ignora.

`lettore.txt` decide chi legge i documenti. Dopo l'installazione lo cambi anche dal portale, in **Impostazioni**:

- `qwen`: il modello locale. Le pagine non escono dal PC.
- `claude`: legge Claude, con il tuo abbonamento. **Le pagine vengono inviate ad Anthropic.** Vedi [LETTURA-CLAUDE.md](../scansione/LETTURA-CLAUDE.md).

### Il modello locale

```sh
mkdir -p motore/dl motore/modelli motore/llama
bash motore/scarica.sh
unzip -oq motore/dl/llama.zip -d motore/llama
unzip -oq motore/dl/cudart.zip -d motore/llama
rm motore/dl/*.zip
```

Scarica circa 34 GB. Dettagli e impostazioni in [MOTORE.md](../scansione/MOTORE.md).

## 3. Il portale

Con Docker Desktop aperto:

```sh
cd ../portale
python -m venv .venv
.venv/Scripts/python -m pip install -r requisiti-pc.txt
sh deploy/avvia.sh --invito
```

Lo script crea le chiavi in `segreti/`, accende i servizi e stampa un link valido un'ora. Aprilo e registra la prima passkey, poi una seconda di riserva. Entra nel portale e apri una volta anche `http://documenti.localhost:8410`.

Poi chiudi la prima messa in servizio con un avvio normale:

```sh
sh deploy/avvia.sh
```

Infine fai tre cose:

1. Copia il contenuto di `segreti/copie` nel tuo gestore di password. È la **password delle copie**: se la perdi, le copie non si aprono più.
2. Installa i collegamenti sul desktop e l'avvio con Windows: `powershell -ExecutionPolicy Bypass -File pc/installa.ps1`
3. Apri «Portale Archivio360» dal desktop. Il portale risponde su `http://portale.localhost:8411`, solo da questo PC.

## 4. Il primo documento

Apri `scansione/Avvia archiviazione.cmd`, lascia aperta la finestra e metti un PDF in `scansione/ingresso`. Il documento letto finisce in `OneDrive/Archivio360` e poi compare nel portale. Il resto è nella [guida alla scansione](../scansione/GUIDA.md).

## 5. Le spese della casa, se le dividi

Serve solo a chi divide energia e spese comuni con un altro appartamento. I fogli Excel e i consumi esportati si caricano in **Spese della casa**, alla voce **Dati**.

Per ricevere i consumi da Home Assistant, apri `portale/Collega Home Assistant.cmd`: lo cerca nella rete di casa e apre la pagina dove creare un token di accesso a lunga durata, meglio con un utente senza diritti di amministratore. Incolla il token nella finestra. Il programma legge soltanto, e il token resta cifrato su questo PC.

Chi ha contatori Shelly Pro 3EM può ricevere i consumi in due modi, da soli o insieme:

- **Dal cloud Shelly**: apri `portale/Collega Shelly cloud.cmd` e scrivi l'indirizzo del server e la chiave, che si prendono nell'app Shelly, in Impostazioni utente.
- **Dalla rete di casa**: apri `portale/Collega Shelly.cmd`. Cerca i contatori e chiede la loro password. Se c'è anche il cloud, questa lettura copre solo i periodi che al cloud mancano.

Chiave e password restano in Gestione credenziali di Windows, e il programma legge soltanto. Poi scegli nel portale, in Spese della casa, Dati, quale contatore è quale. Di solito le letture si aggiornano ogni ora.

Chi ricarica un'auto con una colonnina Wallbox può leggere le ricariche dal cloud Wallbox, di solito due volte al giorno e in sola lettura. Apri `portale/Collega Wallbox.cmd` e scrivi e-mail e password del tuo utente Wallbox: restano in Gestione credenziali di Windows. In Spese della casa, Dati, trovi il confronto mese per mese e scegli in quali mesi usare quelle ricariche. Finché non scegli, i conti non cambiano. Wallbox non documenta gli indirizzi usati, quindi il collegamento potrebbe smettere di funzionare.

Chi ha una bilancia, un sensore del sonno, un termometro o un misuratore di pressione Withings può vedere le misure nella pagina **Salute**. Il collegamento è facoltativo, legge soltanto e usa il tuo account:

1. Su [developer.withings.com](https://developer.withings.com/dashboard/) crea un'applicazione gratuita di tipo «Public API integration», con Callback URL `http://localhost:8989/withings`.
2. Apri `portale/Collega Withings.cmd`, incolla Client ID e Secret, scegli di chi sono le misure e autorizza nel browser. Codici e permesso restano in Gestione credenziali di Windows.

Chi ha un Fitbit o un orologio Google può leggere sonno, passi, distanza e battito dalla Google Health API, con un proprio progetto Google Cloud. La strada consigliata è un progetto «Personal»: vale solo per l'account che lo crea, quindi ogni persona ha il suo, e non ha la scadenza di sette giorni dei progetti in prova.

1. Entra in Google con l'account dell'orologio e [crea un progetto «Personal»](https://console.cloud.google.com/auth/overview/personal).
2. Crea un client «Web application» con «Authorized redirect URI» `http://localhost:8990/google`. Tieni aperta la finestra con Client ID e Client secret.
3. Nello stesso progetto attiva la [Google Health API](https://console.cloud.google.com/apis/library/health.googleapis.com).
4. Apri `portale/Collega Google Health.cmd`, scegli la persona e incolla Client ID e Client secret. Se Google avvisa che l'app non è verificata, prosegui: è il tuo progetto. Poi spunta tutte le caselle.

In alternativa un solo progetto «External» può servire più persone. [Crea il progetto](https://console.cloud.google.com/projectcreate), attiva la stessa API e crea lo stesso client. In [Google Auth Platform](https://console.cloud.google.com/auth/overview), alla voce «Audience», premi «Publish app». Se il pulsante resta spento, l'app può restare in prova: aggiungi in «Test users» l'account di ogni persona. In prova l'autorizzazione dura sette giorni. Il portale avvisa un giorno prima, e per rinnovarla basta riaprire `Collega Google Health.cmd` e premere Invio.

Per aggiungere un'altra persona riapri lo stesso programma, scegli chi è e autorizza il suo profilo. Con Withings o un progetto «External» premi Invio per usare gli stessi codici. Con un progetto «Personal» scrivi N e metti i codici del suo. I collegamenti degli altri non cambiano, e ognuno ha le misure nella propria pagina.

In **Impostazioni**, **Salute**, scegli per ogni persona che cosa leggere e ogni quanto. Da lì puoi anche mettere in pausa un collegamento o scollegarlo: in quel caso spariscono dal portale anche le sue misure. Se due collegamenti misurano la stessa cosa, le misure non si sommano. Di solito vale Withings, e Google Health riempie solo i giorni o le notti che mancano. Nella pagina **Salute**, per ogni gruppo di misure, puoi invertire l'ordine o usare una fonte sola.

Le misure sono stime degli apparecchi, non esami medici, e non arrivano agli agenti né alle esportazioni. Per togliere codici e permesso dal PC, nella cartella `portale` esegui `.venv\Scripts\python pc\withings.py scollega` oppure `.venv\Scripts\python pc\google_salute.py scollega`.

Chi ha un conto mySES può ricevere da lì le fatture nuove e i consumi di tutto lo stabile, di solito una volta alla settimana. Apri `portale/Collega mySES.cmd` e scrivi e-mail e password: restano in Gestione credenziali di Windows. Serve Google Chrome. Al primo giro il programma scarica [agent-browser](https://www.npmjs.com/package/agent-browser), in una versione fissa di cui controlla l'impronta. Se l'accesso viene rifiutato si ferma e non riprova da solo. Per togliere tutto, nella cartella `portale` esegui `.venv\Scripts\python pc\myses.py scollega`.

I collegamenti della casa sono tutti facoltativi. In **Impostazioni**, **Casa**, li metti in pausa, scegli ogni quanto leggere o li scolleghi. «Scollega» toglie la credenziale dal PC e lascia nel portale i dati già letti. Se non dividi spese con nessuno, da lì puoi anche togliere «Spese della casa» dal menu.

Chi abita nell'altro appartamento può vedere le spese in comune in un sito separato, che parte spento:

1. In `portale/deploy/.env` scrivi `CASA_VETRINA=/vetrina`, `CASA_OSPITE=/ospite` e `CASA_PUBBLICO=` con l'indirizzo del sito, per esempio `http://casa.localhost:8413`.
2. Nella cartella `portale` esegui `docker compose -f deploy/compose.yml --profile ospite up -d --build portale ospite ospite_porta`. Il sito risponde solo su `127.0.0.1:8413`.
3. Nel portale apri **Spese della casa**, poi **Accesso**, e crea l'invito. Il link vale tre giorni e una volta sola.

Per aprirlo anche dagli altri dispositivi della rete di casa o da una tua VPN, in `portale/deploy/.env` scrivi `CASA_RETE=` con l'indirizzo fisso di questo PC, `CASA_CADDY=Caddyfile.ospite-rete` e `CASA_PUBBLICO=https://` seguito dallo stesso indirizzo e da `:8413`. Il sito risponde allora solo in HTTPS, con un certificato locale da installare sui dispositivi di chi lo usa. Nel firewall di Windows permetti la porta 8413 solo alla rete di casa e alla VPN. Non aprirla mai su internet.

Accessi e password di questo sito non sono nelle copie di sicurezza: dopo un ripristino crei un invito nuovo.

## Le prove

Usano solo documenti inventati e cartelle temporanee.

```sh
cd scansione && .venv/Scripts/python -m pytest -q test
cd ../portale && .venv/Scripts/python -m pytest -q test
```

I file `prova_*.py` e `benchmark.py` usano il modello vero e quindi la scheda video; `vivo_*.py` vuole un portale di prova acceso.

## Nomi e cartelle diversi

Tutto si cambia con le variabili d'ambiente di Windows, da impostare prima di accendere i programmi. Quello che non imposti resta com'è.

| Variabile | A che cosa serve | Valore di partenza |
|---|---|---|
| `ARCHIVIO_CARTELLA` | Cartella dei documenti | `OneDrive/Archivio360` |
| `COPIE_ONEDRIVE` | Cartella delle copie cifrate | `OneDrive/Portale Archivio360` |
| `SCANSIONI_CARTELLA` | Cartella di lavoro dello scanner | `scansione` |
| `OIDC_UTENTE` | Nome utente del proprietario in Pocket ID | `proprietario` |
| `CODICE_SEPARATORE` | Codice QR dei fogli separatori | `ARCHIVIO360-NUOVO-DOCUMENTO` |
