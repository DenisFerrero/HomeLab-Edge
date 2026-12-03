# Copia dei backup fuori dal server

I backup notturni restano sul server: un disco guasto, un furto o un ransomware li perde insieme ai dati. Il servizio
`offsite` (`offsite/compose.yml`) ogni notte alle `OFFSITE_TIME` (5:00, dopo i backup dei servizi e gli
aggiornamenti) copia tutte le cartelle dei backup in un altro posto con **restic**:

- **cifrate** sul server con la password del repository: la destinazione vede solo dati illeggibili;
- **deduplicate**: ogni notte viaggia solo quello che è cambiato;
- **storico**: 7 copie giornaliere, 4 settimanali, 12 mensili (`OFFSITE_KEEP_*`);
- **verificate**: ogni notte restic rilegge dalla destinazione il 2% dei dati (`OFFSITE_CHECK_SUBSET`), ogni volta una
  parte diversa.

Un solo job per tutto il server; le cartelle le dichiarano i servizi:

| Cartella | Da dove |
|---|---|
| `kit/backups` (`EDGE_BACKUP_DIR`) | Authelia e lldap (backup del kit) |
| `database/backups` | dump di tutti i database condivisi ([Backup dei database](backup-database.md)), sempre |
| `../car-tracking/workspace/car-tracking/volumes/backups` | dump di car-tracking (campo `backup` di `edge/service.toml`) |
| `../Travel-planner/infra/backups` | dump e allegati di Travel Planner (`infra/edge/service.toml`) |
| cartelle di Immich | `services.d/immich.toml`, da attivare (vedi sotto) |

Il campo `backup` di una dichiarazione ([Aggiungere un servizio](aggiungere-un-servizio.md)) contiene percorsi
relativi al file della dichiarazione o assoluti, tutti dentro `OFFSITE_ROOT` (predefinito la cartella che contiene
homelab-edge e i repository, es. `/srv`), l'unica cartella montata, in sola lettura, nel container.

## Copia non cancellabile dal server

Il server ha la password e le credenziali della destinazione: chi lo prende (un ransomware, un servizio bucato fino a
root) può usarle per cancellare anche le copie, proprio quando servirebbero. Per questo la destinazione va preparata
in modo che **le credenziali del server non bastino a perdere le copie**; come, dipende dalla destinazione (sotto,
nelle sezioni di ognuna):

| Destinazione | Protezione | Pulizia delle copie vecchie |
|---|---|---|
| Hetzner Storage Box | snapshot automatici nel pannello di Hetzner: il server (sottoaccount SFTP) non li vede né li cancella | dal server (`OFFSITE_PRUNE=true`) |
| Backblaze B2 | chiave **senza** il permesso di cancellare (`deleteFiles`) e bucket che tiene le versioni vecchie per 30 giorni: il server può solo nasconderle | dal server: i file "cancellati" restano 30 giorni |
| Un altro computer | rest-server in **sola aggiunta** (`--append-only`): il server aggiunge, non cancella | sull'altro computer (`OFFSITE_PRUNE=false` sul server) |

Così, anche con il server perso del tutto, restano almeno le copie degli ultimi 30 giorni (Storage Box e B2) o tutte
(rest-server). Ogni notte `offsite` le verifica come prima.

## Scegliere la destinazione

| Destinazione | Spazio | Note |
|---|---|---|
| **Hetzner Storage Box** (SFTP) | da 1 TB, pochi euro al mese | in Europa, nessun costo per il traffico, snapshot anche lato Hetzner; la scelta consigliata se serve spazio per le foto |
| **Backblaze B2** (S3) | 10 GB gratis, poi a consumo | gratis basta per database e accessi, non per le foto di Immich |
| **Un altro computer** (SFTP o rest-server) | quello del disco | a casa di un parente o in ufficio; tenerlo acceso alle 5:00 |

Per database e accessi (pochi GB) va bene anche B2 gratis; con le foto di Immich serve una Storage Box o un disco
altrove.

## Installazione

1. Scegliere la destinazione e riempire nel `.env` `OFFSITE_REPOSITORY` e le credenziali (esempi sotto).
2. `python3 offsite/offsite.py setup`: scrive l'elenco delle cartelle, genera la password del repository, crea il
   repository nella destinazione e avvia `offsite`.
3. **Copiare la password** (`offsite/data/secrets/restic_password`) in un password manager o su carta, fuori dal
   server. Senza, la copia non si legge più: e il server potrebbe essere proprio quello perso.
4. Aggiungere `offsite` a `COMPOSE_PROFILES` nel `.env`: `COMPOSE_PROFILES=offsite`.
5. Una prima copia subito: `docker compose run --rm offsite now`.

`offsite.py show` mostra destinazione e cartelle senza toccare niente; `setup` si rilancia dopo aver aggiunto un
servizio con `backup`.

### Hetzner Storage Box

Nel pannello della Storage Box: attivare SSH, creare un sottoaccount (o usare quello principale). Sul server, una
chiave solo per le copie (nei nomi predefiniti, che ssh nel container trova da solo):

```bash
mkdir -p offsite/data/ssh
ssh-keygen -t ed25519 -N "" -f offsite/data/ssh/id_ed25519
cat offsite/data/ssh/id_ed25519.pub     # da aggiungere nel pannello (chiavi SSH della Storage Box)
ssh-keyscan u123456.your-storagebox.de > offsite/data/ssh/known_hosts
```

SFTP sulla porta 22, la predefinita:

```bash
OFFSITE_REPOSITORY=sftp:u123456@u123456.your-storagebox.de:/homelab
```

