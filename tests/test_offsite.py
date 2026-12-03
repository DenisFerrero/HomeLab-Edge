"""offsite/offsite.py: cartelle da copiare fuori dal server (senza restic)."""
import unittest
from unittest import mock

from helpers import FIXTURES, ROOT, args

import offsite


class PlanTest(unittest.TestCase):
    def test_folders(self):
        _, root, folders = offsite.plan(args())
        self.assertEqual(root, ROOT.parent)
        self.assertEqual(folders, [("homelab-edge (Authelia e lldap)", ROOT / "kit" / "backups"),
                                   ("database condiviso", ROOT / "database" / "backups"),
                                   ("esempio", FIXTURES / "backups")])
        self.assertEqual(offsite.container_path(root, folders[2][1]),
                         f"/source/{ROOT.name}/tests/fixtures/backups")

    def test_folder_outside_root(self):
        # OFFSITE_ROOT è relativa a offsite/: lì dentro non ci sono i backup del kit.
        with mock.patch.dict("os.environ", {"OFFSITE_ROOT": "."}), self.assertRaises(SystemExit) as caught:
            offsite.plan(args())
        self.assertIn("OFFSITE_ROOT", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
