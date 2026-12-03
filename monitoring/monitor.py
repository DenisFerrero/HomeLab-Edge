#!/usr/bin/env python3
"""homelab-edge - monitoraggio: Gatus controlla i servizi e scrive agli amministratori quando uno smette di rispondere.

Un file, solo libreria standard di Python (3.11+). I controlli vengono dalle dichiarazioni dei servizi (campo health di
services.toml e dei file inclusi), i destinatari dai gruppi di lldap: per ogni servizio i membri del suo admin_group
più quelli del gruppo degli amministratori del monitoraggio (admin_group del servizio "monitoring", predefinito
monitoring-admin), che ricevono anche gli avvisi di Traefik, Authelia, lldap e database.

  monitor.py setup [--no-start]   controlli, account di sola lettura in lldap, destinatari, avvio di Gatus
  monitor.py show                 controlli e destinatari, senza scrivere nulla
  monitor.py sync [--every N]     (nel container monitoring-sync) ogni N secondi: destinatari da lldap, stato dei
                                  container e spazio sui dischi inviati a Gatus, email sugli aggiornamenti

Impostazioni in ../.env e compose in ../docker-compose.yml rispetto a questa cartella.

Oltre agli indirizzi health, controlli inviati da monitoring-sync (endpoint esterni di Gatus): per ogni gruppo i
container del suo progetto compose (campo compose_project della dichiarazione, predefinito l'id del servizio) non sani
o in riavvio continuo, per homelab-edge anche lo spazio libero sui dischi, i certificati HTTPS che Traefik presenta per
gli indirizzi pubblici (validi e lontani dalla scadenza) e, con MONITORING_SMART=true, la salute dei dischi
(data/smart.json, scritto da smart.py sul server). Per ogni database di databases.toml l'esito del backup notturno e
del controllo di integrità (database/backups/<database>/last-backup.json e last-check.json), nel gruppo del servizio
del campo service: l'email va ai suoi amministratori e a quelli del monitoraggio.

monitoring-sync manda anche due email da sé, con il server di posta di Authelia (SMTP_*): quando un container con
l'etichetta di Watchtower cambia immagine (aggiornamento notturno o a mano), agli stessi destinatari degli avvisi del
servizio; e quando Gatus non risponde per GATUS_DOWN_ROUNDS giri, agli amministratori del monitoraggio (nessun altro
controlla Gatus).

File in data/ accanto a questo file: config/ (configurazione di Gatus: endpoints.yaml da setup, alerting.yaml da sync),
sync.json (gruppi lldap, progetto compose e nome di ogni gruppo di controlli), updates.json (immagine dei container
aggiornati da Watchtower, per riconoscere gli aggiornamenti), secrets/lldap_password (account
monitoring-reader, nel gruppo lldap_strict_readonly: legge utenti e gruppi, non cambia nulla), secrets/push_token
(per inviare a Gatus i controlli esterni) e secrets/smtp_password (SMTP_PASSWORD del .env: ai container arriva come
file, mai come variabile d'ambiente). setup si può rilanciare dopo ogni modifica ai servizi o al .env.
"""
import argparse
import json
import os
import secrets
import smtplib
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# Nel container monitoring-sync la cartella data è montata in /data.
DATA = Path(os.environ.get("MONITORING_DATA", HERE / "data"))
CONFIG = DATA / "config"
SYNC = DATA / "sync.json"
PASSWORD = DATA / "secrets" / "lldap_password"
PUSH_TOKEN = DATA / "secrets" / "push_token"
SMTP_PASSWORD = DATA / "secrets" / "smtp_password"
UPDATES = DATA / "updates.json"
# Etichetta dei container che Watchtower aggiorna da solo (updates/compose.yml).
WATCHTOWER_LABEL = "com.centurylinklabs.watchtower.enable"
# Giri di monitoring-sync con Gatus che non risponde prima dell'email (3 x 5 minuti).
GATUS_DOWN_ROUNDS = 3
READER = "monitoring-reader"
INFRA_GROUP = "homelab-edge"
# Controlli inviati da monitoring-sync (endpoint esterni di Gatus).
CONTAINERS = "Container"
DISKS = "Spazio su disco"
SMART = "Dischi (SMART)"
CERTS = "Certificati"
# Traefik dalla rete edge: i certificati si chiedono a lui con il nome pubblico (SNI), senza uscire dal server.
TRAEFIK = os.environ.get("MONITORING_TRAEFIK", "traefik:443")
# Risultato di smart.py (timer di systemd sul server, ogni ora): più vecchio di così, il controllo è fermo.
SMART_RESULT = DATA / "smart.json"
SMART_MAX_AGE = 3 * 3600
# Esiti dei backup dei database condivisi (database/backups, nel container montata in sola lettura): un backup al
# giorno (fermo dopo 26 ore, come il controllo di salute di database-backup), un controllo di integrità a settimana.
DATABASE_BACKUPS = Path(os.environ.get("DATABASE_BACKUPS", ROOT / "database" / "backups"))
DATABASE_BACKUP = "Backup del database {}"
BACKUP_MAX_AGE = 26 * 3600
CHECK_MAX_AGE = 8 * 86400
# Dischi visti dal container monitoring-sync: percorso, descrizione (stesso disco contato una volta).
DISK_PATHS = [("/data", "cartella di homelab-edge"), ("/disks/docker", "dati di Docker"), ("/disks/extra", None)]
# Controlli dell'ingresso e del database condiviso, sempre presenti: nome, indirizzo sulla rete edge o homelab-db.
INFRA = [
    ("Traefik", "tcp://traefik:443"),
    ("Authelia", "http://authelia:9091/api/health"),
    ("lldap", "http://lldap:17170/health"),
    ("Database condiviso", "tcp://homelab-db:5432"),
]
HEADER = "# Generato da monitoring/monitor.py: non modificare a mano, si riscrive a ogni {}."


