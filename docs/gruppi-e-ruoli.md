# Gruppi e ruoli

Utenti e gruppi stanno in lldap (`https://USERS_HOST`). Authelia decide chi entra in quale servizio in base ai
gruppi; ogni servizio decide da sé i ruoli interni, leggendo i gruppi dal token.

## Gruppi

| Gruppo | Effetto |
|---|---|
| `<servizio>` (es. `travel-planner`, `immich`) | può entrare nel servizio; chi non è nel gruppo viene fermato da Authelia prima di arrivare al servizio |
| `<servizio>-admin` | amministratore del servizio, se il servizio lo prevede |
| `lldap_admin` | gestisce utenti e gruppi (pagina `USERS_HOST`, protetta anche da Authelia con passkey) |

I gruppi dei servizi li crea `kit/setup.sh` dalle dichiarazioni (`group` e `admin_group` cambiano i nomi
predefiniti).

Il gruppo `-admin` **non** fa entrare da solo: un amministratore deve essere in entrambi (`travel-planner` e
`travel-planner-admin`).

## Servizi

- **Travel Planner**: entra chi è in `travel-planner`; il ruolo Admin (pagina Utenti) va a chi è anche in
  `travel-planner-admin`, ricalcolato a ogni accesso.
- **Immich**: entra chi è in `immich`; il dato `immich_role` vale `admin` per chi è in `immich-admin`, altrimenti
  `user` (impostazione "Role Claim" di Immich).
- **Servizi forward-auth**: entra chi è nel gruppo; il servizio riceve i gruppi in `Remote-Groups`.

## Togliere l'accesso

Togliendo un utente dal gruppo del servizio, Authelia lo ferma al prossimo accesso. Le sessioni già aperte nel
servizio durano quanto decide il servizio (Travel Planner: blocco immediato dalla sua pagina Utenti, altrimenti al
più tardi dopo `Auth:ReauthenticateAfter`). La sessione di Authelia dura al massimo un giorno (12 ore di
inattività, un mese con "Ricordami").

Disattivare del tutto un utente: eliminarlo in lldap o cambiargli la password; le sue passkey si cancellano con

```bash
docker compose exec authelia authelia storage user webauthn delete <utente> --all --config /config/configuration.yml
```
