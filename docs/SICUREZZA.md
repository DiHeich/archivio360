# Sicurezza

## Segnalare un problema

Usa «Report a vulnerability» nella scheda Security del repository. Non aprire una issue pubblica e non allegare documenti veri.

## Prima di ogni caricamento

- `segreti/`, `dati/`, documenti, registri, `famiglia.json` e `animali.json` sono ignorati da Git.
- Il codice viene copiato qui da un elenco di file ammessi: un file nuovo resta fuori finché qualcuno non lo aggiunge.
- File e cronologia vengono confrontati con i valori veri dell'archivio (nomi, mittenti, importi, numeri) e con le chiavi in uso. Se uno compare, il caricamento si ferma.
- Esempi, prove e schermate usano solo persone, ditte e numeri inventati.
