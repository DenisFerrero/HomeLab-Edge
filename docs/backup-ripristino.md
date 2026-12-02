# Backup e ripristino

Il servizio `edge-backup` (`kit/backup.sh`) ogni notte alle `EDGE_BACKUP_HOUR` crea in `EDGE_BACKUP_DIR`
(predefinito `kit/backups/`) l'archivio `edge-AAAAMMGG-HHMMSS.tar.gz` e lo tiene `EDGE_BACKUP_KEEP_DAYS` giorni.

Contenuto:

| Percorso | Cosa |
|---|---|
| `authelia/db.sqlite3` | passkey, sessioni, identificativi degli utenti per i servizi (copia coerente con l'API di SQLite) |
| `authelia/configuration.yml` | configurazione generata (si rigenera comunque) |
| `lldap/users.db`, `lldap/lldap_config.toml` | utenti, gruppi, password |
| `secrets/` | chiavi e segreti, compresi i segreti dei client dei servizi |

Senza `secrets/storage_encryption_key` il database di Authelia non si legge più: l'archivio contiene segreti e va
copiato fuori dal server solo cifrato, come fa la [copia dei backup fuori dal server](backup-offsite.md) insieme ai
backup dei servizi. I certificati di Let's Encrypt non ci sono (si rifanno da soli).

Esito dell'ultimo backup: `kit/backups/last-backup.json` (`{"time": ..., "ok": true, "error": null}`).

Backup immediato:

```bash
docker compose run --rm edge-backup now
```

## Ripristino

```bash
kit/restore.sh kit/backups/edge-20261201-030000.tar.gz
kit/setup.sh            # gruppi dei servizi aggiunti nel frattempo, avvio di tutto
```

`restore.sh` ferma Authelia e lldap, sposta i dati attuali in `kit/data/prod.prima-del-ripristino-<data>/` (non
cancella niente), estrae l'archivio, rigenera la configurazione con il `.env` attuale e riavvia.

Lo stesso archivio serve per portare in homelab-edge l'accesso di un progetto che aveva il kit copiato:
[Migrazione dei progetti](migrazione-progetti.md#da-un-progetto-con-il-kit-copiato).
