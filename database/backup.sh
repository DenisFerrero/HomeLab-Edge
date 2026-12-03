#!/bin/sh
# Backup notturno dei database condivisi (gira nel container "database-backup", stessa immagine del database).
#   backup.sh                   resta in attesa: backup ogni giorno a DATABASE_BACKUP_TIME, controllo di integrità
#                               nel giorno DATABASE_CHECK_DAY; all'avvio, subito un backup se l'ultimo riuscito di un
#                               database ha più di 24 ore
#   backup.sh now [DATABASE...] subito un backup di tutti i database (o di quelli indicati) ed esce
#   backup.sh check             subito il controllo di integrità (pg_amcheck) ed esce
#   backup.sh health            controllo di salute del container: ogni database ha un backup riuscito nelle ultime 26 ore
#   backup.sh verify FILE       il dump c'è e si legge (lo usa database.py restore prima di cancellare il database)
#   backup.sh restore-data DATABASE FILE
#                               carica un dump in un database già preparato (lo usa database.py restore)
#
# Database: le righe di /config/databases.list (le scrive database.py setup da databases.toml): il nome, poi le
# tabelle di exclude_data, salvate senza dati (pg_dump --exclude-table-data). Per ognuno, in /backups/<database>/:
#   daily/<database>-AAAAMMGG-HHMMSS.dump   pg_dump -Fc, ultimi DATABASE_BACKUP_KEEP_DAILY
#   weekly/   copia del lunedì, ultime DATABASE_BACKUP_KEEP_WEEKLY
#   monthly/  copia del giorno 1, ultime DATABASE_BACKUP_KEEP_MONTHLY
#   last-backup.json  {"time","ok","error","file","bytes"}: esito dell'ultimo backup
#   last-check.json   {"time","ok","error"}: esito dell'ultimo controllo di integrità
# Un dump conta come riuscito solo dopo averlo riletto tutto (pg_restore --list e pg_restore -f /dev/null).
# Cartelle dei dump 700 e dump 600 (contengono tutti i dati dei servizi); stato 644, letto dal monitoraggio e dai
# progetti. Guida: docs/backup-database.md.
set -eu

export PATH="/usr/lib/postgresql/17/bin:$PATH"
BACKUPS=/backups
LIST=/config/databases.list
BACKUP_TIME="${DATABASE_BACKUP_TIME:-03:30}"
KEEP_DAILY="${DATABASE_BACKUP_KEEP_DAILY:-7}"
KEEP_WEEKLY="${DATABASE_BACKUP_KEEP_WEEKLY:-4}"
KEEP_MONTHLY="${DATABASE_BACKUP_KEEP_MONTHLY:-6}"
CHECK_DAY="${DATABASE_CHECK_DAY:-7}"

log() { echo "$(date -Iseconds) $*"; }

fail() { echo "$*" >&2; exit 1; }

number() {
  case "$2" in
    ''|*[!0-9]*) fail "$1=$2: serve un numero intero" ;;
  esac
}

case "$BACKUP_TIME" in
  [01][0-9]:[0-5][0-9]|2[0-3]:[0-5][0-9]) ;;
  *) fail "DATABASE_BACKUP_TIME=$BACKUP_TIME: serve un orario HH:MM" ;;
esac
number DATABASE_BACKUP_KEEP_DAILY "$KEEP_DAILY"
number DATABASE_BACKUP_KEEP_WEEKLY "$KEEP_WEEKLY"
number DATABASE_BACKUP_KEEP_MONTHLY "$KEEP_MONTHLY"
[ "$KEEP_DAILY" -ge 1 ] || fail "DATABASE_BACKUP_KEEP_DAILY: almeno 1"
case "$CHECK_DAY" in
  [1-7]|off) ;;
  *) fail "DATABASE_CHECK_DAY=$CHECK_DAY: un giorno da 1 (lunedì) a 7 (domenica) oppure off" ;;
esac

# Password del superutente da un file montato, mai dall'ambiente del container (lo vedrebbe chi legge i container
# dal proxy di Docker): resta nell'ambiente di questo processo.
if [ -f /run/secrets/postgres_password ]; then
  PGPASSWORD="$(cat /run/secrets/postgres_password)"
  export PGPASSWORD
fi

# Righe valide dell'elenco: database e tabelle senza dati, separati da uno spazio.
list_lines() {
  [ -f "$LIST" ] || return 0
  tr -d '\r' < "$LIST" | grep -E '^[a-z_][a-z0-9_]*( [a-z_][a-z0-9_]*)*$' || true
}

databases() {
  list_lines | cut -d ' ' -f 1
}

# Tabelle di $1 da salvare senza dati.
excluded() {
  list_lines | awk -v db="$1" '$1 == db { for (i = 2; i <= NF; i++) print $i; exit }'
}

json_string() {
  if [ -n "$1" ]; then
    printf '"%s"' "$(printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g')"
  else
    printf null
  fi
}

# Scrittura atomica (file temporaneo e mv): chi legge non vede mai un file a metà.
write_json() {
  printf '%s\n' "$2" > "$1.tmp"
  chmod 644 "$1.tmp"
  mv "$1.tmp" "$1"
}

