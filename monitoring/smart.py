#!/usr/bin/env python3
"""homelab-edge - salute dei dischi (SMART) per il monitoraggio.

Gira sul server, non in un container (serve l'accesso ai dischi): smartctl di smartmontools legge lo stato SMART di
ogni disco e il risultato va in data/smart.json, che monitoring-sync invia a Gatus come controllo "Dischi (SMART)"
(con MONITORING_SMART=true nel .env). Un solo file, solo libreria standard di Python (3.11+).

  sudo python3 monitoring/smart.py install   timer di systemd (ogni ora) che lancia il controllo, e un primo controllo
  sudo python3 monitoring/smart.py check     un controllo subito (lo stesso del timer)
  python3 monitoring/smart.py show           ultimo risultato

Problemi segnalati: stato SMART "guasto previsto", attributi sotto la soglia del produttore, ultimo autotest fallito
(gli autotest li programma smartd, docs/server.md), settori in attesa di riallocazione o non correggibili (dischi
SATA), avvisi critici ed errori sui dati (NVMe), dischi che non rispondono.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULT = HERE / "data" / "smart.json"
SMARTCTL = os.environ.get("SMARTCTL", "smartctl")
UNIT = "homelab-smart"
# Bit del codice di uscita di smartctl (man smartctl, EXIT STATUS).
OPEN_FAILED = 2
FAILING = 8
PREFAIL_BELOW = 16
SELFTEST_ERRORS = 128
# Attributi SATA che non dovrebbero mai essere sopra zero: settori in attesa di riallocazione e non correggibili.
BAD_SECTORS = {197: "settori in attesa di riallocazione", 198: "settori non correggibili"}


def smartctl(*args: str) -> tuple[int, dict]:
    result = subprocess.run([SMARTCTL, "--json=c", *args], capture_output=True, text=True)
    try:
        return result.returncode, json.loads(result.stdout or "{}")
    except ValueError:
        return result.returncode, {}


def disk_problems(name: str, status: int, data: dict) -> list[str]:
    model = data.get("model_name") or data.get("model_family") or ""
    label = f"{name} ({model})" if model else name
    if status & OPEN_FAILED or not data.get("smart_status"):
        return [f"{label}: SMART non leggibile"]
    problems = []
    if status & FAILING or data["smart_status"].get("passed") is False:
        problems.append("guasto previsto dallo stato SMART: sostituirlo")
    if status & PREFAIL_BELOW:
        problems.append("attributi sotto la soglia del produttore")
    if status & SELFTEST_ERRORS:
        problems.append("autotest fallito")
    for attribute in data.get("ata_smart_attributes", {}).get("table", []):
        raw = attribute.get("raw", {}).get("value", 0)
        if attribute.get("id") in BAD_SECTORS and raw > 0:
            problems.append(f"{raw} {BAD_SECTORS[attribute['id']]}")
    nvme = data.get("nvme_smart_health_information_log") or {}
    if nvme.get("critical_warning"):
        problems.append(f"avviso critico NVMe {nvme['critical_warning']:#x}")
    if nvme.get("media_errors"):
        problems.append(f"{nvme['media_errors']} errori sui dati (NVMe)")
    if nvme.get("percentage_used", 0) >= 100:
        problems.append(f"usura {nvme['percentage_used']}% (oltre la durata prevista)")
    return [f"{label}: {p}" for p in problems]


def check() -> dict:
    _, scan = smartctl("--scan-open")
    devices = scan.get("devices", [])
    problems, disks = [], []
    for device in devices:
        name = device["name"]
        status, data = smartctl("--all", "--device", device.get("type", "auto"), name)
        found = disk_problems(name, status, data)
        problems += found
        disks.append({"name": name, "model": data.get("model_name", ""), "serial": data.get("serial_number", ""),
                      "ok": not found})
    if not devices:
        problems.append("nessun disco con SMART trovato (smartctl --scan-open)")
    return {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "problems": problems, "disks": disks}


def cmd_check(_args) -> None:
    if not shutil.which(SMARTCTL):
        sys.exit("smartctl non trovato: sudo apt install smartmontools")
    result = check()
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    tmp = RESULT.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.chmod(0o644)
    tmp.replace(RESULT)
    print_result(result)


def print_result(result: dict) -> None:
    print(f"Controllo SMART del {result['time']}:")
    for disk in result["disks"]:
        print(f"  {disk['name']} {disk['model']} {disk['serial']}: {'ok' if disk['ok'] else 'PROBLEMI'}")
    for problem in result["problems"]:
        print(f"  ! {problem}")


def cmd_show(_args) -> None:
    if not RESULT.exists():
        sys.exit(f"Nessun controllo ancora: {RESULT} non c'è (sudo python3 {Path(__file__).name} check).")
    print_result(json.loads(RESULT.read_text(encoding="utf-8")))


def cmd_install(_args) -> None:
    if os.geteuid() != 0:
        sys.exit("Serve root (accesso ai dischi e a systemd): sudo python3 monitoring/smart.py install")
    if not shutil.which(SMARTCTL):
        sys.exit("smartctl non trovato: sudo apt install smartmontools")
    systemd = Path("/etc/systemd/system")
    (systemd / f"{UNIT}.service").write_text(
        "[Unit]\n"
        "Description=homelab-edge: salute dei dischi (SMART) per il monitoraggio\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={sys.executable} {Path(__file__).resolve()} check\n", encoding="utf-8")
    (systemd / f"{UNIT}.timer").write_text(
        "[Unit]\n"
        "Description=homelab-edge: controllo SMART ogni ora\n\n"
        "[Timer]\n"
        "OnBootSec=5min\n"
        "OnUnitActiveSec=1h\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n", encoding="utf-8")
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", "--now", f"{UNIT}.timer"], check=True)
    cmd_check(_args)
    print(f"Timer attivo: systemctl list-timers {UNIT}.timer. Poi MONITORING_SMART=true nel .env e "
          "python3 monitoring/monitor.py setup.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("install", help="timer di systemd e primo controllo").set_defaults(func=cmd_install)
    sub.add_parser("check", help="controllo subito").set_defaults(func=cmd_check)
    sub.add_parser("show", help="ultimo risultato").set_defaults(func=cmd_show)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
