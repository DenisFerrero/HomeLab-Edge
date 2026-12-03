# homelab-edge

Traefik + Authelia + lldap per i servizi del server di casa (Travel Planner, Immich, car-tracking): un solo proxy
HTTPS, un solo accesso con password e passkey, utenti e gruppi in un solo posto. In più un PostgreSQL condiviso con
un database e un account dedicato per ogni servizio, e un monitoraggio che scrive agli amministratori (gruppi di
lldap) quando un servizio non risponde, CrowdSec contro gli attacchi e la copia cifrata dei backup fuori dal server.

```bash
cp .env.example .env && nano .env
sudo kit/setup.sh
python3 database/database.py setup
python3 monitoring/monitor.py setup
```

- `kit/`: ingresso e accesso (Traefik, Authelia, lldap, backup), `edge.py` per la configurazione di Authelia e i
  gruppi, ambiente di sviluppo comune ai progetti (`kit/dev.sh`, `docs/sviluppo.md`);
- `services.toml`, `services.d/`: servizi dietro homelab-edge (le dichiarazioni dei progetti si includono dai loro
  repository);
- `database/`, `databases.toml`: PostgreSQL condiviso e database dei servizi (`docs/database.md`), con il backup
  notturno di tutti i database e il ripristino (`docs/backup-database.md`);
- `updates/`: un solo Watchtower per gli aggiornamenti dei servizi (`docs/aggiornamenti.md`);
- `monitoring/`: Gatus con gli avvisi email agli amministratori presi da lldap, salute dei dischi
  (`docs/monitoraggio.md`);
- `offsite/`: copia cifrata dei backup fuori dal server con restic (`docs/backup-offsite.md`);
- `security/`: CrowdSec (`docs/crowdsec.md`);
- `docs/`: preparazione del server, installazione, servizi, gruppi, passkey, backup, sviluppo (parti da
  `docs/index.md`); pubblicata come sito con GitHub Pages (`mkdocs.yml`, `.github/workflows/docs.yml`).

Sviluppo: `kit/dev.sh` (Authelia su `https://127.0.0.1:9091`, lldap su `http://localhost:17170`).
