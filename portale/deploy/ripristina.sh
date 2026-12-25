#!/bin/sh
# Ricostruisce tutto il portale dall'ultima copia, in contenitori nuovi. Vedi RIPRISTINO.md.
#   sh deploy/ripristina.sh [nome del progetto]
set -eu
cd "$(dirname "$0")"
[ -s ../segreti/copie ] || { echo "Manca la password delle copie in segreti/copie"; exit 1; }
if [ ! -s ../segreti/db_password ]; then
  # Compose vuole tutti i file delle chiavi: prima si riprendono dalla copia.
  docker build -q -t archivio360-copie:prova -f Dockerfile.copie . >/dev/null
  MSYS_NO_PATHCONV=1 docker run --rm -v "$(cd .. && (pwd -W 2>/dev/null || pwd)):/p" -e RESTIC_REPOSITORY=/p/dati/copie -e RESTIC_PASSWORD_FILE=/p/segreti/copie \
    --entrypoint sh archivio360-copie:prova -c 'restic restore -q --no-lock latest --include /segreti --target /tmp/r && cp -n /tmp/r/segreti/* /p/segreti/'
fi
C="docker compose -p ${1:-archivio360} -f compose.yml"
$C build -q portale copie
$C up -d --wait db
$C run --rm -T ripristino
$C up -d
