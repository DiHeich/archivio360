#!/bin/sh
# Copie cifrate dell'intero portale.  copie ogni_giorno | adesso | ripristina
set -eu
export PGPASSWORD="$(cat /run/secrets/db_password)" PGHOST=db PGUSER=paperless

adesso() {
  restic cat config >/dev/null 2>&1 || restic init
  # Se il PC si è spento durante una copia resta un blocco: toglie solo quelli abbandonati.
  restic unlock -q
  rm -rf /lavoro/*
  # I database si copiano con i loro strumenti: il file vivo potrebbe essere a metà di una scrittura.
  pg_dump -Fc paperless > /lavoro/paperless.dump
  for db in portale/portale.db pocketid/pocket-id.db; do
    [ -f "/dati/$db" ] || { echo "manca $db"; exit 1; }
    sqlite3 "file:/dati/$db?mode=ro" ".backup /lavoro/$(basename "$db")"
    [ "$(sqlite3 "/lavoro/$(basename "$db")" 'PRAGMA integrity_check')" = ok ] || { echo "$db rovinato"; exit 1; }
  done
  # Le chiavi servono per ripartire da zero. La password delle copie resta fuori: sta nel gestore di password.
  restic backup -q --host portale --exclude '/dati/portale/*.db*' --exclude '/dati/pocketid/*.db*' --exclude /segreti/copie --exclude '/dati/paperless_dati/log' /lavoro /dati /segreti
  # Una copia senza uno di questi file non serve a niente: meglio saperlo subito.
  restic ls latest /lavoro > /tmp/elenco
  for f in paperless.dump portale.db pocket-id.db; do grep -q "/lavoro/$f$" /tmp/elenco || { echo "nella copia manca $f"; exit 1; }; done
  restic forget -q --host portale --group-by host --keep-daily 14 --keep-weekly 8 --keep-monthly 24 --prune
  # Ogni giorno rilegge davvero un trentesimo dei dati: in un mese passano tutti.
  restic check -q --read-data-subset="$(( $(date +%s) / 86400 % 30 + 1 ))/30"
  echo "copia riuscita"
}

ripristina() {
  # Si parte solo da zero, oppure da un ripristino interrotto, che lascia il segno e si può rifare.
  segno=/nuovo/portale/.ripristino_a_meta
  if [ ! -f "$segno" ]; then
    for v in paperless_dati paperless_media pocketid portale; do
      [ -z "$(ls -A "/nuovo/$v")" ] || { echo "$v non è vuoto: ripristino annullato, non ho toccato niente"; exit 1; }
    done
    [ "$(psql -tAc "select count(*) from information_schema.tables where table_schema='public'" paperless)" = 0 ] || { echo "il database non è vuoto: ripristino annullato, non ho toccato niente"; exit 1; }
  fi
  restic restore -q --no-lock latest --target /lavoro
  touch "$segno"
  pg_restore --clean --if-exists --no-owner --single-transaction --exit-on-error -d paperless /lavoro/lavoro/paperless.dump
  for v in paperless_dati paperless_media pocketid portale; do cp -a "/lavoro/dati/$v/." "/nuovo/$v/"; done
  # Le scansioni come sono uscite dallo scanner. Quelle già sul PC non si toccano; le copie vecchie non le hanno.
  if [ -d /lavoro/dati/originali ]; then
    (cd /lavoro/dati/originali && find . -type f) | while IFS= read -r f; do
      [ -e "/nuovo/originali/$f" ] && continue
      mkdir -p "$(dirname "/nuovo/originali/$f")" && cp "/lavoro/dati/originali/$f" "/nuovo/originali/$f" && touch -r "/lavoro/dati/originali/$f" "/nuovo/originali/$f" || { echo "scansione non ripristinata: $f"; exit 1; }
    done
  fi
  cp /lavoro/lavoro/portale.db /nuovo/portale/
  chown "$(stat -c %u:%g /nuovo/portale)" /nuovo/portale/portale.db
  cp /lavoro/lavoro/pocket-id.db /nuovo/pocketid/
  chown "$(stat -c %u:%g /nuovo/pocketid)" /nuovo/pocketid/pocket-id.db
  rm "$segno"
  echo "ripristino riuscito"
}

case "$1" in
  adesso|ripristina) "$1" ;;
  ogni_giorno)
    while :; do
      # Il PC non è sempre acceso: la copia parte appena l'ultima riuscita ha più di 20 ore.
      sleep 600
      if [ -z "$(find /copie/.ultima -mmin -1200 2>/dev/null)" ]; then
        copie adesso && date +%FT%T%z > /copie/.ultima || echo "COPIA NON RIUSCITA"
      fi
    done ;;
esac
