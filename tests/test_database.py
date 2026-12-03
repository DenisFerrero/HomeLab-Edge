"""database/database.py: dichiarazioni di databases.toml, istruzioni SQL di preparazione e ripristino, elenco per il
backup (senza database)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        self.assertEqual(found["travelplanner"]["service"], "travel-planner")
        self.assertEqual(found["car_tracking"]["service"], "car-tracking")
        self.assertEqual(found["car_tracking"]["exclude_data"], ["opencellid_cells", "opencellid_imports"])
        self.assertEqual(found["travelplanner"]["exclude_data"], [])

    def test_defaults(self):
        [db] = load("[databases.uno]\n")
        self.assertEqual(db, {"name": "uno", "owner": "uno", "extensions": [], "service": None, "exclude_data": []})

    def test_rejected(self):
        for text in ['[databases.Uno]\n',
                     '[databases.uno]\nowner = "postgres"\n',
                     '[databases.uno]\nextensions = ["pg-trgm"]\n',
                     '[databases.uno]\nowner = "x"\n[databases.due]\nowner = "x"\n',
                     '[databases.uno]\nservice = "Uno Servizio"\n',
                     '[databases.uno]\nservizio = "uno"\n',
                     '[databases.uno]\nexclude_data = "celle"\n',
                     '[databases.uno]\nexclude_data = ["public.celle"]\n',
                     '[databases.uno]\nexclude_data = ["celle; DROP"]\n']:
            with self.subTest(text=text), self.assertRaises(SystemExit):
                load(text)

    def test_recreate_removed(self):
        with self.assertRaises(SystemExit) as caught:
            load('[databases.uno]\nrecreate = true\n')
        self.assertIn("database.py restore", str(caught.exception))


class ScriptTest(unittest.TestCase):
    def test_plain_database(self):
        sql = database.script(load('[databases.uno]\nextensions = ["postgis"]\n'), {"uno": "segreto"})
        self.assertIn("NOSUPERUSER NOCREATEROLE NOREPLICATION NOBYPASSRLS NOCREATEDB PASSWORD 'segreto';", sql)
        self.assertIn('OWNER "uno" TEMPLATE template0', sql)
        self.assertIn('REVOKE ALL ON DATABASE "uno" FROM PUBLIC;', sql)
        self.assertIn('CREATE EXTENSION IF NOT EXISTS "postgis";', sql)
        self.assertNotIn("template1", sql)
        self.assertNotIn("timescaledb", sql)

    def test_timescale_database(self):
        sql = database.script(load('[databases.ct]\nextensions = ["timescaledb", "pg_stat_statements"]\n'),
                              {"ct": "x"})
        # Mai più CREATEDB né permessi sul catalogo di TimescaleDB: il ripristino lo fa il superutente.
        self.assertIn(" NOCREATEDB PASSWORD", sql)
        self.assertNotIn("timescaledb.restoring", sql)
        self.assertNotIn("_timescaledb_catalog", sql)
        self.assertNotIn("template1", sql)
        self.assertIn('GRANT EXECUTE ON FUNCTION pg_stat_statements_reset(oid, oid, bigint, boolean) TO "ct";', sql)
        self.assertTrue(sql.rstrip().endswith("SELECT _timescaledb_functions.start_background_workers();"))


class RestoreTest(unittest.TestCase):
    databases = load('[databases.ct]\nowner = "car"\nextensions = ["timescaledb"]\n[databases.tp]\n')

    def test_target(self):
        db, target = database.restore_target(self.databases, "ct", None, True)
        self.assertEqual((db["owner"], target), ("car", "ct"))
        self.assertEqual(database.restore_target(self.databases, "ct", "ct_prova", False)[1], "ct_prova")

    def test_target_rejected(self):
        cases = [("altro", None, True, "non è in databases.toml"),
                 ("ct", None, False, "--yes"),
                 ("ct", "tp", True, "un altro servizio"),
                 ("ct", "postgres", True, "non valido"),
                 ("ct", "Prova", True, "non valido")]
        for name, into, yes, message in cases:
            with self.subTest(name=name, into=into), self.assertRaises(SystemExit) as caught:
                database.restore_target(self.databases, name, into, yes)
            self.assertIn(message, str(caught.exception))

    def test_before_and_after_timescale(self):
        db = self.databases[0]
        before = database.restore_before(db, "ct_prova")
        self.assertIn('DROP DATABASE IF EXISTS "ct_prova" WITH (FORCE);', before)
        self.assertIn('CREATE DATABASE "ct_prova" OWNER "car" TEMPLATE template0', before)
        self.assertIn('REVOKE ALL ON DATABASE "ct_prova" FROM PUBLIC;', before)
        self.assertLess(before.index('CREATE EXTENSION IF NOT EXISTS "timescaledb";'),
                        before.index("SELECT timescaledb_pre_restore();"))
        after = database.restore_after(db, "ct_prova")
        self.assertIn('\\c "ct_prova"', after)
        self.assertLess(after.index("SELECT timescaledb_post_restore();"),
                        after.index("SELECT _timescaledb_functions.start_background_workers();"))

    def test_before_and_after_plain(self):
        db = self.databases[1]
        self.assertNotIn("timescaledb", database.restore_before(db, "tp") + database.restore_after(db, "tp"))


class ListTest(unittest.TestCase):
    def test_written_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with mock.patch.object(database, "LIST", folder / "data" / "databases.list"), \
                    mock.patch.object(database, "BACKUPS", folder / "backups"):
                databases = load("[databases.uno]\n[databases.due]\n")
                self.assertTrue(database.write_list(databases))
                self.assertEqual((folder / "data" / "databases.list").read_bytes(), b"uno\ndue\n")
                self.assertTrue((folder / "backups").is_dir())
                self.assertFalse(database.write_list(databases))
                self.assertTrue(database.write_list(databases[:1]))

    def test_excluded_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with mock.patch.object(database, "LIST", folder / "databases.list"), \
                    mock.patch.object(database, "BACKUPS", folder / "backups"):
                database.write_list(load('[databases.uno]\nexclude_data = ["celle", "importi"]\n[databases.due]\n'))
                self.assertEqual((folder / "databases.list").read_bytes(), b"uno celle importi\ndue\n")


if __name__ == "__main__":
    unittest.main()
