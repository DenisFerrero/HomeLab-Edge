# Sviluppo

L'ambiente di sviluppo riproduce sul PC quello che Travel Planner aveva con la sua Authelia: stessi indirizzi,
stessi utenti, stessa password.

```bash
kit/dev.sh
```

| Cosa | Dove |
|---|---|
| Authelia | `https://127.0.0.1:9091` (certificato autofirmato `kit/data/dev/secrets/tls.crt`, da accettare una volta nel browser) |
| lldap | `http://localhost:17170` (utente `admin`, password in `kit/data/dev/secrets/lldap_admin_password`) |
| Email di Authelia (Mailpit) | `http://localhost:8026` (`EDGE_MAILPIT_PORT`; la 8025 è spesso del Mailpit del progetto) |

Utenti, password `travelplanner-dev` (`DEV_PASSWORD`):

| Utente | Email | Gruppi |
|---|---|---|
| `amministratore` | `admin@travelplanner.local` | tutti i gruppi dei servizi e `lldap_admin` |
| `bea` | `bea-42499@example.com` | solo il gruppo del primo servizio dichiarato (`travel-planner`) |
| `ospite` | `ospite@travelplanner.local` | nessuno: Authelia non lo fa entrare |

I servizi usano i `dev_redirect_uris` delle dichiarazioni. Segreti dei client: `python kit/edge.py secrets --dev
--show`. Fermare: `docker compose -f docker-compose.dev.yml --profile standalone stop`.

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

## Nei progetti

Un progetto con il kit (`infra/edge/`) usa lo stesso script con il proprio compose di sviluppo, che include
`edge/compose.edge.dev.yml`:

```bash
EDGE_COMPOSE_FILE=infra/docker-compose.dev.yml infra/edge/dev.sh
```

Il file di impostazioni (`infra/.env`) serve solo per `EDGE_SERVICES`; gli indirizzi di sviluppo sono fissi.

## Su Windows

- Usare Git Bash; gli script impostano `MSYS2_ARG_CONV_EXCL` dove serve.
- Provando la configurazione di produzione sul PC con Docker Desktop, lldap con `LLDAP_UID=1000` non leggeva i
  propri segreti ("I/O error"); con `LLDAP_UID=0` e `LLDAP_GID=0` sì. Sul server Linux non serve.
