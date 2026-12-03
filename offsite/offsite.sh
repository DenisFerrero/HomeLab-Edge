#!/bin/sh
# Copia dei backup fuori dal server con restic (servizio "offsite", profilo "offsite"): cifrata con la password di
# data/secrets/restic_password, deduplicata, verso OFFSITE_REPOSITORY (sftp:, s3:, b2:, rest:). Cartelle da copiare:
# data/paths, scritto da offsite.py setup.
#   offsite.sh        resta in attesa e copia ogni giorno alle OFFSITE_TIME (dopo i backup notturni dei servizi)
#   offsite.sh now    copia subito ed esce
#   offsite.sh init   crea il repository di restic se non c'è ancora
#   offsite.sh restic ...   un comando di restic con le credenziali caricate (snapshots, restore, ...)
# Esito dell'ultima copia in /status/last-offsite.json (healthcheck del container, monitoraggio di homelab-edge).
set -eu

OFFSITE_TIME="${OFFSITE_TIME:-05:00}"
KEEP_DAILY="${OFFSITE_KEEP_DAILY:-7}"
KEEP_WEEKLY="${OFFSITE_KEEP_WEEKLY:-4}"
KEEP_MONTHLY="${OFFSITE_KEEP_MONTHLY:-12}"
CHECK_SUBSET="${OFFSITE_CHECK_SUBSET:-2%}"
# false: il server aggiunge copie e basta, la pulizia delle vecchie la fa la destinazione (rest-server in sola
# aggiunta, docs/backup-offsite.md#copia-non-cancellabile-dal-server).
PRUNE="${OFFSITE_PRUNE:-true}"
HOST=homelab

# Credenziali di S3 o B2 (offsite.py setup, dal .env) da file: solo nell'ambiente di questo processo, non in quello
# del container, che vedrebbe chi legge i container dal proxy di Docker.
for name in AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY B2_ACCOUNT_ID B2_ACCOUNT_KEY; do
  if [ -s "/run/secrets/$name" ]; then
    export "$name=$(cat "/run/secrets/$name")"
  fi
done

log() { echo "$(date -Iseconds) $*"; }

write_status() {
  ok="$1"
  error="${2:-}"
  if [ -n "$error" ]; then
    error="\"$(printf '%s' "$error" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g')\""
  else
    error=null
  fi
  printf '{"time":"%s","ok":%s,"error":%s}\n' "$(date -Iseconds)" "$ok" "$error" > /status/last-offsite.json.tmp
  mv /status/last-offsite.json.tmp /status/last-offsite.json
}

init() {
  [ -n "${RESTIC_REPOSITORY:-}" ] || { echo "OFFSITE_REPOSITORY vuoto nel .env: nessuna destinazione" >&2; return 1; }
  if restic cat config > /dev/null 2>&1; then
    log "Repository già pronto: $RESTIC_REPOSITORY"
  else
    restic init
  fi
}

# Ogni passo controlla il proprio esito: chiamata dentro un "if", la funzione non si fermerebbe da sola con set -e.
copy() {
  [ -s /app/paths ] || { echo "Nessuna cartella da copiare: lanciare python3 offsite/offsite.py setup" >&2; return 1; }
  list="$(mktemp)" || return 1
  missing=""
  while IFS= read -r path; do
    [ -n "$path" ] || continue
    if [ -e "$path" ]; then echo "$path" >> "$list"; else missing="$missing ${path#/source/}"; fi
  done < /app/paths
  [ -s "$list" ] || { echo "Nessuna delle cartelle esiste:$missing" >&2; return 1; }
  # Lock rimasti da una copia interrotta (server spento a metà): restic toglie solo quelli vecchi.
  restic unlock || return 1
  restic backup --host "$HOST" --tag nightly --files-from-verbatim "$list" || return 1
  rm -f "$list"
  if [ "$PRUNE" = "true" ]; then
    restic forget --host "$HOST" --keep-daily "$KEEP_DAILY" --keep-weekly "$KEEP_WEEKLY" \
      --keep-monthly "$KEEP_MONTHLY" --prune || return 1
  else
    log "Copie vecchie non cancellate dal server (OFFSITE_PRUNE=false): le toglie la destinazione."
  fi
  # Ogni giorno una parte diversa dei dati riletta dalla destinazione: i file rovinati si scoprono prima di servirli.
  restic check --read-data-subset="$CHECK_SUBSET" || return 1
  # Una cartella dichiarata che manca è un errore anche se il resto è copiato: un servizio senza copia.
  [ -z "$missing" ] || { echo "Cartelle dichiarate ma inesistenti (copiato il resto):$missing" >&2; return 1; }
  log "Copia completata."
}

run_copy() {
  errors="$(mktemp)"
  if copy 2>"$errors"; then
    cat "$errors" >&2
    write_status true
    rm -f "$errors"
  else
    cat "$errors" >&2
    write_status false "$(grep -v '^[[:space:]]*$' "$errors" | tail -n 1)"
    log "Copia non riuscita. Controllare con: docker compose logs offsite"
    rm -f "$errors"
    return 1
  fi
}

case "${1:-}" in
  now) run_copy; exit $? ;;
  init) init; exit $? ;;
  restic) shift; exec restic "$@" ;;
  "") ;;
  *) echo "Uso: offsite.sh [now|init|restic ...]" >&2; exit 2 ;;
esac

init
log "Copie programmate ogni giorno alle $OFFSITE_TIME verso $RESTIC_REPOSITORY."
while true; do
  now="$(date +%s)"
  next="$(date -d "$(date +%Y-%m-%d) $OFFSITE_TIME:00" +%s)"
  if [ "$next" -le "$now" ]; then next=$((next + 86400)); fi
  sleep $((next - now))
  # Un errore non ferma le copie dei giorni successivi.
  run_copy || log "Si riprova domani."
done
