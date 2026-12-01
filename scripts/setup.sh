#!/usr/bin/env bash
# Prepara o aggiorna homelab-edge in produzione:
#   1. genera segreti e configurazione di Authelia (data/prod) da services.toml e .env;
#   2. avvia lldap e crea i gruppi dei servizi;
#   3. se in .env ci sono FIRST_ADMIN_USER e FIRST_ADMIN_EMAIL, crea il primo amministratore (in tutti i gruppi dei
#      servizi e in lldap_admin) e chiede la sua password (vuota = la imposterà con "Reimposta la password?");
#   4. avvia o riavvia tutto (Traefik, Authelia, lldap, backup).
# Da rilanciare dopo ogni modifica a services.toml o .env: segreti, utenti, passkey e gruppi esistenti restano.
# Vedi docs/installazione.md.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/docker-compose.yml" --env-file "$ROOT/.env")
PY="$(command -v python3 || command -v python)"

if [[ ! -f "$ROOT/.env" ]]; then
  echo "Manca $ROOT/.env: copia .env.example in .env e compilalo." >&2
  exit 1
fi
set -a
# shellcheck disable=SC1091
source "$ROOT/.env"
set +a

"$PY" "$ROOT/scripts/edge.py" config
mkdir -p "$ROOT/data/prod/letsencrypt" "${BACKUP_DIR:-$ROOT/backups}"
# lldap gira come LLDAP_UID: la sua cartella deve essere sua.
chown -R "${LLDAP_UID:-1000}:${LLDAP_GID:-1000}" "$ROOT/data/prod/lldap" 2>/dev/null || true

echo "Avvio lldap..."
"${COMPOSE[@]}" up -d lldap

users=()
password_args=()
if [[ -n "${FIRST_ADMIN_USER:-}" && -n "${FIRST_ADMIN_EMAIL:-}" ]]; then
  all_groups="$("$PY" -c '
import sys, tomllib
services = tomllib.load(open(sys.argv[1], "rb")).get("services", {})
groups = []
for sid, spec in services.items():
    groups.append(spec.get("group", sid))
    if spec.get("admin_group", sid + "-admin"):
        groups.append(spec.get("admin_group", sid + "-admin"))
print(",".join(groups + ["lldap_admin"]))
' "$ROOT/services.toml")"
  users+=(--user "$FIRST_ADMIN_USER:$FIRST_ADMIN_EMAIL:${FIRST_ADMIN_NAME:-$FIRST_ADMIN_USER}:$all_groups")
  if [[ -t 0 ]]; then
    read -r -s -p "Password per $FIRST_ADMIN_USER (invio per impostarla dopo via email): " password
    echo
    if [[ -n "$password" ]]; then
      password_args=(--password "$password" --container "$("${COMPOSE[@]}" ps -q lldap)")
    fi
  fi
fi

# lldap è pubblicato solo su 127.0.0.1:17170 del server.
"$PY" "$ROOT/scripts/edge.py" groups --url http://127.0.0.1:17170 "${users[@]}" "${password_args[@]}"

"${COMPOSE[@]}" up -d
# Authelia già avviata: rilegge la configurazione.
"${COMPOSE[@]}" restart authelia >/dev/null

echo
echo "homelab-edge pronto:"
echo "  accesso:           https://${AUTH_HOST:-auth.$BASE_DOMAIN}"
echo "  utenti e gruppi:   https://${USERS_HOST:-utenti.$BASE_DOMAIN} (gruppo ${USERS_ADMIN_GROUP:-lldap_admin})"
echo "  segreti dei client da dare ai servizi:"
"$PY" "$ROOT/scripts/edge.py" secrets
