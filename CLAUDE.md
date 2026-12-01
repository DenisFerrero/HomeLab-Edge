# homelab-edge

Traefik v3 + Authelia 4.39 + lldap 0.6 per Travel Planner, Immich e car-tracking sullo stesso server. Leggere
`docs/` prima di cambiare comportamenti descritti e aggiornarla insieme ai file.

## Struttura

- `kit/` è **copiato nei progetti** (modalità standalone): niente riferimenti a file fuori da `kit/`, percorsi
  relativi alla cartella del kit, versione nell'intestazione di ogni file (`KIT_VERSION` in `edge.py`) da alzare
  quando cambia qualcosa che i progetti devono ricopiare.
- `kit/edge.py`: un file, solo libreria standard (Python 3.11+); chiavi, certificati e hash li fa l'immagine di
  Authelia. Configurazione generata in `kit/data/{prod,dev}/authelia/configuration.yml`, mai a mano.
- Servizi del kit nel profilo `standalone`; rete `edge` con `external: ${EDGE_EXTERNAL:-false}`.
- Dichiarazioni dei servizi: `services.toml` (con `include`) e `services.d/`; quelle dei progetti stanno nei loro
  repository.
- Variabili del kit con prefisso `EDGE_` quando possono scontrarsi con quelle di un progetto.

## Verifiche

```bash
python kit/edge.py config --dev && docker compose -f docker-compose.dev.yml --profile standalone config -q
kit/dev.sh            # poi: docker compose -f docker-compose.dev.yml --profile standalone exec authelia \
                      #   authelia validate-config --config /config/configuration.yml
```

Non ci sono test automatici: le prove fatte (accesso reale di Travel Planner, passkey, forward-auth, passaggio da
standalone) sono descritte nei commit.

## Convenzioni

- Testi, commenti, documentazione e commit in italiano; identificatori in inglese.
- I commit terminano con `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`; il push lo fa
  l'utente.
- Mai segreti nel repository (`.env`, `kit/data/`, `kit/backups/` sono ignorati).
- Windows/Git Bash: script con apostrofi italiani scritti con Write, non con heredoc; per `docker run` con percorsi
  usare `MSYS2_ARG_CONV_EXCL="*"`.
