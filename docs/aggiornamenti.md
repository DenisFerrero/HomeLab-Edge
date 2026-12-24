# Aggiornamenti automatici

Un solo **Watchtower** (`updates/compose.yml`) aggiorna i servizi di tutti i progetti dietro homelab-edge, invece di
uno per progetto. Parte sempre con homelab-edge (nessun profilo).

- Aggiorna solo i container con l'etichetta `com.centurylinklabs.watchtower.enable=true`: oggi il backend di
  car-tracking, API e app web di Travel Planner. Scarica di nuovo il tag con cui il container è stato creato (es.
  `ghcr.io/<proprietario>/<repository>:2`, `travel-planner-api:1`), lo ricrea con la stessa configurazione e
  cancella l'immagine vecchia. Le migrazioni dei database partono all'avvio dei servizi.
- **Non** aggiorna database, Traefik, Authelia, lldap né sé stesso: hanno versioni fissate nei file e si aggiornano a
  mano ([Installazione](installazione.md#aggiornare), [Database condiviso](database.md#aggiornare-limmagine)).
- Quando: `UPDATES_SCHEDULE` nel `.env` (cron con i secondi, predefinito ogni giorno alle 4:00), dopo i backup
  notturni (database alle 3:30, allegati di Travel Planner alle 3:45).
- Un servizio può **rimandare** il proprio aggiornamento alla notte dopo con l'etichetta
  `com.centurylinklabs.watchtower.lifecycle.pre-update`: il comando gira nel suo container e, se esce con 75,
  Watchtower lascia tutto com'è. Travel Planner lo usa quando il dump notturno del suo database non è riuscito, per
  non applicare migrazioni senza una copia recente.
- **Email dopo ogni aggiornamento**: la manda il monitoraggio (`monitoring-sync`), che entro 5 minuti vede un
  container con un'immagine nuova e scrive agli stessi destinatari degli avvisi del servizio: i membri del suo
  `admin_group` (es. `travel-planner-admin`) e di `monitoring-admin` ([Gruppi e ruoli](gruppi-e-ruoli.md)). Nell'email
  ci sono il servizio, i container e le versioni (es. `1.2.0 -> 1.3.0`). Vale anche per un aggiornamento fatto a mano;
  un aggiornamento non riuscito non manda email (`docker compose logs watchtower`), ma se il servizio non riparte
  avvisa il monitoraggio come sempre. Serve il monitoraggio attivo ([Monitoraggio](monitoraggio.md)).
- Immagini private su GHCR: `docker login ghcr.io` sul server e il montaggio di `config.json` indicato nel file.

## Versioni nuove

Traefik, Authelia, lldap, database, Gatus, CrowdSec, restic, Watchtower e le immagini di Python hanno versioni fisse
nei compose: nessuno le aggiorna da solo, per non cambiare l'accesso o il database di notte. Per non restare indietro
con le correzioni di sicurezza, ogni lunedì **Dependabot** (`.github/dependabot.yml`) le confronta con le ultime
pubblicate e apre una pull request su GitHub, che arriva per email a chi segue il repository:

- **Immagini** (`ingresso-e-servizi`): tutte insieme tranne il database. Leggere le note di rilascio (link nella
  pull request), unire, poi sul server la procedura di [Installazione](installazione.md#aggiornare). La CI controlla
  prima che la configurazione di Authelia generata sia ancora valida con la versione nuova.
- **Database** (`timescale/timescaledb-ha`): una pull request a parte; si unisce seguendo
  [Database condiviso](database.md#aggiornare-limmagine), insieme alla stessa versione nei progetti (car-tracking).
- **CI**: le azioni dei workflow.

Per ricevere le email: su GitHub **Watch** sul repository (almeno "Participating", o "All activity") e le notifiche
email attive nelle impostazioni del proprio account. Le correzioni di sicurezza urgenti di Authelia e Traefik
conviene installarle subito, senza aspettare il fine settimana.

## Nei progetti

I progetti (car-tracking, Travel Planner) non hanno un loro Watchtower: li aggiorna solo questo, altrimenti due
Watchtower aggiornerebbero gli stessi container.

Un servizio nuovo da aggiornare da solo mette l'etichetta `com.centurylinklabs.watchtower.enable=true` sui container
delle sue immagini (mai sul database) e usa un tag che segue le versioni compatibili (es. il numero di versione
maggiore).

Aggiornamento immediato, senza aspettare la notte:

```bash
docker compose run --rm watchtower --run-once
```