# --- lldap (anche nel container: niente kit) ---------------------------------------------------------------------

def request(url: str, payload: dict | None = None, token: str | None = None, timeout: int = 15) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        body = response.read().decode()
        return json.loads(body) if body.strip().startswith("{") else {}


def graphql(base: str, token: str, query: str, variables: dict | None = None) -> dict:
    result = request(f"{base}/api/graphql", {"query": query, "variables": variables or {}}, token)
    if result.get("errors"):
        raise RuntimeError(result["errors"][0].get("message", str(result["errors"])))
    return result["data"]


def login(base: str, user: str, password: str) -> str:
    return request(f"{base}/auth/simple/login", {"username": user, "password": password})["token"]


def group_emails(base: str, password: str) -> dict[str, set[str]]:
    """Email dei membri di ogni gruppo, lette con l'account di sola lettura."""
    token = login(base, READER, password)
    groups = graphql(base, token, "{ groups { displayName users { email } } }")["groups"]
    return {g["displayName"]: {u["email"].strip() for u in g["users"] if u.get("email")} for g in groups}


# --- configurazione di Gatus ---------------------------------------------------------------------------------------

def q(value: str) -> str:
    """Stringa YAML tra virgolette (una stringa JSON lo è)."""
    return json.dumps(value, ensure_ascii=False)


def write_if_changed(path: Path, text: str, mode: int | None = None) -> bool:
    """Gatus ricarica la configurazione quando un file cambia: si riscrive solo se il contenuto è diverso."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    if mode is not None:
        tmp.chmod(mode)
    tmp.replace(path)
    return True


def alerting_yaml(plan: dict, emails: dict[str, set[str]], fallback: str, insecure: bool,
                  password: str = "") -> tuple[str, dict]:
    """alerting.yaml e destinatari di ogni gruppo di controlli. Un gruppo lldap vuoto (o inesistente) passa agli
    amministratori del monitoraggio; se anche quelli mancano, all'indirizzo fallback (mai nessun destinatario: Gatus
    scarterebbe la configurazione). La password del server di posta sta nel file (scritto solo da monitoring-sync,
    leggibile solo da root): Gatus non legge segreti da file, e nell'ambiente del container la vedrebbe chi legge i
    container dal proxy di Docker."""
    def resolve(groups: list[str]) -> list[str]:
        return sorted(set().union(*(emails.get(g, set()) for g in groups)))

    default = resolve(plan["default"]) or [fallback]
    resolved = {"(predefiniti)": default}
    lines = [HEADER.format("sincronizzazione da lldap (monitoring-sync)"),
             "# SMTP_* dal .env, sostituite da Gatus all'avvio; la password da data/secrets/smtp_password.",
             "alerting:", "  email:",
             '    from: "${SMTP_FROM}"', '    username: "${SMTP_USERNAME}"',
             # Gatus sostituisce le variabili anche qui: $$ è un $ vero.
             f"    password: {q(password.replace('$', '$$'))}",
             '    host: "${SMTP_HOST}"', "    port: ${SMTP_PORT}"]
    if insecure:
        lines += ["    client:", "      insecure: true"]
    lines.append(f"    to: {q(','.join(default))}")
    overrides = []
    for group, groups in plan["groups"].items():
        to = resolve(groups) or default
        resolved[group] = to
        if to != default:
            overrides += [f"      - group: {q(group)}", f"        to: {q(','.join(to))}"]
    if overrides:
        lines += ["    overrides:", *overrides]
    return "\n".join(lines) + "\n", resolved


def endpoint(name: str, group: str, url: str, interval: str, description: str) -> list[str]:
    condition = "[CONNECTED] == true" if url.startswith("tcp://") else "[STATUS] == 200"
    return [
        f"  - name: {q(name)}",
        f"    group: {q(group)}",
        f"    url: {q(url)}",
        f"    interval: {interval}",
        "    client:",
        "      timeout: 10s",
        "    conditions:",
        f"      - {q(condition)}",
        "    alerts:",
        "      - type: email",
        # Tre controlli falliti di fila (3 minuti con l'intervallo predefinito): niente avvisi per un riavvio.
        "        failure-threshold: 3",
        "        success-threshold: 2",
        "        send-on-resolved: true",
        f"        description: {q(description)}",
    ]


def external_endpoint(name: str, group: str, token: str, heartbeat: bool, description: str) -> list[str]:
    """Controllo inviato da monitoring-sync. Con heartbeat, nessun invio per 20 minuti (monitoring-sync fermo) è un
    errore."""
    lines = [f"  - name: {q(name)}", f"    group: {q(group)}", f"    token: {q(token)}"]
    if heartbeat:
        lines += ["    heartbeat:", "      interval: 20m"]
    return lines + [
        "    alerts:",
        "      - type: email",
        # Due invii di fila (10 minuti): niente avvisi per un container che si riavvia durante un aggiornamento.
        "        failure-threshold: 2",
        "        success-threshold: 1",
        "        send-on-resolved: true",
        f"        description: {q(description)}",
    ]


def gatus_key(group: str, name: str) -> str:
    """Chiave di un endpoint nell'API di Gatus (come la calcola Gatus)."""
    def clean(text: str) -> str:
        text = text.strip().lower()
        for c in "/_,.#+& ":
            text = text.replace(c, "-")
        return text
    return f"{clean(group)}_{clean(name)}"


