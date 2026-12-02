#!/usr/bin/env bash
# homelab-edge - ambiente di sviluppo comune a tutti i progetti: genera la configurazione in data/dev, avvia lldap,
# Authelia e Mailpit e crea i gruppi dei servizi e gli utenti di prova. Servizi: quelli di services.toml, compresi i
# progetti clonati accanto a homelab-edge (gli altri si saltano). Si può rilanciare (es. dopo aver clonato un altro
# progetto o cambiato una dichiarazione): segreti, utenti e passkey restano.
#
# Utenti (password DEV_PASSWORD, predefinita "travelplanner-dev"):
#   amministratore  admin@travelplanner.local   tutti i gruppi dei servizi e lldap_admin
#   bea             bea-42499@example.com       i gruppi di accesso dei servizi, nessun gruppo di amministratori
#   ospite          ospite@travelplanner.local  nessun gruppo: Authelia non lo fa entrare in nessun servizio
# Authelia: https://127.0.0.1:9091 (certificato autofirmato: data/dev/secrets/tls.crt); lldap: http://localhost:17170;
# email (codici per registrare le passkey): http://localhost:8026 (EDGE_MAILPIT_PORT).
#
# Impostazioni (facoltative, per EDGE_SERVICES): ../.env rispetto a questa cartella.
# Variabili (facoltative):
#   DEV_POLICY          one_factor (predefinito) o two_factor, per provare le passkey: docs/sviluppo.md
set -euo pipefail

KIT="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="$KIT/../.env"
PY="$(command -v python3 || command -v python)"
PASSWORD="${DEV_PASSWORD:-travelplanner-dev}"
COMPOSE=(docker compose -f "$KIT/../docker-compose.dev.yml")
if [[ -f "$ENV_FILE" ]]; then
  COMPOSE+=(--env-file "$ENV_FILE")
fi

"$PY" "$KIT/edge.py" config --dev
"${COMPOSE[@]}" up -d lldap edge-mailpit authelia

"$PY" "$KIT/edge.py" groups --dev --url http://127.0.0.1:17170 \
  --user "amministratore:admin@travelplanner.local:Admin Viaggi:$("$PY" "$KIT/edge.py" all-groups --dev)" \
  --user "bea:bea-42499@example.com:Bea Bianchi:$("$PY" "$KIT/edge.py" all-groups --dev --users)" \
  --user "ospite:ospite@travelplanner.local:Ospite Senzagruppo:" \
  --password "$PASSWORD" --container "$("${COMPOSE[@]}" ps -q lldap)"

# Authelia rilegge la configurazione appena generata.
"${COMPOSE[@]}" restart authelia >/dev/null
for _ in $(seq 1 30); do
  if curl -fsSk https://127.0.0.1:9091/api/health >/dev/null 2>&1; then
    echo
    echo "Authelia pronta: https://127.0.0.1:9091 (certificato: $KIT/data/dev/secrets/tls.crt)"
    echo "lldap: http://localhost:17170 (admin / $(cat "$KIT/data/dev/secrets/lldap_admin_password")); email: http://localhost:${EDGE_MAILPIT_PORT:-8026}"
    "$PY" "$KIT/edge.py" secrets --dev
    exit 0
  fi
  sleep 2
done
echo "Authelia non risponde: ${COMPOSE[*]} logs authelia" >&2
exit 1
