#!/bin/sh
# Chiude la prova: mette via dati e chiavi di prova e prepara un portale vuoto con chiavi nuove.
#   sh deploy/dai_finti_ai_veri.sh SI
set -eu
cd "$(dirname "$0")/.."
[ "${1:-}" = SI ] || { echo "Toglie il portale di prova con i documenti inventati. Per procedere aggiungi SI"; exit 1; }
C="docker compose -f deploy/compose.yml"
# Si va avanti solo se nel portale ci sono esclusivamente documenti inventati.
if [ -n "$($C ps -q portale 2>/dev/null)" ]; then
  veri=$($C exec -T portale python -c "import sqlite3; print(sqlite3.connect('/dati/portale.db').execute(\"SELECT count(*) FROM documento WHERE coalesce(riassunto,'') NOT LIKE '%documento inventato%' COLLATE NOCASE\").fetchone()[0])" | tr -d '\r')
  [ "$veri" = 0 ] || { echo "Ci sono $veri documenti che non sembrano inventati: mi fermo"; exit 1; }
else
  echo "Il portale di prova deve essere acceso per controllarne il contenuto"; exit 1
fi
via="prova-$(date +%Y%m%d-%H%M%S)"
mkdir -p "dati-prove/$via"
$C down -v
mv dati "dati-prove/$via/dati"
mv segreti "dati-prove/$via/segreti"
sh deploy/avvia.sh --invito
