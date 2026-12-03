# Monitoraggio

**Gatus** (`monitoring/compose.yml`) controlla ogni minuto i servizi del server e scrive agli amministratori quando
uno smette di rispondere, e di nuovo quando torna. I destinatari non si scrivono da nessuna parte: sono gli utenti
di lldap nei gruppi degli amministratori, gli stessi che Authelia usa per l'accesso.

```text
services.toml (health, admin_group) ──monitor.py setup──> controlli di Gatus (endpoints.yaml)
lldap: membri dei gruppi -admin ──monitoring-sync, ogni 5 min──> destinatari (alerting.yaml)
docker-proxy: stato dei container, dischi ──monitoring-sync, ogni 5 min──> Gatus (controlli inviati)
Gatus ──3 controlli falliti di fila──> email (SMTP di Authelia) ──> amministratori del servizio + monitoring-admin
monitoring-sync ──immagine nuova di un container, Gatus fermo──> email (SMTP di Authelia) ──> stessi destinatari
```

## Chi riceve cosa

| Controlli | Destinatari |
|---|---|
| Traefik, Authelia, lldap, database condiviso, container di homelab-edge, spazio su disco, certificati | membri di `monitoring-admin` |
| un servizio con `health` (car-tracking, Travel Planner, Immich) e i suoi container | membri del suo `admin_group` (es. `car-tracking-admin`) e di `monitoring-admin` |
| [backup e controllo di integrità](#backup-dei-database) di un database condiviso | membri dell'`admin_group` del servizio indicato da `service` in `databases.toml` e di `monitoring-admin` |
| [aggiornamenti](#aggiornamenti) di un servizio (Watchtower o a mano) | come gli avvisi del servizio |
| [Gatus fermo](#gatus-fermo) | membri di `monitoring-admin` |

- `monitoring-admin` è l'`admin_group` del servizio `monitoring` (`services.d/monitoring.toml`): riceve tutto.
  `kit/setup.sh` ci mette il primo amministratore, come in tutti i gruppi.
- `monitoring` apre la pagina di stato `https://MONITORING_HOST` (solo da casa o dalla VPN, poi Authelia con il
  secondo fattore).
- Si cambia chi riceve gli avvisi solo in lldap, aggiungendo o togliendo le persone dai gruppi: entro 5 minuti
  `monitoring-sync` riscrive i destinatari e Gatus li ricarica da sé. Gli avvisi già partiti non si ripetono.
- Un gruppo senza nessuno (o senza email) passa a `monitoring-admin`; se è vuoto anche quello, gli avvisi vanno a
  `SMTP_FROM`.
- Ogni avviso parte dopo **3 controlli falliti di fila** (3 minuti con `MONITORING_INTERVAL=1m`): un riavvio o un
  aggiornamento notturno di Watchtower non manda email. Quando il servizio risponde di nuovo per 2 controlli arriva
  l'email "resolved".

`monitoring-sync` legge lldap con l'account **`monitoring-reader`**, nel gruppo `lldap_strict_readonly`: vede utenti,
gruppi ed email ma non può cambiare nulla, e non è in nessun gruppo dei servizi (non entra da nessuna parte). La sua
password la genera `monitor.py setup` in `monitoring/data/secrets/lldap_password`.

## Installazione

Nel `.env`: `MONITORING_HOST` (DNS verso il server, come gli altri indirizzi). La posta è quella di Authelia
(`SMTP_*`). Poi:

```bash
kit/setup.sh                          # regola di Authelia per MONITORING_HOST, gruppi monitoring e monitoring-admin
python3 monitoring/monitor.py setup   # controlli, account di sola lettura, destinatari, avvio di Gatus
```

`monitor.py setup` stampa ogni controllo con i suoi destinatari. Si rilancia dopo ogni modifica ai servizi, a
`databases.toml` o al `.env` (un servizio nuovo, un `health` cambiato, `SMTP_PASSWORD`); i cambi nei gruppi di lldap
no, li segue `monitoring-sync`.

La password del server di posta (`SMTP_PASSWORD`) non arriva ai container come variabile d'ambiente:
`monitor.py setup` la scrive in `monitoring/data/secrets/smtp_password`, `monitoring-sync` la usa da lì e la mette in
`alerting.yaml` per Gatus (che non legge segreti da file), un file leggibile solo da root.
`python3 monitoring/monitor.py show` mostra controlli e gruppi senza toccare nulla.

## Controllare un servizio

Nella dichiarazione del servizio (`services.toml` o il file del progetto), il campo `health`: indirizzi raggiunti
dalla rete `edge` con il **nome del container** (`<progetto>-<servizio>-1` per i compose senza `container_name`).

```toml
health = ["http://car-tracking-backend-1:4000/healthz"]   # deve rispondere 200
health = ["tcp://mio-servizio-1:5000"]                    # deve accettare la connessione
```

Meglio un indirizzo che controlla anche quello che serve al servizio (il database, come `/healthz` di car-tracking e
`/health` di Travel Planner) e non solo che il processo sia vivo.

## Container e dischi

Oltre agli indirizzi `health`, `monitoring-sync` manda a Gatus ogni 5 minuti altri controlli (avviso dopo 2 invii
falliti di fila, cioè 10 minuti):

- **Container**, per ogni servizio con `health` e per homelab-edge: i container del suo progetto compose
  (`compose_project` nella dichiarazione, predefinito l'id del servizio) **non sani** (healthcheck fallito) o **in
  riavvio continuo**. Così arrivano anche i problemi che non fermano il servizio: il backup notturno di car-tracking,
  di Travel Planner o di Authelia e lldap (`edge-backup`) diventa non sano se l'ultimo non è riuscito o ha più di 26
  ore, e così la [copia fuori dal server](backup-offsite.md) (`offsite`) e [CrowdSec](crowdsec.md) se la sua API
  locale non risponde. I container fermati a mano non contano.
- **Spazio su disco** (gruppo homelab-edge): sotto `MONITORING_DISK_MIN_FREE` (10%) di spazio libero sul disco della
  cartella di homelab-edge o su quello dei dati di Docker (immagini, volumi, log). Un altro disco, per esempio quello
  dei backup, con `MONITORING_DISK_EXTRA=/percorso/assoluto` (montato in sola lettura in `monitoring-sync`).
- **Dischi (SMART)** (gruppo homelab-edge, con `MONITORING_SMART=true`): un disco che si sta guastando, secondo il
  controllo orario di `monitoring/smart.py` sul server, o il controllo stesso fermo da più di 3 ore
  ([Preparazione del server](server.md#salute-dei-dischi-smart)).

### Backup dei database

Per ogni database di `databases.toml`, **Backup del database &lt;nome&gt;** nel gruppo del servizio del campo
`service` (senza, in homelab-edge): fallisce quando l'ultimo backup notturno o l'ultimo controllo di integrità non
sono riusciti, quando il backup ha più di 26 ore o il controllo più di 8 giorni. `monitoring-sync` legge gli esiti in
`database/backups/<database>/` (montata in sola lettura). Vedi [Backup dei database](backup-database.md).

L'email dice solo quale controllo è fallito; quali container, quale disco o quale errore lo mostra la pagina di stato
(link nell'email). Lo stato dei container lo legge da `docker-proxy`, l'API di Docker in sola lettura del kit: container
e informazioni generali, niente che cambi qualcosa (non il socket di Docker, che equivale a root sul server). Se `monitoring-sync` si ferma,
dopo 20 minuti senza invii i controlli di homelab-edge falliscono da soli e avvisano `monitoring-admin`.

## Certificati

Il controllo **Certificati** (gruppo homelab-edge, ogni 5 minuti con gli altri di `monitoring-sync`) chiede a Traefik,
dalla rete `edge`, il certificato di ogni indirizzo pubblico: `AUTH_HOST`, `USERS_HOST` e quelli dei servizi
dichiarati (`hosts` dei servizi forward-auth come `MONITORING_HOST`, indirizzi `https://` di `redirect_uris`). Lo
verifica come un browser (catena di Let's Encrypt e nome) e avvisa `monitoring-admin` se:

- Traefik **non ha un certificato** per l'indirizzo e presenta il suo di riserva, autofirmato: nessun router con
  quell'indirizzo (servizio fermo, etichette sbagliate) o certificato mai rilasciato;
- il certificato **non è valido** (scaduto, nome sbagliato);
- **scade entro `MONITORING_CERT_MIN_DAYS` giorni** (14). Traefik lo rinnova 30 giorni prima della scadenza: sotto i
  14 il rinnovo non riesce da più di due settimane. Le cause tipiche sono DNS che non punta più al server, porta 443
  non inoltrata dal router (la sfida TLS-ALPN passa da lì) o i limiti di Let's Encrypt; il motivo è nei log di Traefik
  (`docker compose logs traefik | grep -i acme`).

Quale indirizzo e quanti giorni mancano li mostra la pagina di stato. L'elenco degli indirizzi lo scrive
`monitor.py setup` (`monitor.py show` lo stampa): si rilancia dopo aver aggiunto un servizio.

## Aggiornamenti

Ogni 5 minuti `monitoring-sync` confronta l'immagine dei container con l'etichetta di Watchtower
(`com.centurylinklabs.watchtower.enable=true`) con quella del giro prima: se è cambiata (aggiornamento notturno di
[Watchtower](aggiornamenti.md) o `docker compose pull && docker compose up -d` a mano) manda un'email per servizio, con
i container e le versioni (etichetta `org.opencontainers.image.version` dell'immagine, o l'inizio del suo
identificativo). Destinatari come per gli avvisi del servizio; un progetto senza dichiarazione va a
`monitoring-admin`. Se l'email non parte (posta irraggiungibile) riprova al giro dopo. Le immagini viste sono in
`monitoring/data/updates.json`: al primo avvio le registra senza scrivere.

## Gatus fermo

Gatus non può avvisare di essere fermo lui stesso: se non risponde per 3 giri di fila (15 minuti) `monitoring-sync`
scrive ai membri di `monitoring-admin` "Monitoraggio fermo", e di nuovo quando riparte. Se si ferma
`monitoring-sync`, Gatus avvisa dopo 20 minuti senza invii (controlli "Container" di homelab-edge).

## Controllo da fuori

Tutti i controlli partono dal server: non vedono un problema sul percorso da Internet (DNS sbagliato, router che non
inoltra più la 443, indirizzo pubblico cambiato senza DNS dinamico) finché il certificato non si avvicina alla
scadenza, e se si spegne tutto il server (corrente, rete, disco pieno) nessuno può mandare l'avviso. Per saperlo
subito serve un controllo da un'altra rete, facoltativo e fuori da homelab-edge: un servizio di uptime (es.
UptimeRobot) o un Gatus su un'altra macchina, che apra ogni 5 minuti

```text
https://<AUTH_HOST>/api/health     risposta 200 con {"status":"OK"}
```

È la pagina di salute di Authelia: pubblica, senza accesso, e passa da DNS, router, Traefik e certificato. L'avviso
arriva dal servizio esterno, con la sua email.

## Limiti

- Controlli dall'interno del server: non provano il percorso da Internet (DNS, router) se non quando il certificato
  si avvicina alla scadenza, e non avvisano se si spegne tutto il server; per quello il [controllo da
  fuori](#controllo-da-fuori).
- Container senza healthcheck: si vede solo il riavvio continuo, non un errore interno.
- Le email di Gatus sono in inglese ("Alert triggered" / "Alert resolved"), con la descrizione in italiano.
- Watchtower non aggiorna Gatus (versione fissata in `monitoring/compose.yml`): si aggiorna a mano come Traefik e
  Authelia.

## Problemi

```bash
docker compose logs gatus             # controlli falliti, invio delle email
docker compose logs monitoring-sync   # destinatari letti da lldap, email sugli aggiornamenti
```

- "Destinatari non aggiornati": lldap fermo o password di `monitoring-reader` cambiata; si rilancia
  `monitor.py setup`, che la riallinea. Intanto restano i destinatari di prima.
- Un servizio sempre rosso ma funzionante: il nome del container in `health` è sbagliato o il container non è sulla
  rete `edge` (`docker network inspect edge`).
- "Container" sempre verde con un container non sano: `compose_project` non coincide con il progetto
  (`docker inspect <container> --format '{{index .Config.Labels "com.docker.compose.project"}}'`).
- "Container" di homelab-edge rosso con "docker-proxy non raggiungibile": `docker compose up -d docker-proxy`.
