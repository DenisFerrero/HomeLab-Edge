#!/bin/sh
# Comandi del container Photon:
#   serve                      risponde sulla porta 2322 con il database in /photon/current
#   import <dump> [<paesi>]    importa un dump .jsonl.zst in /photon/next (paesi: codici separati da virgole)
#   swap                       sostituisce /photon/current con /photon/next (a servizio fermo)
set -eu

JAR=/opt/photon/photon.jar
DATA=/photon
# Heap di Java: PHOTON_HEAP (es. 2g) se indicato, altrimenti il 65% del limite di memoria del container (il resto
# serve all'indice).
if [ -n "${PHOTON_HEAP:-}" ]; then
  JAVA="java -Xmx$PHOTON_HEAP"
else
  JAVA="java -XX:MaxRAMPercentage=65"
fi

case "${1:-serve}" in
  serve)
    if [ ! -d "$DATA/current/photon_data" ]; then
      echo "Nessun database in $DATA/current: prepararlo con geocoding/geocoding.sh import." >&2
      # Attesa prima di uscire: con restart unless-stopped il container non riparte in continuazione.
      sleep 300
      exit 1
    fi
    exec $JAVA -jar "$JAR" serve -data-dir "$DATA/current" -listen-ip 0.0.0.0 -listen-port 2322
    ;;
  import)
    dump="${2:?Indica il file del dump}"
    countries="${3:-}"
    # In sh una pipe non segnala gli errori di zstd: meglio fermarsi prima.
    [ -f "$dump" ] || { echo "Dump non trovato: $dump" >&2; exit 1; }
    zstd -tq "$dump" || { echo "Dump danneggiato: $dump" >&2; exit 1; }
    rm -rf "$DATA/next"
    mkdir -p "$DATA/next"
    set -- -import-file - -data-dir "$DATA/next" -languages "$PHOTON_LANGUAGES" -extra-tags "$PHOTON_EXTRA_TAGS"
    [ -n "$countries" ] && set -- "$@" -country-codes "$countries"
    zstd -dc "$dump" | $JAVA -jar "$JAR" import "$@"
    ;;
  swap)
    [ -d "$DATA/next/photon_data" ] || { echo "Nessun database importato in $DATA/next." >&2; exit 1; }
    rm -rf "$DATA/previous"
    [ -d "$DATA/current" ] && mv "$DATA/current" "$DATA/previous"
    mv "$DATA/next" "$DATA/current"
    rm -rf "$DATA/previous"
    ;;
  *)
    exec "$@"
    ;;
esac
