#!/usr/bin/env python3
"""homelab-edge - configurazione di Authelia (OpenID Connect, regole di accesso) e gruppi in lldap a partire dalle
dichiarazioni dei servizi (file TOML).

Un solo file, solo libreria standard di Python (3.11+). Chiavi, certificati e hash li produce l'immagine di Authelia
(docker run).

  edge.py config     [--dev]           segreti (generati una volta e poi riusati) e configurazione di Authelia
  edge.py groups     [--dev] [...]     crea in lldap i gruppi dei servizi (e gli utenti indicati con --user)
  edge.py all-groups [--dev] [--users] gruppi dei servizi separati da virgola (per gli script); --users solo quelli
                                       di accesso, senza i gruppi degli amministratori
  edge.py secrets    [--dev] [--show]  segreto del client OpenID Connect di ogni servizio, da dare al servizio
  edge.py get        CHIAVE [predef.]  valore di un'impostazione con i predefiniti del kit (per gli script)

Impostazioni in ../.env rispetto a questo file. Dichiarazioni dei servizi: EDGE_SERVICES nelle impostazioni (file
separati da virgola e relativi alla cartella del .env), altrimenti ../services.toml. Un file può includerne altri:
include = ["a.toml"]; optional_include per quelli che possono mancare (i repository dei progetti accanto a
homelab-edge: sul PC di sviluppo magari ce n'è uno solo), saltati con un avviso.

Segreti, configurazione generata e database stanno in data/prod e data/dev accanto a questo file. In sviluppo gli
indirizzi sono fissi (https://127.0.0.1:9091, lldap su localhost:17170).
"""
import argparse
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

# Versione di homelab-edge, scritta nella configurazione generata.
KIT_VERSION = "2.0.0"
KIT_DIR = Path(__file__).resolve().parent


def compose_image(name: str, compose: Path = KIT_DIR / "compose.edge.yml") -> str:
    """Immagine (con la versione) di un servizio del compose del kit: un solo posto per la versione, che Dependabot
    aggiorna (.github/dependabot.yml)."""
    for line in compose.read_text(encoding="utf-8").splitlines():
        value = line.strip().removeprefix("image:").strip()
        if line.strip().startswith("image:") and value.split(":")[0] == name:
            return value
    raise SystemExit(f"Immagine {name} non trovata in {compose}")


# Immagine di Authelia per generare chiavi, certificati e hash: la stessa del servizio in compose.edge.yml.
AUTHELIA_IMAGE = os.environ.get("AUTHELIA_IMAGE") or compose_image("authelia/authelia")

# Plugin di Traefik che manda ogni richiesta al filtro AppSec di CrowdSec (docs/crowdsec.md). Traefik lo carica in
# locale (data/prod/plugins-local), scaricato qui una volta e controllato con l'impronta: all'avvio Traefik non
# dipende da Internet né dal catalogo dei plugin. Nuova versione: cambiare versione e impronta
# (curl -sL <TRAEFIK_PLUGIN_URL> | sha256sum), poi kit/setup.sh.
TRAEFIK_PLUGIN = "github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin"
TRAEFIK_PLUGIN_VERSION = "v1.8.1"
TRAEFIK_PLUGIN_SHA256 = "4d9a5cc702ef9aadeb00954ed2c8db7d09cadf26ddec9766ebb1238b47429757"
TRAEFIK_PLUGIN_URL = f"https://{TRAEFIK_PLUGIN}/archive/refs/tags/{TRAEFIK_PLUGIN_VERSION}.tar.gz"

# Valori fissi dell'ambiente di sviluppo.
DEV = {
    "BASE_DOMAIN": "127.0.0.1",
    "AUTH_HOST": "127.0.0.1:9091",
    "USERS_HOST": "localhost:17170",
    "LDAP_BASE_DN": "dc=homelab,dc=local",
    "EDGE_NAME": "Homelab (sviluppo)",
    "USERS_ADMIN_GROUP": "lldap_admin",
    "TOTP_ENABLED": "true",
}
# In sviluppo su https://127.0.0.1:9091 le passkey non funzionano (WebAuthn non accetta un indirizzo IP): i servizi
# chiedono solo la password. DEV_POLICY=two_factor per provare passkey e password su https://auth.edge.localhost:9091.
DEV_POLICY = os.environ.get("DEV_POLICY", "one_factor")


# --- impostazioni e servizi -------------------------------------------------------------------------------------

