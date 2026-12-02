# Modalità standalone

Travel Planner, car-tracking e gli altri progetti devono poter girare **anche da soli**, su un server dove
homelab-edge non c'è. Per questo tutto ciò che avvia Traefik, Authelia e lldap sta nella cartella `kit/`, che il
progetto copia nel proprio repository: in standalone il progetto avvia il kit con un profilo di docker compose; sul
server con homelab-edge lascia spento il kit e usa la rete `edge` di homelab-edge.

Le etichette di Traefik del progetto sono **le stesse** nelle due modalità: rete `edge`, entrypoint `websecure`,
certificati `letsencrypt`, middleware `authelia@docker` e `security-headers@file`.

## Cosa contiene il kit

| File | A cosa serve |
|---|---|
| `edge.py` | genera la configurazione di Authelia e i gruppi in lldap dalle dichiarazioni dei servizi; un solo file, solo libreria standard di Python 3.11+, versione nell'intestazione (`edge.py version`) |
| `compose.edge.yml` | Traefik, Authelia, lldap e backup in produzione, tutti nel profilo `standalone`; dichiara la rete `edge`. Traefik legge i container dal proxy `docker-proxy` (API di Docker in sola lettura), non dal socket |
| `compose.edge.dev.yml` | Authelia, lldap e Mailpit in sviluppo, profilo `standalone` |
| `traefik-dynamic.yml` | opzioni TLS `modern@file`, middleware `security-headers@file`, `compress@file`, `ratelimit@file` |
| `setup.sh`, `dev.sh` | preparazione in produzione e in sviluppo |
| `backup.sh`, `restore.sh` | backup notturno (servizio `edge-backup`) e ripristino |

Segreti, configurazione generata e database finiscono in `data/prod` e `data/dev` dentro la cartella del kit; i
backup in `backups/`. Vanno esclusi dal repository del progetto (`.gitignore`).

## Struttura in un progetto

Esempio con il kit in `infra/edge/` e il compose del progetto in `infra/`:

```text
infra/
  .env                     impostazioni del progetto e del kit
  docker-compose.yml       include edge/compose.edge.yml
  edge/                    copia di kit/ di homelab-edge (stessa versione)
    service.toml           dichiarazione del servizio del progetto (letta anche da homelab-edge)
    data/  backups/        non nel repository
```

`infra/docker-compose.yml`:

```yaml
name: travelplanner

include:
  - edge/compose.edge.yml

services:
  api:
    # ...
    networks: [edge, default]
    labels:
      - traefik.enable=true
      - traefik.http.routers.travel-planner.rule=Host(`${TRAVEL_PLANNER_HOST}`)
      - traefik.http.routers.travel-planner.entrypoints=websecure
      - traefik.http.routers.travel-planner.tls.certresolver=letsencrypt
      - traefik.http.routers.travel-planner.middlewares=security-headers@file
      - traefik.http.services.travel-planner.loadbalancer.server.port=8080
    volumes:
      # Segreto del client OpenID Connect: il percorso cambia con la modalità (vedi sotto).
      - ${OIDC_CLIENT_SECRET_FILE:-./edge/data/prod/secrets/oidc_client_travel_planner}:/run/secrets/oidc_client:ro
```

Il progetto **non** dichiara la rete `edge`: la dichiara `compose.edge.yml`, con `external` deciso da
`EDGE_EXTERNAL` (una seconda dichiarazione nel progetto si fonderebbe con quella del kit e potrebbe annullarne la
scelta). I percorsi relativi dentro `compose.edge.yml` valgono rispetto alla cartella del kit,
mentre le variabili arrivano dal `.env` del progetto.

`infra/edge/service.toml` (stesso formato di `services.toml` di homelab-edge, vedi
[Aggiungere un servizio](aggiungere-un-servizio.md)):

```toml
[services.travel-planner]
name = "Travel Planner"
type = "oidc"
redirect_uris = ["https://{TRAVEL_PLANNER_HOST}/api/auth/oidc/callback"]
dev_redirect_uris = ["http://localhost:5147/api/auth/oidc/callback"]
id_token_claims = ["groups", "email", "email_verified", "preferred_username", "name"]
```

Le variabili `{...}` vengono dal `.env` di chi legge il file: per questo hanno nomi del tipo `<SERVIZIO>_HOST`,
definiti sia nel `.env` del progetto sia in quello di homelab-edge.

## Le due modalità

| | Standalone | Con homelab-edge |
|---|---|---|
| `COMPOSE_PROFILES` nel `.env` del progetto | `standalone` | vuoto |
| `EDGE_EXTERNAL` | `false` (la rete `edge` la crea il progetto) | `true` (la rete è di homelab-edge) |
| Chi legge `service.toml` | il kit del progetto (`EDGE_SERVICES=edge/service.toml`) | homelab-edge (`include` in `services.toml`) |
| Preparazione | `infra/edge/setup.sh` | `kit/setup.sh` in homelab-edge |
| Segreto del client | `infra/edge/data/prod/secrets/oidc_client_<id>` | `homelab-edge/kit/data/prod/secrets/oidc_client_<id>` |
| Database | quello del progetto (profilo `standalone`), con un account dedicato | il [database condiviso](database.md) di homelab-edge (`DATABASE_EXTERNAL=true`) |

Variabili del kit nel `.env` del progetto, in standalone (le stesse di `.env.example` di homelab-edge):