Protezione: nel pannello della Storage Box (Hetzner Console → Storage Box → **Snapshots**) attivare gli snapshot
automatici, uno al giorno, conservandone almeno 30. Gli snapshot li fa e li cancella solo Hetzner, dal pannello:
con la chiave del server non si toccano. Usare per il server un **sottoaccount** limitato alla cartella `homelab`,
non l'account principale (che può entrare nel pannello solo con la sua password). Ripristino da uno snapshot: dal
pannello di Hetzner (ripristino dello snapshot), poi come al solito da `OFFSITE_REPOSITORY`.

### Backblaze B2

Creare un bucket privato e una chiave applicativa limitata a quel bucket:

```bash
OFFSITE_REPOSITORY=s3:s3.eu-central-003.backblazeb2.com/<bucket>/homelab   # endpoint mostrato dal bucket
OFFSITE_AWS_ACCESS_KEY_ID=<keyID>
OFFSITE_AWS_SECRET_ACCESS_KEY=<applicationKey>
```

Le credenziali arrivano al container come file: `offsite.py setup` le scrive in `offsite/data/secrets/` (permessi
600), `offsite.sh` le carica solo nel processo di restic. Dopo averle cambiate nel `.env`, rilanciare `setup`.

Protezione:

- Regole del ciclo di vita del bucket (**Lifecycle Settings**): *Keep prior versions for this number of days*, 30.
  Un file cancellato o sovrascritto resta come versione nascosta per 30 giorni.
- La chiave applicativa del server con i soli permessi `listBuckets`, `listFiles`, `readFiles`, `writeFiles`
  (**senza** `deleteFiles`), creata con la CLI di B2 perché la pagina web non permette di sceglierli uno per uno:

    ```bash
    b2 key create --bucket <bucket> homelab-server listBuckets,listFiles,readFiles,writeFiles
    ```

  Con questa chiave restic fa tutto (anche togliere i suoi file di blocco e le copie vecchie, che diventano versioni
  nascoste), ma nessuna versione si cancella davvero prima dei 30 giorni.

### Un altro computer

Con [rest-server](https://github.com/restic/rest-server) sull'altro computer, in **sola aggiunta**: il server può
aggiungere copie (e togliere i file di blocco di restic) ma non cancellare né sovrascrivere dati.

```bash
# sull'altro computer
docker run -d --name rest-server --restart unless-stopped -p 8000:8000 -v /dati/restic:/data \
  -e OPTIONS="--append-only --private-repos" restic/rest-server:0.14.0
docker exec -it rest-server create_user homelab      # password per il server
```

Sul server `OFFSITE_REPOSITORY=rest:https://homelab:<password>@host:8000/homelab/` (HTTPS con un certificato, o
`rest:http://...` solo nella rete di casa o in una VPN) e `OFFSITE_PRUNE=false`. Le copie vecchie le toglie l'altro
computer, una volta alla settimana, con restic sul repository locale (serve la password del repository):

```bash
restic -r /dati/restic/homelab forget --host homelab --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune
```

Una cartella SFTP semplice (`OFFSITE_REPOSITORY=sftp:utente@host:/percorso`) funziona, ma è cancellabile dal server:
in quel caso servono snapshot del disco sull'altro computer (es. ZFS o Btrfs) che il server non può toccare.

## Immich

Immich fa da sé i dump del suo database in `UPLOAD_LOCATION/backups`; le foto sono il resto di `UPLOAD_LOCATION`.
In `services.d/immich.toml` togliere il commento a `backup` con i percorsi reali (dentro `OFFSITE_ROOT`): solo i dump
se la destinazione è piccola, anche `library`, `upload` e `profile` per le foto. Le miniature e i video ricodificati
non servono (Immich li rifà). Poi `python3 offsite/offsite.py setup`. La prima copia delle foto può durare ore.

## Controllo

- `offsite` ha un healthcheck: diventa non sano se l'ultima copia non è riuscita o ha più di 26 ore, e il controllo
  "Container" di homelab-edge del [monitoraggio](monitoraggio.md#container-e-dischi) avvisa `monitoring-admin`.
  Anche una cartella dichiarata che non esiste (il resto viene copiato comunque) rende la copia non riuscita.
- Esito dell'ultima copia: `offsite/data/status/last-offsite.json`; dettagli: `docker compose logs offsite`.
- Copie presenti: `docker compose run --rm offsite restic snapshots`.

## Ripristino

Dal server (o da un altro computer con Docker e una copia di homelab-edge, `.env` e password del repository):

```bash
docker compose run --rm offsite restic snapshots
docker compose run --rm -v /srv/ripristino:/restore offsite restic restore latest --target /restore
```

In `/srv/ripristino/source/` ci sono le cartelle dei backup com'erano: si usa poi il ripristino di ogni servizio
(`kit/restore.sh` per Authelia e lldap, [Backup e ripristino](backup-ripristino.md); `database.py restore` per i
database condivisi, [Backup dei database](backup-database.md#ripristino); quello degli allegati di Travel Planner e
di Immich nelle loro guide). Una sola cartella: `restore latest --target /restore --include
/source/homelab-edge/kit/backups`. Una copia più vecchia: l'ID mostrato da `snapshots` al posto di `latest`.

Se il server non c'è più, su un computer nuovo bastano: questo repository, il `.env` (o almeno
`OFFSITE_REPOSITORY` e le credenziali), la password del repository e, per SFTP, la chiave in `offsite/data/ssh/`.
Conviene tenere una copia di `.env` e `offsite/data/` insieme alla password, fuori dal server.

Una prova completa del ripristino, ogni tanto, è l'unico modo di sapere che i backup servono davvero.
