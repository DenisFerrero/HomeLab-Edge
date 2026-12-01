# homelab-edge

Ingresso unico del server di casa: **Traefik** (HTTPS con Let's Encrypt) davanti a tutti i servizi e un solo
accesso, **Authelia** con password e passkey, utenti e gruppi in **lldap**. Lo usano Travel Planner, Immich e
car-tracking, ognuno con il proprio compose collegato alla rete `edge`.

```text
Internet ─443─> Traefik ──> auth.<dominio>    Authelia ──LDAP──> lldap
                   │──────> utenti.<dominio>  lldap (solo lldap_admin, dopo Authelia)
                   │──────> viaggi.<dominio>  Travel Planner  (OpenID Connect)
                   │──────> foto.<dominio>    Immich          (OpenID Connect)
                   └──────> altri servizi     OpenID Connect o forward-auth
```

- [Installazione](installazione.md)
- [Aggiungere un servizio](aggiungere-un-servizio.md)
- [Gruppi e ruoli](gruppi-e-ruoli.md)
- [Passkey](passkey.md)
- [Backup e ripristino](backup-ripristino.md)
- [Modalità standalone](standalone.md): i progetti che girano anche senza homelab-edge
- [Migrazione da Travel Planner](migrazione-da-travel-planner.md)
- [Sviluppo](sviluppo.md)
