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
- I progetti in produzione non hanno un loro PostgreSQL: usano questo, ognuno con il suo database e il suo account.
  In sviluppo hanno il loro (nei loro compose di sviluppo).
- Backup notturno di tutti i database, controllo di integrità settimanale e ripristino:
  [Backup dei database](backup-database.md).

## Dichiarazioni

`databases.toml`, nella cartella di homelab-edge:

```toml
[databases.car_tracking]          # nome del database
owner = "car_tracking"            # account dedicato (predefinito: il nome del database)
extensions = ["timescaledb", "citext", "pg_stat_statements"]
service = "car-tracking"          # id del servizio: i suoi amministratori ricevono gli avvisi sul backup
exclude_data = ["opencellid_cells", "opencellid_imports"]   # tabelle nei dump senza dati

[databases.travelplanner]
owner = "travelplanner"
extensions = ["postgis"]
service = "travel-planner"
```

Per ogni database `database.py setup`:

1. crea l'account (o lo riallinea): login con password, **non** superutente, nessun ruolo né replica, non può creare
   database (`NOCREATEDB`);
2. crea il database da `template0` (senza le estensioni di `template1`) con proprietario l'account e toglie
   `CONNECT` a `PUBLIC`: gli altri account non lo aprono;
3. crea le estensioni come superutente: anche quelle che l'account non potrebbe creare (PostGIS,
   `pg_stat_statements`). Con `pg_stat_statements` l'account può azzerare le statistiche
   (`pg_stat_statements_reset`, per le query lente di car-tracking).

Il servizio non cancella né ricrea mai il suo database: il ripristino lo fa il superutente con
`database.py restore` ([Backup dei database](backup-database.md#ripristino)).

Le password sono in `database/data/secrets/db_<account>` (generate una volta, esadecimali: si scrivono senza
problemi in un indirizzo `postgres://`); quella del superutente in `database/data/secrets/postgres_password`, usata
alla prima preparazione del volume e dal backup. La cartella è chiusa agli altri utenti del server (700), i file sono
leggibili (644) perché ogni servizio monta il suo come singolo file, qualunque sia l'utente del suo container.
`database/data/` non va mai nel repository.

## Preparazione

```bash
python3 database/database.py setup          # password mancanti, avvio del database, database e account
python3 database/database.py passwords --show
```

Si rilancia dopo ogni modifica di `databases.toml`: aggiunge quello che manca e riallinea permessi e password, non
cancella nulla. `python3 database/database.py sql` mostra le istruzioni senza eseguirle (password nascoste). Scrive
anche `database/data/databases.list`, l'elenco dei database di cui `database-backup` fa il backup, e avvia (o
riavvia, se l'elenco è cambiato) `database-backup`.

## Regolazione

`database.py setup` scrive anche i parametri di PostgreSQL (`ALTER SYSTEM`, in `postgresql.auto.conf` del volume),
ricavati da `DATABASE_MEMORY` nel `.env` (predefinita `2GB`: la memoria da dedicare al database, non tutta quella del
server) e dai processori del server. Se uno dei parametri cambiati vale solo dopo un riavvio (memoria condivisa,
connessioni, processi in background), riavvia il database: i servizi perdono le connessioni per qualche secondo e le
riaprono da soli. Dopo aver cambiato `DATABASE_MEMORY` basta rilanciare `setup`; `database.py sql` mostra i valori.

| Parametro | Con 2GB | Perché |
|---|---|---|
| `max_connections` | 50 | car-tracking ne apre al più 10, Travel Planner 20, più backup e `psql` a mano |
| `shared_buffers` / `effective_cache_size` | 512MB / 1536MB | un quarto e tre quarti della memoria |
| `work_mem` | 16MB | ordinamenti e raggruppamenti (copertura e statistiche di car-tracking) senza file temporanei |
| `maintenance_work_mem` | 128MB | indici e `VACUUM`; vale per ognuno dei 3 processi di autovacuum |
| `autovacuum_naptime` | 30s | righe aggiornate spesso: dispositivi di car-tracking a ogni posizione, versione dei viaggi |
| `checkpoint_timeout` / `max_wal_size` | 15min / 1GB | poche scritture: meno checkpoint, meno pagine intere nel WAL |
| `random_page_cost` / `effective_io_concurrency` | 1.1 / 200 | disco SSD |
| `jit` | off | query brevi: la compilazione costa più di quanto fa risparmiare |
| `idle_in_transaction_session_timeout` | 10min | una transazione dimenticata aperta terrebbe i lock e fermerebbe l'autovacuum |
| `log_min_duration_statement`, `log_lock_waits`, `log_temp_files` | 1s, on, 64MB | query lente, attese di lock e file temporanei grandi nel log del container |

Gli altri (processi paralleli e di TimescaleDB, WAL, lock per i chunk) sono in `tuning()` di `database/database.py`,
con il motivo accanto. Le query lente si leggono con `docker compose logs database`; per car-tracking anche nel suo
registro della piattaforma (`pg_stat_statements`).

## Collegare un servizio

Il compose del progetto collega i servizi che usano il database alla rete esterna `homelab-db` (interna, senza
Internet); host `homelab-db`, porta 5432, database e account vanno nella sua configurazione, la password **come
file**: `database/data/secrets/db_<account>` montato in sola lettura (es. in `/run/secrets/db_password`) e letto dal
servizio, mai copiato in una variabile d'ambiente ([perché](aggiungere-un-servizio.md#segreti-solo-come-file)).
Guide dei progetti: car-tracking `docs/server/install.md`, Travel Planner `docs/produzione.md`.

```yaml
    volumes:
      - ../homelab-edge/database/data/secrets/db_car_tracking:/run/secrets/db_password:ro
```

Un servizio nuovo: una voce in `databases.toml` con le estensioni che le sue migrazioni creano (l'account crea da
solo solo quelle *trusted*, come `citext`) e `service` (il suo id, per gli avvisi sul backup), `database.py setup`,
poi le impostazioni sopra. `exclude_data` elenca le tabelle che i dump salvano senza dati: solo per dati che il
servizio ricrea da sé dopo un ripristino (copie scaricate da Internet, cache), mai per dati degli utenti.

## Backup e ripristino

homelab-edge fa ogni notte il backup di tutti i database (`database-backup`, come superutente) e li ripristina con
`database.py restore`: [Backup dei database](backup-database.md). Ruoli e permessi non sono nei dump: li ricrea
`database.py setup` (su un server nuovo: prima `setup`, poi `restore`).

Un dump di TimescaleDB si carica solo con la **stessa versione di TimescaleDB** da cui viene (catalogo
dell'estensione): car-tracking usa la stessa versione di questa immagine anche in sviluppo e nei test, così i dump
passano da un database all'altro. Aggiornando l'immagine, aggiornare anche quella dei progetti.

## Aggiornare l'immagine

1. Backup di tutti i database: `docker compose exec database-backup sh /scripts/backup.sh now`.
2. Nuova versione in `database/compose.yml` (anche per `database-backup`: sempre la stessa immagine), poi
   `docker compose pull database database-backup && docker compose up -d database database-backup`.
3. Estensioni alla nuova versione, in ogni database che le usa:

    ```bash
    docker compose exec database psql -X -U postgres -d car_tracking -c "ALTER EXTENSION timescaledb UPDATE"
    ```

4. Riavviare i servizi che usano il database.
5. Prova di ripristino del backup del punto 1 in un database a parte (`--into`,
   [Backup dei database](backup-database.md#prova-senza-toccare-il-database-in-uso)).

La versione principale di PostgreSQL (17) non si cambia così: serve un dump e un ripristino di ogni database.
