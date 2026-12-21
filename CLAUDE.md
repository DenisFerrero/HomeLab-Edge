# homelab-edge

Traefik v3 + Authelia 4.39 + lldap 0.6 per Travel Planner, Immich e car-tracking sullo stesso server. Leggere
`docs/` prima di cambiare comportamenti descritti e aggiornarla insieme ai file.

## Struttura

- `kit/` (Traefik, Authelia, lldap, backup, `dev.sh`) vive **solo qui**: dalla 2.0 non si copia più nei progetti e
  non c'è la modalità standalone. I progetti hanno solo la loro dichiarazione (`service.toml`) e usano homelab-edge
  anche in sviluppo (`kit/dev.sh`, clonato accanto al progetto). `KIT_VERSION` in `edge.py` è la versione di
  homelab-edge, scritta in testa alla configurazione generata.
- `kit/edge.py`: un file, solo libreria standard (Python 3.11+); chiavi, certificati e hash li fa l'immagine di
  Authelia, con la versione letta da `kit/compose.edge.yml` (un solo posto, aggiornato da Dependabot:
  `.github/dependabot.yml`, immagini e azioni ogni lunedì, database a parte). Configurazione generata in `kit/data/{prod,dev}/authelia/configuration.yml`, mai a mano.
- Rete `edge` creata da `kit/compose.edge.yml` (nome fisso, esterna per i progetti); nessun profilo per i servizi
  di base, profili solo per le parti facoltative (`offsite`).
- Dichiarazioni dei servizi: `services.toml` e `services.d/` (`include`); quelle dei progetti stanno nei loro
  repository e si leggono con `optional_include` (un file che manca si salta con un avviso: in sviluppo e nella CI
  non tutti i progetti sono clonati).
- `database/`: PostgreSQL condiviso (`timescaledb-ha`), l'unico in produzione (i progetti ne hanno uno solo in
  sviluppo e nei test); `database.py` crea da `databases.toml` database (da `template0`), account dedicati (mai
  superutente né `CREATEDB`, `CONNECT` tolto a `PUBLIC`) ed estensioni; regola PostgreSQL con `ALTER SYSTEM`
  (`tuning()`, da `DATABASE_MEMORY` e processori, riavvio solo se serve; niente `timescaledb-tune`, `NO_TS_TUNE`;
  `max_connections` 50 = car-tracking 10 + Travel Planner 20 + margine). Stessa versione di TimescaleDB dell'immagine
  di sviluppo di car-tracking. `database-backup` (stessa immagine, `backup.sh`, root con solo `DAC_OVERRIDE`) fa ogni
  notte `pg_dump -Fc` di ogni database come superutente (tabelle di `exclude_data` senza dati: solo dati che il
  servizio riscarica da sé) in `database/backups/<db>/{daily,weekly,monthly}`, riletti
  tutti prima di contare, `pg_amcheck` settimanale; esiti in `last-backup.json` e `last-check.json` (interfaccia
  per i progetti e per `monitoring-sync`: non cambiarne i campi). Ripristino solo dal superutente con
  `database.py restore` (`--into` per le prove); il campo `service` lega un database al servizio per gli avvisi.
- `updates/`: l'unico Watchtower del server, solo container con l'etichetta `com.centurylinklabs.watchtower.enable=true`;
  i progetti non ne hanno uno loro.
- Il socket di Docker lo monta solo `docker-proxy` del kit (API in sola lettura, `CONTAINERS=1`, `INFO=1`, rete
  interna `docker-api`): Traefik, `monitoring-sync` e CrowdSec passano da lì. Unica eccezione Watchtower (`updates/`), che deve creare
  e cancellare container.
- `geocoding/`: Photon (ricerca dei luoghi su OpenStreetMap) comune ai servizi, facoltativo (profilo `geocoding`):
  immagine costruita qui (`geocoding/Dockerfile`, versione in `PHOTON_VERSION`, Watchtower non la tocca), sulla rete
  `edge` con il nome `homelab-photon` (porta 2322, senza etichette di Traefik); i servizi lo usano con
  `GEOCODING_URL=http://homelab-photon:2322` e senza ne fanno a meno. Dati in `geocoding/data` da
  `geocoding/geocoding.sh import` (dump `GEOCODING_DUMP_URL`); in sviluppo `compose.dev.yml` con la porta su
  `127.0.0.1:2322`. Vedi `docs/geocoding.md`.
- `offsite/`: un solo restic per la copia fuori dal server dei backup di tutto il server (profilo
  `offsite`). Cartelle: backup del kit, `database/backups` e campo `backup` delle dichiarazioni, dentro
  `OFFSITE_ROOT` montata in sola lettura; `offsite.py setup` scrive `offsite/data/paths`, genera la password e scrive
  le credenziali `OFFSITE_*` in `offsite/data/secrets/` (caricate da `offsite.sh`; `offsite restic ...` per i comandi
  a mano).
- **Segreti solo come file** montati nei container, mai in `environment`: `docker-proxy` con `CONTAINERS=1` mostra a
  Traefik, CrowdSec e `monitoring-sync` la descrizione dei container, variabili d'ambiente comprese. File dei segreti
  644 in cartelle 700 (i container li montano da soli e spesso non girano come root). Se l'immagine non legge da file,
  lo script di avvio carica il valore nel proprio processo (`offsite.sh`); Gatus, che non sa fare nemmeno questo, ha la
  password della posta in `alerting.yaml` (scritto da `monitoring-sync`, 600 di root, `$` raddoppiato).
