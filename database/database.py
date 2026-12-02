#!/usr/bin/env python3
"""homelab-edge - database condiviso: database, account dedicati ed estensioni a partire da databases.toml.

Un file, solo libreria standard di Python (3.11+). Il database è il servizio "database" di database/compose.yml;
le istruzioni SQL vanno al superutente con docker compose exec (connessione locale nel container, senza password).

  database.py setup     [--no-start]   password mancanti, avvio del database, database, account ed estensioni
  database.py sql                      istruzioni SQL che setup eseguirebbe, con le password nascoste
  database.py passwords [--show]       account e file della password di ognuno, da dare ai servizi

Opzioni comuni:
  --env-file FILE   impostazioni (predefinito: variabile EDGE_ENV_FILE, altrimenti ../.env rispetto a questa cartella)
  --compose FILE    compose che include database/compose.yml (predefinito: EDGE_COMPOSE_FILE, altrimenti
                    ../docker-compose.yml)
  --databases FILE  dichiarazioni (predefinito: ../databases.toml)

Password in data/secrets accanto a questo file: postgres_password (superutente, usata solo alla prima preparazione
del volume) e db_<account> per ogni account. setup si può rilanciare: aggiunge quello che manca, riallinea permessi
e password degli account, non cancella nulla.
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
NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")
# Estensioni con schemi di catalogo che pg_restore riempie: nei database ricreati dal servizio (recreate) l'account
# ci deve poter scrivere.
TIMESCALE_SCHEMAS = "_timescaledb_catalog, _timescaledb_config, _timescaledb_internal"


def load(path: Path) -> list[dict]:
    if not path.exists():
        sys.exit(f"Dichiarazioni non trovate: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        sys.exit(f"{path}: {e}")
    found = []
    for name, spec in data.get("databases", {}).items():
        owner = spec.get("owner", name)
        extensions = spec.get("extensions", [])
        for value in [name, owner, *extensions]:
            if not isinstance(value, str) or not NAME.fullmatch(value):
                sys.exit(f"{path} [databases.{name}]: nome non valido {value!r} (minuscole, cifre e trattino basso)")
        if owner == "postgres":
            sys.exit(f"{path} [databases.{name}]: l'account non può essere il superutente postgres")
        found.append({"name": name, "owner": owner, "extensions": extensions,
                      "recreate": bool(spec.get("recreate", False))})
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
        # Il superutente la legge il container (utente postgres, uid 1000) da un file montato da solo: agli altri
        # utenti del server la nasconde la cartella.
        path.chmod(0o644 if name == "postgres_password" else 0o600)
    except OSError:
        pass
    return path.read_text(encoding="utf-8").strip()


def ident(name: str) -> str:
    return f'"{name}"'


def grants(db: dict, template: bool) -> list[str]:
    """Estensioni e permessi in un database (o in template1, per i database che il servizio ricrea)."""
    owner = ident(db["owner"])
    lines = [f"CREATE EXTENSION IF NOT EXISTS {ident(e)};" for e in db["extensions"]]
    if "pg_stat_statements" in db["extensions"]:
        lines.append(f"GRANT EXECUTE ON FUNCTION pg_stat_statements_reset(oid, oid, bigint, boolean) TO {owner};")
    if "timescaledb" in db["extensions"] and (db["recreate"] or template):
        lines += [
            f"GRANT USAGE, CREATE ON SCHEMA {TIMESCALE_SCHEMAS} TO {owner};",
            f"GRANT ALL ON ALL TABLES IN SCHEMA {TIMESCALE_SCHEMAS} TO {owner};",
            f"GRANT ALL ON ALL SEQUENCES IN SCHEMA _timescaledb_catalog, _timescaledb_config TO {owner};",
        ]
    return lines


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
            f"ALTER ROLE {ident(owner)} WITH LOGIN NOSUPERUSER NOCREATEROLE NOREPLICATION NOBYPASSRLS "
            f"{'CREATEDB' if db['recreate'] else 'NOCREATEDB'} PASSWORD '{passwords[owner]}';",
        ]
        if db["recreate"] and "timescaledb" in db["extensions"]:
            out.append(f"GRANT SET ON PARAMETER timescaledb.restoring TO {ident(owner)};")
        if db["recreate"]:
            out += ["\\c template1", *grants(db, template=True), "\\c postgres"]
        # Senza recreate da template0: nessuna estensione di template1 (timescaledb dell'immagine) dove non serve.
        template = "template1" if db["recreate"] else "template0"
        out += [
            f"SELECT 'CREATE DATABASE {ident(name)} OWNER {ident(owner)} TEMPLATE {template}' "
            f"WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '{name}') \\gexec",
            f"ALTER DATABASE {ident(name)} OWNER TO {ident(owner)};",
            # Nessun altro account lo apre (CONNECT di PUBLIC tolto)
            f"REVOKE ALL ON DATABASE {ident(name)} FROM PUBLIC;",
            f"GRANT ALL ON DATABASE {ident(name)} TO {ident(owner)};",
            f"\\c {ident(name)}",
            *grants(db, template=False),
        ]
        if "timescaledb" in db["extensions"]:
            # Job (compressione, retention) subito: il launcher di TimescaleDB non avvia da solo lo scheduler di un
            # database creato da template1 con l'estensione già dentro (lo farebbe solo al riavvio del container).
            out.append("SELECT _timescaledb_functions.start_background_workers();")
    return "\n".join(out) + "\n"


def settings(args) -> tuple[Path, Path]:
    env = Path(args.env_file or os.environ.get("EDGE_ENV_FILE") or ROOT / ".env")
    compose = Path(args.compose or os.environ.get("EDGE_COMPOSE_FILE") or ROOT / "docker-compose.yml")
    return env, compose


def compose_cmd(args) -> list[str]:
    env, compose = settings(args)
    cmd = ["docker", "compose", "-f", str(compose)]
    if env.exists():
        cmd += ["--env-file", str(env)]
    return cmd


def cmd_setup(args) -> None:
    databases = load(Path(args.databases))
    secret("postgres_password")
    passwords = {d["owner"]: secret(f"db_{d['owner']}") for d in databases}
    base = compose_cmd(args)
    # Git Bash su Windows altrimenti trasforma i percorsi del container.
    env = dict(os.environ, MSYS2_ARG_CONV_EXCL="*")
    if not args.no_start:
        subprocess.run([*base, "up", "-d", "database"], check=True, env=env)
    exec_db = [*base, "exec", "-T", "database"]
    for attempt in range(60):
        ready = subprocess.run([*exec_db, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-q"],
                               env=env, capture_output=True)
        if ready.returncode == 0:
            break
        if attempt == 59:
            sys.exit("Il database non risponde: docker compose logs database")
        time.sleep(2)
    # Solo gli avvisi veri, non "estensione già presente" a ogni rilancio
    quiet = ["-e", "PGOPTIONS=-c client_min_messages=warning"]
    subprocess.run([*base, "exec", "-T", *quiet, "database", "psql", "-X", "-q", "-U", "postgres", "-d", "postgres"],
                   input=script(databases, passwords), text=True, check=True, env=env)
    print("Database pronti (host homelab-db, porta 5432, rete homelab-db):")
    for d in databases:
        print(f"  {d['name']}: account {d['owner']}, password in {SECRETS / ('db_' + d['owner'])}"
              + (f", estensioni {', '.join(d['extensions'])}" if d["extensions"] else ""))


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


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--env-file", help="file delle impostazioni")
    common.add_argument("--compose", help="compose che include database/compose.yml")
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
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
