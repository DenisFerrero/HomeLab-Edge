#!/usr/bin/env python3
"""homelab-edge - copia dei backup fuori dal server (restic, servizio offsite).

Un file, solo libreria standard di Python (3.11+). Le cartelle da copiare sono i backup di Authelia e lldap del kit
(EDGE_BACKUP_DIR) e quelle del campo backup delle dichiarazioni dei servizi (services.toml e file inclusi), relative
al file della dichiarazione o assolute; tutte devono stare dentro OFFSITE_ROOT (predefinito: la cartella che contiene
homelab-edge e i repository dei servizi), montata in sola lettura nel container.

  offsite.py setup [--no-start]   cartelle da copiare, password del repository, creazione del repository, avvio
  offsite.py show                 cartelle e destinazione, senza scrivere nulla

Opzioni comuni:
  --env-file FILE   impostazioni (predefinito: variabile EDGE_ENV_FILE, altrimenti ../.env rispetto a questa cartella)
  --compose FILE    compose che include offsite/compose.yml (predefinito: EDGE_COMPOSE_FILE, altrimenti
                    ../docker-compose.yml)

File in data/ accanto a questo file: paths (cartelle viste dal container), secrets/restic_password (senza, la copia
non si legge più: tenerne una copia fuori dal server), ssh/ (chiave e known_hosts per SFTP), status/last-offsite.json
(esito dell'ultima copia).
"""
import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data"
PATHS = DATA / "paths"
PASSWORD = DATA / "secrets" / "restic_password"


def load_kit():
    sys.path.insert(0, str(ROOT / "kit"))
    import edge  # noqa: E402  (kit/edge.py: stesse regole di lettura di .env e servizi)
    return edge


def plan(args) -> tuple[dict, Path, list[tuple[str, Path]]]:
    """Impostazioni, OFFSITE_ROOT e cartelle da copiare (origine, percorso sul server)."""
    edge = load_kit()
    args.dev = False
    args.services = []
    env = edge.settings(args)
    # Come docker compose: un percorso relativo nel .env vale rispetto al compose che lo usa (offsite/compose.yml).
    root = (HERE / (env.get("OFFSITE_ROOT") or "../..")).resolve()
    folders = [("homelab-edge (Authelia e lldap)", (ROOT / "kit" / (env.get("EDGE_BACKUP_DIR") or "./backups")).resolve())]
    found: dict = {}
    for path in edge.service_files(args, env):
        edge.read_services(path, found)
    for sid, (path, spec) in found.items():
        origin = f"{edge.show(path)} [services.{sid}]"
        paths = spec.get("backup", [])
        if isinstance(paths, str):
            paths = [paths]
        for item in edge.expand(paths, env, origin):
            folders.append((sid, (path.parent / item).resolve()))
    for origin, folder in folders:
        if not folder.is_relative_to(root):
            sys.exit(f"{origin}: {folder} è fuori da OFFSITE_ROOT ({root}), che è l'unica cartella montata nel "
                     "container: spostare i backup o allargare OFFSITE_ROOT nel .env.")
    return env, root, folders


def container_path(root: Path, folder: Path) -> str:
    return "/source/" + folder.relative_to(root).as_posix() if folder != root else "/source"


def compose_cmd(args, env: dict) -> list[str]:
    compose = Path(args.compose or os.environ.get("EDGE_COMPOSE_FILE") or ROOT / "docker-compose.yml")
    cmd = ["docker", "compose", "-f", str(compose)]
    if Path(env["_ENV_FILE"]).exists():
        cmd += ["--env-file", env["_ENV_FILE"]]
    # --profile sostituisce COMPOSE_PROFILES: si ripetono anche quelli del .env (standalone, da cui dipendono altri).
    for profile in dict.fromkeys(configured_profiles(env) + ["offsite"]):
        cmd += ["--profile", profile]
    return cmd


def configured_profiles(env: dict) -> list[str]:
    return [p.strip() for p in env.get("COMPOSE_PROFILES", "").split(",") if p.strip()]


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    try:
        path.parent.chmod(0o700)
        path.chmod(0o600)
    except OSError:
        pass


def print_plan(env: dict, root: Path, folders: list[tuple[str, Path]]) -> None:
    print(f"Destinazione: {env.get('OFFSITE_REPOSITORY') or '(nessuna: OFFSITE_REPOSITORY vuoto)'}")
    print(f"Cartelle copiate (dentro {root}):")
    for origin, folder in folders:
        print(f"  [{origin}] {folder}" + ("" if folder.exists() else "   (non esiste ancora)"))
    sys.stdout.flush()


def cmd_setup(args) -> None:
    env, root, folders = plan(args)
    lines = sorted({container_path(root, folder) for _, folder in folders})
    PATHS.parent.mkdir(parents=True, exist_ok=True)
    # Letto da sh nel container: righe Linux anche se setup gira su Windows.
    PATHS.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    for folder in ("ssh", "status"):
        (DATA / folder).mkdir(parents=True, exist_ok=True)
    try:
        (DATA / "ssh").chmod(0o700)
    except OSError:
        pass
    if not PASSWORD.exists():
        write_private(PASSWORD, secrets.token_hex(32) + "\n")
        print(f"Password del repository generata in {PASSWORD}: copiarla subito in un password manager. Senza, la copia "
              "fuori dal server non si legge più (e il server potrebbe essere proprio quello perso).")
    print_plan(env, root, folders)
    repository = env.get("OFFSITE_REPOSITORY", "")
    if not repository:
        print("Nessuna destinazione: impostare OFFSITE_REPOSITORY nel .env (docs/backup-offsite.md) e rilanciare.")
        return
    cmd = compose_cmd(args, env)
    run_env = dict(os.environ, MSYS2_ARG_CONV_EXCL="*")
    subprocess.run([*cmd, "run", "--rm", "offsite", "init"], check=True, env=run_env)
    if not args.no_start:
        subprocess.run([*cmd, "up", "-d", "offsite"], check=True, env=run_env)
    if "offsite" not in configured_profiles(env):
        print("Aggiungere offsite a COMPOSE_PROFILES nel .env, altrimenti docker compose up -d non lo riavvia dopo un "
              "aggiornamento di homelab-edge.")
    print(f"Copia programmata ogni giorno alle {env.get('OFFSITE_TIME') or '05:00'}. Subito: "
          "docker compose run --rm offsite now")


def cmd_show(args) -> None:
    print_plan(*plan(args))


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--env-file", help="file delle impostazioni")
    common.add_argument("--compose", help="compose che include offsite/compose.yml")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup", parents=[common], help="cartelle, password, repository, avvio")
    p.add_argument("--no-start", action="store_true", help="non avviare il servizio offsite")
    p.set_defaults(func=cmd_setup)
    p = sub.add_parser("show", parents=[common], help="cartelle e destinazione")
    p.set_defaults(func=cmd_show)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