- `security/`: CrowdSec legge i log di Traefik (`EDGE_ACCESS_LOG=true`) e Authelia da `docker-proxy`;
  il firewall bouncer è sul server (non in un container), API locale solo su `127.0.0.1`. Filtro AppSec: plugin di
  Traefik `crowdsec-bouncer-traefik-plugin` (versione e sha256 in `edge.py`, scaricato da `edge.py config` in
  `kit/data/prod/plugins-local`, mai nel repository), middleware `crowdsec@file` sull'ingresso `websecure`, rete
  interna `appsec`, chiave `crowdsec_appsec_key` (bouncer `traefik`); la chiave del firewall bouncer
  (`CROWDSEC_BOUNCER_KEY`) la scrive `edge.py config` in `crowdsec_bouncer_key` (bouncer `firewall`, vuota = nessuno);
  se CrowdSec non risponde le richieste passano.
  Regole spente in `security/appsec-configs/eccezioni.yaml`.
- Container irrobustiti (`docs/server.md#container-irrobustiti`): `no-new-privileges`, `cap_drop: ALL`, `read_only`
  dove si può. Una capacità o una cartella scrivibile in più va motivata nel commento del compose. Traefik pubblica
  80 e 443 solo su IPv4 (su IPv6 il proxy di Docker nasconderebbe l'indirizzo vero a CrowdSec e ad `ADMIN_NETWORKS`).
- `monitoring/smart.py` gira sul server (timer di systemd, root) e scrive `monitoring/data/smart.json`, che
  `monitoring-sync` invia a Gatus con `MONITORING_SMART=true`.
- `monitoring/`: Gatus. `monitor.py setup` genera i controlli dal campo `health` delle dichiarazioni
  (usa `kit/edge.py` per leggerle) e crea l'account lldap `monitoring-reader` (`lldap_strict_readonly`, mai uno con
  permessi di scrittura); `monitor.py sync` (container `monitoring-sync`, senza kit) riscrive i destinatari dai
  gruppi `admin_group` + `monitoring-admin` e invia a Gatus (endpoint esterni) stato dei container per progetto
  compose (`compose_project`), spazio su disco e certificati (TLS verso `traefik:443` con il nome pubblico di ogni
  indirizzo: `AUTH_HOST`, `USERS_HOST`, `hosts` e `redirect_uris` https dei servizi). `monitoring-sync` manda anche
  da sé (smtplib, `SMTP_*`) l'email sugli aggiornamenti (immagine cambiata di un container con l'etichetta di
  Watchtower, stato in `monitoring/data/updates.json`, stessi destinatari degli avvisi del servizio) e quella di Gatus
  fermo; nessun battito verso servizi esterni. Mai email o password nei file del repository: stanno in lldap e nel
  `.env` (Gatus sostituisce `${SMTP_*}` tranne la password, vedi sotto). Esiti dei backup dei database da
  `database/backups` (controllo "Backup del database <nome>" nel gruppo del campo `service`).
- Secondo fattore di Authelia: passkey o, in alternativa, codice a tempo (`TOTP_ENABLED=true` predefinito).

## Verifiche

```bash
python -m unittest discover -s tests -t tests   # test (solo libreria standard), anche nella CI (check.yml)
bash tests/config-check.sh   # configurazioni generate, compose, script: SOLO su una copia del repository (scrive .env
                             # e kit/data); la CI lo lancia con le dichiarazioni di tests/fixtures
python kit/edge.py config --dev && docker compose -f docker-compose.dev.yml config -q
python offsite/offsite.py show       # cartelle copiate fuori dal server
pip install -r docs/requirements.txt && mkdocs build --strict    # sito della documentazione (GitHub Pages)
python database/database.py sql     # istruzioni del database condiviso (setup le esegue)
python monitoring/monitor.py show    # controlli del monitoraggio e gruppi dei destinatari
kit/dev.sh            # poi: docker compose -f docker-compose.dev.yml exec authelia \
                      #   authelia validate-config --config /config/configuration.yml
```

CI in `.github/workflows/check.yml`: test su Python 3.11 (minimo dichiarato) e 3.13, `tests/config-check.sh`,
shellcheck. Una funzione nuova negli script Python va coperta in `tests/` (Docker, lldap, Gatus finti: vedi
`fake_docker` e `fetch` di `cert_problems`). Le prove con i servizi veri (accesso di Travel Planner, passkey,
forward-auth, migrazione dei progetti) sono descritte nei commit.

## Convenzioni

- Testi, commenti, documentazione e commit in italiano; identificatori in inglese.
- I commit terminano con `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`; il push lo fa
  l'utente.
- Mai segreti nel repository (`.env`, `kit/data/`, `kit/backups/`, `database/data/`, `database/backups/` sono
  ignorati).
- Windows/Git Bash: script con apostrofi italiani scritti con Write, non con heredoc; per `docker run` con percorsi
  usare `MSYS2_ARG_CONV_EXCL="*"`.
