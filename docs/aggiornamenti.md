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
  notturni dei progetti (3:00 Travel Planner, 3:30 car-tracking).
- Resoconto facoltativo: `UPDATES_NOTIFICATION_URL`, un URL shoutrrr (email `smtp://...`, Telegram,
  ntfy...).
- Immagini private su GHCR: `docker login ghcr.io` sul server e il montaggio di `config.json` indicato nel file.

## Nei progetti

Con homelab-edge il Watchtower del progetto resta spento, altrimenti due Watchtower aggiornerebbero gli stessi
container:

| Progetto | Standalone | Dietro homelab-edge |
|---|---|---|
| car-tracking | profilo `autoupdate` (`COMPOSE_PROFILES=standalone,autoupdate`) | `COMPOSE_PROFILES=` vuoto: lo aggiorna homelab-edge |
| Travel Planner | profilo `standalone` | `COMPOSE_PROFILES=` vuoto: lo aggiorna homelab-edge |

Un servizio nuovo da aggiornare da solo mette l'etichetta `com.centurylinklabs.watchtower.enable=true` sui container
delle sue immagini (mai sul database) e usa un tag che segue le versioni compatibili (es. il numero di versione
maggiore).

Aggiornamento immediato, senza aspettare la notte:

```bash
docker compose run --rm watchtower --run-once
```
