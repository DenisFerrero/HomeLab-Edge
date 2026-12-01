#!/bin/sh
# Backup notturno di Authelia e lldap (gira nel container "edge-backup", immagine python:alpine, senza rete).
#   backup.sh       resta in attesa e fa il backup ogni giorno alle BACKUP_HOUR
#   backup.sh now   fa subito un backup ed esce
# Archivio /backups/edge-AAAAMMGG-HHMMSS.tar.gz con:
#   authelia/db.sqlite3   sessioni, passkey, identificativi degli utenti per i servizi (copia coerente, API di SQLite)
#   lldap/users.db        utenti, gruppi e password (copia coerente)
#   secrets/              chiavi e segreti: senza storage_encryption_key il database di Authelia non si legge più
#   authelia/configuration.yml
# L'archivio contiene segreti: va copiato fuori dal server solo cifrato. Esito dell'ultimo in /backups/last-backup.json.
set -eu

BACKUP_HOUR="${BACKUP_HOUR:-3}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"

log() { echo "$(date -Iseconds) $*"; }

write_status() {
  ok="$1"
  error="${2:-}"
  if [ -n "$error" ]; then
    error="\"$(printf '%s' "$error" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g')\""
  else
    error=null
  fi
  printf '{"time":"%s","ok":%s,"error":%s}\n' "$(date -Iseconds)" "$ok" "$error" > /backups/last-backup.json.tmp
  mv /backups/last-backup.json.tmp /backups/last-backup.json
}

# Copia coerente di un database SQLite anche mentre il servizio scrive (backup online di SQLite).
sqlite_copy() {
  python3 -c '
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
' "$1" "$2"
}

# Ogni passo controlla il proprio esito: chiamata dentro un "if", la funzione non si fermerebbe da sola con set -e.
backup() {
  stamp="$(date +%Y%m%d-%H%M%S)"
  stage="$(mktemp -d)" || return 1
  mkdir -p "$stage/authelia" "$stage/lldap" || return 1
  [ -d /data/secrets ] || { echo "Manca /data/secrets: niente da salvare" >&2; return 1; }
  if [ -f /data/authelia/db.sqlite3 ]; then sqlite_copy /data/authelia/db.sqlite3 "$stage/authelia/db.sqlite3" || return 1; fi
  if [ -f /data/authelia/configuration.yml ]; then cp /data/authelia/configuration.yml "$stage/authelia/" || return 1; fi
  if [ -f /data/lldap/users.db ]; then sqlite_copy /data/lldap/users.db "$stage/lldap/users.db" || return 1; fi
  if [ -f /data/lldap/lldap_config.toml ]; then cp /data/lldap/lldap_config.toml "$stage/lldap/" || return 1; fi
  cp -a /data/secrets "$stage/secrets" || return 1
  tar -czf "/backups/edge-$stamp.tar.gz.part" -C "$stage" . || return 1
  mv "/backups/edge-$stamp.tar.gz.part" "/backups/edge-$stamp.tar.gz" || return 1
  chmod 600 "/backups/edge-$stamp.tar.gz"
  rm -rf "$stage"
  find /backups -maxdepth 1 -name 'edge-*.tar.gz' -mtime +"$BACKUP_KEEP_DAYS" -delete
  log "Backup completato: edge-$stamp.tar.gz"
}

run_backup() {
  errors="$(mktemp)"
  if backup 2>"$errors"; then
    cat "$errors" >&2
    write_status true
    rm -f "$errors"
  else
    cat "$errors" >&2
    rm -f /backups/*.part
    write_status false "$(grep -v '^[[:space:]]*$' "$errors" | tail -n 1)"
    log "Backup non riuscito. Controllare con: docker compose logs edge-backup"
    rm -f "$errors"
    return 1
  fi
}

if [ "${1:-}" = "now" ]; then
  run_backup
  exit $?
fi

log "Backup programmati ogni giorno alle $BACKUP_HOUR:00, conservati $BACKUP_KEEP_DAYS giorni."
while true; do
  now="$(date +%s)"
  next="$(date -d "$(date +%Y-%m-%d) $BACKUP_HOUR:00:00" +%s)"
  if [ "$next" -le "$now" ]; then next=$((next + 86400)); fi
  sleep $((next - now))
  # Un errore non ferma i backup dei giorni successivi.
  run_backup || log "Si riprova domani."
done
