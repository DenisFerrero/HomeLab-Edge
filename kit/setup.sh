#!/usr/bin/env bash
# homelab-edge kit 1.3.0 - prepara o aggiorna Traefik, Authelia e lldap in produzione:
#   1. genera segreti e configurazione di Authelia (data/prod) dalle dichiarazioni dei servizi e dal .env;
#   2. avvia lldap e crea i gruppi dei servizi;
#   3. se nel .env ci sono FIRST_ADMIN_USER e FIRST_ADMIN_EMAIL, crea il primo amministratore (in tutti i gruppi dei
#      servizi e in USERS_ADMIN_GROUP) e chiede la sua password (vuota = la imposterà con "Reimposta la password?");
#   4. avvia o riavvia Traefik, Authelia, lldap e il backup.
# Da rilanciare dopo ogni modifica ai servizi o al .env: segreti, utenti, passkey e gruppi esistenti restano.
#
# Variabili (facoltative):
#   EDGE_ENV_FILE       impostazioni (predefinito: ../.env rispetto a questa cartella)
#   EDGE_COMPOSE_FILE   compose che include compose.edge.yml (predefinito: ../docker-compose.yml)
# Vedi docs/installazione.md e docs/standalone.md.
set -euo pipefail

KIT="$(cd "$(dirname "$0")" && pwd)"
export EDGE_ENV_FILE="${EDGE_ENV_FILE:-$KIT/../.env}"
EDGE_COMPOSE_FILE="${EDGE_COMPOSE_FILE:-$KIT/../docker-compose.yml}"
PY="$(command -v python3 || command -v python)"

if [[ ! -f "$EDGE_ENV_FILE" ]]; then
  echo "Manca $EDGE_ENV_FILE: copia .env.example e compilalo." >&2
  exit 1
fi
# Impostazioni lette da edge.py, con i suoi predefiniti (il .env non si legge con "source").
get() { "$PY" "$KIT/edge.py" get "$@"; }
if [[ "$(get EDGE_EXTERNAL false)" == "true" ]]; then
  echo "EDGE_EXTERNAL=true: Traefik, Authelia e lldap sono quelli di homelab-edge. Aggiungi il servizio lì" >&2
  echo "(docs/aggiungere-un-servizio.md) e lancia il suo kit/setup.sh." >&2
  exit 1
fi
COMPOSE=(docker compose -f "$EDGE_COMPOSE_FILE" --env-file "$EDGE_ENV_FILE" --profile standalone)

"$PY" "$KIT/edge.py" config
mkdir -p "$KIT/data/prod/letsencrypt"
backups="$(get EDGE_BACKUP_DIR ./backups)"
[[ "$backups" == /* ]] || backups="$KIT/$backups"
mkdir -p "$backups"
# lldap gira come LLDAP_UID: la sua cartella deve essere sua.
chown -R "$(get LLDAP_UID 1000):$(get LLDAP_GID 1000)" "$KIT/data/prod/lldap" 2>/dev/null || true

echo "Avvio lldap..."
"${COMPOSE[@]}" up -d lldap

users=()
password_args=()
admin_user="$(get FIRST_ADMIN_USER)"
admin_email="$(get FIRST_ADMIN_EMAIL)"
if [[ -n "$admin_user" && -n "$admin_email" ]]; then
  groups="$("$PY" "$KIT/edge.py" all-groups)"
  users+=(--user "$admin_user:$admin_email:$(get FIRST_ADMIN_NAME "$admin_user"):$groups")
  if [[ -t 0 ]]; then
    read -r -s -p "Password per $admin_user (invio per impostarla dopo via email): " password
    echo
    if [[ -n "$password" ]]; then
      password_args=(--password "$password" --container "$("${COMPOSE[@]}" ps -q lldap)")
    fi
  fi
fi

# lldap è pubblicato solo su 127.0.0.1:17170 del server.
"$PY" "$KIT/edge.py" groups --url http://127.0.0.1:17170 "${users[@]}" "${password_args[@]}"

"${COMPOSE[@]}" up -d traefik authelia lldap edge-backup
# Authelia già avviata: rilegge la configurazione.
"${COMPOSE[@]}" restart authelia >/dev/null

echo
echo "Accesso pronto:"
echo "  accesso:           https://$(get AUTH_HOST)"
echo "  utenti e gruppi:   https://$(get USERS_HOST) (gruppo $(get USERS_ADMIN_GROUP))"
echo "  segreti dei client da dare ai servizi:"
"$PY" "$KIT/edge.py" secrets
