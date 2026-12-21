# Sviluppo

Un solo ambiente di sviluppo per tutti i progetti: Authelia, lldap e Mailpit sul PC, con i servizi di
`services.toml` (i progetti clonati accanto a homelab-edge, Immich e il monitoraggio).

```bash
kit/dev.sh
```

| Cosa | Dove |
|---|---|
| Authelia | `https://127.0.0.1:9091` (certificato autofirmato `kit/data/dev/secrets/tls.crt`, da accettare una volta nel browser) |
| lldap | `http://localhost:17170` (utente `admin`, password in `kit/data/dev/secrets/lldap_admin_password`) |
| Email di Authelia (Mailpit) | `http://localhost:8026` (`EDGE_MAILPIT_PORT`) |

Utenti, password `travelplanner-dev` (`DEV_PASSWORD`):

| Utente | Email | Gruppi |
|---|---|---|
| `amministratore` | `admin@travelplanner.local` | tutti i gruppi dei servizi e `lldap_admin` |
| `bea` | `bea-42499@example.com` | i gruppi di accesso dei servizi (`travel-planner`, `car-tracking`, ...), nessun gruppo di amministratori |
| `ospite` | `ospite@travelplanner.local` | nessuno: Authelia non lo fa entrare |

I servizi usano i `dev_redirect_uris` delle dichiarazioni. Segreti dei client: `python kit/edge.py secrets --dev
--show`. Fermare: `docker compose -f docker-compose.dev.yml stop`.

## Passkey in sviluppo

Su `https://127.0.0.1:9091` le passkey non funzionano (WebAuthn non accetta un indirizzo IP), quindi in sviluppo i
servizi chiedono solo la password (`DEV_POLICY=one_factor`, predefinito). Per provare password e passkey:

```bash
DEV_POLICY=two_factor kit/dev.sh
```

e usare `https://auth.edge.localhost:9091` come indirizzo di Authelia (Chrome risolve da sé i nomi
`*.localhost`; Python e .NET su Windows no, quindi un servizio che deve chiamare Authelia da Windows continua a
usare `127.0.0.1`). Il codice per registrare la passkey arriva in Mailpit.

## Servizi in Docker

Un servizio in un container (es. Immich) raggiunge Authelia come `https://host.docker.internal:9091`: il
certificato lo comprende e c'è un cookie anche per quel nome.

La [ricerca dei luoghi](geocoding.md) (Photon) è facoltativa anche qui: `geocoding/geocoding.sh import --dev`
con un paese piccolo, poi le API sul PC la usano su `http://localhost:2322`.

## Nei progetti

Travel Planner e car-tracking non hanno un'Authelia loro, nemmeno in sviluppo: homelab-edge va clonato accanto al
progetto, come sul server, e si avvia questo ambiente.

```text
Projects/
  homelab-edge/                              kit/dev.sh, kit/data/dev (segreti e dati di sviluppo)
  Travel-planner/                            infra/edge/service.toml
  car-tracking/workspace/car-tracking/       edge/service.toml
```

```bash
../homelab-edge/kit/dev.sh                   # da Travel-planner
```

Un progetto che manca si salta (`optional_include` in `services.toml`): basta clonare quelli su cui si lavora. Dopo
aver clonato un altro progetto, o cambiato la sua dichiarazione, si rilancia `kit/dev.sh`: aggiunge client e gruppi,
utenti e passkey restano. Il progetto legge da `kit/data/dev/secrets/` il segreto del suo client
(`oidc_client_<id>`) e il certificato di Authelia (`tls.crt`): i percorsi sono nelle sue impostazioni di sviluppo.

## Controlli automatici

A ogni push e pull request il workflow `check.yml` lancia:

| Controllo | Cosa prova |
|---|---|
| `python -m unittest discover -s tests -t tests` (Python 3.11 e 3.13) | lettura di `.env` e dichiarazioni, configurazione di Authelia (con Docker finto), istruzioni SQL, controlli e destinatari del monitoraggio, certificati, cartelle della copia fuori dal server |
| `tests/config-check.sh` | configurazione di sviluppo e di produzione validata dall'immagine di Authelia, compose con tutti i profili, `database.py sql`, `monitor.py show`, `offsite.py show` |
| shellcheck | gli script `.sh` |

Ogni lunedì Dependabot apre le pull request delle versioni nuove di immagini e azioni
([Aggiornamenti](aggiornamenti.md#versioni-nuove)): la CI le prova come le altre.

Le dichiarazioni dei progetti (`../Travel-planner/...`) nella CI non ci sono: test e `config-check.sh` usano quelle
di `tests/fixtures` (Immich e monitoraggio veri, più un servizio di esempio). In locale i test si lanciano dalla
cartella del repository; `config-check.sh` scrive `.env` e `kit/data`, quindi va lanciato su una copia (si rifiuta
se li trova già).

## Su Windows

- Usare Git Bash; gli script impostano `MSYS2_ARG_CONV_EXCL` dove serve.
- Provando la configurazione di produzione sul PC con Docker Desktop, lldap con `LLDAP_UID=1000` non leggeva i
  propri segreti ("I/O error"); con `LLDAP_UID=0` e `LLDAP_GID=0` sì. Sul server Linux non serve.
