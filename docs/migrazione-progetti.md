# Migrazione dei progetti

I progetti non hanno più un accesso proprio: Traefik, Authelia, lldap, database e aggiornamenti sono quelli di
homelab-edge, anche in sviluppo. Le installazioni fatte prima si portano qui spostando i dati, senza ricreare gli
utenti. I nomi dei file dei segreti sono gli stessi ovunque.

## Da Travel Planner fino alla M42

Fino alla M42 Travel Planner aveva nel proprio compose Authelia e lldap (configurazione da
`infra/scripts/authelia-setup.sh`, dati in `infra/data/authelia/`) e Caddy sulle porte 80 e 443.

### Dati

| Travel Planner (`infra/data/authelia/`) | homelab-edge (`kit/data/prod/`) |
|---|---|
| `config/db.sqlite3` | `authelia/db.sqlite3` |
| `lldap/` (tutta la cartella) | `lldap/` |
| `secrets/` (tutti i file) | `secrets/` |

`secrets/` contiene `storage_encryption_key` (senza, il database di Authelia non si legge), i segreti di lldap e i
segreti dei client `oidc_client_travel_planner` e `oidc_client_immich`: copiandoli, Travel Planner e Immich non
vanno riconfigurati per il segreto. `configuration.yml` non si copia: lo rigenera `kit/setup.sh`.

### Procedura

1. Backup di Travel Planner (`docker compose run --rm backup now` nel suo `infra/`).
2. Fermare l'Authelia e l'lldap di Travel Planner (`docker compose stop authelia lldap`) e Caddy, che libera le
   porte 80 e 443.
3. In homelab-edge, `.env`:
    - `LDAP_BASE_DN=dc=travelplanner,dc=local` (la base di lldap è scritta nei suoi dati);
    - `BASE_DOMAIN`, `AUTH_HOST`, `USERS_HOST`, `TRAVEL_PLANNER_HOST`, `IMMICH_HOST`.
4. Copiare i dati come nella tabella, poi:

    ```bash
    sudo chown -R 1000:1000 kit/data/prod/lldap        # LLDAP_UID:LLDAP_GID
    sudo kit/setup.sh
    ```

    `setup.sh` crea i gruppi mancanti (`immich-admin` se non c'era) e non tocca utenti, password e gruppi esistenti.
5. Travel Planner aggiornato, con il database spostato nel [database condiviso](database.md): procedura nella sua
   guida (`docs/produzione.md`).
6. Immich: Issuer URL `https://AUTH_HOST`, scope `openid profile email immich`, Role Claim `immich_role`.

## Da un progetto con il kit copiato

Fino a homelab-edge 1.3 il kit era copiato nei progetti, che potevano avviarlo da soli (modalità standalone): Travel
Planner dalla M43 alla M44 in `infra/edge/`, car-tracking in `edge/`. Utenti, gruppi, password, passkey e
identificativi degli utenti per i servizi passano con l'archivio del backup del kit.

1. Nel progetto, **prima di aggiornarlo** alla versione senza kit, backup e spegnimento:

    ```bash
    docker compose -f infra/docker-compose.yml run --rm edge-backup now     # archivio in infra/edge/backups/
    docker compose -f infra/docker-compose.yml --profile standalone down    # toglie i container e la rete edge
    ```

    (car-tracking: gli stessi comandi senza `-f infra/docker-compose.yml`, archivio in `edge/backups/`, e
    `down` con `--profile standalone --profile autoupdate --profile offsite`; guida in `docs/server/install.md`.) `down` non
    tocca i dati (sono cartelle), ma toglie la rete `edge` creata dal progetto: homelab-edge crea la sua. Fare anche
    il backup del database del progetto, che va spostato nel database condiviso.

2. In homelab-edge (appena installato, senza utenti):
    - stesso `LDAP_BASE_DN`, `BASE_DOMAIN` e `AUTH_HOST` del progetto (le passkey sono legate al dominio di
      `AUTH_HOST`: se cambia vanno registrate di nuovo);
    - `services.toml` include il `service.toml` del progetto e il `.env` definisce le sue variabili
      (`TRAVEL_PLANNER_HOST`, `CAR_TRACKING_HOST`);
    - ripristino e preparazione:

    ```bash
    kit/restore.sh /percorso/infra/edge/backups/edge-AAAAMMGG-HHMMSS.tar.gz
    kit/setup.sh
    ```

    Il segreto del client resta lo stesso (è nell'archivio), quindi il servizio non va riconfigurato per il segreto.

3. Database del progetto nel [database condiviso](database.md) e progetto aggiornato, come nella sua guida (Travel
   Planner `docs/produzione.md`, car-tracking `docs/server/install.md`).

Se homelab-edge ha già utenti (altri servizi), il ripristino sostituirebbe i suoi dati: in quel caso si aggiunge il
servizio come in [Aggiungere un servizio](aggiungere-un-servizio.md), si ricreano in lldap gli utenti del progetto
(stessa email: Travel Planner e car-tracking ricollegano l'account per email) e ognuno registra di nuovo la passkey.
Il segreto del client si può tenere copiando `oidc_client_<id>` del progetto in `kit/data/prod/secrets/` prima di
`kit/setup.sh`.

## Cosa cambia per gli utenti

- Se `AUTH_HOST` è diverso dall'indirizzo di accesso di prima, cambia l'emittente (issuer) dei token: va aggiornato
  nei servizi, e le passkey eventualmente registrate vanno registrate di nuovo (sono legate al dominio).
- Con il database di Authelia copiato, gli identificativi degli utenti (`sub`) restano gli stessi. Se non lo si
  copia, Travel Planner ricollega comunque gli account per email al primo accesso.
- La prima volta che entrano dopo la migrazione, gli utenti senza passkey la registrano con il codice via email
  ([Passkey](passkey.md)): ora l'accesso chiede password e passkey.
- Un amministratore di Travel Planner deve essere in `travel-planner` **e** in `travel-planner-admin`.
