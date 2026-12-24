# Installazione

homelab-edge mette davanti a tutti i servizi del server un solo **Traefik** (HTTPS con Let's Encrypt) e un solo
accesso: **Authelia** (password e passkey) con utenti e gruppi in **lldap**. I servizi (Travel Planner, Immich,
car-tracking, ...) hanno ognuno il proprio compose e si collegano alla rete Docker `edge`.

## Requisiti

- Linux con Docker e il plugin compose (v2.24 o successivo, per `include`), Python 3.11 o successivo.
- DNS: `AUTH_HOST` (es. `auth.example.com`), `USERS_HOST` (`utenti.example.com`), `MONITORING_HOST`
  (`stato.example.com`) e gli indirizzi dei servizi puntano al server, solo con record A (IPv4, vedi
  [Preparazione del server](server.md#ipv6)).
- Porta **443** raggiungibile da Internet (il certificato arriva con la sfida TLS-ALPN). La 80 serve solo a
  rimandare su HTTPS e sul router può restare chiusa.
- Un server di posta (SMTP): Authelia manda il codice per registrare una passkey o un codice a tempo e quello per
  reimpostare la password, il monitoraggio gli avvisi e le email sugli aggiornamenti.
- Nessun altro programma sulle porte 80 e 443 (un servizio che oggi ha il proprio Caddy o Traefik va prima
  portato dietro homelab-edge).
- Server preparato ([Preparazione del server](server.md)): aggiornamenti automatici, SSH solo con chiavi, firewall,
  log di Docker con un limite di dimensione.

## Prima installazione

```bash
git clone <repository> /srv/homelab-edge && cd /srv/homelab-edge
cp .env.example .env
nano .env               # dominio, SMTP, primo amministratore (FIRST_ADMIN_*)
sudo kit/setup.sh       # sudo solo per dare a lldap la sua cartella (LLDAP_UID)
python3 database/database.py setup   # database condiviso: database e account dedicati dei servizi
python3 monitoring/monitor.py setup  # monitoraggio: controlli e avvisi agli amministratori
```

Poi, quando servono: il firewall bouncer di [CrowdSec](crowdsec.md) sul server (CrowdSec parte con
`docker compose up -d`) e la [copia dei backup fuori dal server](backup-offsite.md) (`python3 offsite/offsite.py
setup`).

`kit/setup.sh`:

1. genera i segreti (una volta sola) e la configurazione di Authelia in `kit/data/prod/` da `services.toml` e dal
   `.env`, e scarica il plugin di Traefik per il [filtro AppSec](crowdsec.md#filtro-sulle-richieste-appsec) di
   CrowdSec (serve Internet; il download si rifà solo quando cambia la versione);
2. avvia lldap e crea i gruppi dei servizi;
3. crea il primo amministratore in tutti i gruppi e in `lldap_admin` e chiede la sua password (invio per
   impostarla dopo con "Password dimenticata?", consigliato: solo così Authelia ne controlla la forza, vedi
   [Gruppi e ruoli](gruppi-e-ruoli.md#password));
4. avvia Traefik, Authelia, lldap e il backup;
5. stampa dove sono i segreti dei client OpenID Connect da dare ai servizi.

Si rilancia dopo ogni modifica ai servizi o al `.env`: segreti, utenti, gruppi e passkey restano.

`database/database.py setup` avvia il PostgreSQL condiviso e crea, da `databases.toml`, il database e l'account
dedicato di ogni servizio; le password da dare ai servizi (come file) sono in `database/data/secrets/` ([Database
condiviso](database.md)). Avvia anche il backup notturno di tutti i database ([Backup dei
database](backup-database.md)).

`monitoring/monitor.py setup` avvia Gatus, che controlla ogni minuto l'accesso, il database e i servizi e scrive agli
amministratori presi dai gruppi di lldap ([Monitoraggio](monitoraggio.md)).

Dopo l'avvio:

- `https://AUTH_HOST`: pagina di accesso;
- `https://USERS_HOST`: utenti e gruppi, solo da casa o dalla VPN (solo `lldap_admin`, con il secondo fattore;
  poi l'accesso di lldap con il proprio utente o con `admin`, password in `kit/data/prod/secrets/lldap_admin_password`);
- `docker compose logs -f traefik authelia`: certificati ed errori.

Il primo accesso di ogni utente: password, poi registrazione della passkey con il codice ricevuto per email
([Passkey](passkey.md)).

## Impostazioni (.env)

| Variabile | Significato |
|---|---|
| `COMPOSE_PROFILES` | profili facoltativi, separati da virgola: `offsite` per la [copia fuori dal server](backup-offsite.md), `geocoding` per la [ricerca dei luoghi](geocoding.md); vuoto altrimenti |
| `GEOCODING_*`, `PHOTON_VERSION` | dump, paesi e memoria della [ricerca dei luoghi](geocoding.md) |
| `EDGE_SERVICES` | file delle dichiarazioni (predefinito `services.toml`) |
| `BASE_DOMAIN` | dominio principale; il cookie di Authelia vale per tutti i suoi sottodomini |
| `AUTH_HOST`, `USERS_HOST` | pagina di accesso e pagina di utenti e gruppi |
| `ADMIN_NETWORKS` | reti da cui si aprono le pagine di amministrazione (utenti e gruppi, stato dei servizi): predefinite quelle private di casa, VPN e Docker ([Preparazione del server](server.md#pagine-di-amministrazione)) |
| `<SERVIZIO>_HOST` | indirizzi dei servizi usati nelle dichiarazioni (`TRAVEL_PLANNER_HOST`, `IMMICH_HOST`, `CAR_TRACKING_HOST`) |
| `ACME_EMAIL` | email per Let's Encrypt (facoltativa) |
| `EDGE_NAME` | nome mostrato da Authelia e sulle passkey |
| `USERS_ADMIN_GROUP` | gruppo che apre la pagina degli utenti (`lldap_admin`) |
| `LDAP_BASE_DN` | base di lldap |
| `TOTP_ENABLED` | codici a tempo come secondo fattore in alternativa alle passkey (predefinito `true`; `false` = solo passkey) |
| `SMTP_*` | server di posta; `SMTP_TLS=false` solo per un relay locale senza TLS |
| `FIRST_ADMIN_*` | primo amministratore |
| `LLDAP_UID`, `LLDAP_GID` | utente con cui gira lldap |
| `EDGE_BACKUP_DIR`, `EDGE_BACKUP_HOUR`, `EDGE_BACKUP_KEEP_DAYS` | backup notturno |
| `DATABASE_MEMORY` | memoria del database condiviso ([Database condiviso](database.md)) |
| `DATABASE_BACKUP_TIME`, `DATABASE_BACKUP_KEEP_*`, `DATABASE_CHECK_DAY` | backup notturno dei database e controllo di integrità ([Backup dei database](backup-database.md#impostazioni)) |
| `UPDATES_SCHEDULE` | ora degli aggiornamenti automatici ([Aggiornamenti](aggiornamenti.md)) |
| `MONITORING_HOST`, `MONITORING_INTERVAL` | pagina di stato e frequenza dei controlli ([Monitoraggio](monitoraggio.md)) |
| `MONITORING_DISK_MIN_FREE`, `MONITORING_DISK_EXTRA` | soglia di spazio libero (%) e disco in più da controllare ([Monitoraggio](monitoraggio.md#container-e-dischi)) |
| `MONITORING_CERT_MIN_DAYS` | giorni prima della scadenza di un certificato per l'avviso, 14 ([Monitoraggio](monitoraggio.md#certificati)) |
| `MONITORING_SMART` | `true` per gli avvisi sulla salute dei dischi ([Preparazione del server](server.md#salute-dei-dischi-smart)) |
| `OFFSITE_*` | copia dei backup fuori dal server, `OFFSITE_PRUNE=false` con una destinazione in sola aggiunta ([Copia dei backup fuori dal server](backup-offsite.md#copia-non-cancellabile-dal-server)) |
| `EDGE_ACCESS_LOG`, `CROWDSEC_BOUNCER_KEY`, `CROWDSEC_API_PORT` | registro degli accessi di Traefik e chiave del firewall bouncer ([CrowdSec](crowdsec.md)) |

Nel `.env` si può scrivere `${ALTRA}` (es. `AUTH_HOST=auth.${BASE_DOMAIN}`), come in docker compose.

Le password e le chiavi del `.env` (`SMTP_PASSWORD`, `CROWDSEC_BOUNCER_KEY`, credenziali `OFFSITE_*`) non arrivano ai
container come variabili d'ambiente, che chiunque legga i container dal proxy di Docker vedrebbe: gli script di
preparazione le scrivono in file montati. Dopo averle cambiate si rilancia lo script che le usa (`kit/setup.sh`,
`monitor.py setup`, `offsite.py setup`).

## Servizi

- [Aggiungere un servizio](aggiungere-un-servizio.md): dichiarazione ed etichette di Traefik.
- Immich: impostazioni OAuth in `services.d/immich.toml`.

## Aggiornare

```bash
git pull
kit/setup.sh            # rigenera la configurazione con le nuove versioni
python3 database/database.py setup --no-start
python3 monitoring/monitor.py setup --no-start
python3 offsite/offsite.py setup --no-start     # se la copia fuori dal server è attiva
docker compose pull && docker compose up -d
```

Per una nuova versione del database vedi [Database condiviso](database.md#aggiornare-limmagine).

### Indirizzo fisso di Traefik

La rete `edge` ha indirizzi scritti nel compose e Traefik ne ha uno fisso (`TRAEFIK_ADDRESS`, predefinito
`10.213.0.2`): i servizi credono all'indirizzo dei client solo se lo dice lui. Docker non cambia gli indirizzi di una
rete in uso: se `edge` è stata creata prima, una volta sola va rifatta a servizi fermi (qualche minuto di
interruzione).

```bash
docker network inspect edge --format '{{range .IPAM.Config}}{{.Subnet}}{{end}} {{range .Containers}}{{.Name}} {{end}}'
# se la rete non è già 10.213.0.0/24: fermare tutti i progetti collegati, ognuno nella sua cartella
docker compose down            # Travel Planner, car-tracking, Immich... poi homelab-edge
docker compose up -d           # homelab-edge per primo: ricrea la rete
```

Poi si riavviano gli altri. `docker compose down` ferma e toglie i container, non i volumi con i dati (mai aggiungere
`-v`). Se `10.213.0.x` è già usato in casa o da una VPN, cambiare `EDGE_SUBNET`, `EDGE_IP_RANGE` e `TRAEFIK_ADDRESS`
nel `.env`, e `TRAEFIK_ADDRESS` anche nei servizi che lo usano (Travel Planner: `.env.production`).

### Backup dei database e segreti come file

Con questa versione homelab-edge fa il backup di tutti i database condivisi ([Backup dei
database](backup-database.md)) e i segreti arrivano ai container solo come file. Una volta, sul server:

1. Togliere `recreate = true` da `databases.toml` se c'è ancora (il file del repository non l'ha più: `git pull` lo
   aggiorna, salvo modifiche locali) e aggiungere `service` ai database aggiunti a mano.
2. I comandi sopra: `kit/setup.sh` scrive la chiave del firewall bouncer di CrowdSec in un file, `monitor.py setup`
   la password della posta, `offsite.py setup` le credenziali della destinazione, `database.py setup` toglie
   `CREATEDB` all'account di car-tracking; `docker compose up -d` avvia `database-backup`, che fa subito il primo
   backup di ogni database.
3. Permessi rimasti da `recreate` (servivano a car-tracking per ripristinare da sé i suoi dump; ora lo fa
   `database.py restore`):

    ```bash
    docker compose exec -T database psql -X -U postgres <<'SQL'
    \set ON_ERROR_STOP on
    REVOKE SET ON PARAMETER timescaledb.restoring FROM car_tracking;
    \c template1
    REVOKE ALL ON ALL TABLES IN SCHEMA _timescaledb_catalog, _timescaledb_config FROM car_tracking;
    REVOKE ALL ON ALL SEQUENCES IN SCHEMA _timescaledb_catalog, _timescaledb_config FROM car_tracking;
    REVOKE ALL ON SCHEMA _timescaledb_catalog, _timescaledb_config, _timescaledb_internal FROM car_tracking;
    DROP EXTENSION IF EXISTS pg_stat_statements;
    DROP EXTENSION IF EXISTS citext;
    \c car_tracking
    REVOKE ALL ON ALL TABLES IN SCHEMA _timescaledb_catalog, _timescaledb_config FROM car_tracking;
    REVOKE ALL ON ALL SEQUENCES IN SCHEMA _timescaledb_catalog, _timescaledb_config FROM car_tracking;
    REVOKE ALL ON SCHEMA _timescaledb_catalog, _timescaledb_config, _timescaledb_internal FROM car_tracking;
    SQL
    ```

    Le tabelle di `_timescaledb_internal` (i chunk, di car-tracking) restano come sono.

4. Nei progetti: la password del database come file (`database/data/secrets/db_<account>`, [Database
   condiviso](database.md#collegare-un-servizio)) e niente più ripristini con il loro account (car-tracking:
   `database.py restore`).
5. Controllo: `docker compose ps database-backup` (healthy) e `cat database/backups/*/last-backup.json`.

Le versioni delle immagini sono fisse nei compose (`kit/compose.edge.yml` e gli altri); `kit/edge.py` usa per chiavi
e hash la stessa versione di Authelia, letta da `kit/compose.edge.yml`. Quando ne esce una nuova arriva una pull
request di Dependabot ([Aggiornamenti](aggiornamenti.md#versioni-nuove)).