# --- controlli inviati da monitoring-sync ---------------------------------------------------------------------------

def container_problems(containers: list[dict], project: str) -> list[str]:
    """Container del progetto compose non sani (healthcheck) o in riavvio continuo. Quelli fermati a mano non contano:
    se serviva, lo segnala il controllo health del servizio."""
    problems = []
    for c in containers:
        labels = c.get("Labels") or {}
        if labels.get("com.docker.compose.project") != project or labels.get("com.docker.compose.oneoff") == "True":
            continue
        name = (c.get("Names") or ["?"])[0].lstrip("/")
        if c.get("State") in ("restarting", "dead"):
            problems.append(f"{name}: si riavvia di continuo" if c["State"] == "restarting" else f"{name}: dead")
        elif "(unhealthy)" in c.get("Status", ""):
            problems.append(f"{name}: non sano (healthcheck)")
    return problems


def disk_problems(min_free: float, extra: str) -> list[str]:
    problems, seen = [], set()
    for path, label in DISK_PATHS:
        try:
            device = os.stat(path).st_dev
            st = os.statvfs(path)
        except OSError:
            continue
        if device in seen or not st.f_blocks:
            continue
        seen.add(device)
        free = 100 * st.f_bavail / st.f_blocks
        if free < min_free:
            problems.append(f"{label or extra or path}: {free:.0f}% libero ({st.f_bavail * st.f_frsize / 1e9:.1f} GB)")
    return problems


