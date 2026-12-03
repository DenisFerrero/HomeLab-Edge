# CrowdSec

Da Internet arrivano di continuo scansioni automatiche (`/.env`, `/wp-login.php`, `/.git/config`), tentativi di
indovinare le password e richieste che provano vulnerabilità note. **CrowdSec** legge i log di Traefik e di
Authelia, riconosce questi comportamenti e blocca l'indirizzo che li fa; in più blocca in anticipo gli indirizzi che
la comunità di CrowdSec ha già visto attaccare altri server.

```text
Internet ─443─> firewall del server ──> Traefik ──> servizi
                     ^  blocca              │ registro degli accessi
                     │                      v
     firewall bouncer (sul server) <── CrowdSec (container, security/) <── log di Authelia
                          API locale 127.0.0.1:8180
```

- `crowdsec` (`security/compose.yml`, sempre attivo): legge i log dei container di Traefik e Authelia dall'API di
  Docker in sola lettura del kit (`docker-proxy`) e decide i blocchi. Regole installate: `crowdsecurity/linux`,
  `crowdsecurity/traefik` (scansioni, crawler aggressivi, file sensibili), `crowdsecurity/http-cve` (vulnerabilità
  note), `LePresidente/authelia` (password sbagliate ripetute, nomi utente provati a caso).
- **firewall bouncer**, installato sul server (non in un container): chiede a CrowdSec i blocchi e li applica nel
  firewall, prima che il traffico arrivi a Traefik. Un indirizzo bloccato non apre più nemmeno la connessione.