backup_status() {
  # $1 database, $2 ok, $3 errore, $4 file (relativo), $5 byte
  json_file=null
  json_bytes=null
  if [ -n "${4:-}" ]; then json_file="$(json_string "$4")"; json_bytes="$5"; fi
  write_json "$BACKUPS/$1/last-backup.json" "$(printf '{"time":"%s","ok":%s,"error":%s,"file":%s,"bytes":%s}' \
    "$(date -Iseconds)" "$2" "$(json_string "${3:-}")" "$json_file" "$json_bytes")"
}

check_status() {
  write_json "$BACKUPS/$1/last-check.json" "$(printf '{"time":"%s","ok":%s,"error":%s}' \
    "$(date -Iseconds)" "$2" "$(json_string "${3:-}")")"
}

folders() {
  mkdir -p "$BACKUPS/$1/daily" "$BACKUPS/$1/weekly" "$BACKUPS/$1/monthly" || return 1
  chmod 755 "$BACKUPS/$1" 2>/dev/null || true
  chmod 700 "$BACKUPS/$1/daily" "$BACKUPS/$1/weekly" "$BACKUPS/$1/monthly" 2>/dev/null || true
}

# Tiene gli ultimi $3 dump di $1 in $2 (il nome contiene data e ora: l'ordine alfabetico è quello cronologico).
prune() {
  find "$2" -maxdepth 1 -type f -name "$1-*.dump" | grep -E "/$1-[0-9]{8}-[0-9]{6}\.dump$" | sort -r |
    tail -n +"$(($3 + 1))" | while read -r old; do
      rm -f "$old"
    done
}

# Copia settimanale o mensile: un collegamento al dump del giorno (nessuno spazio in più), una sola per giorno.
keep_copy() {
  # $1 database, $2 cartella, $3 dump, $4 quanti tenerne
  [ "$4" -ge 1 ] || return 0
  rm -f "$2/$1-$(date +%Y%m%d)"-*.dump
  ln "$3" "$2/" 2>/dev/null || cp -p "$3" "$2/" || return 1
  prune "$1" "$2" "$4"
}

# Ogni passo controlla il proprio esito: chiamata dentro un "if", la funzione non si fermerebbe da sola con set -e.
backup_one() {
  db="$1"
  folders "$db" || return 1
  name="$db-$(date +%Y%m%d-%H%M%S).dump"
  part="$BACKUPS/$db/daily/.$name.part"
  set --
  for table in $(excluded "$db"); do set -- "$@" "--exclude-table-data=$table"; done
  pg_dump -Fc "$@" -d "$db" -f "$part" || return 1
  # Il dump si rilegge tutto: un file troncato o illeggibile non conta come backup.
  pg_restore --list "$part" > /dev/null || { echo "dump illeggibile (pg_restore --list)" >&2; return 1; }
  pg_restore -f /dev/null "$part" || { echo "dump illeggibile (pg_restore)" >&2; return 1; }
  mv "$part" "$BACKUPS/$db/daily/$name" || return 1
  chmod 600 "$BACKUPS/$db/daily/$name"
  prune "$db" "$BACKUPS/$db/daily" "$KEEP_DAILY"
  if [ "$(date +%u)" = 1 ]; then keep_copy "$db" "$BACKUPS/$db/weekly" "$BACKUPS/$db/daily/$name" "$KEEP_WEEKLY" || return 1; fi
  if [ "$(date +%d)" = 01 ]; then keep_copy "$db" "$BACKUPS/$db/monthly" "$BACKUPS/$db/daily/$name" "$KEEP_MONTHLY" || return 1; fi
  echo "daily/$name"
}

last_line() {
  grep -v '^[[:space:]]*$' "$1" | tail -n 1
}

# Errore da riportare: il primo di pg_dump o pg_restore (dopo vengono i dettagli), altrimenti l'ultima riga.
error_line() {
  grep -m 1 ': error: ' "$1" || last_line "$1"
}

# Backup dei database indicati, o di tutti.
run_backups() {
  # Uno alla volta anche con "backup.sh now" lanciato mentre gira quello notturno.
  exec 9> /tmp/backup.lock
  flock 9
  failed=0
  targets="$*"
  [ -n "$targets" ] || targets="$(databases)"
  for db in $targets; do
    errors="$(mktemp)"
    if file="$(backup_one "$db" 2>"$errors")"; then
      cat "$errors" >&2
      backup_status "$db" true "" "$file" "$(stat -c %s "$BACKUPS/$db/$file")"
      log "Backup di $db: $file"
    else
      cat "$errors" >&2
      rm -f "$BACKUPS/$db/daily/".*.part
      message="$(error_line "$errors")"
      backup_status "$db" false "${message:-backup non riuscito}"
      log "Backup di $db non riuscito. Controllare con: docker compose logs database-backup"
      failed=1
    fi
    rm -f "$errors"
  done
  exec 9>&-
  return "$failed"
}