def smart_problems() -> list[str]:
    """Problemi trovati dall'ultimo controllo di smart.py, o il controllo stesso fermo."""
    try:
        result = json.loads(SMART_RESULT.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ["controllo SMART mai eseguito: sudo python3 monitoring/smart.py install"]
    except ValueError:
        return ["data/smart.json illeggibile"]
    if time.time() - SMART_RESULT.stat().st_mtime > SMART_MAX_AGE:
        return [f"controllo SMART fermo dal {result.get('time', '?')}: systemctl status homelab-smart.timer"]
    return result.get("problems", [])


def public_hosts(env: dict, services: list[dict]) -> list[str]:
    """Indirizzi pubblici serviti da Traefik: Authelia, lldap e quelli dei servizi (hosts dei forward-auth, indirizzi
    https di redirect_uris; non quelli delle app, es. app.immich:///)."""
    hosts = [env["AUTH_HOST"], env["USERS_HOST"]]
    for s in services:
        hosts += s.get("hosts", [])
        hosts += [urllib.parse.urlsplit(u).hostname or "" for u in s.get("redirect_uris", []) if u.startswith("https://")]
    unique: list[str] = []
    for host in hosts:
        host = host.split(":")[0].strip().lower()
        if host and host not in unique:
            unique.append(host)
    return unique


def peer_certificate(host: str, address: str) -> dict:
    """Certificato che Traefik presenta per host, verificato come farebbe un browser (catena e nome)."""
    name, _, port = address.rpartition(":")
    context = ssl.create_default_context()
    with socket.create_connection((name, int(port)), timeout=10) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            return tls.getpeercert()


def cert_problems(hosts: list[str], min_days: int, fetch=peer_certificate, now: float | None = None) -> list[str]:
    """Certificati non validi o in scadenza. Traefik li rinnova 30 giorni prima della scadenza: sotto min_days il
    rinnovo non riesce da settimane (DNS, porta 443 chiusa dal router, limiti di Let's Encrypt)."""
    now = time.time() if now is None else now
    problems = []
    for host in hosts:
        try:
            cert = fetch(host, TRAEFIK)
        except ssl.SSLCertVerificationError as e:
            if e.verify_code == 18:
                # Certificato autofirmato: quello di riserva di Traefik, che non ne ha uno per questo nome (nessun
                # router con questo indirizzo, o Let's Encrypt non l'ha mai rilasciato).
                problems.append(f"{host}: Traefik non ha un certificato per questo indirizzo")
            else:
                problems.append(f"{host}: certificato non valido ({e.verify_message})")
            continue
        except ssl.SSLError as e:
            problems.append(f"{host}: Traefik non presenta un certificato ({getattr(e, 'reason', None) or e})")
            continue
        except OSError as e:
            problems.append(f"{host}: Traefik non raggiungibile ({e})")
            continue
        expires = ssl.cert_time_to_seconds(cert["notAfter"])
        days = int((expires - now) // 86400)
        if days < min_days:
            date = time.strftime("%d/%m/%Y", time.gmtime(expires))
            problems.append(f"{host}: scaduto il {date}" if expires <= now else f"{host}: scade il {date} (tra {days} giorni)")
    return problems


def read_status(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"{path.name} illeggibile ({e})"}


def status_age(status: dict, now: float) -> tuple[float, str]:
    """Secondi trascorsi dall'esito e sua data leggibile (un orario illeggibile conta come vecchissimo)."""
    try:
        when = datetime.fromisoformat(status["time"])
    except (KeyError, TypeError, ValueError):
        return float("inf"), "?"
    return now - when.timestamp(), when.strftime("%d/%m/%Y %H:%M")


def database_problems(name: str, check_day: str, base: Path | None = None, now: float | None = None) -> list[str]:
    """Backup notturno non riuscito o fermo, controllo di integrità non riuscito o fermo (con DATABASE_CHECK_DAY=off
    non conta). Un controllo mai fatto non è un problema: il primo arriva entro una settimana."""
    folder = (base or DATABASE_BACKUPS) / name
    now = time.time() if now is None else now
    problems = []
    backup = read_status(folder / "last-backup.json")
    if backup is None:
        problems.append("nessun backup ancora: docker compose ps database-backup")
    else:
        age, when = status_age(backup, now)
        if not backup.get("ok"):
            problems.append(f"backup del {when} non riuscito: {backup.get('error') or '?'}")
        elif age > BACKUP_MAX_AGE:
            problems.append(f"ultimo backup del {when}: database-backup fermo?")
    check = read_status(folder / "last-check.json") if check_day != "off" else None
    if check is not None:
        age, when = status_age(check, now)
        if not check.get("ok"):
            problems.append(f"controllo di integrità del {when} non riuscito: {check.get('error') or '?'}")
        elif age > CHECK_MAX_AGE:
            problems.append(f"ultimo controllo di integrità del {when}: database-backup fermo?")
    return problems


def push(gatus: str, token: str, group: str, name: str, problems: list[str]) -> None:
    params = {"success": "false" if problems else "true"}
    if problems:
        params["error"] = "; ".join(problems)[:1000]
    req = urllib.request.Request(f"{gatus}/api/v1/endpoints/{gatus_key(group, name)}/external?"
                                 + urllib.parse.urlencode(params),
                                 method="POST", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as response:
        response.read()


def report(gatus: str, docker: str, plan_data: dict) -> list[dict] | None:
    """Stato dei container di ogni gruppo e spazio sui dischi, inviati a Gatus. Restituisce i container letti (None
    senza l'API di Docker)."""
    token = PUSH_TOKEN.read_text(encoding="utf-8").strip()
    disks = disk_problems(float(os.environ.get("MONITORING_DISK_MIN_FREE") or 10),
                          os.environ.get("MONITORING_DISK_EXTRA", ""))
    push(gatus, token, INFRA_GROUP, DISKS, disks)
    if plan_data.get("smart"):
        push(gatus, token, INFRA_GROUP, SMART, smart_problems())
    certificates = plan_data.get("certificates")
    if certificates:
        push(gatus, token, INFRA_GROUP, CERTS, cert_problems(certificates["hosts"], certificates["min_days"]))
    for name, group in plan_data.get("databases", {}).items():
        push(gatus, token, group, DATABASE_BACKUP.format(name),
             database_problems(name, plan_data.get("database_check_day", "7")))
    try:
        with urllib.request.urlopen(f"{docker}/containers/json?all=1", timeout=15) as response:
            containers = json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError) as e:
        # Senza l'API di Docker lo dice solo il controllo di homelab-edge; gli altri restano com'erano.
        push(gatus, token, INFRA_GROUP, CONTAINERS, [f"API di Docker (docker-proxy) non raggiungibile: {e}"])
        return None
    for group, project in plan_data.get("projects", {}).items():
        push(gatus, token, group, CONTAINERS, container_problems(containers, project))
    return containers


# --- email di monitoring-sync (aggiornamenti, Gatus fermo) ------------------------------------------------------------

def smtp_password() -> str:
    try:
        return SMTP_PASSWORD.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def send_mail(to: list[str], subject: str, body: str) -> None:
    """Email con il server di posta di Authelia (SMTP_* del .env): 465 TLS implicito, altrimenti STARTTLS, salvo
    SMTP_TLS=false (relay nella rete locale, come per Authelia)."""
    env = os.environ
    port = int(env.get("SMTP_PORT") or 587)
    message = EmailMessage()
    message["From"] = formataddr((env.get("EDGE_NAME") or "Homelab", env["SMTP_FROM"]))
    message["To"] = ", ".join(to)
    message["Subject"] = subject
    message.set_content(body)
    context = ssl.create_default_context()
    if port == 465:
        smtp = smtplib.SMTP_SSL(env["SMTP_HOST"], port, timeout=30, context=context)
    else:
        smtp = smtplib.SMTP(env["SMTP_HOST"], port, timeout=30)
    with smtp:
        if port != 465 and env.get("SMTP_TLS", "true").lower() != "false":
            smtp.starttls(context=context)
        if env.get("SMTP_USERNAME"):
            smtp.login(env["SMTP_USERNAME"], smtp_password())
        smtp.send_message(message)


def image_changes(containers: list[dict], previous: dict) -> tuple[list[tuple[str, dict, dict]], dict]:
    """Container con l'etichetta di Watchtower che hanno cambiato immagine dall'ultimo giro, e lo stato nuovo. Un
    container assente (ricreato proprio adesso) tiene lo stato di prima, così l'aggiornamento si vede al giro dopo."""
    current = dict(previous)
    changes = []
    for c in containers:
        labels = c.get("Labels") or {}
        if labels.get(WATCHTOWER_LABEL, "").lower() != "true" or labels.get("com.docker.compose.oneoff") == "True":
            continue
        name = (c.get("Names") or ["?"])[0].lstrip("/")
        info = {"image": c.get("ImageID", ""), "ref": c.get("Image", ""),
                "version": labels.get("org.opencontainers.image.version", ""),
                "project": labels.get("com.docker.compose.project", "")}
        old = previous.get(name)
        if old and old.get("image") != info["image"]:
            changes.append((name, old, info))
        current[name] = info
    return changes, current


def describe(info: dict) -> str:
    """Versione dell'immagine (etichetta OCI) o, senza, l'inizio del suo identificativo."""
    return info.get("version") or info.get("image", "").split(":")[-1][:12] or "?"


def update_mails(changes: list, plan_data: dict, resolved: dict, edge_name: str,
                 page: str) -> list[tuple[list[str], str, str, list[str]]]:
    """Un'email per servizio: destinatari, oggetto, testo e container compresi. Destinatari come per gli avvisi del
    servizio (admin_group e monitoring-admin); un progetto senza dichiarazione va ai predefiniti."""
    groups = {project: group for group, project in plan_data.get("projects", {}).items()}
    names = plan_data.get("names", {})
    mails: dict[tuple[str, tuple[str, ...]], list] = {}
    for container, old, new in changes:
        group = groups.get(new.get("project"))
        title = names.get(group) or new.get("project") or container
        to = tuple(resolved.get(group) or resolved["(predefiniti)"])
        mails.setdefault((title, to), []).append((container, old, new))
    result = []
    for (title, to), items in mails.items():
        lines = [f"Aggiornamento automatico di {title}:", ""]
        for container, old, new in items:
            lines.append(f"- {container}: {describe(old)} -> {describe(new)}")
            if new.get("ref"):
                lines.append(f"  immagine {new['ref']}")
        lines += ["", "Se il servizio non riparte bene arriva a parte l'avviso del monitoraggio."
                  + (f" Stato dei servizi: {page}" if page else "")]
        result.append((list(to), f"[{edge_name}] {title} aggiornato", "\n".join(lines) + "\n",
                       [c for c, _, _ in items]))
    return result


def notify_updates(containers: list[dict], plan_data: dict, resolved: dict, mailer=send_mail,
                   state_path: Path = UPDATES) -> None:
    """Email sugli aggiornamenti dei servizi. Il primo giro (nessuno stato salvato) registra le immagini e basta; un
    aggiornamento la cui email non parte resta da segnalare al giro dopo."""
    try:
        previous, first = json.loads(state_path.read_text(encoding="utf-8")), False
    except (FileNotFoundError, ValueError):
        previous, first = {}, True
    changes, current = image_changes(containers, previous)
    state = dict(current)
    if changes and not first:
        for name, old, _ in changes:
            state[name] = old
        edge_name = os.environ.get("EDGE_NAME") or "Homelab"
        host = os.environ.get("MONITORING_HOST", "")
        for to, subject, body, names in update_mails(changes, plan_data, resolved, edge_name,
                                                     f"https://{host}" if host else ""):
            try:
                mailer(to, subject, body)
            except (smtplib.SMTPException, OSError) as e:
                print(f"Email sull'aggiornamento non inviata ({subject}): {e}", file=sys.stderr, flush=True)
                continue
            for name in names:
                state[name] = current[name]
            print(f"Email sull'aggiornamento inviata: {subject} -> {', '.join(to)}", flush=True)
    write_if_changed(state_path, json.dumps(state, indent=2, sort_keys=True) + "\n")


class GatusWatch:
    """Gatus fermo: nessun altro lo controlla, quindi dopo `rounds` giri senza risposta monitoring-sync avvisa da sé
    gli amministratori del monitoraggio, e di nuovo quando torna."""

    def __init__(self, rounds: int = GATUS_DOWN_ROUNDS, minutes: int = 15, mailer=send_mail):
        self.rounds, self.minutes, self.mailer = rounds, minutes, mailer
        self.failures, self.alerted = 0, False

    def step(self, ok: bool, to: list[str], edge_name: str) -> None:
        if ok:
            self.failures = 0
            if self.alerted and self._send(to, f"[{edge_name}] Monitoraggio di nuovo attivo",
                                           "Gatus risponde di nuovo: i controlli e gli avvisi dei servizi ripartono.\n"):
                self.alerted = False
            return
        self.failures += 1
        if self.failures >= self.rounds and not self.alerted and to:
            self.alerted = self._send(to, f"[{edge_name}] Monitoraggio fermo",
                                      f"Gatus non risponde da almeno {self.minutes} minuti: finché è fermo non parte "
                                      "nessun avviso sui servizi.\nSul server: docker compose ps gatus; docker compose "
                                      "logs gatus.\n")

    def _send(self, to: list[str], subject: str, body: str) -> bool:
        try:
            self.mailer(to, subject, body)
            return True
        except (smtplib.SMTPException, OSError) as e:
            print(f"Email non inviata ({subject}): {e}", file=sys.stderr, flush=True)
            return False


# --- impostazioni e servizi (solo sul server: usa il kit) ----------------------------------------------------------

def load_kit():
    sys.path.insert(0, str(ROOT / "kit"))
    import edge  # noqa: E402  (kit/edge.py: stesse regole di lettura di .env e servizi)
    return edge


def load_databases(args) -> list[dict]:
    """Database di databases.toml (stesse regole di database.py); nessuno se il file non c'è."""
    path = Path(getattr(args, "databases", None) or ROOT / "databases.toml")
    if not path.exists():
        return []
    sys.path.insert(0, str(ROOT / "database"))
    import database  # noqa: E402  (database/database.py)
    return database.load(path)


def plan(args, token: str = "") -> tuple[dict, dict, list[str], dict]:
    """Impostazioni, destinatari e progetto compose per gruppo (sync.json) e testo di endpoints.yaml."""
    edge = load_kit()
    args.dev = False
    env = edge.settings(args)
    found: dict = {}
    for path in edge.service_files(args, env):
        edge.read_services(path, found)
    services = {s["id"]: s for s in edge.load_services(args, env)}
    admin = services["monitoring"]["admin_group"] if "monitoring" in services else env["USERS_ADMIN_GROUP"]
    if not admin:
        sys.exit("Il servizio monitoring ha admin_group vuoto: serve il gruppo che riceve gli avvisi.")
    interval = env.get("MONITORING_INTERVAL") or "1m"
    lines = [HEADER.format("monitor.py setup"),
             "# Un file della cartella di configurazione: Gatus la legge tutta (alerting.yaml lo scrive monitoring-sync).",
             "skip-invalid-config-update: true",
             "storage:", "  type: sqlite", "  path: /data/data.db",
             "ui:", f"  title: {q('Stato dei servizi | ' + env['EDGE_NAME'])}", f"  header: {q('Stato dei servizi')}",
             "endpoints:"]
    for name, url in INFRA:
        lines += endpoint(name, INFRA_GROUP, url, interval, f"{name} non risponde: accesso o database dei servizi a rischio.")
    # L'email di Gatus non riporta il dettaglio dei controlli inviati (quali container, quale disco): sta nella pagina.
    page = f" Dettagli: https://{env.get('MONITORING_HOST') or 'stato.' + env['BASE_DOMAIN']}"
    external = ["external-endpoints:"]
    external += external_endpoint(CONTAINERS, INFRA_GROUP, token, True,
                                  "Container di homelab-edge non sani o in riavvio continuo (backup compresi)." + page)
    external += external_endpoint(DISKS, INFRA_GROUP, token, True,
                                  f"Disco quasi pieno (meno del {env.get('MONITORING_DISK_MIN_FREE') or 10}% libero)." + page)
    smart = env.get("MONITORING_SMART", "false").lower() == "true"
    if smart:
        external += external_endpoint(SMART, INFRA_GROUP, token, True,
                                      "Un disco del server si sta guastando o il controllo SMART è fermo." + page)
    hosts = public_hosts(env, list(services.values()))
    min_days = int(env.get("MONITORING_CERT_MIN_DAYS") or 14)
    external += external_endpoint(CERTS, INFRA_GROUP, token, True,
                                  f"Certificato HTTPS non valido o che scade entro {min_days} giorni: Traefik non riesce"
                                  " a rinnovarlo da Let's Encrypt (DNS, porta 443, log di Traefik)." + page)
    recipients = {"default": [admin], "groups": {}, "smart": smart,
                  "certificates": {"hosts": hosts, "min_days": min_days},
                  "projects": {INFRA_GROUP: env.get("COMPOSE_PROJECT_NAME") or "homelab-edge"},
                  "names": {INFRA_GROUP: "homelab-edge"}}
    checks = [(INFRA_GROUP, name, url) for name, url in INFRA]
    checks += [(INFRA_GROUP, CONTAINERS, f"container del progetto {recipients['projects'][INFRA_GROUP]}"),
               (INFRA_GROUP, DISKS, "dischi di homelab-edge e di Docker")]
    if smart:
        checks.append((INFRA_GROUP, SMART, "data/smart.json (monitoring/smart.py, ogni ora)"))
    checks.append((INFRA_GROUP, CERTS, ", ".join(hosts)))
    for sid, (path, spec) in found.items():
        urls = spec.get("health", [])
        if isinstance(urls, str):
            urls = [urls]
        if not urls:
            continue
        service = services[sid]
        for i, url in enumerate(edge.expand(urls, env, f"{edge.show(path)} [services.{sid}]")):
            if not url.startswith(("http://", "https://", "tcp://")):
                sys.exit(f"{edge.show(path)} [services.{sid}]: health {url!r} non è http(s):// né tcp://")
            name = service["name"] if i == 0 else f"{service['name']} ({i + 1})"
            lines += endpoint(name, sid, url, interval, f"{service['name']} non risponde.")
            checks.append((sid, name, url))
        recipients["groups"][sid] = [g for g in (service["admin_group"], admin) if g]
        project = spec.get("compose_project") or sid
        recipients["projects"][sid] = project
        recipients["names"][sid] = service["name"]
        external += external_endpoint(CONTAINERS, sid, token, False,
                                      f"Container di {service['name']} non sani o in riavvio continuo (backup compresi)."
                                      + page)
        checks.append((sid, CONTAINERS, f"container del progetto {project}"))
    # Backup dei database: nel gruppo del servizio (campo service di databases.toml), altrimenti in homelab-edge.
    check_day = (env.get("DATABASE_CHECK_DAY") or "7").strip().lower()
    recipients["databases"], recipients["database_check_day"] = {}, check_day
    for db in load_databases(args):
        sid = db["service"] if db["service"] in services else INFRA_GROUP
        if sid != INFRA_GROUP:
            admins = (services[sid]["admin_group"], admin)
            recipients["groups"].setdefault(sid, list(dict.fromkeys(g for g in admins if g)))
            recipients["names"].setdefault(sid, services[sid]["name"])
        name = DATABASE_BACKUP.format(db["name"])
        external += external_endpoint(name, sid, token, False,
                                      f"Backup notturno o controllo di integrità del database {db['name']} non riuscito"
                                      " o fermo (database-backup, docs/backup-database.md)." + page)
        recipients["databases"][db["name"]] = sid
        checks.append((sid, name, f"database/backups/{db['name']}"))
    return env, recipients, checks, {"endpoints.yaml": "\n".join(lines + external) + "\n"}


def compose_cmd(args, env_path: Path) -> list[str]:
    cmd = ["docker", "compose", "-f", str(ROOT / "docker-compose.yml")]
    if env_path.exists():
        cmd += ["--env-file", str(env_path)]
    return cmd


def secret(path: Path) -> str:
    """Segreto in data/secrets, generato la prima volta."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_hex(24), encoding="utf-8")
    try:
        path.parent.chmod(0o700)
        path.chmod(0o600)
    except OSError:
        pass
    return path.read_text(encoding="utf-8").strip()


def check_logs() -> None:
    """Avviso per i container con log senza limite (driver json-file senza max-size): riempiono il disco."""
    ids = subprocess.run(["docker", "ps", "-q"], capture_output=True, text=True).stdout.split()
    if not ids:
        return
    out = subprocess.run(["docker", "inspect", "--format", "{{.Name}}|{{json .HostConfig.LogConfig}}", *ids],
                         capture_output=True, text=True).stdout
    unlimited = []
    for line in out.splitlines():
        name, _, config = line.partition("|")
        try:
            log = json.loads(config)
        except ValueError:
            continue
        if log.get("Type") == "json-file" and "max-size" not in (log.get("Config") or {}):
            unlimited.append(name.lstrip("/"))
    if unlimited:
        print(f"Attenzione: {len(unlimited)} container scrivono log senza limite ({', '.join(sorted(unlimited)[:5])}"
              f"{', ...' if len(unlimited) > 5 else ''}). Vedi docs/server.md, rotazione dei log.")


def ensure_reader(args, env: dict, base: str, password: str) -> None:
    """Account monitoring-reader in lldap_strict_readonly, con la password di data/secrets (riallineata a ogni setup)."""
    edge = load_kit()
    admin_password = (edge.data_dir(False) / "secrets" / "lldap_admin_password").read_text(encoding="utf-8").strip()
    token = edge.lldap_login(base, admin_password)
    users = {u["id"] for u in graphql(base, token, "{ users { id } }")["users"]}
    if READER not in users:
        graphql(base, token, "mutation($u: CreateUserInput!) { createUser(user: $u) { id } }",
                {"u": {"id": READER, "email": f"{READER}@homelab.invalid", "displayName": "Monitoraggio (sola lettura)"}})
        print(f"Utente creato in lldap: {READER}")
    groups = {g["displayName"]: g["id"] for g in graphql(base, token, "{ groups { id displayName } }")["groups"]}
    try:
        graphql(base, token, "mutation($u: String!, $g: Int!) { addUserToGroup(userId: $u, groupId: $g) { ok } }",
                {"u": READER, "g": groups["lldap_strict_readonly"]})
    except RuntimeError as e:
        if "UNIQUE" not in str(e).upper() and "already" not in str(e).lower():
            raise
    subprocess.run([*compose_cmd(args, Path(env["_ENV_FILE"])), "exec", "-T", "lldap", "/app/lldap_set_password",
                    "--base-url", "http://localhost:17170", "--admin-username", "admin", "--admin-password",
                    admin_password, "--username", READER, "--password", password],
                   check=True, capture_output=True, env=dict(os.environ, MSYS2_ARG_CONV_EXCL="*"))


def sync_once(base: str, fallback: str, insecure: bool, write: bool = True) -> dict:
    """Destinatari da lldap. alerting.yaml (con la password del server di posta) lo scrive solo monitoring-sync, come
    root e leggibile solo da root: lo legge Gatus, che gira come root ma senza capacità."""
    plan_data = json.loads(SYNC.read_text(encoding="utf-8"))
    text, resolved = alerting_yaml(plan_data, group_emails(base, PASSWORD.read_text(encoding="utf-8").strip()),
                                   fallback, insecure, smtp_password())
    if write and write_if_changed(CONFIG / "alerting.yaml", text, 0o600):
        print("Destinatari aggiornati: " + "; ".join(f"{g} -> {', '.join(to)}" for g, to in resolved.items()), flush=True)
    return resolved


# --- comandi -------------------------------------------------------------------------------------------------------

def cmd_setup(args) -> None:
    env, recipients, checks, files = plan(args, secret(PUSH_TOKEN))
    if not env.get("SMTP_HOST") or not env.get("SMTP_FROM"):
        sys.exit("Mancano SMTP_HOST o SMTP_FROM nel .env: Gatus manda gli avvisi con lo stesso server di Authelia.")
    for name, text in files.items():
        write_if_changed(CONFIG / name, text)
    write_if_changed(SYNC, json.dumps(recipients, indent=2) + "\n")
    write_if_changed(SMTP_PASSWORD, env.get("SMTP_PASSWORD", ""), 0o600)
    password = secret(PASSWORD)
    base = "http://127.0.0.1:17170"
    ensure_reader(args, env, base, password)
    resolved = sync_once(base, env["SMTP_FROM"], env.get("SMTP_TLS", "true").lower() == "false", write=False)
    if not args.no_start:
        compose = compose_cmd(args, Path(env["_ENV_FILE"]))
        run_env = dict(os.environ, MSYS2_ARG_CONV_EXCL="*")
        subprocess.run([*compose, "up", "-d", "gatus", "monitoring-sync"], check=True, env=run_env)
        # Destinatari, password e controlli nuovi subito (alerting.yaml lo scrive monitoring-sync all'avvio).
        subprocess.run([*compose, "restart", "monitoring-sync"], check=True, env=run_env)
    print(f"Monitoraggio pronto: https://{env.get('MONITORING_HOST') or 'stato.' + env['BASE_DOMAIN']}")
    print_plan(checks, resolved)
    check_logs()


def print_plan(checks: list, resolved: dict | None) -> None:
    for group, name, url in checks:
        to = (resolved or {}).get(group) or (resolved or {}).get("(predefiniti)")
        print(f"  [{group}] {name}: {url}" + (f" -> {', '.join(to)}" if to else ""))


def cmd_show(args) -> None:
    env, recipients, checks, _ = plan(args)
    print("Gruppi lldap che ricevono gli avvisi:")
    print(f"  {INFRA_GROUP} e predefiniti: {', '.join(recipients['default'])}")
    for group, groups in recipients["groups"].items():
        print(f"  {group}: {', '.join(groups)}")
    print("Controlli:")
    print_plan(checks, None)


def cmd_sync(args) -> None:
    base = os.environ.get("LLDAP_URL", "http://lldap:17170").rstrip("/")
    fallback = os.environ.get("SMTP_FROM", "")
    insecure = os.environ.get("SMTP_TLS", "true").lower() == "false"
    edge_name = os.environ.get("EDGE_NAME") or "Homelab"
    gatus = os.environ.get("GATUS_URL", "http://gatus:8080").rstrip("/")
    docker = os.environ.get("DOCKER_API", "http://docker-proxy:2375").rstrip("/")
    watch = GatusWatch(minutes=max(1, GATUS_DOWN_ROUNDS * (args.every or 300) // 60))
    resolved = None
    while True:
        try:
            resolved = sync_once(base, fallback, insecure)
        except (urllib.error.URLError, OSError, RuntimeError, KeyError, ValueError) as e:
            # lldap fermo o in riavvio: restano i destinatari di prima.
            print(f"Destinatari non aggiornati (restano quelli di prima): {e}", file=sys.stderr, flush=True)
        plan_data = json.loads(SYNC.read_text(encoding="utf-8"))
        containers = None
        try:
            containers = report(gatus, docker, plan_data)
        except (urllib.error.URLError, OSError, ValueError) as e:
            # Gatus fermo o in riavvio: dopo 20 minuti senza invii avvisa da sé (heartbeat); se è fermo Gatus stesso,
            # GatusWatch.
            print(f"Stato di container e dischi non inviato a Gatus: {e}", file=sys.stderr, flush=True)
        try:
            request(f"{gatus}/health")
            gatus_ok = True
        except (urllib.error.URLError, OSError, ValueError):
            gatus_ok = False
        watch.step(gatus_ok, (resolved or {}).get("(predefiniti)") or ([fallback] if fallback else []), edge_name)
        if containers is None:
            try:
                with urllib.request.urlopen(f"{docker}/containers/json?all=1", timeout=15) as response:
                    containers = json.loads(response.read())
            except (urllib.error.URLError, OSError, ValueError):
                containers = None
        # Senza destinatari letti da lldap (fermo dall'avvio) gli aggiornamenti si segnalano al giro dopo.
        if containers is not None and resolved:
            notify_updates(containers, plan_data, resolved)
        if not args.every:
            return
        time.sleep(args.every)


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup", parents=[common], help="controlli, account di sola lettura, destinatari, avvio")
    p.add_argument("--no-start", action="store_true", help="non avviare Gatus e monitoring-sync")
    p.set_defaults(func=cmd_setup)
    p = sub.add_parser("show", parents=[common], help="controlli e gruppi dei destinatari")
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("sync", help="destinatari da lldap (nel container monitoring-sync)")
    p.add_argument("--every", type=int, default=0, help="ripeti ogni N secondi (0 = una volta)")
    p.set_defaults(func=cmd_sync)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