- **filtro AppSec** (nel plugin di Traefik): ferma la singola richiesta pericolosa prima che arrivi al servizio,
  senza aspettare che CrowdSec veda più tentativi ([sotto](#filtro-sulle-richieste-appsec)).

Un blocco dura 4 ore e poi decade da solo. Gli indirizzi privati (rete di casa, VPN, reti di Docker) non vengono mai
bloccati: chi usa i servizi da casa o dalla VPN non può chiudersi fuori.

## Installazione

Nel `.env` di homelab-edge (sono già in `.env.example`):

```bash
EDGE_ACCESS_LOG=true                       # Traefik scrive il registro degli accessi (lo legge CrowdSec)
CROWDSEC_BOUNCER_KEY=<openssl rand -hex 32>
```

Poi `kit/setup.sh`: scrive la chiave in `kit/data/prod/secrets/crowdsec_bouncer_key`, che CrowdSec legge come file
(`/run/secrets/bouncer_key_firewall`, mai come variabile d'ambiente del container) e registra a ogni avvio come
bouncer `firewall`. Dopo averla cambiata: `kit/setup.sh` e `docker compose up -d --force-recreate crowdsec`.

```bash
docker compose up -d                       # ricrea Traefik con il registro degli accessi e avvia crowdsec
docker compose exec crowdsec cscli lapi status
docker compose exec crowdsec cscli bouncers list    # "firewall", registrato con la chiave del .env
```

Il firewall bouncer, sul server (repository dei pacchetti di CrowdSec, poi il pacchetto per iptables, che va bene
anche con iptables-nft di Debian e Ubuntu recenti):

```bash
curl -s https://install.crowdsec.net | sudo sh
sudo apt install crowdsec-firewall-bouncer-iptables
```

Il pacchetto non trova un CrowdSec installato sul sistema (è nel container) e si ferma in attesa di configurazione.
In `/etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml`:

```yaml
mode: iptables
api_url: http://127.0.0.1:8180/          # CROWDSEC_API_PORT del .env
api_key: <CROWDSEC_BOUNCER_KEY del .env>
# INPUT: il server stesso; DOCKER-USER: il traffico verso i container (Traefik), che non passa da INPUT.
iptables_chains:
  - INPUT
  - DOCKER-USER
```

```bash
sudo systemctl enable --now crowdsec-firewall-bouncer
sudo systemctl status crowdsec-firewall-bouncer
docker compose exec crowdsec cscli bouncers list    # "Last API pull" di pochi secondi fa
```

`DOCKER-USER` è la catena che Docker lascia agli amministratori per filtrare il traffico verso i container: senza,
i blocchi varrebbero solo per il server e non per Traefik.

## Verifica

Un blocco di prova su un indirizzo di documentazione, che non esiste:

```bash
docker compose exec crowdsec cscli decisions add --ip 198.51.100.7 --duration 5m --reason prova
sudo ipset list | grep 198.51.100.7                         # il bouncer l'ha messo nel firewall
sudo iptables -L DOCKER-USER -n | grep -i crowdsec            # e la regola vale anche per i container
docker compose exec crowdsec cscli decisions delete --ip 198.51.100.7
```

Quello che CrowdSec legge e riconosce:

```bash
docker compose exec crowdsec cscli metrics show acquisition   # righe lette da Traefik e Authelia
docker compose exec crowdsec cscli alerts list                # attacchi riconosciuti
docker compose exec crowdsec cscli decisions list             # indirizzi bloccati adesso
```

Nella tabella delle letture, le righe di Traefik "unparsed" sono i suoi messaggi di servizio, non accessi; quelle
"whitelisted" vengono da indirizzi privati.

## Filtro sulle richieste (AppSec)

Il blocco nel firewall arriva dopo: CrowdSec deve prima vedere nei log una serie di tentativi. Il **filtro AppSec**
ferma invece subito la richiesta pericolosa. Traefik, con il plugin
[crowdsec-bouncer-traefik-plugin](https://github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin) (middleware
`crowdsec@file` su tutto l'ingresso HTTPS, `kit/traefik-dynamic.yml`), manda a CrowdSec ogni richiesta (indirizzo,
intestazioni e i primi 10 MB del corpo) sulla rete interna `appsec` e risponde 403 se una regola la riconosce.

```text
Internet ──> Traefik ──(passa?)──> CrowdSec, porta 7422 della rete appsec
                │  sì
                v
             servizio            no: 403, e un alert di tipo "waf"
```

Regole installate (`security/compose.yml`):

- `crowdsecurity/appsec-virtual-patching`: vulnerabilità note dei programmi web, una regola per ognuna, aggiunte da
  CrowdSec quando ne escono di nuove; anche i file che non devono mai uscire (`/.env`, `/.git/config`);
- `crowdsecurity/appsec-generic-rules`: attacchi generici frequenti.

Non è un WAF completo: una SQL injection generica, per esempio, passa (le regole OWASP CRS non sono installate:
danno molti falsi positivi). I servizi devono comunque controllare quello che ricevono. Richieste bloccate da due
regole diverse dallo stesso indirizzo pubblico portano anche al blocco nel firewall (scenario
`crowdsecurity/appsec-vpatch`); gli indirizzi privati no.

- **Niente da installare a mano**: `kit/setup.sh` scarica il plugin (versione fissa in `kit/edge.py`, controllata con
  l'impronta SHA-256: un archivio diverso non si installa) in `kit/data/prod/plugins-local/` e genera la chiave
  `crowdsec_appsec_key`, con cui l'avvio di CrowdSec registra Traefik come bouncer `traefik`. Internet serve alla
  preparazione, non dopo.
- **Se CrowdSec non risponde** (fermo, in riavvio, oltre 2 secondi) le richieste passano senza controllo: un problema
  del filtro non chiude fuori nessuno. Il container fermo lo segnala il
  [monitoraggio](monitoraggio.md#container-e-dischi).
- **Caricamenti grandi**: il filtro legge i primi 10 MB del corpo, il resto va al servizio senza essere letto né
  tenuto in memoria (provato con 200 MB, anche a pezzi).
- Le richieste dalla rete di casa e dalla VPN passano dal filtro come le altre (una richiesta pericolosa lo è da
  qualsiasi indirizzo); le allowlist di CrowdSec non valgono per il filtro.

Verifica:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<indirizzo di un servizio>/.env   # 403
docker compose exec crowdsec cscli bouncers list            # "traefik" e "firewall"
docker compose exec crowdsec cscli metrics show appsec      # richieste esaminate e bloccate, per regola
docker compose exec crowdsec cscli alerts list              # tipo "waf": indirizzo e regola
```

### Falsi positivi

Se un servizio risponde 403 a un'azione normale (pagina "Forbidden", errore nell'app), in `cscli alerts list`
l'alert di tipo `waf` con l'indirizzo di chi l'ha fatta ha nella colonna `reason` il nome della regola. Per spegnerla,
in `security/appsec-configs/eccezioni.yaml`:

```yaml
name: homelab/eccezioni
on_load:
  - apply:
      - RemoveInBandRuleByName("crowdsecurity/vpatch-<nome>")
```

poi `docker compose restart crowdsec`. Le altre regole restano attive; il file è nel repository, quindi la modifica
resta dopo gli aggiornamenti e si vede in `git diff`.

### Aggiornare il plugin

Il plugin non lo aggiorna Dependabot: le novità sono nelle
[release](https://github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin/releases). In `kit/edge.py` si cambiano
`TRAEFIK_PLUGIN_VERSION` e `TRAEFIK_PLUGIN_SHA256`, l'impronta dell'archivio della nuova versione:

```bash
curl -sL https://github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin/archive/refs/tags/<versione>.tar.gz | sha256sum
```

poi `kit/setup.sh` (scarica la nuova versione) e `docker compose up -d --force-recreate traefik`.

## Uso

- **Sbloccare un indirizzo** (un amico bloccato dopo troppe password sbagliate):
  `docker compose exec crowdsec cscli decisions delete --ip <indirizzo>`.
- **Indirizzi da non bloccare mai** nel firewall oltre a quelli privati (es. l'indirizzo pubblico dell'ufficio;
  il [filtro AppSec](#filtro-sulle-richieste-appsec) vale comunque):
  `docker compose exec crowdsec cscli allowlists create fidati -d "Indirizzi fidati"`, poi
  `docker compose exec crowdsec cscli allowlists add fidati <indirizzo>`.
- **Aggiornare le regole**: le scarica CrowdSec da solo; `docker compose exec crowdsec cscli hub update && docker
  compose exec crowdsec cscli hub upgrade` per farlo subito.
- **Console di CrowdSec** (facoltativa, <https://app.crowdsec.net>): grafici degli attacchi e liste di blocco in più.
  `docker compose exec crowdsec cscli console enroll <chiave>`. Il messaggio "Machine is not enrolled in the console"
  nei log è normale senza.
- **Aggiornare CrowdSec**: versione fissata in `security/compose.yml` (non la aggiorna Watchtower); configurazione e
  blocchi stanno nei volumi `homelab-crowdsec-config` e `homelab-crowdsec-data`. Il firewall bouncer si aggiorna con
  `apt`, insieme al resto del sistema.

Il container `crowdsec` ha un healthcheck: se l'API locale smette di rispondere, il controllo "Container" di
homelab-edge del [monitoraggio](monitoraggio.md#container-e-dischi) avvisa `monitoring-admin`. Se si ferma CrowdSec i
servizi restano raggiungibili (il bouncer tiene i blocchi già scaricati, senza aggiungerne).

## Limiti

- CrowdSec vede l'indirizzo vero di chi si collega solo se il router inoltra la 443 direttamente al server (come in
  [Preparazione del server](server.md#router)). Dietro un altro proxy o Cloudflare vedrebbe sempre quello del proxy.
- Legge solo Traefik e Authelia: un servizio con il proprio accesso (non OpenID Connect) e i propri errori di login
  non è coperto, salvo le scansioni che passano comunque da Traefik.
- Il firewall bouncer non si prova sul PC di sviluppo (Windows): le prove fatte sono lettura dei log di Traefik e
  Authelia dall'API di Docker, blocco dopo una serie di password sbagliate su Authelia, lettura dei blocchi
  dall'API locale con la chiave del bouncer.
- Il filtro AppSec è stato provato su una copia di produzione in locale (certificato di prova): 403 su `/.env` e
  `/.git/config`, richieste normali, WebSocket e caricamenti fino a 200 MB invariati, eccezione con
  `RemoveInBandRuleByName`.
