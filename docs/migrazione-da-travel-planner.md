# Migrazione da Travel Planner

Fino alla M42 Travel Planner aveva nel proprio compose Authelia e lldap (configurazione da
`infra/scripts/authelia-setup.sh`, dati in `infra/data/authelia/`) e Caddy sulle porte 80 e 443. Con homelab-edge
l'accesso passa a un'Authelia comune; Travel Planner tiene il proprio Caddy solo all'interno, dietro Traefik.

Gli utenti non si ricreano: si spostano i dati. I nomi dei file dei segreti sono gli stessi nei due progetti.

## Dati

| Travel Planner (`infra/data/authelia/`) | homelab-edge (`kit/data/prod/`) |
|---|---|
| `config/db.sqlite3` | `authelia/db.sqlite3` |
| `lldap/` (tutta la cartella) | `lldap/` |
| `secrets/` (tutti i file) | `secrets/` |

`secrets/` contiene `storage_encryption_key` (senza, il database di Authelia non si legge), i segreti di lldap e i
segreti dei client `oidc_client_travel_planner` e `oidc_client_immich`: copiandoli, Travel Planner e Immich non
vanno riconfigurati per il segreto. `configuration.yml` non si copia: lo rigenera `kit/setup.sh`.

La stessa tabella vale per la modalità standalone di Travel Planner, con `infra/edge/data/prod/` al posto di
`kit/data/prod/`.

## Procedura

1. Backup di Travel Planner (`docker compose run --rm backup now` nel suo `infra/`).
2. Fermare l'Authelia e l'lldap di Travel Planner (`docker compose stop authelia lldap`) e Caddy, che libera le
   porte 80 e 443.
3. In homelab-edge, `.env`:
    - `LDAP_BASE_DN=dc=travelplanner,dc=local` (la base di lldap è scritta nei suoi dati);
    - `BASE_DOMAIN`, `AUTH_HOST`, `USERS_HOST`, `TRAVEL_PLANNER_HOST`, `IMMICH_HOST`.
4. Copiare i dati come nella tabella, poi:

    ```bash
    sudo chown -R 1000:1000 kit/data/prod/lldap        # LLDAP_UID:LLDAP_GID
    sudo kit/setup.sh
    ```

    `setup.sh` crea i gruppi mancanti (`immich-admin` se non c'era) e non tocca utenti, password e gruppi esistenti.
5. Travel Planner (fase 2 della M43): compose senza Authelia, lldap e porte pubbliche, rete `edge` esterna,
   etichette di Traefik; impostazioni `Oidc` verso `https://AUTH_HOST`.
6. Immich: Issuer URL `https://AUTH_HOST`, scope `openid profile email immich`, Role Claim `immich_role`.

## Cosa cambia per gli utenti

- Se `AUTH_HOST` è diverso dall'indirizzo di accesso di prima, cambia l'emittente (issuer) dei token: va aggiornato
  in Travel Planner e in Immich, e le passkey eventualmente registrate vanno registrate di nuovo (sono legate al
  dominio).
- Con il database di Authelia copiato, gli identificativi degli utenti (`sub`) restano gli stessi. Se non lo si
  copia, Travel Planner ricollega comunque gli account per email al primo accesso.
- La prima volta che entrano dopo la migrazione, gli utenti senza passkey la registrano con il codice via email
  ([Passkey](passkey.md)): ora l'accesso chiede password e passkey.
- Un amministratore di Travel Planner deve essere in `travel-planner` **e** in `travel-planner-admin`.
