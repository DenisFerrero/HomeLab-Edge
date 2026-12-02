# Database condiviso

Un solo PostgreSQL per i servizi del server, con **un database e un account dedicato per ogni servizio**: l'account
di car-tracking apre solo `car_tracking`, quello di Travel Planner solo `travelplanner`; nessuno dei due è
superutente. Il superutente `postgres` lo usa solo `database/database.py`, per creare database, account ed
estensioni.

```text
rete homelab-db (interna, senza Internet)
  homelab-db:5432  PostgreSQL 17 (timescaledb-ha)
     ├─ car_tracking    proprietario car_tracking    timescaledb, citext, pg_stat_statements
     └─ travelplanner   proprietario travelplanner   postgis
        ▲                          ▲
  backend e backup di car-tracking  API e backup di Travel Planner
```

- Immagine `timescale/timescaledb-ha` (Ubuntu, amd64 e arm64): PostgreSQL 17 con TimescaleDB, PostGIS e le versioni
  precedenti di TimescaleDB.
- Servizio `database` in `database/compose.yml`, incluso da `docker-compose.yml`: parte sempre con homelab-edge
  (nessun profilo). Dati nel volume Docker `homelab-db-data`.
- Raggiungibile solo dalla rete `homelab-db`, con il nome `homelab-db` e la porta 5432. Nessuna porta sul server.
- I progetti in modalità [standalone](standalone.md) non lo usano: avviano il loro database, sempre con un account
  dedicato e non con il superutente.

## Dichiarazioni

`databases.toml`, nella cartella di homelab-edge:

```toml
[databases.car_tracking]          # nome del database
owner = "car_tracking"            # account dedicato (predefinito: il nome del database)
extensions = ["timescaledb", "citext", "pg_stat_statements"]
recreate = true                   # il servizio ripristina i dump ricreando il database

[databases.travelplanner]
owner = "travelplanner"
extensions = ["postgis"]
```

Per ogni database `database.py setup`:

1. crea l'account (o lo riallinea): login con password, **non** superutente, nessun ruolo né replica, `CREATEDB` solo
   con `recreate = true`;
2. crea il database con proprietario l'account e toglie `CONNECT` a `PUBLIC`: gli altri account non lo aprono;
3. crea le estensioni come superutente: anche quelle che l'account non potrebbe creare (PostGIS,
   `pg_stat_statements`). Con `pg_stat_statements` l'account può azzerare le statistiche
   (`pg_stat_statements_reset`, per le query lente di car-tracking);
4. con `recreate = true` prepara anche `template1` con le stesse estensioni e gli stessi permessi, così un database
   cancellato e ricreato dal servizio (ripristino, prova settimanale del backup di car-tracking) è identico. Con
   TimescaleDB l'account può scrivere nel catalogo dell'estensione dei propri database e impostare
   `timescaledb.restoring`: è quello che serve a `pg_restore` per caricare un dump senza superutente. I database
   senza `recreate` nascono da `template0`, senza le estensioni di `template1`.

Le password sono in `database/data/secrets/db_<account>` (generate una volta, esadecimali: si scrivono senza
problemi in un indirizzo `postgres://`); quella del superutente in `database/data/secrets/postgres_password`, usata
solo alla prima preparazione del volume. `database/data/` non va mai nel repository.

## Preparazione

```bash
python3 database/database.py setup          # password mancanti, avvio del database, database e account
python3 database/database.py passwords --show
```

Si rilancia dopo ogni modifica di `databases.toml`: aggiunge quello che manca e riallinea permessi e password, non
cancella nulla. `python3 database/database.py sql` mostra le istruzioni senza eseguirle (password nascoste).

La memoria per la regolazione automatica di PostgreSQL (`timescaledb-tune`, alla prima preparazione) è
`DATABASE_MEMORY` nel `.env` (predefinita `2GB`): quella da dedicare al database, non tutta quella del server.

## Collegare un servizio

Nel `.env` del progetto, oltre a `COMPOSE_PROFILES=` vuoto e `EDGE_EXTERNAL=true`:

```dotenv
POSTGRES_HOST=homelab-db
POSTGRES_PASSWORD=<contenuto di database/data/secrets/db_<account>>
DATABASE_EXTERNAL=true
DATABASE_NETWORK=homelab-db
```

Il compose del progetto dichiara la rete del database `external: ${DATABASE_EXTERNAL:-false}` con nome
`${DATABASE_NETWORK:-...}` e il proprio PostgreSQL nel profilo `standalone`, con `depends_on` `required: false`: con
`COMPOSE_PROFILES` vuoto non parte e il servizio usa quello di homelab-edge. Guide dei progetti: car-tracking
`docs/server/install.md`, Travel Planner `docs/produzione.md`.

Un servizio nuovo: una voce in `databases.toml` con le estensioni che le sue migrazioni creano (l'account crea da
solo solo quelle *trusted*, come `citext`), `database.py setup`, poi le variabili sopra.

## Backup e ripristino

Ogni progetto fa il backup del proprio database con il suo account (`pg_dump`) e lo ripristina con i suoi script:
homelab-edge non fa il dump dei database dei servizi. Ruoli e permessi non sono nei dump: li ricrea
`database.py setup` (su un server nuovo: prima `setup`, poi i ripristini dei progetti).

Un dump di TimescaleDB si carica solo con la **stessa versione di TimescaleDB** da cui viene (catalogo
dell'estensione): car-tracking usa la stessa versione di questa immagine anche in standalone, così i dump passano
da un database all'altro. Aggiornando l'immagine, aggiornare anche quella dei progetti.

## Aggiornare l'immagine

1. Backup dei progetti (`docker compose run --rm backup now` in ognuno).
2. Nuova versione in `database/compose.yml`, poi `docker compose pull database && docker compose up -d database`.
3. Estensioni alla nuova versione, in ogni database e in `template1`:

    ```bash
    for db in template1 car_tracking; do
      docker compose exec database psql -X -U postgres -d "$db" -c "ALTER EXTENSION timescaledb UPDATE"
    done
    python3 database/database.py setup --no-start    # permessi sulle tabelle nuove del catalogo
    ```

4. Riavviare i servizi che usano il database.

La versione principale di PostgreSQL (17) non si cambia così: serve un dump e un ripristino di ogni database.