# pg_amcheck sul database in uso: tabelle e indici letti tutti, senza bloccare le scritture. L'estensione amcheck
# serve solo durante il controllo: se manca la crea e poi la toglie (non finisce nei dump dei servizi).
check_one() {
  db="$1"
  had="$(psql -X -A -t -q -d "$db" -c "SELECT 1 FROM pg_extension WHERE extname = 'amcheck'")" || return 1
  if [ -z "$had" ]; then psql -X -q -d "$db" -c "CREATE EXTENSION amcheck" || return 1; fi
  result=0
  found="$(mktemp)"
  pg_amcheck -d "$db" > "$found" 2>&1 || result=$?
  cat "$found"
  first="$(grep -m 1 . "$found" | sed 's/:$//')" || true
  rm -f "$found"
  if [ -z "$had" ]; then psql -X -q -d "$db" -c "DROP EXTENSION IF EXISTS amcheck" || return 1; fi
  case "$result" in
    0) return 0 ;;
    2) echo "pg_amcheck ha trovato dati danneggiati, il primo in $first (tutti nel log di database-backup)" ;;
  esac
  return 1
}

run_checks() {
  exec 9> /tmp/backup.lock
  flock 9
  failed=0
  for db in $(databases); do
    folders "$db" || { failed=1; continue; }
    output="$(mktemp)"
    if check_one "$db" > "$output" 2>&1; then
      check_status "$db" true
      log "Controllo di integrità di $db: nessun problema"
    else
      cat "$output" >&2
      message="$(last_line "$output")"
      check_status "$db" false "${message:-controllo non riuscito}"
      log "Controllo di integrità di $db non riuscito (sopra i dettagli)"
      failed=1
    fi
    rm -f "$output"
  done
  exec 9>&-
  return "$failed"
}

# Vero se $1 ha un dump riuscito più recente di $2 minuti.
recent() {
  [ -d "$BACKUPS/$1/daily" ] && [ -n "$(find "$BACKUPS/$1/daily" -maxdepth 1 -name "$1-*.dump" -mmin -"$2" | head -n 1)" ]
}

health() {
  for db in $(databases); do
    recent "$db" 1560 || { echo "$db: nessun backup riuscito nelle ultime 26 ore"; return 1; }
  done
}

# Carica un dump nel database già ricreato da database.py restore (estensioni create dal superutente e saltate qui;
# con TimescaleDB timescaledb_pre_restore() è già stato chiamato). I proprietari restano quelli del dump.
restore_data() {
  [ -f "$2" ] || fail "Dump non trovato: $2"
  pg_restore --list "$2" | grep -Ev ' EXTENSION - | COMMENT - EXTENSION |FUNCTION .* pg_stat_statements_reset' \
    > /tmp/restore.list
  pg_restore -d "$1" -L /tmp/restore.list "$2"
}

case "${1:-}" in
  now) shift; run_backups "$@"; exit $? ;;
  check) run_checks; exit $? ;;
  health) health; exit $? ;;
  verify)
    [ $# -eq 2 ] || fail "Uso: backup.sh verify FILE"
    [ -f "$2" ] || fail "Dump non trovato: $2"
    pg_restore --list "$2" > /dev/null; exit $? ;;
  restore-data) [ $# -eq 3 ] || fail "Uso: backup.sh restore-data DATABASE FILE"; restore_data "$2" "$3"; exit $? ;;
  '') ;;
  *) fail "Comando sconosciuto: $1 (now, check, health, verify, restore-data)" ;;
esac

# Resti di un backup interrotto (container fermato a metà).
find "$BACKUPS" -mindepth 3 -maxdepth 3 -name '.*.part' -delete 2>/dev/null || true

check_text="controllo di integrità ogni settimana (giorno $CHECK_DAY)"
[ "$CHECK_DAY" = off ] && check_text="controllo di integrità spento"
log "Backup dei database ogni giorno alle $BACKUP_TIME (tenuti $KEEP_DAILY giornalieri, $KEEP_WEEKLY settimanali, $KEEP_MONTHLY mensili), $check_text."

late=""
for db in $(databases); do
  recent "$db" 1440 || late="$late $db"
done
if [ -n "$late" ]; then
  log "Nessun backup riuscito nelle ultime 24 ore:$late. Backup subito."
  # shellcheck disable=SC2086 # un argomento per database
  run_backups $late || log "Si riprova alle $BACKUP_TIME."
fi

while true; do
  now="$(date +%s)"
  next="$(date -d "$(date +%Y-%m-%d) $BACKUP_TIME:00" +%s)"
  if [ "$next" -le "$now" ]; then next="$(date -d "$(date -d tomorrow +%Y-%m-%d) $BACKUP_TIME:00" +%s)"; fi
  sleep $((next - now))
  # Un errore non ferma i backup dei giorni successivi.
  run_backups || log "Si riprova domani."
  if [ "$CHECK_DAY" != off ] && [ "$(date +%u)" = "$CHECK_DAY" ]; then
    run_checks || log "Controllo di integrità da rivedere."
  fi
done
