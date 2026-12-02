"""kit/edge.py: impostazioni, dichiarazioni dei servizi, configurazione di Authelia (senza Docker: chiavi e hash finti)."""
import hashlib
import io
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FIXTURES, ROOT, args

import edge


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


class ReadEnvTest(unittest.TestCase):
    def test_values_quotes_and_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp), ".env", "\n".join([
                "# commento",
                "BASE_DOMAIN=example.com",
                "AUTH_HOST=auth.${BASE_DOMAIN}",
                'SMTP_FROM="accesso@example.com"',
                "EDGE_NAME='Casa'",
                "PORT=${MANCA:-587}",
                "VUOTA=",
                "riga senza uguale",
            ]))
            env = edge.read_env(path)
        self.assertEqual(env["AUTH_HOST"], "auth.example.com")
        self.assertEqual(env["SMTP_FROM"], "accesso@example.com")
        self.assertEqual(env["EDGE_NAME"], "Casa")
        self.assertEqual(env["PORT"], "587")
        self.assertEqual(env["VUOTA"], "")

    def test_process_environment_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp), ".env", "BASE_DOMAIN=example.com\nAUTH_HOST=auth.${BASE_DOMAIN}\n")
            with mock.patch.dict("os.environ", {"BASE_DOMAIN": "casa.it"}):
                env = edge.read_env(path)
        self.assertEqual(env["AUTH_HOST"], "auth.casa.it")

    def test_settings_defaults(self):
        env = edge.settings(args())
        self.assertEqual(env["AUTH_HOST"], "auth.example.com")
        self.assertEqual(env["USERS_HOST"], "utenti.example.com")
        self.assertEqual(env["USERS_ADMIN_GROUP"], "lldap_admin")
        # Codici a tempo attivi in alternativa alle passkey.
        self.assertEqual(env["TOTP_ENABLED"], "true")

    def test_settings_without_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp), ".env", "EDGE_NAME=Casa\n")
            with self.assertRaises(SystemExit):
                edge.settings(args(env_file=str(path)))


class ExpandTest(unittest.TestCase):
    env = {"A_HOST": "a.example.com", "_ENV_FILE": ".env"}

    def test_strings_and_lists(self):
        self.assertEqual(edge.expand(["https://{A_HOST}/x", 3], self.env, "prova"), ["https://a.example.com/x", 3])

    def test_missing_variable(self):
        with self.assertRaises(SystemExit) as caught:
            edge.expand("https://{B_HOST}", self.env, "prova")
        self.assertIn("B_HOST", str(caught.exception))


class ServicesTest(unittest.TestCase):
    def load(self, text: str, extra: dict | None = None):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp), "services.toml", text)
            env = {"_ENV_FILE": ".env", "X_HOST": "x.example.com", **(extra or {})}
            return edge.load_services(args(services=[str(path)]), env)

    def test_fixture_services(self):
        services = {s["id"]: s for s in edge.load_services(args(), edge.settings(args()))}
        self.assertEqual(set(services), {"esempio", "immich", "monitoring"})
        self.assertEqual(services["esempio"]["redirect_uris"][0], "https://esempio.example.com/callback")
        self.assertEqual(services["esempio"]["admin_group"], "esempio-admin")
        self.assertEqual(services["monitoring"]["hosts"], ["stato.example.com"])
        self.assertTrue(services["esempio"]["pkce"])

    def test_oidc_defaults(self):
        [s] = self.load('[services.uno]\nredirect_uris = ["https://{X_HOST}/cb"]\n')
        self.assertEqual((s["type"], s["group"], s["policy"]), ("oidc", "uno", "two_factor"))
        self.assertEqual(s["scopes"], ["openid", "profile", "email", "groups"])

    def test_forward_auth_needs_hosts(self):
        with self.assertRaises(SystemExit):
            self.load('[services.uno]\ntype = "forward-auth"\n')

    def test_invalid_values(self):
        for text in ['[services.Uno]\nredirect_uris = ["https://a"]\n',
                     '[services.uno]\ntype = "saml"\n',
                     '[services.uno]\npolicy = "none"\nredirect_uris = ["https://a"]\n',
                     '[services.uno]\nname = "senza indirizzi"\n']:
            with self.subTest(text=text), self.assertRaises(SystemExit):
                self.load(text)

    def test_same_id_in_two_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp), "altro.toml", '[services.uno]\nredirect_uris = ["https://a"]\n')
            path = write(Path(tmp), "services.toml",
                         'include = ["altro.toml"]\n[services.uno]\nredirect_uris = ["https://a"]\n')
            with self.assertRaises(SystemExit) as caught:
                edge.read_services(path, {})
        self.assertIn("uno", str(caught.exception))

    def test_circular_and_missing_include(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp), "a.toml", 'include = ["b.toml"]\n')
            write(Path(tmp), "b.toml", 'include = ["a.toml"]\n')
            with self.assertRaises(SystemExit) as caught:
                edge.read_services(Path(tmp) / "a.toml", {})
            self.assertIn("circolare", str(caught.exception))
            write(Path(tmp), "c.toml", 'include = ["manca.toml"]\n')
            with self.assertRaises(SystemExit) as caught:
                edge.read_services(Path(tmp) / "c.toml", {})
            self.assertIn("manca.toml", str(caught.exception))

    def test_optional_include(self):
        """Un file di optional_include che manca si salta con un avviso; se c'è si legge come include."""
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp), "progetto.toml", '[services.uno]\nredirect_uris = ["https://a"]\n')
            path = write(Path(tmp), "services.toml", 'optional_include = ["progetto.toml", "../manca/service.toml"]\n')
            found = {}
            with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                edge.read_services(path, found)
        self.assertEqual(set(found), {"uno"})
        self.assertIn("Non trovato, saltato", err.getvalue())
        self.assertIn("service.toml", err.getvalue())

    def test_all_groups(self):
        services = edge.load_services(args(), edge.settings(args()))
        groups = edge.all_groups(services, {"USERS_ADMIN_GROUP": "lldap_admin"})
        self.assertEqual(groups[-1], "lldap_admin")
        self.assertIn("monitoring-admin", groups)
        self.assertEqual(len(groups), len(set(groups)))

    def test_all_groups_users(self):
        """--users: solo i gruppi di accesso (per bea in sviluppo), senza amministratori né lldap_admin."""
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            edge.cmd_all_groups(args(users=True))
        self.assertEqual(sorted(out.getvalue().strip().split(",")), ["esempio", "immich", "monitoring"])
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            edge.cmd_all_groups(args(users=False))
        groups = out.getvalue().strip().split(",")
        self.assertIn("esempio-admin", groups)
        self.assertEqual(groups[-1], "lldap_admin")