def show(path: Path) -> str:
    """Percorso da mostrare: relativo alla cartella corrente quando possibile."""
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def env_file(args) -> Path:
    # args.env_file (e args.services in service_files) li indicano solo i test.
    if getattr(args, "env_file", None):
        return Path(args.env_file).resolve()
    return KIT_DIR.parent / ".env"


def read_env(path: Path) -> dict[str, str]:
    """File .env semplice (CHIAVE=valore, commenti con #, ${ALTRA} e ${ALTRA:-predefinito} come in docker compose);
    l'ambiente del processo ha la precedenza."""
    raw: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            raw[key.strip()] = value.strip().strip('"').strip("'")
    raw.update({k: v for k, v in os.environ.items() if k.isupper()})

    def resolve(value: str, depth: int = 0) -> str:
        def repl(match: re.Match) -> str:
            name, default = match.group(1), match.group(3)
            found = raw.get(name, "")
            return resolve(found, depth + 1) if found and depth < 10 else (default or "")
        return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:-([^}]*))?\}", repl, value)

    return {k: resolve(v) for k, v in raw.items()}


def settings(args) -> dict[str, str]:
    path = env_file(args)
    env = read_env(path)
    env["_ENV_FILE"] = str(path)
    if args.dev:
        env.update(DEV)
        return env
    base = env.get("BASE_DOMAIN", "").strip()
    if not base:
        sys.exit(f"Manca BASE_DOMAIN in {path} (es. example.com): vedi .env.example.")
    env["AUTH_HOST"] = env.get("AUTH_HOST") or f"auth.{base}"
    env["USERS_HOST"] = env.get("USERS_HOST") or f"utenti.{base}"
    env["LDAP_BASE_DN"] = env.get("LDAP_BASE_DN") or "dc=homelab,dc=local"
    env["EDGE_NAME"] = env.get("EDGE_NAME") or "Homelab"
    env["USERS_ADMIN_GROUP"] = env.get("USERS_ADMIN_GROUP") or "lldap_admin"
    env["TOTP_ENABLED"] = env.get("TOTP_ENABLED") or "true"
    return env


def expand(value, env: dict[str, str], origin: str):
    """Sostituisce {VARIABILE} con il valore delle impostazioni nelle stringhe (anche dentro liste)."""
    if isinstance(value, list):
        return [expand(v, env, origin) for v in value]
    if not isinstance(value, str):
        return value

    def repl(match: re.Match) -> str:
        key = match.group(1)
        if not env.get(key):
            sys.exit(f"{origin} usa {{{key}}}, che manca nelle impostazioni ({env['_ENV_FILE']}).")
        return env[key]

    return re.sub(r"\{([A-Z][A-Z0-9_]*)\}", repl, value)


def service_files(args, env: dict[str, str]) -> list[Path]:
    if getattr(args, "services", None):
        return [Path(p).resolve() for p in args.services]
    listed = [p.strip() for p in env.get("EDGE_SERVICES", "").split(",") if p.strip()]
    if listed:
        base = Path(env["_ENV_FILE"]).parent
        return [(base / p).resolve() for p in listed]
    return [KIT_DIR.parent / "services.toml"]


def read_services(path: Path, found: dict[str, tuple[Path, dict]], chain: tuple[Path, ...] = ()) -> None:
    """Legge un file di servizi e quelli che include; lo stesso id in due file è un errore."""
    path = path.resolve()
    if path in chain:
        sys.exit(f"Inclusione circolare: {' -> '.join(show(p) for p in chain + (path,))}")
    if not path.exists():
        sys.exit(f"File dei servizi non trovato: {show(path)}" + (f" (incluso da {show(chain[-1])})" if chain else ""))
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        sys.exit(f"{show(path)}: {e}")
    for item in data.get("include", []):
        read_services(path.parent / item, found, chain + (path,))
    for item in data.get("optional_include", []):
        if (path.parent / item).exists():
            read_services(path.parent / item, found, chain + (path,))
        else:
            print(f"Non trovato, saltato: {show(path.parent / item)} (optional_include di {show(path)})", file=sys.stderr)
    for sid, spec in data.get("services", {}).items():
        if sid in found and found[sid][0] != path:
            sys.exit(f"Il servizio {sid} è dichiarato sia in {show(found[sid][0])} sia in {show(path)}")
        found[sid] = (path, spec)


