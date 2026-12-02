#!/usr/bin/env bash
# homelab-edge kit 1.3.0 - ripristina un backup di Authelia e lldap (archivio edge-AAAAMMGG-HHMMSS.tar.gz di backup.sh).
#   restore.sh <archivio>
# Ferma Authelia e lldap, sposta i dati attuali in data/prod.prima-del-ripristino-<data> (non cancella niente),
# estrae l'archivio in data/prod, rigenera la configurazione (che dipende anche dal .env attuale) e riavvia.
# Serve anche per passare da standalone a homelab-edge e viceversa: docs/standalone.md.
#
# Variabili come setup.sh: EDGE_ENV_FILE, EDGE_COMPOSE_FILE.
set -euo pipefail

KIT="$(cd "$(dirname "$0")" && pwd)"
export EDGE_ENV_FILE="${EDGE_ENV_FILE:-$KIT/../.env}"
EDGE_COMPOSE_FILE="${EDGE_COMPOSE_FILE:-$KIT/../docker-compose.yml}"
PY="$(command -v python3 || command -v python)"
COMPOSE=(docker compose -f "$EDGE_COMPOSE_FILE" --env-file "$EDGE_ENV_FILE" --profile standalone)

archive="${1:-}"
if [[ -z "$archive" || ! -f "$archive" ]]; then
  echo "Uso: $0 <archivio edge-*.tar.gz>" >&2
  exit 1
fi
archive="$(cd "$(dirname "$archive")" && pwd)/$(basename "$archive")"
tar -tzf "$archive" | grep -q '^\./secrets/storage_encryption_key$' || {
  echo "$archive non sembra un backup di homelab-edge (manca secrets/storage_encryption_key)." >&2
  exit 1
}

"${COMPOSE[@]}" stop authelia lldap

data="$KIT/data/prod"
if [[ -d "$data" ]]; then
  old="$KIT/data/prod.prima-del-ripristino-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$old"
  # I certificati di Let's Encrypt non sono nel backup: restano dove sono.
  for item in authelia lldap secrets; do
    if [[ -e "$data/$item" ]]; then mv "$data/$item" "$old/"; fi
  done
  echo "Dati precedenti spostati in $old"
fi
mkdir -p "$data"
tar -xzf "$archive" -C "$data"
chown -R "$("$PY" "$KIT/edge.py" get LLDAP_UID 1000):$("$PY" "$KIT/edge.py" get LLDAP_GID 1000)" "$data/lldap" 2>/dev/null || true

# Configurazione rigenerata con i segreti ripristinati (indirizzi e servizi dal .env attuale).
"$PY" "$KIT/edge.py" config
"${COMPOSE[@]}" up -d lldap authelia
echo "Ripristino completato. Controllare: ${COMPOSE[*]} logs authelia lldap"
