# Preparazione del server

Impostazioni del server (fuori dai compose) da fare una volta, prima o dopo l'[installazione](installazione.md).

## Rotazione dei log

Docker tiene i log di ogni container finché il container esiste. Con il driver `json-file` (il predefinito di molte
installazioni) senza `max-size` crescono senza limite: un servizio che scrive molto, o un container in riavvio
continuo, può riempire il disco e fermare tutti i servizi.

Controllo:

```bash
docker info --format '{{.LoggingDriver}}'   # "local": già a posto (20 MB x 5 file compressi per container)
```

Con `json-file`, in `/etc/docker/daemon.json` (se il file c'è già, aggiungere le due chiavi a quelle presenti):

```json
{
  "log-driver": "local",
  "log-opts": {
    "max-size": "20m",
    "max-file": "5"
  }
}
```

Il driver `local` comprime i file vecchi; `docker logs` e `docker compose logs` funzionano come prima. Poi:

```bash
sudo systemctl restart docker      # i container con restart: unless-stopped ripartono da soli
# L'impostazione vale per i container creati da qui in poi: ricrearli in ogni progetto
cd /srv/homelab-edge && docker compose up -d --force-recreate
cd /srv/<progetto> && docker compose up -d --force-recreate   # car-tracking, Travel Planner, Immich, ...
```

`python3 monitoring/monitor.py setup` avvisa se trova ancora container con log senza limite (`json-file` senza
`max-size`), per esempio uno non ricreato.

Lo spazio libero sui dischi lo controlla il [monitoraggio](monitoraggio.md#container-e-dischi), che avvisa sotto
`MONITORING_DISK_MIN_FREE` (10%).