def load_services(args, env: dict[str, str]) -> list[dict]:
    found: dict[str, tuple[Path, dict]] = {}
    for path in service_files(args, env):
        read_services(path, found)
    dev = args.dev
    services = []
    for sid, (path, spec) in found.items():
        origin = f"{show(path)} [services.{sid}]"
        if not re.fullmatch(r"[a-z][a-z0-9-]*", sid):
            sys.exit(f"{origin}: id non valido (minuscole, cifre e trattini)")
        kind = spec.get("type", "oidc")
        if kind not in ("oidc", "forward-auth"):
            sys.exit(f"{origin}: type deve essere \"oidc\" o \"forward-auth\"")
        policy = DEV_POLICY if dev else spec.get("policy", "two_factor")
        if policy not in ("one_factor", "two_factor"):
            sys.exit(f"{origin}: policy deve essere \"one_factor\" o \"two_factor\"")
        service = {
            "id": sid,
            "name": spec.get("name", sid),
            "type": kind,
            "group": spec.get("group", sid),
            "admin_group": spec.get("admin_group", f"{sid}-admin"),
            "policy": policy,
        }
        if kind == "forward-auth":
            hosts = expand(spec.get("dev_hosts" if dev else "hosts", []), env, origin)
            if not hosts and not dev:
                sys.exit(f"{origin}: un servizio forward-auth ha bisogno di hosts")
            service["hosts"] = hosts
        else:
            uris = expand(spec.get("dev_redirect_uris" if dev else "redirect_uris", []), env, origin)
            if not uris:
                sys.exit(f"{origin}: mancano {'dev_redirect_uris' if dev else 'redirect_uris'}")
            service.update({
                "redirect_uris": uris,
                "scopes": spec.get("scopes", ["openid", "profile", "email", "groups"]),
                "token_endpoint_auth_method": spec.get("token_endpoint_auth_method", "client_secret_basic"),
                "pkce": bool(spec.get("pkce", True)),
                "id_token_claims": spec.get("id_token_claims", []),
                "claims": dict(spec.get("claims", {})),
            })
        services.append(service)
    return services


def all_groups(services: list[dict], env: dict[str, str]) -> list[str]:
    """Gruppi di tutti i servizi più quello di chi gestisce gli utenti: quelli del primo amministratore."""
    groups: list[str] = []
    for s in services:
        groups += [g for g in (s["group"], s["admin_group"]) if g and g not in groups]
    if env["USERS_ADMIN_GROUP"] not in groups:
        groups.append(env["USERS_ADMIN_GROUP"])
    return groups


# --- segreti ----------------------------------------------------------------------------------------------------

def docker(*args: str, keys: Path | None = None) -> str:
    cmd = ["docker", "run", "--rm"]
    if hasattr(os, "getuid"):
        # Chiavi e certificati di proprietà di chi lancia lo script (non di root), che poi deve leggerli.
        cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
    if keys is not None:
        cmd += ["-v", f"{keys.resolve()}:/keys"]
    cmd += [AUTHELIA_IMAGE, *args]
    # Git Bash su Windows altrimenti trasforma "/keys" in un percorso Windows.
    env = dict(os.environ, MSYS2_ARG_CONV_EXCL="*")
    return subprocess.run(cmd, check=True, capture_output=True, text=True, env=env).stdout


def secret_file(folder: Path, name: str, length: int = 48) -> str:
    path = folder / name
    if not path.exists():
        path.write_text(secrets.token_urlsafe(length), encoding="utf-8")
        path.chmod(0o600)
    return path.read_text(encoding="utf-8").strip()


def hex_secret(folder: Path, name: str) -> str:
    """Segreto esadecimale (chiavi delle API di CrowdSec: nessun carattere da trattare a parte)."""
    path = folder / name
    if path.is_dir() and not any(path.iterdir()):
        # Cartella vuota creata da Docker per il montaggio, con un avvio prima della preparazione.
        path.rmdir()
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="utf-8")
        path.chmod(0o600)
    return path.read_text(encoding="utf-8").strip()


