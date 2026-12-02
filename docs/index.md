# homelab-edge

Ingresso unico del server di casa: **Traefik** (HTTPS con Let's Encrypt) davanti a tutti i servizi e un solo
accesso, **Authelia** con password e passkey, utenti e gruppi in **lldap**. Lo usano Travel Planner, Immich e
car-tracking, ognuno con il proprio compose collegato alla rete `edge`. In più un **database PostgreSQL condiviso**,
con un database e un account dedicato per ogni servizio, e il **monitoraggio** che scrive agli amministratori
(presi dai gruppi di lldap) quando un servizio smette di rispondere.

```text
Internet ─443─> Traefik ──> auth.<dominio>    Authelia ──LDAP──> lldap
                   │──────> utenti.<dominio>  lldap (solo lldap_admin, dopo Authelia)
                   │──────> viaggi.<dominio>  Travel Planner  (OpenID Connect)
                   │──────> foto.<dominio>    Immich          (OpenID Connect)
                   └──────> altri servizi     OpenID Connect o forward-auth
```

- [Installazione](installazione.md)
- [Preparazione del server](server.md): rotazione dei log di Docker
- [Aggiungere un servizio](aggiungere-un-servizio.md)
- [Gruppi e ruoli](gruppi-e-ruoli.md)
- [Passkey](passkey.md)
- [Database condiviso](database.md)
- [Aggiornamenti automatici](aggiornamenti.md)
- [Monitoraggio](monitoraggio.md): avvisi email agli amministratori quando un servizio non risponde
- [Backup e ripristino](backup-ripristino.md)
- [Modalità standalone](standalone.md): i progetti che girano anche senza homelab-edge
- [Migrazione da Travel Planner](migrazione-da-travel-planner.md)
- [Sviluppo](sviluppo.md)
