# Gruppi e ruoli

Utenti e gruppi stanno in lldap (`https://USERS_HOST`). Authelia decide chi entra in quale servizio in base ai
gruppi; ogni servizio decide da sé i ruoli interni, leggendo i gruppi dal token.

## Gruppi

I gruppi di questa installazione, con le dichiarazioni di oggi (Travel Planner, car-tracking, Immich, monitoraggio).
Li crea `kit/setup.sh` (`group` e `admin_group` delle dichiarazioni cambiano i nomi predefiniti); il primo
amministratore (`FIRST_ADMIN_*`) finisce in tutti.

| Gruppo | Chi metterci | Cosa permette | Email che riceve |
|---|---|---|---|
| `travel-planner` | chi usa Travel Planner | entrare in Travel Planner | - |
| `travel-planner-admin` | chi gestisce Travel Planner (anche in `travel-planner`) | ruolo Admin: pagina Utenti, stato del sistema | Travel Planner non risponde o ha container non sani; Travel Planner aggiornato |
| `car-tracking` | chi usa car-tracking | entrare in car-tracking | - |
| `car-tracking-admin` | chi gestisce car-tracking (anche in `car-tracking`) | amministrazione di car-tracking | car-tracking non risponde o ha container non sani (backup compresi); car-tracking aggiornato |
| `immich` | chi usa Immich | entrare in Immich | - |
| `immich-admin` | chi gestisce Immich (anche in `immich`) | amministratore di Immich (`immich_role`) | Immich non risponde o ha container non sani |
| `monitoring` | chi deve vedere lo stato dei servizi | pagina di stato `MONITORING_HOST` | - |
| `monitoring-admin` | chi si occupa del server (almeno una persona, meglio due) | - | **tutti** gli avvisi: servizi, Traefik, Authelia, lldap, database, container di homelab-edge (backup, copia fuori dal server, CrowdSec), dischi, certificati, Gatus fermo; tutti gli aggiornamenti |
| `lldap_admin` | chi gestisce utenti e gruppi | pagina `USERS_HOST` (solo da casa o dalla VPN, poi Authelia con il secondo fattore) | - |
| `lldap_strict_readonly` | solo l'account `monitoring-reader` | leggere utenti, gruppi ed email senza cambiarli | - |

Le email di "servizio non risponde" e degli aggiornamenti vanno quindi ai membri del gruppo `-admin` del servizio
**più** quelli di `monitoring-admin`: chi gestisce un solo servizio sta solo nel suo `-admin`, chi gestisce il server
in `monitoring-admin` (e riceve tutto). Si cambia solo in lldap, entro 5 minuti vale anche per gli avvisi; un gruppo
senza nessuno passa a `monitoring-admin`. Dettagli in [Monitoraggio](monitoraggio.md#chi-riceve-cosa).

`python3 monitoring/monitor.py show` stampa i controlli e i gruppi che ricevono gli avvisi di ognuno, letti dalle
dichiarazioni attuali; un servizio aggiunto dopo ha i suoi due gruppi `<id>` e `<id>-admin` con le stesse regole.

Il gruppo `-admin` **non** fa entrare da solo: un amministratore deve essere in entrambi (`travel-planner` e
`travel-planner-admin`).

I membri di `<servizio>-admin` ricevono anche le email del monitoraggio quando il servizio smette di rispondere
(se la sua dichiarazione ha `health`): chi riceve gli avvisi si decide solo qui, con i gruppi.

## Servizi

- **Travel Planner**: entra chi è in `travel-planner`; il ruolo Admin (pagina Utenti) va a chi è anche in
  `travel-planner-admin`, ricalcolato a ogni accesso.
- **car-tracking**: entra chi è in `car-tracking`; amministratore chi è anche in `car-tracking-admin`,
  ricalcolato a ogni accesso. I tracker, i link pubblici alla posizione e le notifiche restano fuori da Authelia.
- **Immich**: entra chi è in `immich`; il dato `immich_role` vale `admin` per chi è in `immich-admin`, altrimenti
  `user` (impostazione "Role Claim" di Immich).
- **Servizi forward-auth**: entra chi è nel gruppo; il servizio riceve i gruppi in `Remote-Groups`.

## Togliere l'accesso

Togliendo un utente dal gruppo del servizio, Authelia lo ferma al prossimo accesso. Le sessioni già aperte nel
servizio durano quanto decide il servizio (Travel Planner: blocco immediato dalla sua pagina Utenti, altrimenti al
più tardi dopo `Auth:ReauthenticateAfter`; car-tracking: *Blocca* in Account → Amministrazione, altrimenti dopo
`OIDC_REAUTH_DAYS`). La sessione di Authelia dura al massimo un giorno (12 ore di
inattività, un mese con "Ricordami").

## Password

Authelia accetta una password nuova solo se è difficile da indovinare (zxcvbn, punteggio 3 su 4: per esempio tre o
quattro parole qualsiasi, non nomi, date o sequenze); mentre la si scrive mostra quanto è forte. Vale per le
password scelte dall'utente con **Password dimenticata?** nella pagina di accesso, che è anche il modo per
sceglierla la prima volta.

Un nuovo utente si crea quindi in lldap **senza password** (o con una provvisoria lunga e casuale, mai detta a voce):
l'utente la sceglie da sé con "Password dimenticata?", con il codice ricevuto per email. lldap non controlla la forza
delle password che imposta l'amministratore.

## Disattivare un utente

Disattivare del tutto un utente: eliminarlo in lldap o cambiargli la password; le sue passkey si cancellano con

```bash
docker compose exec authelia authelia storage user webauthn delete <utente> --all --config /config/configuration.yml
```