def extract_plugin(archive: bytes, target: Path, sha256: str) -> None:
    """Sorgente del plugin in target, solo se l'archivio ha l'impronta attesa. Si scartano la cartella principale
    dell'archivio di GitHub e qualsiasi voce che non sia un file o una cartella dentro target."""
    digest = hashlib.sha256(archive).hexdigest()
    if digest != sha256:
        raise SystemExit(f"Plugin di Traefik con impronta inattesa ({digest}, attesa {sha256}): non installato.")
    tmp = target.with_name(target.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar.getmembers():
            parts = Path(member.name).parts[1:]
            if not parts or ".." in parts or not (member.isfile() or member.isdir()):
                continue
            path = tmp.joinpath(*parts)
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(tar.extractfile(member).read())
            path.chmod(0o644)
    if not (tmp / ".traefik.yml").exists():
        raise SystemExit("Archivio del plugin di Traefik senza .traefik.yml: non installato.")
    shutil.rmtree(target, ignore_errors=True)
    tmp.replace(target)


def traefik_plugin(data: Path, fetch=None) -> None:
    """Plugin di Traefik in data/plugins-local/src/<modulo>, scaricato solo se manca o cambia la versione."""
    target = data / "plugins-local" / "src" / TRAEFIK_PLUGIN
    marker = target / ".homelab-sha256"
    if marker.exists() and marker.read_text(encoding="utf-8").strip() == TRAEFIK_PLUGIN_SHA256:
        return
    if fetch is None:
        def fetch(url: str) -> bytes:
            with urllib.request.urlopen(url, timeout=60) as response:
                return response.read()
    try:
        archive = fetch(TRAEFIK_PLUGIN_URL)
    except (urllib.error.URLError, OSError) as e:
        sys.exit(f"Plugin di Traefik non scaricato da {TRAEFIK_PLUGIN_URL}: {e}")
    extract_plugin(archive, target, TRAEFIK_PLUGIN_SHA256)
    marker.write_text(TRAEFIK_PLUGIN_SHA256, encoding="utf-8")
    print(f"Plugin di Traefik {TRAEFIK_PLUGIN_VERSION} installato in {show(target)}")


def client_hash(folder: Path, name: str, plain: str) -> str:
    """Hash pbkdf2 del segreto del client, ricalcolato solo se il segreto cambia."""
    path = folder / f"{name}.hash"
    marker = folder / f"{name}.hash.src"
    fingerprint = hashlib.sha256(plain.encode()).hexdigest()
    if path.exists() and marker.exists() and marker.read_text(encoding="utf-8") == fingerprint:
        return path.read_text(encoding="utf-8").strip()
    out = docker("authelia", "crypto", "hash", "generate", "pbkdf2", "--variant", "sha512", "--password", plain, "--no-confirm")
    digest = next(line.split("Digest:", 1)[1].strip() for line in out.splitlines() if "Digest:" in line)
    path.write_text(digest, encoding="utf-8")
    marker.write_text(fingerprint, encoding="utf-8")
    return digest


def client_secret_name(sid: str) -> str:
    return f"oidc_client_{sid.replace('-', '_')}"


# --- YAML -------------------------------------------------------------------------------------------------------

def scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def to_yaml(value, indent: int = 0) -> list[str]:
    """YAML a blocchi per dizionari, liste e valori semplici; le stringhe su più righe (chiavi PEM) come blocco |."""
    pad = "  " * indent
    lines: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{key}:")
                lines += to_yaml(item, indent + 1)
            elif isinstance(item, dict):
                lines.append(f"{pad}{key}: {{}}")
            elif isinstance(item, list):
                lines.append(f"{pad}{key}: []")
            elif isinstance(item, str) and "\n" in item:
                lines.append(f"{pad}{key}: |")
                lines += [f"{pad}  {line}" for line in item.strip().splitlines()]
            else:
                lines.append(f"{pad}{key}: {scalar(item)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item:
                sub = to_yaml(item, indent + 1)
                lines.append(f"{pad}- {sub[0].strip()}")
                lines += sub[1:]
            else:
                lines.append(f"{pad}- {scalar(item)}")
    return lines


# --- configurazione di Authelia ---------------------------------------------------------------------------------

def build_config(env: dict[str, str], services: list[dict], sec: Path, dev: bool) -> dict:
    edge_name = env["EDGE_NAME"]
    config: dict = {"theme": "auto", "server": {"address": "tcp://:9091"}, "log": {"level": "info"}}

    if dev:
        # In sviluppo Authelia serve da sé l'HTTPS (certificato autofirmato): niente Traefik davanti.
        # host.docker.internal: indirizzo con cui i servizi dentro Docker (es. Immich) raggiungono Authelia.
        sans = "localhost,127.0.0.1,host.docker.internal,auth.edge.localhost"
        marker = sec / "tls.sans"
        if not (sec / "tls.crt").exists() or not marker.exists() or marker.read_text(encoding="utf-8") != sans:
            docker("authelia", "crypto", "certificate", "rsa", "generate", "--common-name", "localhost",
                   "--sans", sans, "--directory", "/keys",
                   "--file.private-key", "tls.key", "--file.certificate", "tls.crt", keys=sec)
            marker.write_text(sans, encoding="utf-8")
        config["server"]["tls"] = {"key": "/secrets/tls.key", "certificate": "/secrets/tls.crt"}
    else:
        # Il controllo di salute dell'immagine vuole scrivere /app/.healthcheck.env: in produzione il file system del
        # container è in sola lettura e il controllo sta nel compose.
        config["server"]["disable_healthcheck"] = True

    # Secondo fattore: passkey (WebAuthn) o, in alternativa, codice a tempo (TOTP, app di codici; TOTP_ENABLED=false
    # per lasciare solo le passkey). Con "Accedi con una passkey" la passkey fa da primo fattore e la password da
    # secondo.
    config["totp"] = {"disable": env["TOTP_ENABLED"].lower() != "true", "issuer": edge_name}
    config["webauthn"] = {
        "disable": False,
        "enable_passkey_login": True,
        "display_name": edge_name,
        "attestation_conveyance_preference": "indirect",
        "timeout": "60 seconds",
        # Credenziali "rilevabili": ogni passkey registrata serve anche per entrare senza scrivere il nome utente.
        "selection_criteria": {"discoverability": "preferred", "user_verification": "preferred"},
    }
    config["identity_validation"] = {"reset_password": {"jwt_secret": secret_file(sec, "reset_password_secret")}}
    config["authentication_backend"] = {
        "password_reset": {"disable": False},
        "password_change": {"disable": False},
        "ldap": {
            "implementation": "lldap",
            "address": "ldap://lldap:3890",
            "base_dn": env["LDAP_BASE_DN"],
            "user": f"uid=admin,ou=people,{env['LDAP_BASE_DN']}",
            "password": secret_file(sec, "lldap_admin_password", 24),
        },
    }

    # Dati extra nei token (es. immich_role): attributi calcolati con un'espressione CEL sui dati dell'utente.
    attributes: dict = {}
    for s in services:
        for claim, expression in s.get("claims", {}).items():
            if claim in attributes:
                sys.exit(f"Il dato {claim} è definito da più servizi: usare nomi diversi.")
            attributes[claim] = {"expression": expression}
    if attributes:
        config["definitions"] = {"user_attributes": attributes}

    # Pagine senza accesso proprio (forward-auth di Traefik): la pagina degli utenti (lldap) e i servizi forward-auth.
    rules = []
    if not dev:
        rules.append({"domain": env["USERS_HOST"], "policy": "two_factor", "subject": [f"group:{env['USERS_ADMIN_GROUP']}"]})
    for s in services:
        if s["type"] == "forward-auth" and s["hosts"]:
            rules.append({"domain": s["hosts"], "policy": s["policy"], "subject": [f"group:{s['group']}"]})
    # Authelia vuole almeno una regola con "deny" (in sviluppo senza servizi forward-auth non ce ne sono): per OpenID
    # Connect contano comunque le regole dei client.
    config["access_control"] = {"default_policy": "deny", "rules": rules} if rules else {"default_policy": "two_factor"}

    if dev:
        # Authelia non accetta "localhost" come dominio del cookie: si usa 127.0.0.1 (e host.docker.internal per Immich).
        # edge.localhost: nome (non IP) per provare le passkey, che WebAuthn non accetta su un indirizzo IP.
        cookies = [{"domain": "127.0.0.1", "authelia_url": "https://127.0.0.1:9091"},
                   {"domain": "host.docker.internal", "authelia_url": "https://host.docker.internal:9091"},
                   {"domain": "edge.localhost", "authelia_url": "https://auth.edge.localhost:9091"}]
    else:
        # Un solo cookie per il dominio principale: entrando in un servizio si è già dentro anche negli altri.
        cookies = [{"domain": env["BASE_DOMAIN"], "authelia_url": f"https://{env['AUTH_HOST']}"}]
    config["session"] = {
        "secret": secret_file(sec, "session_secret"),
        "expiration": "1 day",
        "inactivity": "12 hours",
        "remember_me": "1 month",
        "cookies": cookies,
    }
    config["regulation"] = {"max_retries": 5, "find_time": "10 minutes", "ban_time": "15 minutes"}
    # Password nuove (reimpostate da Authelia) solo se difficili da indovinare: zxcvbn stima quanti tentativi servono,
    # 3 su 4 = "molto difficile" (frasi di più parole, non nomi o date); la pagina mostra la forza mentre si scrive.
    config["password_policy"] = {"zxcvbn": {"enabled": True, "min_score": 3}}
    config["storage"] = {"encryption_key": secret_file(sec, "storage_encryption_key"), "local": {"path": "/config/db.sqlite3"}}

    if dev:
        config["notifier"] = {"smtp": {"address": "smtp://edge-mailpit:1025", "sender": f"{edge_name} <accesso@homelab.local>",
                                       "disable_require_tls": True}}
    else:
        host = env.get("SMTP_HOST", "").strip()
        if not host:
            sys.exit("Manca SMTP_HOST in .env: Authelia manda i codici per registrare le passkey e reimpostare la password.")
        port = env.get("SMTP_PORT", "587").strip() or "587"
        scheme = "submissions" if port == "465" else "submission" if port == "587" else "smtp"
        smtp = {"address": f"{scheme}://{host}:{port}",
                "sender": f"{edge_name} <{env.get('SMTP_FROM') or 'noreply@' + env['BASE_DOMAIN']}>"}
        if env.get("SMTP_TLS", "true").lower() == "false":
            # Server di posta nella rete locale senza TLS (es. un relay): la password non deve passarci.
            smtp["disable_require_tls"] = True
        if env.get("SMTP_USERNAME"):
            smtp["username"] = env["SMTP_USERNAME"]
            smtp["password"] = env.get("SMTP_PASSWORD", "")
        config["notifier"] = {"smtp": smtp}

    # OpenID Connect: per ogni servizio una regola (solo il suo gruppo entra), i dati nei token e il client.
    if not (sec / "oidc_jwks.pem").exists():
        docker("authelia", "crypto", "pair", "rsa", "generate", "--bits", "2048", "--directory", "/keys",
               "--file.private-key", "oidc_jwks.pem", "--file.public-key", "oidc_jwks.pub.pem", keys=sec)
    policies: dict = {}
    claims_policies: dict = {}
    scopes: dict = {}
    clients: list = []
    for s in (s for s in services if s["type"] == "oidc"):
        sid = s["id"]
        policies[sid] = {"default_policy": "deny", "rules": [{"policy": s["policy"], "subject": f"group:{s['group']}"}]}
        claims_policy: dict = {}
        if s["id_token_claims"]:
            claims_policy["id_token"] = s["id_token_claims"]
        if s["claims"]:
            claims_policy["custom_claims"] = {claim: {"attribute": claim} for claim in s["claims"]}
            scopes[sid] = {"claims": list(s["claims"])}
        plain = secret_file(sec, client_secret_name(sid))
        client = {
            "client_id": sid,
            "client_name": s["name"],
            "client_secret": client_hash(sec, client_secret_name(sid), plain),
            "public": False,
            "authorization_policy": sid,
            "consent_mode": "implicit",
        }
        if s["pkce"]:
            client.update({"require_pkce": True, "pkce_challenge_method": "S256"})
        if claims_policy:
            claims_policies[sid] = claims_policy
            client["claims_policy"] = sid
        client.update({
            "redirect_uris": s["redirect_uris"],
            "scopes": s["scopes"] + ([sid] if s["claims"] else []),
            "response_types": ["code"],
            "grant_types": ["authorization_code"],
            "token_endpoint_auth_method": s["token_endpoint_auth_method"],
        })
        clients.append(client)

    oidc: dict = {
        "hmac_secret": secret_file(sec, "oidc_hmac_secret"),
        "jwks": [{"key_id": "homelab-edge", "algorithm": "RS256", "use": "sig",
                  "key": (sec / "oidc_jwks.pem").read_text(encoding="utf-8")}],
    }
    if policies:
        oidc["authorization_policies"] = policies
    if claims_policies:
        oidc["claims_policies"] = claims_policies
    if scopes:
        oidc["scopes"] = scopes
    oidc["clients"] = clients
    # Authelia non parte con OpenID Connect attivo e nessun client (es. solo servizi forward-auth).
    if clients:
        config["identity_providers"] = {"oidc": oidc}
    return config


def data_dir(dev: bool) -> Path:
    return KIT_DIR / "data" / ("dev" if dev else "prod")


def cmd_config(args) -> None:
    env = settings(args)
    services = load_services(args, env)
    data = data_dir(args.dev)
    sec, conf = data / "secrets", data / "authelia"
    sec.mkdir(parents=True, exist_ok=True)
    conf.mkdir(parents=True, exist_ok=True)
    (data / "lldap").mkdir(exist_ok=True)
    # Segreti di lldap (li legge dai file *_FILE).
    secret_file(sec, "lldap_jwt_secret")
    secret_file(sec, "lldap_key_seed")

    config = build_config(env, services, sec, args.dev)
    header = [f"# Generato da edge.py (homelab-edge {KIT_VERSION}) dalle dichiarazioni dei servizi e dalle impostazioni:",
              "# non modificare a mano, si riscrive a ogni preparazione. Contiene segreti: permessi 600.", ""]
    out = conf / "configuration.yml"
    out.write_text("\n".join(header + to_yaml(config)) + "\n", encoding="utf-8")
    out.chmod(0o600)
    if not args.dev:
        # Filtro AppSec di CrowdSec: chiave condivisa da Traefik (plugin) e CrowdSec (bouncer "traefik"), plugin locale.
        hex_secret(sec, "crowdsec_appsec_key")
        # Chiave del firewall bouncer del server (CROWDSEC_BOUNCER_KEY): a CrowdSec come file, mai nell'ambiente del
        # container (lo vedrebbe chi legge i container dal proxy di Docker). Vuota: nessun bouncer registrato.
        bouncer = sec / "crowdsec_bouncer_key"
        if bouncer.is_dir() and not any(bouncer.iterdir()):
            bouncer.rmdir()
        bouncer.write_text(env.get("CROWDSEC_BOUNCER_KEY", "").strip(), encoding="utf-8")
        traefik_plugin(data)
        # Segreti chiusi agli altri utenti. lldap (che non gira come root) legge i suoi da una cartella a parte, copiati
        # da qui a ogni preparazione: montare singoli file dà problemi con Docker Desktop.
        sec.chmod(0o700)
        for path in sec.iterdir():
            path.chmod(0o600)
        # Il segreto di un client OpenID Connect il servizio lo monta come singolo file (in sola lettura) e di solito
        # non gira come root: deve poterlo leggere. Agli altri utenti del server lo nasconde la cartella (700).
        for path in sec.glob("oidc_client_*"):
            if "." not in path.name:
                path.chmod(0o644)
        # Lo stesso per le chiavi di CrowdSec: Traefik e CrowdSec girano come root ma senza capacità, e un file 600 di
        # un altro utente non lo leggerebbero.
        for name in ("crowdsec_appsec_key", "crowdsec_bouncer_key"):
            (sec / name).chmod(0o644)
        lldap_sec = data / "lldap-secrets"
        lldap_sec.mkdir(exist_ok=True)
        lldap_sec.chmod(0o755)
        for name in ["lldap_admin_password", "lldap_jwt_secret", "lldap_key_seed"]:
            target = lldap_sec / name
            target.write_text((sec / name).read_text(encoding="utf-8"), encoding="utf-8")
            target.chmod(0o644)
    print(f"Configurazione di Authelia scritta in {show(out)}")
    for s in services:
        kind = "OpenID Connect" if s["type"] == "oidc" else "forward-auth " + (", ".join(s["hosts"]) or "(nessun indirizzo)")
        print(f"  {s['id']}: {kind}, gruppo {s['group']}" + (f" (amministratori {s['admin_group']})" if s["admin_group"] else "")
              + f", {s['policy']}")


# --- lldap ------------------------------------------------------------------------------------------------------

def lldap_request(url: str, payload: dict, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read().decode())


def lldap_login(base: str, password: str) -> str:
    # lldap appena avviato può non rispondere ancora: si riprova per un minuto.
    for attempt in range(30):
        try:
            return lldap_request(f"{base}/auth/simple/login", {"username": "admin", "password": password})["token"]
        except (urllib.error.URLError, ConnectionError) as e:
            if attempt == 29:
                sys.exit(f"lldap non risponde su {base}: {e}")
            time.sleep(2)
    raise AssertionError


def graphql(base: str, token: str, query: str, variables: dict | None = None) -> dict:
    result = lldap_request(f"{base}/api/graphql", {"query": query, "variables": variables or {}}, token)
    if result.get("errors"):
        raise RuntimeError(result["errors"][0].get("message", str(result["errors"])))
    return result["data"]


def cmd_groups(args) -> None:
    env = settings(args)
    services = load_services(args, env)
    sec = data_dir(args.dev) / "secrets"
    admin_password = (sec / "lldap_admin_password").read_text(encoding="utf-8").strip()
    base = args.url.rstrip("/")
    token = lldap_login(base, admin_password)

    groups = {g["displayName"]: g["id"] for g in graphql(base, token, "{ groups { id displayName } }")["groups"]}

    def ensure_group(name: str) -> int:
        if name not in groups:
            groups[name] = graphql(base, token, "mutation($n: String!) { createGroup(name: $n) { id } }", {"n": name})["createGroup"]["id"]
            print(f"Gruppo creato: {name}")
        return groups[name]

    for s in services:
        ensure_group(s["group"])
        if s["admin_group"]:
            ensure_group(s["admin_group"])

    existing = {u["id"] for u in graphql(base, token, "{ users { id } }")["users"]}
    for spec in args.user:
        parts = spec.split(":")
        if len(parts) != 4:
            sys.exit(f"Utente non valido (serve id:email:Nome:gruppi): {spec}")
        uid, email, display, user_groups = parts
        if uid not in existing:
            first, _, last = display.partition(" ")
            graphql(base, token, "mutation($u: CreateUserInput!) { createUser(user: $u) { id } }",
                    {"u": {"id": uid, "email": email, "displayName": display, "firstName": first, "lastName": last}})
            print(f"Utente creato: {uid} <{email}>")
        for group in filter(None, user_groups.split(",")):
            try:
                graphql(base, token, "mutation($u: String!, $g: Int!) { addUserToGroup(userId: $u, groupId: $g) { ok } }",
                        {"u": uid, "g": ensure_group(group)})
            except RuntimeError as e:
                # Già nel gruppo: lldap risponde con un errore di vincolo, non è un problema.
                if "UNIQUE" not in str(e).upper() and "already" not in str(e).lower():
                    raise
        if args.password and args.container:
            subprocess.run(["docker", "exec", args.container, "/app/lldap_set_password", "--base-url", "http://localhost:17170",
                            "--admin-username", "admin", "--admin-password", admin_password,
                            "--username", uid, "--password", args.password],
                           check=True, capture_output=True, env=dict(os.environ, MSYS2_ARG_CONV_EXCL="*"))
            print(f"Password impostata per {uid}")


def cmd_all_groups(args) -> None:
    env = settings(args)
    services = load_services(args, env)
    if args.users:
        print(",".join(dict.fromkeys(s["group"] for s in services)))
    else:
        print(",".join(all_groups(services, env)))


def cmd_get(args) -> None:
    """Valore di un'impostazione con i predefiniti del kit: gli script non leggono il .env da sé (in bash "source"
    non accetta tutto quello che accetta docker compose)."""
    print(settings(args).get(args.key) or args.default)


def cmd_secrets(args) -> None:
    env = settings(args)
    sec = data_dir(args.dev) / "secrets"
    for s in load_services(args, env):
        if s["type"] != "oidc":
            continue
        path = sec / client_secret_name(s["id"])
        if not path.exists():
            sys.exit(f"Manca {show(path)}: prima edge.py config")
        value = path.read_text(encoding="utf-8").strip() if args.show else "(--show per vederlo)"
        print(f"{s['id']}: client_id {s['id']}, segreto in {show(path)} {value}")


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dev", action="store_true", help="ambiente di sviluppo (data/dev, indirizzi fissi)")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("config", parents=[common], help="segreti e configurazione di Authelia")
    p.set_defaults(func=cmd_config)
    p = sub.add_parser("groups", parents=[common], help="gruppi (e utenti) in lldap")
    p.add_argument("--url", default="http://127.0.0.1:17170")
    p.add_argument("--user", action="append", default=[], help="id:email:Nome visualizzato:gruppo1,gruppo2")
    p.add_argument("--password", help="password per gli utenti indicati")
    p.add_argument("--container", help="container lldap in cui impostare la password")
    p.set_defaults(func=cmd_groups)
    p = sub.add_parser("all-groups", parents=[common], help="gruppi dei servizi, separati da virgola")
    p.add_argument("--users", action="store_true", help="solo i gruppi di accesso, senza amministratori (utente di prova bea)")
    p.set_defaults(func=cmd_all_groups)
    p = sub.add_parser("get", parents=[common], help="valore di un'impostazione (per gli script)")
    p.add_argument("key")
    p.add_argument("default", nargs="?", default="")
    p.set_defaults(func=cmd_get)
    p = sub.add_parser("secrets", parents=[common], help="segreti dei client OpenID Connect")
    p.add_argument("--show", action="store_true")
    p.set_defaults(func=cmd_secrets)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
