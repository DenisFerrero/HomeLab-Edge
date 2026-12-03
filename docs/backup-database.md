# Backup dei database

Il servizio `database-backup` (`database/compose.yml`, script `database/backup.sh`) fa ogni notte il backup di
**tutti i database di `databases.toml`** con il superutente: i progetti non devono fare niente. Stessa immagine del
database, quindi `pg_dump` e `pg_restore` della stessa versione di PostgreSQL e di TimescaleDB.

- Ogni giorno alle `DATABASE_BACKUP_TIME` (03:30, ora di `TZ`) un `pg_dump -Fc` di ogni database. Le tabelle di
  `exclude_data` ([Dichiarazioni](database.md#dichiarazioni)) ci sono senza dati: dopo un ripristino sono vuote e il
  servizio le riempie da sé (car-tracking riscarica le celle di OpenCelliD).
- All'avvio del container, subito il backup dei database che non ne hanno uno riuscito nelle ultime 24 ore (server
  spento di notte, database appena aggiunto: `database.py setup` riavvia il container quando cambia l'elenco).
- Ogni dump viene **riletto tutto** (`pg_restore --list` e `pg_restore -f /dev/null`) prima di contare come riuscito:
  un file troncato o illeggibile è un backup non riuscito.
- Una volta alla settimana, dopo il backup, il **controllo di integrità** dei database in uso (sotto).

Non c'è una prova automatica di ripristino: il ripristino si prova a mano con `--into` (sotto), per esempio dopo un
aggiornamento dell'immagine.

## Cartelle e file

```text
database/backups/                              (755)
  car_tracking/                                (755)
    daily/                                     (700) ultimi DATABASE_BACKUP_KEEP_DAILY (7)
      car_tracking-20261203-033000.dump        (600)
    weekly/                                    (700) copia del lunedì, ultime DATABASE_BACKUP_KEEP_WEEKLY (4)
    monthly/                                   (700) copia del giorno 1, ultime DATABASE_BACKUP_KEEP_MONTHLY (6)
    last-backup.json                           (644) esito dell'ultimo backup
    last-check.json                            (644) esito dell'ultimo controllo di integrità
  travelplanner/
    ...
```

- Nome dei dump: `<database>-AAAAMMGG-HHMMSS.dump` (formato custom di `pg_dump`, compresso).
- Le copie settimanali e mensili sono collegamenti allo stesso file del giorno (nessuno spazio in più finché il
  giornaliero esiste); `0` in `DATABASE_BACKUP_KEEP_WEEKLY` o `..._MONTHLY` le spegne.
- I dump contengono tutti i dati dei servizi: sono di root e leggibili solo da root (cartelle 700, file 600). Gli
  esiti sono leggibili da tutti.
- `database/backups/` non va mai nel repository; la [copia fuori dal server](backup-offsite.md) la prende da sé.

### Esiti per i progetti

I file di stato si scrivono in modo atomico (file temporaneo e `mv`): chi li legge non ne vede mai uno a metà. Un
progetto che vuole mostrare l'esito del backup del suo database (pagina di stato, amministrazione) monta in sola
lettura `../homelab-edge/database/backups/<database>` e legge:

```js
// last-backup.json
{"time": "2026-12-03T03:30:12+01:00", "ok": true, "error": null,
 "file": "daily/car_tracking-20261203-033000.dump", "bytes": 1834567}
// se non è riuscito
{"time": "2026-12-03T03:30:02+01:00", "ok": false,
 "error": "pg_dump: error: connection to server at \"homelab-db\" ... failed", "file": null, "bytes": null}

// last-check.json
{"time": "2026-12-06T03:31:40+01:00", "ok": true, "error": null}
```

`time` è l'ora del tentativo (ISO 8601 con il fuso), `file` il dump relativo alla cartella del database, `bytes` la
sua dimensione. Un backup non riuscito non cancella i dump precedenti: l'ultimo buono resta in `daily/`.

## Controllo di integrità

Il giorno `DATABASE_CHECK_DAY` (7 = domenica; 1 = lunedì; `off` lo spegne), dopo il backup, `pg_amcheck` legge
tutte le tabelle e gli indici B-tree di ogni database **in uso** e verifica che pagine, righe e indici siano coerenti:
trova i dati rovinati da un disco o da una memoria difettosi, che un dump potrebbe non notare (o notare solo il giorno
in cui si legge proprio quella riga). Non blocca le scritture dei servizi. L'estensione `amcheck` serve solo durante
il controllo: se il database non l'ha, la crea e poi la toglie (non finisce nei dump).

Con dati rovinati `last-check.json` ha `"ok": false` e il primo problema; l'elenco completo è nel log
(`docker compose logs database-backup`). Il backup di quel database di solito non riesce più dalla notte stessa: il
dump buono più recente resta in `daily/`, `weekly/` e `monthly/` e nella copia fuori dal server.

## Controllo e avvisi

- Il container ha un controllo di salute: diventa non sano se un database non ha un backup riuscito nelle ultime 26
  ore. Lo segnala il controllo "Container" di homelab-edge del [monitoraggio](monitoraggio.md#container-e-dischi).
- Per ogni database il monitoraggio ha anche il controllo **Backup del database &lt;nome&gt;**: email quando l'ultimo
  backup o l'ultimo controllo di integrità non sono riusciti, quando il backup ha più di 26 ore o il controllo più di 8
  giorni. Va agli amministratori del servizio indicato da `service` in `databases.toml` (es. `car-tracking-admin`) e
  a `monitoring-admin`; senza `service`, solo a `monitoring-admin`.

```bash
docker compose ps database-backup
docker compose logs database-backup
cat database/backups/*/last-backup.json database/backups/*/last-check.json
```

A mano:

```bash
docker compose exec database-backup sh /scripts/backup.sh now                 # tutti i database
docker compose exec database-backup sh /scripts/backup.sh now car_tracking    # uno solo
docker compose exec database-backup sh /scripts/backup.sh check               # controllo di integrità
```

## Ripristino

Il ripristino lo fa il superutente con `database.py`, dalla cartella di homelab-edge. **Prima si ferma il servizio**
che usa il database (altrimenti continua a scrivere mentre il database viene sostituito, o ci riprova subito dopo):

```bash
cd /srv/car-tracking/workspace/car-tracking && docker compose stop      # il servizio del database
cd /srv/homelab-edge
sudo ls database/backups/car_tracking/daily                            # i dump sono leggibili solo da root
python3 database/database.py restore car_tracking \
  database/backups/car_tracking/daily/car_tracking-20261203-033000.dump --yes
cd /srv/car-tracking/workspace/car-tracking && docker compose start
```

`restore`:

1. chiude le connessioni rimaste e cancella il database;
2. lo ricrea come `setup`: proprietario l'account del servizio, `CONNECT` tolto a `PUBLIC`, estensioni create dal
   superutente;
3. con TimescaleDB chiama `timescaledb_pre_restore()`, carica il dump (proprietari degli oggetti come nel dump) e poi
   `timescaledb_post_restore()`, e riavvia i lavori in background (compressione, retention, aggregati continui);
4. aggiorna le statistiche (`ANALYZE`).

Senza `--yes` si ferma: il ripristino cancella tutti i dati attuali del database. Se `pg_restore` segnala errori il
comando finisce con un errore e il database va controllato prima di riavviare il servizio.

### Prova senza toccare il database in uso

```bash
python3 database/database.py restore car_tracking \
  database/backups/car_tracking/daily/car_tracking-20261203-033000.dump --into car_tracking_prova
docker compose exec database psql -U postgres -d car_tracking_prova -c '\dt+'
docker compose exec database psql -U postgres -c 'DROP DATABASE car_tracking_prova'   # alla fine
```

`--into` ripristina in un database a parte, con lo stesso proprietario e le stesse estensioni; il servizio resta
acceso. Il nome non può essere quello di un altro database di `databases.toml`.

### Da dove viene il dump

- `database/backups/<database>/{daily,weekly,monthly}`: sul server.
- La [copia fuori dal server](backup-offsite.md#ripristino): restic restituisce le cartelle com'erano
  (`/source/homelab-edge/database/backups/...`); il dump si passa a `restore` con il suo percorso.
- Un dump fatto da un progetto (con il suo account, `pg_dump -Fc`): funziona se gli oggetti erano dello stesso
  account dichiarato in `databases.toml`.

Su un server nuovo: prima `python3 database/database.py setup` (account, password ed estensioni non sono nei dump),
poi `restore` di ogni database. Un dump di TimescaleDB si carica con la stessa versione di TimescaleDB da cui viene:
l'immagine contiene anche le versioni precedenti; aggiornare l'estensione dopo il ripristino come in [Aggiornare
l'immagine](database.md#aggiornare-limmagine).

## Impostazioni

Nel `.env` (valori predefiniti in `.env.example`):

| Variabile | Predefinita | |
|---|---|---|
| `DATABASE_BACKUP_TIME` | `03:30` | ora del backup notturno (prima della copia fuori dal server, `OFFSITE_TIME`) |
| `DATABASE_BACKUP_KEEP_DAILY` | `7` | dump giornalieri tenuti (almeno 1) |
| `DATABASE_BACKUP_KEEP_WEEKLY` | `4` | copie del lunedì tenute (`0`: nessuna) |
| `DATABASE_BACKUP_KEEP_MONTHLY` | `6` | copie del giorno 1 tenute (`0`: nessuna) |
| `DATABASE_CHECK_DAY` | `7` | giorno del controllo di integrità, 1 (lunedì) ... 7 (domenica), `off` per spegnerlo |

Dopo una modifica: `docker compose up -d database-backup`.

## Sicurezza

`database-backup` gira come root (per scrivere in `database/backups` qualunque sia l'utente che ha preparato la
cartella) ma con la sola capacità di superare i permessi dei file, senza privilegi guadagnabili, con il file system in
sola lettura e solo sulla rete `homelab-db` (nessun accesso a Internet). La password del superutente la legge da un
file montato, mai da una variabile d'ambiente.
