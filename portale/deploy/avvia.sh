#!/bin/sh
# Prima messa in servizio. Si può ripetere: crea solo le chiavi che mancano.  sh deploy/avvia.sh [--invito]
set -e
cd "$(dirname "$0")"
export MSYS_NO_PATHCONV=1
# Con l'invito Paperless accetta il primo ingresso. Si richiude da solo al prossimo avvio normale.
[ "${1:-}" != --invito ] || export PAPERLESS_PRIMO_INGRESSO=true
mkdir -p ../segreti ../dati/copie
for f in db_password paperless_secret paperless_admin_password pocketid_cifratura pocketid_api sessione chiave_pc copie; do
  [ -s "../segreti/$f" ] || head -c 32 /dev/urandom | base64 | tr -d '\n' > "../segreti/$f"
done
# Questi li riempiono i due programmi qui sotto, ma Docker li vuole già presenti.
for f in gettone_portale gettone_agente gettone_agente_medico oidc_portale_id oidc_portale_segreto; do [ -e "../segreti/$f" ] || : > "../segreti/$f"; done
[ -s ../segreti/paperless_oidc ] || printf '{}' > ../segreti/paperless_oidc
P=${PORTALE_PUBBLICO:-http://portale.localhost:8411} D=${PAPERLESS_PUBBLICO:-http://documenti.localhost:8410} O=${OIDC_INDIRIZZO:-http://chiave.localhost:8412}
S=$(cd ../segreti && (pwd -W 2>/dev/null || pwd))
C="docker compose -f compose.yml"
esegui() { $C run --rm --no-deps -T --user 0 --cap-add DAC_OVERRIDE -v "$S:/segreti" portale python "$@"; }
$C build -q portale
$C -f avvio.yml up -d pocketid paperless
until $C exec -T paperless curl -fs -o /dev/null http://localhost:8000/accounts/login/ -L --max-redirs 0 || [ $? -eq 47 ]; do sleep 2; done
esegui predisponi.py http://paperless:8000 /segreti /dati/portale.db
$C run --rm --no-deps -T --user 0 portale chown -R 10001 /dati 2>/dev/null || $C run --rm --no-deps -T --user 0 --cap-add CHOWN portale chown -R 10001 /dati
esegui predisponi_accesso.py http://pocketid:1411 /segreti "$P" "$D" "$O" $1
$C build -q copie
$C up -d --wait --force-recreate pocketid paperless portale mcp caddy copie
