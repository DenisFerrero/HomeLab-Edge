# homelab-edge

Ingresso unico del server di casa: **Traefik** (HTTPS con Let's Encrypt) davanti a tutti i servizi e un solo
accesso, **Authelia** con password e passkey, utenti e gruppi in **lldap**. Lo usano Travel Planner, Immich e
car-tracking, ognuno con il proprio compose collegato alla rete `edge`. In più un **database PostgreSQL condiviso**,
con un database e un account dedicato per ogni servizio, il **monitoraggio** che scrive agli amministratori (presi
dai gruppi di lldap) quando un servizio smette di rispondere, **CrowdSec** che blocca gli indirizzi che attaccano e la
**copia cifrata dei backup** fuori dal server.

```text
Internet ─443─> Traefik ──> auth.<dominio>    Authelia ──LDAP──> lldap
                   │──────> utenti.<dominio>  lldap (solo lldap_admin, dopo Authelia)
                   │──────> viaggi.<dominio>  Travel Planner  (OpenID Connect)
                   │──────> foto.<dominio>    Immich          (OpenID Connect)
                   └──────> altri servizi     OpenID Connect o forward-auth
```

- [Preparazione del server](server.md): aggiornamenti automatici, SSH, firewall, router, Docker, salute dei dischi
- [Disco cifrato](disco-cifrato.md): facoltativo, si sblocca da solo solo nella rete di casa
- [Installazione](installazione.md)
- [Aggiungere un servizio](aggiungere-un-servizio.md)
- [Gruppi e ruoli](gruppi-e-ruoli.md)
- [Passkey](passkey.md)
- [Database condiviso](database.md)
- [Aggiornamenti automatici](aggiornamenti.md)
- [Monitoraggio](monitoraggio.md): avvisi email agli amministratori quando un servizio non risponde
- [CrowdSec](crowdsec.md): blocco degli indirizzi che attaccano
- [Backup e ripristino](backup-ripristino.md)
- [Backup dei database](backup-database.md): dump notturni, controllo di integrità, ripristino
- [Copia dei backup fuori dal server](backup-offsite.md)
- [Sviluppo](sviluppo.md)