class YamlTest(unittest.TestCase):
    def test_scalars_and_blocks(self):
        lines = edge.to_yaml({"a": True, "b": 3, "c": "l'uno", "d": [], "e": {"f": ["x", {"g": 1, "h": 2}]},
                              "k": "riga 1\nriga 2\n"})
        self.assertEqual(lines, ["a: true", "b: 3", "c: 'l''uno'", "d: []", "e:", "  f:", "    - 'x'",
                                 "    - g: 1", "      h: 2", "k: |", "  riga 1", "  riga 2"])


def fake_docker(*command: str, keys: Path | None = None) -> str:
    """Al posto dell'immagine di Authelia: scrive file finti dove li scriverebbe lei."""
    if "pair" in command or "certificate" in command:
        for name in ("oidc_jwks.pem", "tls.key", "tls.crt"):
            (keys / name).write_text("-----BEGIN FINTO-----\nabc\n-----END FINTO-----\n", encoding="utf-8")
        return ""
    return "Digest: $pbkdf2-sha512$finto\n"


class ImagesTest(unittest.TestCase):
    def test_authelia_image_from_compose(self):
        self.assertTrue(edge.AUTHELIA_IMAGE.startswith("authelia/authelia:"))
        self.assertEqual(edge.AUTHELIA_IMAGE, edge.compose_image("authelia/authelia"))

    def test_same_versions_in_development(self):
        # Dependabot aggiorna i due compose del kit insieme: sviluppo e produzione con le stesse versioni.
        dev = edge.KIT_DIR / "compose.edge.dev.yml"
        for name in ("authelia/authelia", "lldap/lldap"):
            self.assertEqual(edge.compose_image(name), edge.compose_image(name, dev))


class BuildConfigTest(unittest.TestCase):
    def build(self, dev: bool, **env_extra) -> dict:
        env = {**edge.settings(args(dev=dev)), **env_extra}
        services = edge.load_services(args(dev=dev), env)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(edge, "docker", fake_docker):
            return edge.build_config(env, services, Path(tmp), dev)

    def test_production(self):
        config = self.build(False)
        rules = config["access_control"]["rules"]
        self.assertEqual(rules[0], {"domain": "utenti.example.com", "policy": "two_factor",
                                    "subject": ["group:lldap_admin"]})
        self.assertIn({"domain": ["stato.example.com"], "policy": "two_factor", "subject": ["group:monitoring"]}, rules)
        self.assertEqual(config["session"]["cookies"], [{"domain": "example.com", "authelia_url": "https://auth.example.com"}])
        self.assertEqual(config["notifier"]["smtp"]["address"], "submission://smtp.example.com:587")
        clients = {c["client_id"]: c for c in config["identity_providers"]["oidc"]["clients"]}
        self.assertEqual(set(clients), {"esempio", "immich"})
        self.assertTrue(clients["esempio"]["require_pkce"])
        self.assertNotIn("require_pkce", clients["immich"])
        self.assertEqual(clients["immich"]["token_endpoint_auth_method"], "client_secret_post")
        self.assertIn("immich", clients["immich"]["scopes"])
        self.assertIn("immich_role", config["definitions"]["user_attributes"])
        self.assertFalse(config["totp"]["disable"])
        self.assertEqual(config["password_policy"], {"zxcvbn": {"enabled": True, "min_score": 3}})
        self.assertFalse(config["webauthn"]["disable"])
        self.assertTrue(config["server"]["disable_healthcheck"])
        self.assertTrue(self.build(False, TOTP_ENABLED="false")["totp"]["disable"])

    def test_development(self):
        config = self.build(True)
        self.assertEqual(config["server"]["tls"]["certificate"], "/secrets/tls.crt")
        self.assertNotIn("disable_healthcheck", config["server"])
        self.assertEqual(config["notifier"]["smtp"]["address"], "smtp://edge-mailpit:1025")
        self.assertEqual(config["session"]["cookies"][0]["domain"], "127.0.0.1")
        uris = {c["client_id"]: c["redirect_uris"] for c in config["identity_providers"]["oidc"]["clients"]}
        self.assertEqual(uris["esempio"], ["http://localhost:4000/callback"])

    def test_smtp_port_465_and_plain_relay(self):
        smtp = self.build(False, SMTP_PORT="465")["notifier"]["smtp"]
        self.assertEqual(smtp["address"], "submissions://smtp.example.com:465")
        smtp = self.build(False, SMTP_PORT="25", SMTP_TLS="false")["notifier"]["smtp"]
        self.assertEqual(smtp["address"], "smtp://smtp.example.com:25")
        self.assertTrue(smtp["disable_require_tls"])

    def test_missing_smtp(self):
        with self.assertRaises(SystemExit):
            self.build(False, SMTP_HOST="")


