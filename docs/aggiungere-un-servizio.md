# Aggiungere un servizio

Un servizio dietro homelab-edge ha due parti:

1. la **dichiarazione** per Authelia e lldap (file TOML): chi può entrare, indirizzi di ritorno, dati nei token;
2. le **etichette di Traefik** nel compose del servizio: indirizzo pubblico e porta interna.

Ci sono due modi di proteggere un servizio:

- **OpenID Connect** (`type = "oidc"`): il servizio ha il suo accesso e manda l'utente ad Authelia (Travel Planner,
  Immich, car-tracking). Authelia controlla il gruppo prima di restituire il codice al servizio.
- **forward-auth** (`type = "forward-auth"`): il servizio non ha un accesso proprio; Traefik chiede ad Authelia
  prima di ogni richiesta e passa al servizio le intestazioni `Remote-User`, `Remote-Groups`, `Remote-Email`,
  `Remote-Name` (es. una dashboard).

## 1. Dichiarazione

La dichiarazione sta nel repository del progetto (es. `infra/edge/service.toml`), così cambia insieme al progetto.
In homelab-edge la si aggiunge a `optional_include` in `services.toml`, con il percorso relativo:

```toml
optional_include = [
  "../Travel-planner/infra/edge/service.toml",
]
```

`optional_include` invece di `include` perché sul PC di sviluppo può esserci solo qualcuno dei progetti: un file che
manca si salta con un avviso ("Non trovato, saltato"). Sul server ci sono tutti; se l'avviso compare lì, il percorso
è sbagliato.

Il percorso dipende dal nome della cartella del repository accanto a homelab-edge (sul server Linux anche
maiuscole e minuscole contano). In alternativa si elenca in `EDGE_SERVICES` nel `.env` (file separati da virgola). Per un servizio senza
repository proprio (come Immich) il file sta in `services.d/`.

### Servizio OpenID Connect

```toml
[services.car-tracking]
name = "Car Tracking"                       # mostrato da Authelia
type = "oidc"
redirect_uris = ["https://{CAR_TRACKING_HOST}/api/auth/oidc/callback"]
dev_redirect_uris = ["http://localhost:4000/api/auth/oidc/callback"]
scopes = ["openid", "profile", "email", "groups"]
token_endpoint_auth_method = "client_secret_basic"   # o "client_secret_post"
pkce = true
id_token_claims = ["groups", "email", "email_verified", "preferred_username", "name"]
# group = "car-tracking"          predefinito: l'id
# admin_group = "car-tracking-admin"   predefinito: "<id>-admin"; "" = nessuno
# policy = "two_factor"           predefinito: password e passkey
```

Dati calcolati nei token (come `immich_role`):

```toml
[services.immich.claims]
immich_role = '"immich-admin" in groups ? "admin" : "user"'
```

L'espressione è CEL sugli attributi dell'utente (`groups`, `username`, `email`, ...); il servizio riceve il dato
chiedendo lo scope con il nome dell'id (per Immich `openid profile email immich`).

Dopo `kit/setup.sh`, il servizio si configura con:

| Impostazione | Valore |
|---|---|
| Issuer / Authority | `https://AUTH_HOST` (scoperta: `https://AUTH_HOST/.well-known/openid-configuration`) |
| Client ID | l'id del servizio |
| Client secret | `kit/data/prod/secrets/oidc_client_<id con _>` (`kit/edge.py secrets --show`) |

