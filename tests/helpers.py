"""Percorsi e moduli per i test: kit/edge.py, database/database.py, monitoring/monitor.py e offsite/offsite.py sono
script a sé, senza pacchetto; qui si rendono importabili."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
TEST_ENV = FIXTURES / "test.env"

for folder in ("kit", "database", "monitoring", "offsite"):
    if str(ROOT / folder) not in sys.path:
        sys.path.insert(0, str(ROOT / folder))

# Le impostazioni del processo hanno la precedenza sul file (edge.read_env): nei test valgono solo quelle del file.
for key in [k for k in os.environ if k.isupper() and (k.endswith("_HOST") or k.startswith(("EDGE_", "MONITORING_",
                                                                                            "OFFSITE_", "SMTP_")))
            or k == "BASE_DOMAIN"]:
    del os.environ[key]


def args(**extra) -> argparse.Namespace:
    """Opzioni comuni degli script, con le impostazioni dei test."""
    values = {"env_file": str(TEST_ENV), "dev": False, "services": [], "compose": None}
    values.update(extra)
    return argparse.Namespace(**values)