```dotenv
COMPOSE_PROFILES=standalone
EDGE_EXTERNAL=false
EDGE_SERVICES=edge/service.toml
BASE_DOMAIN=example.com
AUTH_HOST=auth.${BASE_DOMAIN}
USERS_HOST=utenti.${BASE_DOMAIN}
TRAVEL_PLANNER_HOST=viaggi.${BASE_DOMAIN}
ACME_EMAIL=admin@example.com
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=...
SMTP_PASSWORD=...
SMTP_FROM=accesso@example.com
FIRST_ADMIN_USER=...
FIRST_ADMIN_EMAIL=...
# Nomi con EDGE_ per non scontrarsi con il backup del progetto.
EDGE_BACKUP_DIR=./backups
```

Avvio in standalone:

```bash
infra/edge/setup.sh        # segreti, configurazione di Authelia, gruppi, primo amministratore; avvia il kit
docker compose -f infra/docker-compose.yml up -d
```

Con homelab-edge (`COMPOSE_PROFILES=` e `EDGE_EXTERNAL=true`) `docker compose up -d` avvia solo i servizi del
progetto, collegati alla rete `edge` già esistente; `infra/edge/setup.sh` si rifiuta di partire e rimanda a
homelab-edge.

`EDGE_EXTERNAL` è una variabile invece di un file di override perché la stessa riga del `.env` sceglie tutto; chi
preferisce un override può usare `docker compose -f docker-compose.yml -f edge-esterna.yml` con
`networks: {edge: {external: true}}`.

In sviluppo vale lo stesso schema con `compose.edge.dev.yml` e `dev.sh`
(`EDGE_COMPOSE_FILE=infra/docker-compose.dev.yml infra/edge/dev.sh`): vedi [Sviluppo](sviluppo.md).

## Da standalone a homelab-edge

Utenti, gruppi, password, passkey e identificativi degli utenti per i servizi passano spostando i dati del kit. La
procedura è stata provata con un progetto di prova: la passkey registrata in standalone ha funzionato in
homelab-edge senza registrarla di nuovo.

1. Nel progetto, backup e spegnimento del kit:

    ```bash
    docker compose -f infra/docker-compose.yml run --rm edge-backup now     # archivio in infra/edge/backups/
    docker compose -f infra/docker-compose.yml --profile standalone down    # toglie i container e la rete edge
    ```

    `down` non tocca i dati (sono cartelle), ma toglie la rete `edge` creata dal progetto: homelab-edge deve
    crearne una sua.

2. In homelab-edge (appena installato, senza utenti):
    - stesso `LDAP_BASE_DN`, `BASE_DOMAIN` e `AUTH_HOST` del progetto (le passkey sono legate al dominio di
      `AUTH_HOST`; se cambia vanno registrate di nuovo);
    - `services.toml` include il `service.toml` del progetto (es. `"../Travel-planner/infra/edge/service.toml"`) e
      il `.env` definisce le sue variabili (`TRAVEL_PLANNER_HOST`);
    - ripristino e preparazione:

    ```bash
    kit/restore.sh /percorso/infra/edge/backups/edge-AAAAMMGG-HHMMSS.tar.gz
    kit/setup.sh
    ```

    Il segreto del client resta lo stesso (è nell'archivio), quindi il servizio non va riconfigurato.

3. Nel progetto, `.env`:

    ```dotenv
    COMPOSE_PROFILES=
    EDGE_EXTERNAL=true
    OIDC_CLIENT_SECRET_FILE=/srv/homelab-edge/kit/data/prod/secrets/oidc_client_travel_planner
    ```

    poi `docker compose -f infra/docker-compose.yml up -d`.

Se homelab-edge ha già utenti (altri servizi), il ripristino sostituirebbe i suoi dati: in quel caso si aggiunge il
servizio come in [Aggiungere un servizio](aggiungere-un-servizio.md), si ricreano in lldap gli utenti del progetto
(stessa email: Travel Planner ricollega l'account per email) e ognuno registra di nuovo la passkey. Il segreto del
client si può tenere copiando `oidc_client_<id>` del progetto in `kit/data/prod/secrets/` prima di `kit/setup.sh`.

Il passaggio inverso (da homelab-edge a standalone) è simmetrico: backup in homelab-edge, `infra/edge/restore.sh`
nel progetto.

## Aggiornare il kit

homelab-edge è l'origine del kit. Per aggiornare un progetto si copiano i file di `kit/` (non `data/` né
`backups/`) nella sua cartella e si confronta la versione:

```bash
python infra/edge/edge.py version            # nel progetto
python kit/edge.py version                   # in homelab-edge
```

Ogni file del kit riporta la versione nell'intestazione. Conviene che tutti i progetti usino la stessa: i dati
(`data/`) sono compatibili tra progetti con la stessa versione.

Dal kit 1.2.0 Traefik non monta più il socket di Docker ma passa da `docker-proxy`, e `edge-backup` diventa non sano
(`docker ps`) se l'ultimo backup non è riuscito o ha più di 26 ore: dopo la copia basta `docker compose up -d`.

Il kit 1.3.0 aggiunge `EDGE_ACCESS_LOG` (registro degli accessi di Traefik, spento se non impostato: serve a
CrowdSec di homelab-edge) e lascia leggere a `docker-proxy` le informazioni generali di Docker. Nei progetti in
standalone non cambia nulla: dopo la copia basta `docker compose up -d`.
