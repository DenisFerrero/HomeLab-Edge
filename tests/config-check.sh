#!/usr/bin/env bash
# Prova delle configurazioni (CI, .github/workflows/check.yml): .env da .env.example con le dichiarazioni di
# tests/fixtures (quelle dei progetti stanno nei loro repository), poi
#   - configurazione di Authelia in sviluppo e in produzione, controllata dall'immagine di Authelia;
#   - compose di produzione con tutti i profili e di sviluppo;
#   - istruzioni del database condiviso, controlli del monitoraggio, cartelle della copia fuori dal server.
# Scrive .env, kit/data e i segreti di prova: in locale si lancia su una copia del repository, mai nella cartella di
# lavoro (sovrascriverebbe la configurazione di sviluppo).
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ "${CI:-}" != "true" ]] && [[ -e .env || -e kit/data ]]; then
  echo "Ci sono già .env o kit/data: lanciare lo script su una copia del repository (li sovrascrive)." >&2
  exit 1
fi

python=python3
command -v "$python" >/dev/null 2>&1 || python=python
# Git Bash su Windows: percorsi Windows per i volumi di Docker, senza conversione degli argomenti.
here="$(pwd -W 2>/dev/null || pwd)"
export MSYS2_ARG_CONV_EXCL="*"

echo "== .env di prova"
sed -e 's|^EDGE_SERVICES=.*|EDGE_SERVICES=tests/fixtures/services.toml|' .env.example > .env

echo "== Authelia: configurazione di sviluppo e di produzione"
"$python" kit/edge.py config --dev
"$python" kit/edge.py config
image="$("$python" -c 'import sys; sys.path.insert(0, "kit"); import edge; print(edge.AUTHELIA_IMAGE)')"
for mode in dev prod; do
  docker run --rm -v "$here/kit/data/$mode/authelia:/config" -v "$here/kit/data/$mode/secrets:/secrets:ro" \
    "$image" authelia validate-config --config /config/configuration.yml
done

echo "== Compose"
docker compose --profile '*' config -q
docker compose -f docker-compose.dev.yml --profile standalone config -q

echo "== Database condiviso"
"$python" database/database.py sql > /dev/null

echo "== Monitoraggio"
"$python" monitoring/monitor.py show

echo "== Copia fuori dal server"
"$python" offsite/offsite.py show

echo "Configurazioni a posto."
