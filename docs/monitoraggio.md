# Monitoraggio

**Gatus** (`monitoring/compose.yml`) controlla ogni minuto i servizi del server e scrive agli amministratori quando
uno smette di rispondere, e di nuovo quando torna. I destinatari non si scrivono da nessuna parte: sono gli utenti
di lldap nei gruppi degli amministratori, gli stessi che Authelia usa per l'accesso.

```text
services.toml (health, admin_group) ──monitor.py setup──> controlli di Gatus (endpoints.yaml)
lldap: membri dei gruppi -admin ──monitoring-sync, ogni 5 min──> destinatari (alerting.yaml)
docker-proxy: stato dei container, dischi ──monitoring-sync, ogni 5 min──> Gatus (controlli inviati)
Gatus ──3 controlli falliti di fila──> email (SMTP di Authelia) ──> amministratori del servizio + monitoring-admin
```

## Chi riceve cosa

| Controlli | Destinatari |
|---|---|
| Traefik, Authelia, lldap, database condiviso, container di homelab-edge, spazio su disco, certificati | membri di `monitoring-admin` |
| un servizio con `health` (car-tracking, Travel Planner, Immich) e i suoi container | membri del suo `admin_group` (es. `car-tracking-admin`) e di `monitoring-admin` |

- `monitoring-admin` è l'`admin_group` del servizio `monitoring` (`services.d/monitoring.toml`): riceve tutto.
  `kit/setup.sh` ci mette il primo amministratore, come in tutti i gruppi.
- `monitoring` apre la pagina di stato `https://MONITORING_HOST` (dietro Authelia, con passkey).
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

Nel `.env`: `MONITORING_HOST` (DNS verso il server, come gli altri indirizzi) e, se si vuole, il battito esterno
(sotto). La posta è quella di Authelia (`SMTP_*`). Poi:

```bash
kit/setup.sh                          # regola di Authelia per MONITORING_HOST, gruppi monitoring e monitoring-admin
python3 monitoring/monitor.py setup   # controlli, account di sola lettura, destinatari, avvio di Gatus
```

`monitor.py setup` stampa ogni controllo con i suoi destinatari. Si rilancia dopo ogni modifica ai servizi o al
`.env` (un servizio nuovo, un `health` cambiato); i cambi nei gruppi di lldap no, li segue `monitoring-sync`.
`python3 monitoring/monitor.py show` mostra controlli e gruppi senza toccare nulla.

## Controllare un servizio

Nella dichiarazione del servizio (`services.toml` o il file del progetto), il campo `health`: indirizzi raggiunti
dalla rete `edge` con il **nome del container** (`<progetto>-<servizio>-1` per i compose senza `container_name`).

```toml
health = ["http://car-tracking-backend-1:4000/healthz"]   # deve rispondere 200
health = ["tcp://mio-servizio-1:5000"]                    # deve accettare la connessione
```

Meglio un indirizzo che controlla anche quello che serve al servizio (il database, come `/healthz` di car-tracking e
`/health` di Travel Planner) e non solo che il processo sia vivo. Il kit dei progetti in standalone ignora il campo.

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

L'email dice solo quale controllo è fallito; quali container o quale disco lo mostra la pagina di stato (link
nell'email). Lo stato dei container lo legge da `docker-proxy`, l'API di Docker in sola lettura del kit: container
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

## Controllo da fuori

Tutti i controlli partono dal server: non vedono un problema sul percorso da Internet (DNS sbagliato, router che non
inoltra più la 443, indirizzo pubblico cambiato senza DNS dinamico) finché il certificato non si avvicina alla
scadenza. Per saperlo subito serve un controllo da un'altra rete: un servizio gratuito di uptime (es. UptimeRobot o
Better Stack) o un Gatus su un'altra macchina, che apra ogni 5 minuti

```text
https://<AUTH_HOST>/api/health     risposta 200 con {"status":"OK"}
```

È la pagina di salute di Authelia: pubblica, senza accesso, e passa da DNS, router, Traefik e certificato. L'avviso
arriva dal servizio esterno, con la sua email; in homelab-edge non serve altro. Il [battito esterno](#battito-esterno)
copre l'altro verso: il server spento, o acceso ma che non riesce più a uscire, o Gatus fermo.

## Battito esterno

Se si spegne tutto il server (corrente, rete, disco pieno) nessuno può mandare l'avviso. `MONITORING_HEARTBEAT_URL`
risolve con un servizio esterno a "battito" (es. healthchecks.io, gratuito, o la sua versione self-hosted su un'altra
macchina): `monitoring-sync` lo chiama ogni 5 minuti, solo se Gatus risponde. Quando il battito non arriva più (server
spento, Gatus fermo) avvisa il servizio esterno. Impostare lì un periodo di 5 minuti e una tolleranza di almeno 10.

## Limiti

- Controlli dall'interno del server: non provano il percorso da Internet (DNS, router) se non quando il certificato
  si avvicina alla scadenza; per quello il [controllo da fuori](#controllo-da-fuori). Il battito esterno copre il
  server spento.
- Gatus non si controlla da solo: lo copre il battito esterno (che parte solo se Gatus risponde).
- Container senza healthcheck: si vede solo il riavvio continuo, non un errore interno.
- Le email di Gatus sono in inglese ("Alert triggered" / "Alert resolved"), con la descrizione in italiano.
- Watchtower non aggiorna Gatus (versione fissata in `monitoring/compose.yml`): si aggiorna a mano come Traefik e
  Authelia.

## Problemi

```bash
docker compose logs gatus             # controlli falliti, invio delle email
docker compose logs monitoring-sync   # destinatari letti da lldap, battito
```

- "Destinatari non aggiornati": lldap fermo o password di `monitoring-reader` cambiata; si rilancia
  `monitor.py setup`, che la riallinea. Intanto restano i destinatari di prima.
- Un servizio sempre rosso ma funzionante: il nome del container in `health` è sbagliato o il container non è sulla
  rete `edge` (`docker network inspect edge`).
- "Container" sempre verde con un container non sano: `compose_project` non coincide con il progetto
  (`docker inspect <container> --format '{{index .Config.Labels "com.docker.compose.project"}}'`).
- "Container" di homelab-edge rosso con "docker-proxy non raggiungibile": `docker compose up -d docker-proxy`.
