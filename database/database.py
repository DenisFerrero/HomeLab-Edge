#!/usr/bin/env python3
"""homelab-edge - database condiviso: database, account dedicati ed estensioni a partire da databases.toml.

Un file, solo libreria standard di Python (3.11+). Il database è il servizio "database" di database/compose.yml;
le istruzioni SQL vanno al superutente con docker compose exec (connessione locale nel container, senza password).

  database.py setup     [--no-start]   password mancanti, avvio del database, regolazione, database, account ed
                                       estensioni
  database.py sql                      istruzioni SQL che setup eseguirebbe, con le password nascoste
  database.py passwords [--show]       account e file della password di ognuno, da dare ai servizi
  database.py restore DATABASE DUMP [--into NOME] [--yes]
                                       ripristino di un dump (servizio fermo): ricrea il database e lo ricarica;
                                       con --into in un database a parte, senza toccare quello in uso

Impostazioni in ../.env e compose in ../docker-compose.yml rispetto a questa cartella.
  --databases FILE  dichiarazioni (predefinito: ../databases.toml)

Password in data/secrets accanto a questo file: postgres_password (superutente) e db_<account> per ogni account,
che i servizi montano come file (cartella 700, file 644: leggibili da un container con un utente qualsiasi, nascosti
agli altri utenti del server). setup si può rilanciare: aggiunge quello che manca, riallinea permessi e password degli
account, non cancella nulla; scrive anche data/databases.list, i database di cui database-backup fa il backup ogni
notte in backups/<database>/ (guida: docs/backup-database.md).

Regolazione: setup scrive i parametri di PostgreSQL (tuning()) con ALTER SYSTEM, ricavati da DATABASE_MEMORY (.env,
predefinita 2GB) e dai processori del server, e riavvia il database se uno di quelli cambiati lo richiede.
"""
import argparse
import os
import re
import secrets
import subprocess
import sys
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SECRETS = HERE / "data" / "secrets"
LIST = HERE / "data" / "databases.list"
BACKUPS = HERE / "backups"
NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")
# Id dei servizi nelle dichiarazioni di homelab-edge (services.toml).
SERVICE = re.compile(r"[a-z0-9][a-z0-9-]*")
FIELDS = {"owner", "extensions", "service", "exclude_data"}
MEMORY = re.compile(r"(\d+)\s*([MG])B?", re.IGNORECASE)
DEFAULT_MEMORY = "2GB"


