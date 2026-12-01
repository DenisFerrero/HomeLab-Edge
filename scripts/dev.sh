#!/usr/bin/env bash
# Ambiente di sviluppo: genera la configurazione in data/dev, avvia lldap, Authelia e Mailpit e crea i gruppi dei
# servizi e gli utenti di prova. Si può rilanciare (es. dopo aver cambiato services.toml): segreti e utenti restano.
#
# Utenti (password "travelplanner-dev"):
#   amministratore  admin@travelplanner.local   tutti i gruppi dei servizi e lldap_admin
#   bea             bea-42499@example.com       solo travel-planner (non entra in Immich)
#   ospite          ospite@travelplanner.local  nessun gruppo: Authelia non lo fa entrare in nessun servizio
# Authelia: https://127.0.0.1:9091 (certificato autofirmato: data/dev/secrets/tls.crt); lldap: http://localhost:17170;
# email (codici per registrare le passkey): http://localhost:8025. Vedi docs/sviluppo.md.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/docker-compose.dev.yml")
PY="$(command -v python3 || command -v python)"
PASSWORD="travelplanner-dev"

"$PY" "$ROOT/scripts/edge.py" config --dev
"${COMPOSE[@]}" up -d lldap mailpit authelia

# Gruppi di tutti i servizi: l'amministratore li riceve tutti, più lldap_admin (gestione di utenti e gruppi).
all_groups="$("$PY" - "$ROOT/services.toml" <<'PY'
import sys, tomllib
services = tomllib.load(open(sys.argv[1], "rb")).get("services", {})
groups = []
for sid, spec in services.items():
    groups.append(spec.get("group", sid))
    admin = spec.get("admin_group", f"{sid}-admin")
    if admin:
        groups.append(admin)
print(",".join(groups + ["lldap_admin"]))
PY
)"

"$PY" "$ROOT/scripts/edge.py" groups --dev --url http://127.0.0.1:17170 \
  --user "amministratore:admin@travelplanner.local:Admin Viaggi:$all_groups" \
  --user "bea:bea-42499@example.com:Bea Bianchi:travel-planner" \
  --user "ospite:ospite@travelplanner.local:Ospite Senzagruppo:" \
  --password "$PASSWORD" --container "$("${COMPOSE[@]}" ps -q lldap)"

# Authelia rilegge la configurazione appena generata.
"${COMPOSE[@]}" restart authelia >/dev/null
for _ in $(seq 1 30); do
  if curl -fsSk https://127.0.0.1:9091/api/health >/dev/null 2>&1; then
    echo
    echo "Authelia pronta: https://127.0.0.1:9091 (certificato: $ROOT/data/dev/secrets/tls.crt)"
    echo "lldap: http://localhost:17170 (admin / $(cat "$ROOT/data/dev/secrets/lldap_admin_password")); email: http://localhost:${DEV_MAILPIT_PORT:-8025}"
    "$PY" "$ROOT/scripts/edge.py" secrets --dev
    exit 0
  fi
  sleep 2
done
echo "Authelia non risponde: ${COMPOSE[*]} logs authelia" >&2
exit 1
