# homelab-edge

Traefik + Authelia + lldap per i servizi del server di casa (Travel Planner, Immich, car-tracking): un solo proxy
HTTPS, un solo accesso con password e passkey, utenti e gruppi in un solo posto.

```bash
cp .env.example .env && nano .env
sudo kit/setup.sh
```

- `kit/`: tutto ciò che serve ad avviare l'accesso, copiabile nei progetti per la modalità standalone
  (`docs/standalone.md`);
- `services.toml`, `services.d/`: servizi dietro homelab-edge (le dichiarazioni dei progetti si includono dai loro
  repository);
- `docs/`: installazione, servizi, gruppi, passkey, backup, migrazione, sviluppo (parti da `docs/index.md`).

Sviluppo: `kit/dev.sh` (Authelia su `https://127.0.0.1:9091`, lldap su `http://localhost:17170`).
