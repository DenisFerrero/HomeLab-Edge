"""database/database.py: dichiarazioni di databases.toml e istruzioni SQL (senza database)."""
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT

import database


def load(text: str) -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "databases.toml"
        path.write_text(text, encoding="utf-8")
        return database.load(path)


class LoadTest(unittest.TestCase):
    def test_repository_declarations(self):
        found = {d["name"]: d for d in database.load(ROOT / "databases.toml")}
        self.assertEqual(found["travelplanner"]["extensions"], ["postgis"])
        self.assertFalse(found["travelplanner"]["recreate"])
        self.assertTrue(found["car_tracking"]["recreate"])

    def test_defaults(self):
        [db] = load("[databases.uno]\n")
        self.assertEqual(db, {"name": "uno", "owner": "uno", "extensions": [], "recreate": False})

    def test_rejected(self):
        for text in ['[databases.Uno]\n',
                     '[databases.uno]\nowner = "postgres"\n',
                     '[databases.uno]\nextensions = ["pg-trgm"]\n',
                     '[databases.uno]\nowner = "x"\n[databases.due]\nowner = "x"\n']:
            with self.subTest(text=text), self.assertRaises(SystemExit):
                load(text)


class ScriptTest(unittest.TestCase):
    def test_plain_database(self):
        sql = database.script(load('[databases.uno]\nextensions = ["postgis"]\n'), {"uno": "segreto"})
        self.assertIn("NOSUPERUSER NOCREATEROLE NOREPLICATION NOBYPASSRLS NOCREATEDB PASSWORD 'segreto';", sql)
        self.assertIn('OWNER "uno" TEMPLATE template0', sql)
        self.assertIn('REVOKE ALL ON DATABASE "uno" FROM PUBLIC;', sql)
        self.assertIn('CREATE EXTENSION IF NOT EXISTS "postgis";', sql)
        self.assertNotIn("template1", sql)
        self.assertNotIn("timescaledb", sql)

    def test_recreated_timescale_database(self):
        sql = database.script(load('[databases.ct]\nextensions = ["timescaledb"]\nrecreate = true\n'), {"ct": "x"})
        self.assertIn(" CREATEDB PASSWORD", sql)
        self.assertIn('GRANT SET ON PARAMETER timescaledb.restoring TO "ct";', sql)
        # Estensioni e permessi anche in template1, da cui il servizio ricrea il database.
        template1 = sql.split("\\c template1", 1)[1].split("\\c postgres", 1)[0]
        self.assertIn('CREATE EXTENSION IF NOT EXISTS "timescaledb";', template1)
        self.assertIn('OWNER "ct" TEMPLATE template1', sql)
        self.assertTrue(sql.rstrip().endswith("SELECT _timescaledb_functions.start_background_workers();"))


if __name__ == "__main__":
    unittest.main()
