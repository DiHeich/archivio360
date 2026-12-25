# Regole fiscali: aggiornamento annuale

Un file JSON per periodo fiscale (`2025.json`, `2026.json`). Le dichiarazioni le prepara Claude; il modello locale marca solo i documenti.

## Quando
A febbraio o marzo, quando il Cantone pubblica istruzioni, tabella deduzioni e programma eTax dell'anno precedente.

## Come
1. Copiare il file dell'anno prima, cambiare `anno`, riportare `versione` a 1. Non toccare il file dell'anno vecchio, salvo correzioni (in quel caso alzare `versione`).
2. Aprire la pagina ufficiale <https://www4.ti.ch/dfe/dc/dichiarazione/istruzioni-pf/istr-pf-attuale> e controllare che l'anno sia quello giusto. Leggere tabella deduzioni, istruzioni e moduli 2, 4, 5, 6 e 7.
3. Leggere il decreto cantonale annuale sull'imposizione delle persone fisiche e la guida federale 2a dell'anno.
4. Per ogni voce aggiornare `limiti`, `fonti`, `stato` e `da_verificare`. Mantenere `nome` identico; aggiungere una voce solo se nasce una nuova deduzione o un nuovo reddito.
5. Risolvere le voci "da verificare".
6. Riprovare la marcatura su documenti già classificati e controllare le differenze.

## Anno fiscale di un documento
- Certificati e attestati: periodo a cui si riferiscono. Il certificato di salario 2025 emesso a gennaio 2026 vale 2025.
- Fatture di manutenzione e mediche: anno di **pagamento**. Una fattura di dicembre 2025 pagata a gennaio 2026 vale 2026. Se il pagamento non si vede, `anno_fiscale` va confermato.
- Conti, titoli e debiti: situazione al 31 dicembre.

Fonti: [prassi immobili 2024](https://www4.ti.ch/fileadmin/DFE/DC/DOC-PRASSI/2024-04_Deduzione_proventi_sostanza_immobiliare_privata_21.05.2024.pdf), [circolare 9/2023](https://m4.ti.ch/fileadmin/DFE/DC/DOC-CIRC/2023-9_Deduzioni_malattia-infortunio-disabilita-Ultima_versione.pdf).

## eTax 2025
- Importa i dati da una dichiarazione eTax 2024 o 2025 già salvata (il file 2025 ha estensione `.tipf2025`). La guida non descrive l'importazione di attestati bancari elettronici, certificati di salario o CSV: gli importi vanno inseriti a mano.
- Allegati: PDF, JPG, JPEG, PNG. La guida indica 35 MB in totale, le FAQ 100 MB: restare sotto 35 MB.
- L'invio elettronico è possibile **una sola volta**. Servono numero di registro e password del Modulo 1. Inviare solo dopo l'approvazione dell'utente.

Fonti: [guida eTax 2025](https://www4.ti.ch/fileadmin/DFE/DC/DOC-IPF/2025/Guida_al_programma-2025.pdf), [FAQ eTax](https://www4.ti.ch/dfe/dc/dichiarazione/dichiarazione-elettronica/faq-etax-pf).
