#!/usr/bin/env bash
# Prepara il database di Photon (geocoding/compose.yml) da un dump per paese, poi riavvia il servizio.
#
# Uso: geocoding/geocoding.sh import [--dev]
#   --dev   in sviluppo (docker-compose.dev.yml)
# Dump e paesi da GEOCODING_DUMP_URL e GEOCODING_COUNTRIES del .env (predefinito: Italia, San Marino e Vaticano).
#
# I dump (Italia: circa 600 MB, aggiornati ogni settimana) sono su https://download1.graphhopper.com/public/; per più
# paesi serve un dump che li contenga tutti (es. un continente). L'importazione dell'Italia richiede qualche decina di
# minuti; nel frattempo Photon continua a rispondere con i dati precedenti. Per tenerli aggiornati basta rilanciarlo
# (anche da cron): il dump si riscarica solo se è cambiato. Guida: docs/geocoding.md.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$HERE/.."
PY="$(command -v python3 || command -v python)"
DUMPS="$HERE/data/dumps"
# Git Bash su Windows: i percorsi del container (/photon/...) non vanno convertiti.
export MSYS2_ARG_CONV_EXCL="*"

[[ "${1:-}" == "import" ]] || { echo "Uso: $0 import [--dev]" >&2; exit 2; }
compose_file="$ROOT/docker-compose.yml"
[[ "${2:-}" == "--dev" ]] && compose_file="$ROOT/docker-compose.dev.yml"
[[ -f "$ROOT/.env" ]] || { echo "Manca $ROOT/.env: copia .env.example e compilalo." >&2; exit 1; }

# Impostazioni del .env, con i loro predefiniti (il .env non si legge con "source").
get() { "$PY" "$ROOT/kit/edge.py" get "$@"; }
dump_url="$(get GEOCODING_DUMP_URL https://download1.graphhopper.com/public/europe/italy/photon-dump-italy-1.0-latest.jsonl.zst)"
countries="$(get GEOCODING_COUNTRIES it,sm,va)"

mkdir -p "$DUMPS"
dump="$DUMPS/$(basename "$dump_url")"
echo "Scarico il dump $(basename "$dump_url") (solo se è cambiato)..."
if [[ -f "$dump" ]]; then
  curl -fL --retry 3 -z "$dump" -o "$dump.part" "$dump_url"
  # Con -z e il file invariato curl non scarica nulla.
  if [[ -s "$dump.part" ]]; then mv "$dump.part" "$dump"; else rm -f "$dump.part"; fi
else
  curl -fL --retry 3 -o "$dump.part" "$dump_url"
  mv "$dump.part" "$dump"
fi

COMPOSE=(docker compose -f "$compose_file" --env-file "$ROOT/.env" --profile geocoding)
"${COMPOSE[@]}" build photon
echo "Importo ${countries:-tutti i paesi del dump} (può richiedere qualche decina di minuti)..."
"${COMPOSE[@]}" run --rm --no-deps photon import "/photon/dumps/$(basename "$dump")" "$countries"

echo "Sostituisco il database e riavvio Photon..."
"${COMPOSE[@]}" stop photon >/dev/null 2>&1 || true
"${COMPOSE[@]}" run --rm --no-deps photon swap
"${COMPOSE[@]}" up -d photon
echo "Fatto. Con \"geocoding\" in COMPOSE_PROFILES Photon riparte da solo; nei servizi GEOCODING_URL=http://homelab-photon:2322."
