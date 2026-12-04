# Preparazione del server

Impostazioni del server fuori dai compose, da fare una volta prima dell'[installazione](installazione.md). I comandi
sono per Debian 13 o Ubuntu 24.04 LTS; le parti di homelab-edge (CrowdSec, copia dei backup, controllo dei dischi)
hanno ognuna la propria pagina, qui c'è solo il loro posto nella sequenza.

## In ordine

Prima ancora, durante l'installazione del sistema: il [disco cifrato](disco-cifrato.md), facoltativo, che si
sblocca da solo solo in casa.

1. [Sistema e aggiornamenti automatici](#sistema-e-aggiornamenti-automatici)
2. [Accesso SSH](#accesso-ssh): solo chiavi, solo dalla rete di casa e dalla VPN
3. [Firewall](#firewall) e [router](#router): da Internet solo la 443
4. [Docker](#docker) con la [rotazione dei log](#rotazione-dei-log)
5. [Installazione](installazione.md) di homelab-edge e dei servizi
6. [Salute dei dischi](#salute-dei-dischi-smart) (smartmontools)
7. [CrowdSec](crowdsec.md): blocco degli indirizzi che attaccano
8. [Copia dei backup fuori dal server](backup-offsite.md)
9. Prova del ripristino (cancellare tutto su un altro computer e ripartire dai backup)

Alla fine, il [controllo finale](#controllo-finale).

## Sistema e aggiornamenti automatici

Un utente normale con `sudo` (mai lavorare come root), il fuso orario e l'ora sincronizzata:

```bash
sudo adduser <utente> && sudo usermod -aG sudo <utente>   # se l'installazione non l'ha già creato
sudo timedatectl set-timezone Europe/Rome
timedatectl                                          # "System clock synchronized: yes"
```

Aggiornamenti di sicurezza installati da soli ogni notte:

```bash
sudo apt install unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades      # "Sì"
```

Il riavvio, quando un aggiornamento lo chiede (kernel, librerie di sistema), va fatto a un'ora in cui non gira nulla:
dopo i backup dei servizi (3:00-3:30), gli aggiornamenti dei container (4:00) e la copia fuori dal server (5:00). In
`/etc/apt/apt.conf.d/52homelab`:

```text
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "06:30";
```

I container ripartono da soli (`restart: unless-stopped`).

Docker viene dal suo repository, non da quelli di sicurezza della distribuzione: senza altro unattended-upgrades non
lo aggiornerebbe, e le correzioni di sicurezza del motore dei container resterebbero da installare a mano. Nello
stesso `/etc/apt/apt.conf.d/52homelab`:

```text
Unattended-Upgrade::Origins-Pattern {
        "origin=Docker,label=Docker CE";
};
```

L'origine giusta la mostra `apt-cache policy docker-ce` (riga `release o=Docker,...,l=Docker CE`): se è diversa,
usare quella. Con `live-restore` (sotto, [Rotazione dei log](#rotazione-dei-log)) un aggiornamento di Docker non
ferma i container.

Verifica: `sudo unattended-upgrade --dry-run --debug` (nessun errore, e tra le origini consentite anche
`o=Docker,l=Docker CE`), e dopo qualche giorno `/var/log/unattended-upgrades/unattended-upgrades.log`.

## Accesso SSH

SSH si raggiunge solo dalla rete di casa e dalla VPN già presente nella rete (sul router non si apre la porta 22),
solo con chiavi e mai come root. Senza la porta esposta a Internet non serve fail2ban: nessuno da fuori può provare
password, e comunque le password sono spente.

Dal proprio computer, una volta:

```bash
ssh-keygen -t ed25519                  # se non c'è già una chiave
ssh-copy-id <utente>@<server>
ssh <utente>@<server>                  # deve entrare senza chiedere la password del server
```

Poi sul server, in `/etc/ssh/sshd_config.d/10-hardening.conf`:

```text
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AuthenticationMethods publickey
```

```bash
sudo sshd -t && sudo systemctl reload ssh
```

Prima di chiudere la sessione aperta, provare a entrare da un secondo terminale: se qualcosa non va si corregge dalla
prima. Una chiave per ogni computer da cui si entra; una chiave persa si toglie da `~/.ssh/authorized_keys`.

## Firewall

ufw blocca tutto quello che arriva al server, tranne SSH dalla rete di casa e dalla VPN e le porte di Traefik. Le
reti sono quelle reali di casa e della VPN (es. `192.168.1.0/24` e `10.8.0.0/24`, come le mostra il router):

```bash
sudo apt install ufw
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.1.0/24 to any port 22 proto tcp     # rete di casa
sudo ufw allow from 10.8.0.0/24 to any port 22 proto tcp        # VPN
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose
```

**Docker scavalca ufw**: le porte pubblicate dai container (`ports:` nei compose) restano raggiungibili anche senza
una regola di ufw, perché Docker scrive le proprie regole del firewall prima di quelle di ufw. Per questo nei compose
di homelab-edge e dei servizi solo Traefik pubblica porte su tutte le interfacce (80 e 443); le altre sono legate a
`127.0.0.1` (l'API locale di CrowdSec) o non ci sono. Controllo, da rifare dopo aver aggiunto un servizio:

```bash
docker ps --format '{{.Names}}\t{{.Ports}}'
```

Va bene solo `0.0.0.0:80` e `0.0.0.0:443` su Traefik (solo IPv4, [sotto](#ipv6)) e `127.0.0.1:...`; qualsiasi altro
`0.0.0.0:<porta>` è un servizio raggiungibile da tutta la rete (e da Internet, se il router lo inoltra) senza passare
da Traefik e da Authelia: togliere la porta dal suo compose o legarla a `127.0.0.1:`.

## Router

- Inoltrare al server **solo la porta TCP 443** (e la 80, facoltativa: rimanda soltanto a HTTPS). Il certificato
  arriva da Let's Encrypt con la sfida TLS-ALPN sulla 443.
- Nessun inoltro per la 22 né per altre porte: SSH e tutto il resto passano dalla VPN.
- Indirizzo del server fisso (prenotazione DHCP sul router), così l'inoltro non si perde.
- DNS: i sottodomini dei servizi (`AUTH_HOST`, `USERS_HOST`, `MONITORING_HOST`, quelli dei servizi) puntano
  all'indirizzo pubblico di casa, solo con record A ([IPv6](#ipv6)); con un indirizzo pubblico che cambia serve un DNS
  dinamico. `USERS_HOST` e
  `MONITORING_HOST` rispondono solo da casa e dalla VPN ([sotto](#pagine-di-amministrazione)).
- Dall'esterno (rete del telefono, non il Wi-Fi di casa) la 22 deve risultare chiusa, la 443 aperta: per esempio
  con `nmap -Pn -p 22,80,443 <indirizzo pubblico>` da un altro computer fuori casa.

Con la VPN di casa attiva, il server si raggiunge come dalla rete di casa: SSH e anche i servizi.

### Pagine di amministrazione

La pagina di utenti e gruppi (`USERS_HOST`) e quella di stato dei servizi (`MONITORING_HOST`) si aprono solo dalla
rete di casa e dalla VPN (`ADMIN_NETWORKS`, predefinite le reti private): da Internet Traefik risponde 403 prima
ancora della pagina di accesso. Traefik guarda l'indirizzo da cui arriva la connessione, che è quello vero perché il
router inoltra la 443 direttamente.

- Da casa con l'indirizzo pubblico (es. `utenti.example.com` dal Wi-Fi): il router di solito presenta il suo
  indirizzo di casa (privato, va bene). Se risponde 403, il router presenta l'indirizzo pubblico: usare la VPN,
  oppure un DNS locale che dia l'indirizzo del server.
- Prova: dalla rete del telefono (Wi-Fi spento, VPN spenta) `https://USERS_HOST` deve rispondere 403; dalla VPN la
  pagina di accesso.

### IPv6

Traefik è pubblicato solo su IPv4. Su IPv6 Docker farebbe passare le connessioni da un suo proxy e Traefik vedrebbe
come mittente un indirizzo interno di Docker: CrowdSec non saprebbe chi bloccare (e gli indirizzi privati non li
blocca mai) e le pagine di amministrazione si aprirebbero da Internet, perché l'attaccante sembrerebbe in casa.
Quindi:

- nel DNS nessun record AAAA per i nomi dei servizi: con un AAAA i dispositivi con IPv6 proverebbero prima quello, e
  non risponderebbe;
- sul router nessuna regola che apra la 443 del server su IPv6.

Controllo: `dig AAAA auth.example.com +short` (con il proprio `AUTH_HOST`) non stampa niente.

## Docker

Docker dal suo repository ufficiale (quello della distribuzione è spesso vecchio e senza il plugin compose):
<https://docs.docker.com/engine/install/debian/> o `/ubuntu/`. Verifica:

```bash
docker version --format '{{.Server.Version}}'    # 27 o successivo
docker compose version                           # v2.24 o successivo (include)
```

Aggiungere il proprio utente al gruppo `docker` (`sudo usermod -aG docker <utente>`, poi uscire e rientrare) evita
`sudo` davanti a ogni comando, ma il gruppo `docker` equivale a root sul server: va bene solo per l'utente che
amministra già il server con `sudo`.

### Rotazione dei log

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
  },
  "live-restore": true,
  "no-new-privileges": true
}
```

Il driver `local` comprime i file vecchi; `docker logs` e `docker compose logs` funzionano come prima (anche per
CrowdSec, che legge i log di Traefik e Authelia da Docker). `live-restore` lascia girare i container mentre Docker
si riavvia (aggiornamento automatico, sopra); `no-new-privileges` vale per tutti i container, anche quelli dei
servizi: un programma nel container non può guadagnare privilegi con i file setuid. Le immagini di homelab-edge e dei
servizi di oggi partono così; un'immagine che usa `sudo` o un altro programma setuid dentro il container no, e nei log
scrive "operation not permitted": per quel solo servizio, nel suo compose, `security_opt: ["no-new-privileges:false"]`.
Poi:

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

### Container irrobustiti

I container di homelab-edge partono con il minimo che serve (`security_opt`, `cap_drop`, `read_only` nei compose):

- **nessun privilegio guadagnabile** (`no-new-privileges`), anche senza `daemon.json`;
- **nessuna capacità di root** (`cap_drop: ALL`), salvo quelle scritte e spiegate nel compose: Traefik apre le porte
  80 e 443; Authelia e lldap all'avvio danno la propria cartella al proprio utente e passano a quello; il backup del
  kit, `monitoring-sync` e `database-backup` superano i permessi dei file per leggere e scrivere dati di altri
  utenti; `offsite` legge qualsiasi file, senza poterlo scrivere;
- **file system in sola lettura** (`read_only`) dove il programma scrive solo nei propri volumi: Traefik,
  `docker-proxy`, Authelia, backup del kit, `database-backup`, Watchtower, Gatus, `monitoring-sync`, `offsite`; i file
  temporanei stanno in memoria (`tmpfs`). lldap, PostgreSQL e CrowdSec scrivono anche dentro l'immagine e restano
  senza;
- **segreti solo come file** montati, mai nelle variabili d'ambiente: la descrizione di un container, che
  `docker-proxy` mostra a Traefik, CrowdSec e `monitoring-sync`, le contiene tutte
  ([Aggiungere un servizio](aggiungere-un-servizio.md#segreti-solo-come-file)).

Chi riuscisse a eseguire comandi in uno di questi container non potrebbe cambiare i programmi, installarne altri o
usare i poteri di root sul resto del sistema. Watchtower e `docker-proxy` montano comunque il socket di Docker
(Watchtower anche in scrittura): restano i container più delicati. Il controllo di salute di Authelia è nel compose,
perché quello dell'immagine scrive in `/app`.

```bash
docker inspect --format '{{.Name}} ro={{.HostConfig.ReadonlyRootfs}} drop={{.HostConfig.CapDrop}} add={{.HostConfig.CapAdd}} {{.HostConfig.SecurityOpt}}' $(docker ps -q)
```

Un servizio che si ferma con "read-only file system" o "operation not permitted" dopo un aggiornamento della sua
immagine (che ha cominciato a scrivere altrove o a cambiare utente) va guardato nei log: si aggiunge la cartella a
`tmpfs` o la capacità a `cap_add`, con il motivo nel commento.

## Salute dei dischi (SMART)

Un disco che si guasta di solito lo annuncia prima: settori che non si leggono più, autotest falliti, lo stato SMART
che passa a "guasto previsto". `smartmontools` legge questi dati; `monitoring/smart.py` li passa al monitoraggio,
che scrive a `monitoring-admin` come per gli altri controlli (non serve un server di posta sul sistema).

```bash
sudo apt install smartmontools
sudo smartctl --scan-open          # i dischi trovati; ogni riga senza errori
```

Autotest programmati da `smartd` (il servizio di smartmontools): breve ogni notte alle 2, lungo il sabato alle 3. In
`/etc/smartd.conf`, al posto della riga `DEVICESCAN` presente:

```text
DEVICESCAN -a -o on -S on -n standby,q -s (S/../.././02|L/../../6/03) -W 4,45,55
```

```bash
sudo systemctl restart smartmontools      # su alcune distribuzioni: smartd
```

Poi il controllo per il monitoraggio, ogni ora con un timer di systemd:

```bash
cd /srv/homelab-edge
sudo python3 monitoring/smart.py install     # timer homelab-smart.timer e primo controllo
python3 monitoring/smart.py show             # ultimo risultato
```

Infine `MONITORING_SMART=true` nel `.env` e `python3 monitoring/monitor.py setup`: nella pagina di stato compare
"Dischi (SMART)" nel gruppo homelab-edge. Avvisa per stato SMART "guasto previsto", attributi sotto la soglia del
produttore, ultimo autotest fallito, settori in attesa di riallocazione o non correggibili, avvisi critici ed errori
sui dati dei dischi NVMe, usura oltre il 100%, dischi che non rispondono; e se il controllo stesso si ferma (nessun
risultato da più di 3 ore).

Solo dischi fisici: una macchina virtuale non ha dati SMART (lasciare `MONITORING_SMART=false`). Un disco in un box
USB a volte risponde solo con il tipo indicato a mano: `sudo smartctl -a -d sat /dev/sdX`; se nemmeno così, il box
non passa i comandi SMART.

## Controllo finale

```bash
sudo ufw status                                   # 22 solo dalle reti di casa e VPN, 80 e 443
sudo sshd -T | grep -E 'passwordauth|permitroot'  # no, no
docker info --format '{{.LoggingDriver}}'         # local (o json-file con max-size)
docker info --format '{{.LiveRestoreEnabled}}'    # true
apt-cache policy docker-ce | grep Docker          # origine negli aggiornamenti automatici
docker ps --format '{{.Names}}\t{{.Ports}}'       # porte pubbliche solo su Traefik, solo 0.0.0.0
dig AAAA <AUTH_HOST> +short                       # niente: solo IPv4
systemctl list-timers homelab-smart.timer         # prossimo controllo dei dischi
docker compose exec crowdsec cscli bouncers list  # firewall con "Last API pull" recente
docker compose ps                                 # tutto "healthy" o "running"
```

E la pagina di stato `https://MONITORING_HOST` tutta verde.