class FilesTest(unittest.TestCase):
    def test_real_declarations_parse(self):
        """services.toml e services.d del repository: TOML valido (le inclusioni dei progetti non si seguono)."""
        import tomllib
        for path in [ROOT / "services.toml", *sorted((ROOT / "services.d").glob("*.toml")), FIXTURES / "services.toml"]:
            with self.subTest(path=path.name):
                tomllib.loads(path.read_text(encoding="utf-8"))

    def test_real_services_without_projects(self):
        """services.toml del repository si legge anche senza i progetti clonati accanto (come nella CI)."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "homelab-edge"
            shutil.copytree(ROOT / "services.d", repo / "services.d")
            shutil.copy(ROOT / "services.toml", repo)
            found = {}
            with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                edge.read_services(repo / "services.toml", found)
        self.assertEqual(set(found), {"immich", "monitoring"})
        self.assertEqual(err.getvalue().count("Non trovato, saltato"), 2)


def plugin_archive(extra: list[tarfile.TarInfo] | None = None, manifest: bool = True) -> bytes:
    """Archivio come quelli dei tag di GitHub: tutto dentro una cartella principale."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        files = {"plugin-1.0/main.go": b"package main", "plugin-1.0/pkg/a.go": b"package pkg"}
        if manifest:
            files["plugin-1.0/.traefik.yml"] = b"displayName: prova"
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
        for info in extra or []:
            tar.addfile(info, io.BytesIO(b"x") if info.isfile() else None)
    return buffer.getvalue()


class TraefikPluginTest(unittest.TestCase):
    def test_extract_skips_unsafe_entries(self):
        evil = tarfile.TarInfo("plugin-1.0/../../fuori.txt")
        evil.size = 1
        link = tarfile.TarInfo("plugin-1.0/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        archive = plugin_archive([evil, link])
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "src" / "plugin"
            edge.extract_plugin(archive, target, hashlib.sha256(archive).hexdigest())
            found = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
            self.assertEqual(found, [".traefik.yml", "main.go", "pkg/a.go"])
            self.assertFalse((Path(tmp) / "fuori.txt").exists())
            self.assertFalse(target.with_name("plugin.tmp").exists())

    def test_wrong_hash_or_manifest_installs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "plugin"
            with self.assertRaises(SystemExit):
                edge.extract_plugin(plugin_archive(), target, "0" * 64)
            self.assertFalse(target.exists())
            archive = plugin_archive(manifest=False)
            with self.assertRaises(SystemExit):
                edge.extract_plugin(archive, target, hashlib.sha256(archive).hexdigest())
            self.assertFalse(target.exists())

    def test_download_only_when_version_changes(self):
        archive = plugin_archive()
        calls = []

        def fetch(url):
            calls.append(url)
            return archive

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(edge, "TRAEFIK_PLUGIN_SHA256", hashlib.sha256(archive).hexdigest()), \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            edge.traefik_plugin(Path(tmp), fetch)
            edge.traefik_plugin(Path(tmp), fetch)
            self.assertTrue((Path(tmp) / "plugins-local" / "src" / edge.TRAEFIK_PLUGIN / ".traefik.yml").exists())
        self.assertEqual(calls, [edge.TRAEFIK_PLUGIN_URL])

    def test_hex_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = edge.hex_secret(Path(tmp), "chiave")
            self.assertRegex(first, r"^[0-9a-f]{64}$")
            self.assertEqual(edge.hex_secret(Path(tmp), "chiave"), first)
            (Path(tmp) / "montata").mkdir()
            self.assertRegex(edge.hex_secret(Path(tmp), "montata"), r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
