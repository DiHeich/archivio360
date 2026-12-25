# Ripartire da zero con il portale

Serve: un PC Windows con Docker Desktop, questa cartella di OneDrive e la **password delle copie**, che sta nel tuo gestore di password. Senza quella password le copie non si aprono.

1. Estrai lo zip più recente della cartella `programma`, per esempio in `C:\\archivio360`.
2. Copia la cartella `copie` di OneDrive (se ce n'è anche una `copie-…`, prendi quella con i file più recenti in `snapshots`) in `portale\\dati\\copie`.
3. Crea il file `portale\\segreti\\copie` con dentro solo la password.
4. Da Git Bash, nella cartella `portale`: `sh deploy/ripristina.sh`

5. Installa Python 3.13 e Tesseract, con la lingua italiana. Poi, da PowerShell nella cartella `portale`, prepara i programmi del PC:

   ```powershell
   py -3.13 -m venv .venv
   .venv\Scripts\python -m pip install -r pc\requisiti.txt
   py -3.13 -m venv ..\scansione\.venv
   ..\scansione\.venv\Scripts\python -m pip install -r pc\requisiti-scansione.txt
   powershell -ExecutionPolicy Bypass -File pc\installa.ps1
   ```

6. Apri «Portale Archivio360» dal desktop. Da qui ripartono anche le copie su OneDrive. Per usare di nuovo il modello locale segui `scansione\MOTORE.md`.

Se il comando del punto 4 si ferma a metà, rilancialo: riprende da solo. Se dice che i dati non sono vuoti, non ha toccato niente: vuol dire che su quel PC c'è già un portale con dei documenti.

Il comando rimette le altre chiavi, i documenti, i dati, le YubiKey registrate e le scansioni originali, in `scansione\originali`. Provato con 500 documenti inventati.

I PDF originali non dipendono da queste copie: stanno in chiaro in `Archivio360`, su OneDrive.
