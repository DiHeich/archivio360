# Il modello locale e chi lo usa

Cartella `motore`: `llama/llama-server.exe` (llama.cpp b13588, CUDA 13.5) e `modelli/` (Qwen4-35B-A3B UD-IQ4_XS in due file, più
`mmproj-F16.gguf` per le immagini). Non spostare né rinominare nulla: i percorsi sono in `archivia.py`.

**Un motore solo, condiviso da archivio e portale.** Due copie insieme non stanno nella scheda video (16 GB).

- **Come collegarsi.** Chiamare `archivia.avvia_motore()` prima di ogni richiesta: restituisce `{url, chiave, pid}` del motore già
  acceso, oppure lo accende (circa 10 secondi). Due programmi che lo chiamano insieme ottengono lo stesso motore.
  Non avviare mai `llama-server.exe` in altro modo.
- **`.motore.json`** contiene gli stessi dati. Può essere vecchio dopo un riavvio del PC: per questo si passa da `avvia_motore()`,
  che lo verifica. La chiave dà accesso al modello: non va mai mandata al browser, nei registri o fuori dal PC.
- **API.** Compatibile OpenAI, `POST {url}/v1/chat/completions` con `Authorization: Bearer {chiave}`. Accetta immagini, `tools` e
  schemi JSON. Contesto 32768 token, una richiesta per volta: le altre aspettano in coda.
- **Pausa.** Dopo 10 minuti senza richieste libera la scheda video, e si risveglia da solo alla richiesta seguente. Il processo
  resta acceso anche quando il programma che l'ha avviato si chiude. Nessuno lo spegne, perché l'altro potrebbe usarlo.
- **Precedenza alle scansioni.** Il portale aspetta finché `ingresso` contiene file, e tiene corte le sue richieste:
  l'archiviazione rinuncia dopo 300 secondi di coda, lascia il file in `ingresso` e riprova.
- **Registro** in `motore.log`, riscritto a ogni accensione.

## Impostazioni e velocità

Le opzioni stanno in `OPZIONI_MOTORE` di `archivia.py`. Misure del 22.12.2026, con il PC occupato: `--moe-cache-fit` e `--threads 8`
portano la lettura di un documento da 20 a 13 secondi. `--ubatch-size` più grande cambia poco, `--spec-type draft-mtp` rallenta.
Il modello tiene circa 16 GB in RAM: se altri programmi la riempiono, può rallentare. Un motore già acceso conserva le vecchie opzioni finché non viene riavviato.

## Esempi presi dall'archivio

Prima di leggere un documento, `simili()` cerca nell'archivio fino a quattro documenti che gli somigliano, solo tra quelli letti da Claude e non da
verificare, e li passa al modello come esempio per tipo, cartella, persone e imposte. Il confronto è sulle parole, senza altri modelli.
Più documenti controllati ci sono, più gli esempi aiutano. Costano circa 12 secondi in più per documento.
