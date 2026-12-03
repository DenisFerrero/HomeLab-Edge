#!/usr/bin/env python3
"""homelab-edge - database condiviso: database, account dedicati ed estensioni a partire da databases.toml.

Un file, solo libreria standard di Python (3.11+). Il database è il servizio "database" di database/compose.yml;
le istruzioni SQL vanno al superutente con docker compose exec (connessione locale nel container, senza password).

  database.py setup     [--no-start]   password mancanti, avvio del database, database, account ed estensioni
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