Il file del segreto si monta nel container (in sola lettura), mai copiato in una variabile d'ambiente
([Segreti solo come file](#segreti-solo-come-file)). Il file è leggibile da tutti (644) perché il servizio di solito
non gira come root; la cartella `secrets` resta chiusa (700) agli altri utenti del server.

Il servizio parla con Authelia anche da server a server (token, chiavi, dati dell'utente) all'indirizzo
`https://AUTH_HOST`: se il suo container è sulla rete `edge`, quel nome porta direttamente a Traefik (alias della
rete), con il certificato vero e senza passare dal router.

### Servizio forward-auth

```toml
[services.grafana]
name = "Grafana"
type = "forward-auth"
hosts = ["grafana.{BASE_DOMAIN}"]
```

Authelia accetta solo chi è nel gruppo (`grafana`) con la verifica richiesta (`two_factor`); gli altri ricevono
403.

## 2. Etichette di Traefik

Il servizio si collega alla rete esterna `edge` (la crea homelab-edge) e dichiara il suo indirizzo:

```yaml
services:
  app:
    image: ...
    networks: [edge, default]
    labels:
      - traefik.enable=true
      - traefik.http.routers.car-tracking.rule=Host(`${CAR_TRACKING_HOST}`)
      - traefik.http.routers.car-tracking.entrypoints=websecure
      - traefik.http.routers.car-tracking.tls.certresolver=letsencrypt
      - traefik.http.routers.car-tracking.middlewares=security-headers@file
      - traefik.http.services.car-tracking.loadbalancer.server.port=4000
```

Per un servizio forward-auth si aggiunge `authelia@docker` **prima** degli altri middleware:

```yaml
      - traefik.http.routers.grafana.middlewares=authelia@docker,security-headers@file
```

Note:

- `tls.certresolver=letsencrypt` è già il predefinito dell'entrypoint `websecure`; scriverlo non cambia niente e
  rende l'etichetta valida anche altrove.
- Middleware disponibili per tutti: `security-headers@file`, `compress@file`, `ratelimit@file` (in
  `kit/traefik-dynamic.yml`), `authelia@docker`, `admin-networks@docker` (solo dalla rete di casa e dalla VPN, per le
  pagine di amministrazione). `security-headers` mette HSTS, `X-Frame-Options: SAMEORIGIN` (pagine dentro altri siti
  solo dallo stesso indirizzo) e una `Permissions-Policy` che spegne sensori, pagamenti, USB, seriale, Bluetooth e
  MIDI: un servizio che li usa, o che deve essere mostrato dentro un altro sito, ne dichiara una sua. Quelli propri di un servizio si dichiarano nelle sue etichette
  (`traefik.http.middlewares.<nome>...`) e si usano con `@docker` (es. `ct-inflight@docker` e
  `ct-tracker-ratelimit@docker` di car-tracking).
- I nomi dei router (`car-tracking`) devono essere unici su tutto il server.
- Traefik ignora i container che non sono ancora "healthy": all'avvio, per qualche secondo, nel log può comparire
  `middleware "authelia@docker" does not exist`.
- Servizi con porte TCP proprie (non HTTP) richiedono un entrypoint in più nel kit: oggi non previsto.

### Indirizzo vero dei client

Traefik scrive l'indirizzo del client in `X-Forwarded-For`. Un servizio che lo usa (limiti sugli accessi, blocchi, log)
deve crederci **solo** se la richiesta arriva da Traefik, che sulla rete `edge` ha un indirizzo fisso
(`TRAEFIK_ADDRESS`, predefinito `10.213.0.2`): fidandosi di tutte le reti private, un altro container del server
potrebbe scriverne uno qualsiasi. In Caddy, ad esempio, `trusted_proxies static 10.213.0.2`.

## 3. Database (se serve)

Un servizio con PostgreSQL può usare il database condiviso: una voce in `databases.toml` (database, account dedicato,
estensioni, `service` con il suo id) e il file della password montato nel container. Vedi [Database
condiviso](database.md#collegare-un-servizio). Il backup notturno e il ripristino li fa homelab-edge ([Backup dei
database](backup-database.md)): il servizio non ha bisogno di un suo backup del database.

### Segreti solo come file

Password, chiavi e segreti dei client arrivano ai container **solo come file montati** (in sola lettura, es.
`/run/secrets/...`, letti dal servizio con le varianti `*_FILE` o dal suo codice), **mai nella sezione `environment`**
del compose né in un `.env` che il compose passa al container. Il motivo: `docker-proxy` dà a Traefik, CrowdSec e
`monitoring-sync` la lettura dei container (`CONTAINERS=1`), e la descrizione di un container comprende tutte le sue
variabili d'ambiente. Chi prendesse il controllo di uno di quei tre leggerebbe le password di tutti i servizi; i file
montati invece restano dentro il container che li usa.

Se l'immagine di un programma non legge un segreto da file, lo script di avvio del container può caricarlo da sé
(`export VAR="$(cat /run/secrets/...)"`: resta nel processo, non nella descrizione del container), come fa la copia
fuori dal server con le credenziali di restic.

## 4. Monitoraggio

Con `health` nella dichiarazione Gatus controlla il servizio ogni minuto e, se smette di rispondere, scrive ai
membri del suo `admin_group` e di `monitoring-admin`. Indirizzo dalla rete `edge` con il nome del container
(`<progetto>-<servizio>-1`), meglio uno che controlla anche il database del servizio:

```toml
health = ["http://car-tracking-backend-1:4000/healthz"]
compose_project = "car-tracking"   # predefinito: l'id del servizio
```

Con `health` avvisa anche quando un container del progetto compose `compose_project` è non sano (healthcheck, es. un
backup troppo vecchio) o si riavvia di continuo.

Le cartelle dei backup del servizio, da copiare fuori dal server ([Copia dei backup fuori dal
server](backup-offsite.md)), relative al file della dichiarazione o assolute, dentro `OFFSITE_ROOT`:

```toml
backup = ["../volumes/backups"]
```

Poi `python3 offsite/offsite.py setup`.

Vedi [Monitoraggio](monitoraggio.md#controllare-un-servizio).

## 5. Applicare

```bash
kit/setup.sh                      # configurazione di Authelia rigenerata, gruppi creati, Authelia riavviata
python3 database/database.py setup   # solo con una voce nuova in databases.toml
python3 monitoring/monitor.py setup  # solo con health nuovo o cambiato
docker compose up -d              # nel progetto del servizio
```

Poi in lldap (`https://USERS_HOST`) si mettono gli utenti nei gruppi `<id>` e, se serve, `<id>-admin`.