def load(path: Path) -> list[dict]:
    if not path.exists():
        sys.exit(f"Dichiarazioni non trovate: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        sys.exit(f"{path}: {e}")
    found = []
    for name, spec in data.get("databases", {}).items():
        if "recreate" in spec:
            sys.exit(f"{path} [databases.{name}]: recreate non c'è più (il ripristino lo fa database.py restore): "
                     "toglierlo")
        unknown = set(spec) - FIELDS
        if unknown:
            sys.exit(f"{path} [databases.{name}]: campi sconosciuti {', '.join(sorted(unknown))}")
        owner = spec.get("owner", name)
        extensions = spec.get("extensions", [])
        for value in [name, owner, *extensions]:
            if not isinstance(value, str) or not NAME.fullmatch(value):
                sys.exit(f"{path} [databases.{name}]: nome non valido {value!r} (minuscole, cifre e trattino basso)")
        if owner == "postgres":
            sys.exit(f"{path} [databases.{name}]: l'account non può essere il superutente postgres")
        service = spec.get("service")
        if service is not None and (not isinstance(service, str) or not SERVICE.fullmatch(service)):
            sys.exit(f"{path} [databases.{name}]: service {service!r} non è l'id di un servizio")
        exclude = spec.get("exclude_data", [])
        if not isinstance(exclude, list) or not all(isinstance(t, str) and NAME.fullmatch(t) for t in exclude):
            sys.exit(f"{path} [databases.{name}]: exclude_data {exclude!r} non è un elenco di nomi di tabelle")
        found.append({"name": name, "owner": owner, "extensions": extensions, "service": service,
                      "exclude_data": exclude})
    owners = [d["owner"] for d in found]
    if len(set(owners)) != len(owners):
        sys.exit(f"{path}: ogni database ha il suo account (un account in due database li aprirebbe entrambi)")
    return found


def secret(name: str) -> str:
    """Password generata una volta: esadecimale, si scrive senza problemi dentro un indirizzo postgres://."""
    SECRETS.mkdir(parents=True, exist_ok=True)
    path = SECRETS / name
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    try:
        SECRETS.chmod(0o700)
        # Il container la legge da un file montato da solo (database: utente postgres; i servizi: il loro utente, mai
        # da una variabile d'ambiente): agli altri utenti del server la nasconde la cartella.
        path.chmod(0o644)
    except OSError:
        pass
    return path.read_text(encoding="utf-8").strip()


def ident(name: str) -> str:
    return f'"{name}"'


def grants(db: dict) -> list[str]:
    """Estensioni e permessi dentro il database."""
    lines = [f"CREATE EXTENSION IF NOT EXISTS {ident(e)};" for e in db["extensions"]]
    if "pg_stat_statements" in db["extensions"]:
        lines.append(f"GRANT EXECUTE ON FUNCTION pg_stat_statements_reset(oid, oid, bigint, boolean) TO {ident(db['owner'])};")
    return lines


def create(db: dict, target: str) -> list[str]:
    """Database del servizio (target: il suo nome o quello di un ripristino a parte), chiuso agli altri account."""
    owner = ident(db["owner"])
    return [
        # Da template0: nessuna estensione di template1 (timescaledb dell'immagine) dove non serve.
        f"SELECT 'CREATE DATABASE {ident(target)} OWNER {owner} TEMPLATE template0' "
        f"WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '{target}') \\gexec",
        f"ALTER DATABASE {ident(target)} OWNER TO {owner};",
        # Nessun altro account lo apre (CONNECT di PUBLIC tolto)
        f"REVOKE ALL ON DATABASE {ident(target)} FROM PUBLIC;",
        f"GRANT ALL ON DATABASE {ident(target)} TO {owner};",
        f"\\c {ident(target)}",
        *grants(db),
    ]


def script(databases: list[dict], passwords: dict[str, str]) -> str:
    out = ["\\set ON_ERROR_STOP on", "SET client_min_messages = warning;"]
    for db in databases:
        name, owner = db["name"], db["owner"]
        out += [
            "",
            f"-- {name}: account {owner}",
            "\\c postgres",
            f"SELECT 'CREATE ROLE {ident(owner)}' "
            f"WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{owner}') \\gexec",
            f"ALTER ROLE {ident(owner)} WITH LOGIN NOSUPERUSER NOCREATEROLE NOREPLICATION NOBYPASSRLS NOCREATEDB "
            f"PASSWORD '{passwords[owner]}';",
            *create(db, name),
        ]
        if "timescaledb" in db["extensions"]:
            # Job (compressione, retention) subito: il launcher di TimescaleDB non avvia da solo lo scheduler di un
            # database nuovo (lo farebbe solo al riavvio del container).
            out.append("SELECT _timescaledb_functions.start_background_workers();")
    return "\n".join(out) + "\n"


def memory_mb(value: str) -> int:
    match = MEMORY.fullmatch(value.strip())
    if not match:
        sys.exit(f"DATABASE_MEMORY={value!r}: scriverla come 2GB o 1536MB")
    mb = int(match[1]) * (1024 if match[2].upper() == "G" else 1)
    if mb < 512:
        sys.exit(f"DATABASE_MEMORY={value}: almeno 512MB")
    return mb


def tuning(memory: int, cpus: int) -> dict[str, str]:
    """Parametri di PostgreSQL per memory MB dedicati al database e cpus processori del server. Uso previsto: pochi
    utenti, car-tracking (molti piccoli inserimenti dai tracker, letture di intervalli di tempo, importazione mensile di
    OpenCelliD da centinaia di MB di file temporanei) e Travel Planner (query brevi), su disco SSD."""
    parallel = min(cpus, 4)
    background = 8
    return {
        # car-tracking apre al più 10 connessioni, Travel Planner 20 (Maximum Pool Size), poi backup, ripristini,
        # psql a mano; 3 in più restano al superutente. Ogni connessione aperta costa pochi MB.
        "max_connections": "50",
        "shared_buffers": f"{memory // 4}MB",
        "effective_cache_size": f"{memory * 3 // 4}MB",
        # Per ogni ordinamento o hash di una query: con le poche query contemporanee resta lontano dal limite.
        "work_mem": f"{max(4, memory // 128)}MB",
        # Anche per ogni processo di autovacuum: 3 x 128MB con 2GB.
        "maintenance_work_mem": f"{min(256, max(64, memory // 16))}MB",
        "autovacuum_max_workers": "3",
        # Righe aggiornate spesso (dispositivi di car-tracking a ogni posizione, versione dei viaggi).
        "autovacuum_naptime": "30s",
        "wal_buffers": "16MB",
        "min_wal_size": "512MB",
        "max_wal_size": "1GB",
        # Meno checkpoint con poche scritture: meno pagine intere nel WAL, meno usura del disco.
        "checkpoint_timeout": "15min",
        "random_page_cost": "1.1",
        "effective_io_concurrency": "200",
        # Query brevi: la compilazione JIT costerebbe più di quanto fa risparmiare.
        "jit": "off",
        "default_toast_compression": "lz4",
        # TimescaleDB: una query su un intervallo lungo blocca molti chunk.
        "max_locks_per_transaction": "128",
        "timescaledb.max_background_workers": str(background),
        "max_worker_processes": str(background + parallel + 3),
        "max_parallel_workers": str(parallel),
        "max_parallel_workers_per_gather": str(min(2, cpus // 2)),
        "max_parallel_maintenance_workers": str(min(2, cpus // 2)),
        # Una transazione dimenticata aperta tiene i lock e ferma l'autovacuum per tutti i database.
        "idle_in_transaction_session_timeout": "10min",
        # Nel log del container: query lente, attese di lock, file temporanei grandi.
        "log_min_duration_statement": "1s",
        "log_lock_waits": "on",
        "log_temp_files": "64MB",
    }


def tuning_script(settings: dict[str, str]) -> str:
    """Parametri in postgresql.auto.conf (ALTER SYSTEM): RESET ALL prima, così un parametro tolto da tuning() torna
    al valore predefinito. Quelli che si applicano senza riavvio valgono dal pg_reload_conf()."""
    out = ["\\set ON_ERROR_STOP on", "SET client_min_messages = warning;", "\\c postgres", "ALTER SYSTEM RESET ALL;"]
    out += [f"ALTER SYSTEM SET {name} = '{value}';" for name, value in settings.items()]
    out.append("SELECT pg_reload_conf();")
    return "\n".join(out) + "\n"


# Parametri scritti da ALTER SYSTEM che valgono solo dopo un riavvio. Solo postgresql.auto.conf: shared_preload_libraries
# di postgresql.conf risulta sempre non applicato, perché vince quello della riga di comando (database/compose.yml).
PENDING_RESTART = ("SELECT name FROM pg_file_settings WHERE error IS NOT NULL "
                   "AND sourcefile LIKE '%/postgresql.auto.conf' ORDER BY name")


def database_memory() -> str:
    """DATABASE_MEMORY come la legge docker compose: dall'ambiente, altrimenti dal .env."""
    if os.environ.get("DATABASE_MEMORY"):
        return os.environ["DATABASE_MEMORY"]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key.strip() == "DATABASE_MEMORY" and value.strip():
                return value.strip().strip("'\"")
    return DEFAULT_MEMORY


def restore_before(db: dict, target: str) -> str:
    """Database ricreato vuoto, con proprietario, permessi ed estensioni, pronto per pg_restore."""
    out = ["\\set ON_ERROR_STOP on", "SET client_min_messages = warning;", "\\c postgres",
           # Chiude anche le connessioni del servizio (che andrebbe comunque fermato prima).
           f"DROP DATABASE IF EXISTS {ident(target)} WITH (FORCE);",
           *create(db, target)]
    if "timescaledb" in db["extensions"]:
        # Catalogo di TimescaleDB caricato così com'è dal dump, lavori in background fermi durante il caricamento.
        out.append("SELECT timescaledb_pre_restore();")
    return "\n".join(out) + "\n"


def restore_after(db: dict, target: str) -> str:
    out = ["\\set ON_ERROR_STOP on", "SET client_min_messages = warning;", f"\\c {ident(target)}"]
    if "timescaledb" in db["extensions"]:
        out += ["SELECT timescaledb_post_restore();", "SELECT _timescaledb_functions.start_background_workers();"]
    out.append("ANALYZE;")
    return "\n".join(out) + "\n"


def compose_cmd(args) -> list[str]:
    env = ROOT / ".env"
    cmd = ["docker", "compose", "-f", str(ROOT / "docker-compose.yml")]
    if env.exists():
        cmd += ["--env-file", str(env)]
    return cmd


def run_env() -> dict:
    # Git Bash su Windows altrimenti trasforma i percorsi del container.
    return dict(os.environ, MSYS2_ARG_CONV_EXCL="*")


def wait_ready(base: list[str]) -> None:
    for attempt in range(60):
        ready = subprocess.run([*base, "exec", "-T", "database", "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-q"],
                               env=run_env(), capture_output=True)
        if ready.returncode == 0:
            return
        if attempt == 59:
            sys.exit("Il database non risponde: docker compose logs database")
        time.sleep(2)


def psql(base: list[str], text: str) -> None:
    # Solo gli avvisi veri, non "estensione già presente" a ogni rilancio, né i risultati delle SELECT (gli errori
    # restano visibili)
    quiet = ["-e", "PGOPTIONS=-c client_min_messages=warning"]
    subprocess.run([*base, "exec", "-T", *quiet, "database", "psql", "-X", "-q", "-o", "/dev/null", "-U", "postgres",
                    "-d", "postgres"],
                   input=text, text=True, check=True, env=run_env())


def query(base: list[str], sql: str) -> list[str]:
    """Righe del risultato di una SELECT del superutente."""
    result = subprocess.run([*base, "exec", "-T", "database", "psql", "-X", "-A", "-t", "-U", "postgres", "-d",
                             "postgres", "-c", sql], capture_output=True, text=True, check=True, env=run_env())
    return [line for line in result.stdout.splitlines() if line]


def apply_tuning(base: list[str]) -> None:
    memory, cpus = memory_mb(database_memory()), os.cpu_count() or 1
    psql(base, tuning_script(tuning(memory, cpus)))
    pending = query(base, PENDING_RESTART)
    print(f"Regolazione per {memory}MB e {cpus} processori", flush=True)
    if pending:
        print(f"Riavvio del database per {', '.join(pending)}", flush=True)
        subprocess.run([*base, "restart", "database"], check=True, env=run_env())
        wait_ready(base)


def write_list(databases: list[dict]) -> bool:
    """Database di cui database-backup fa il backup, uno per riga con le tabelle di exclude_data (montato nel
    container: righe Linux anche da Windows). Vero se l'elenco è cambiato."""
    LIST.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(" ".join([d["name"], *d["exclude_data"]]) + "\n" for d in databases)
    changed = not LIST.is_file() or LIST.read_text(encoding="utf-8") != text
    if changed:
        # Riscritto sul posto (stesso file): il container, che lo monta da solo, vede subito il nuovo contenuto.
        with open(LIST, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    BACKUPS.mkdir(exist_ok=True)
    try:
        LIST.chmod(0o644)
        BACKUPS.chmod(0o755)
    except OSError:
        pass
    return changed


def cmd_setup(args) -> None:
    databases = load(Path(args.databases))
    secret("postgres_password")
    passwords = {d["owner"]: secret(f"db_{d['owner']}") for d in databases}
    changed = write_list(databases)
    base = compose_cmd(args)
    if not args.no_start:
        subprocess.run([*base, "up", "-d", "database"], check=True, env=run_env())
    wait_ready(base)
    apply_tuning(base)
    psql(base, script(databases, passwords))
    if not args.no_start:
        subprocess.run([*base, "up", "-d", "database-backup"], check=True, env=run_env())
    if changed:
        # All'avvio fa subito il backup dei database senza uno recente: anche di quelli appena aggiunti. Con --no-start
        # solo se è già in esecuzione (altrimenti nessun container da riavviare).
        subprocess.run([*base, "restart", "database-backup"], env=run_env())
    print("Database pronti (host homelab-db, porta 5432, rete homelab-db):")
    for d in databases:
        print(f"  {d['name']}: account {d['owner']}, password in {SECRETS / ('db_' + d['owner'])} (da montare come file)"
              + (f", estensioni {', '.join(d['extensions'])}" if d["extensions"] else ""))
    print(f"Backup ogni notte in {BACKUPS}/<database> (docs/backup-database.md).")


def cmd_sql(args) -> None:
    databases = load(Path(args.databases))
    memory, cpus = memory_mb(database_memory()), os.cpu_count() or 1
    print(f"-- Regolazione per {memory}MB e {cpus} processori (DATABASE_MEMORY e processori di questo computer)")
    print(tuning_script(tuning(memory, cpus)))
    print(script(databases, {d["owner"]: "********" for d in databases}), end="")


def cmd_passwords(args) -> None:
    for d in load(Path(args.databases)):
        path = SECRETS / f"db_{d['owner']}"
        if not path.exists():
            sys.exit(f"Manca {path}: prima database.py setup")
        value = path.read_text(encoding="utf-8").strip() if args.show else "(--show per vederla)"
        print(f"{d['name']}: account {d['owner']}, password in {path} {value}")


def restore_target(databases: list[dict], name: str, into: str | None, yes: bool) -> tuple[dict, str]:
    """Database dichiarato e database da riempire; si ferma se il ripristino cancellerebbe qualcosa per sbaglio."""
    found = {d["name"]: d for d in databases}
    if name not in found:
        sys.exit(f"{name}: non è in databases.toml ({', '.join(found) or 'nessun database'})")
    target = into or name
    if not NAME.fullmatch(target) or target in ("postgres", "template0", "template1"):
        sys.exit(f"--into {target!r}: nome non valido")
    if target != name and target in found:
        sys.exit(f"--into {target}: è il database di un altro servizio")
    if target == name and not yes:
        sys.exit(f"Il ripristino cancella tutti i dati di {name} e li sostituisce con quelli del dump: fermare prima il "
                 f"servizio e aggiungere --yes. Per una prova senza toccarlo: --into {name}_prova")
    return found[name], target


def cmd_restore(args) -> None:
    db, target = restore_target(load(Path(args.databases)), args.database, args.into, args.yes)
    dump = Path(args.dump).resolve()
    # Le cartelle dei dump sono di root (700): da qui si vede solo la cartella che li contiene, il file lo legge il
    # container.
    if not dump.parent.is_dir():
        sys.exit(f"Cartella non trovata: {dump.parent}")
    base = compose_cmd(args)
    wait_ready(base)

    def backup_container(*command: str) -> int:
        # pg_restore della stessa immagine del database, nel container di database-backup: il dump si legge dalla sua
        # cartella montata in sola lettura (anche un dump vecchio di un progetto, fuori da backups/).
        return subprocess.run([*base, "run", "--rm", "--no-deps", "-v", f"{dump.parent}:/restore:ro",
                               "database-backup", *command], env=run_env()).returncode

    # Prima di cancellare qualcosa: il dump c'è e si legge.
    if backup_container("verify", f"/restore/{dump.name}") != 0:
        sys.exit(f"{dump}: dump mancante o illeggibile, niente è stato toccato.")
    print(f"Ripristino di {dump.name} in {target} (proprietario {db['owner']})", flush=True)
    psql(base, restore_before(db, target))
    loaded = backup_container("restore-data", target, f"/restore/{dump.name}")
    psql(base, restore_after(db, target))
    if loaded != 0:
        sys.exit(f"pg_restore con errori (sopra): {target} va controllato prima di riavviare il servizio.")
    if target == db["name"]:
        print("Fatto. Riavviare il servizio.")
    else:
        print(f"Fatto. Da cancellare dopo la prova: docker compose exec database psql -U postgres -c 'DROP DATABASE {target}'")


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--databases", default=str(ROOT / "databases.toml"), help="dichiarazioni dei database")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup", parents=[common], help="database, account ed estensioni")
    p.add_argument("--no-start", action="store_true", help="il database è già avviato")
    p.set_defaults(func=cmd_setup)
    p = sub.add_parser("sql", parents=[common], help="istruzioni SQL di setup, senza password")
    p.set_defaults(func=cmd_sql)
    p = sub.add_parser("passwords", parents=[common], help="password degli account")
    p.add_argument("--show", action="store_true")
    p.set_defaults(func=cmd_passwords)
    p = sub.add_parser("restore", parents=[common], help="ripristino di un dump")
    p.add_argument("database", help="database di databases.toml")
    p.add_argument("dump", help="file del dump (pg_dump -Fc), es. database/backups/<database>/daily/...")
    p.add_argument("--into", help="ripristina in questo database a parte (prova), senza toccare quello in uso")
    p.add_argument("--yes", action="store_true", help="conferma: sostituisce il database in uso")
    p.set_defaults(func=cmd_restore)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
