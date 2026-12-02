"""monitoring/monitor.py: controlli generati, destinatari, container, certificati (senza Gatus, lldap né Docker)."""
import ssl
import time
import unittest

from helpers import args

import monitor

DAY = 86400


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.env, self.recipients, self.checks, self.files = monitor.plan(args(), "gettone")

    def test_checks(self):
        names = {(group, name) for group, name, _ in self.checks}
        for name in ("Traefik", "Authelia", "lldap", "Database condiviso", "Container", "Spazio su disco", "Certificati"):
            self.assertIn(("homelab-edge", name), names)
        self.assertIn(("esempio", "Esempio"), names)
        self.assertIn(("esempio", "Container"), names)
        # Il monitoraggio non ha health: nessun controllo suo.
        self.assertNotIn("monitoring", {group for group, _, _ in self.checks})

    def test_recipients_and_projects(self):
        self.assertEqual(self.recipients["default"], ["monitoring-admin"])
        self.assertEqual(self.recipients["groups"]["esempio"], ["esempio-admin", "monitoring-admin"])
        self.assertEqual(self.recipients["projects"]["esempio"], "esempio")
        self.assertEqual(self.recipients["projects"]["immich"], "immich")

    def test_certificates(self):
        self.assertEqual(self.recipients["certificates"], {
            # Prima i file inclusi (Immich, monitoraggio), poi i servizi del file che li include.
            "hosts": ["auth.example.com", "utenti.example.com", "foto.example.com", "stato.example.com",
                      "esempio.example.com"],
            "min_days": 10,
        })

    def test_endpoints_yaml(self):
        text = self.files["endpoints.yaml"]
        self.assertIn('url: "http://esempio-app-1:8080/health"', text)
        self.assertIn('- "[CONNECTED] == true"', text)
        self.assertIn('name: "Certificati"', text)
        self.assertIn('token: "gettone"', text)
        self.assertIn("entro 10 giorni", text)


class PublicHostsTest(unittest.TestCase):
    def test_hosts(self):
        services = [{"hosts": ["Stato.example.com:443"]},
                    {"redirect_uris": ["https://a.example.com/cb", "https://a.example.com/altro", "app.a:///cb",
                                       "http://localhost:4000/cb"]}]
        env = {"AUTH_HOST": "auth.example.com", "USERS_HOST": "utenti.example.com"}
        self.assertEqual(monitor.public_hosts(env, services),
                         ["auth.example.com", "utenti.example.com", "stato.example.com", "a.example.com"])


def certificate(days: float, now: float) -> dict:
    return {"notAfter": time.strftime("%b %d %H:%M:%S %Y GMT", time.gmtime(now + days * DAY))}


def failing(error: Exception):
    def fetch(host, address):
        raise error
    return fetch


class CertProblemsTest(unittest.TestCase):
    now = 1_800_000_000.0

    def check(self, fetch, min_days: int = 14) -> list[str]:
        return monitor.cert_problems(["a.example.com"], min_days, fetch=fetch, now=self.now)

    def test_valid_and_expiring(self):
        self.assertEqual(self.check(lambda h, a: certificate(60, self.now)), [])
        [problem] = self.check(lambda h, a: certificate(5.5, self.now))
        self.assertTrue(problem.startswith("a.example.com: scade il "))
        self.assertTrue(problem.endswith("(tra 5 giorni)"))
        self.assertEqual(self.check(lambda h, a: certificate(-1, self.now))[0][:24], "a.example.com: scaduto i")

    def test_fetch_receives_traefik(self):
        seen = []
        monitor.cert_problems(["a.example.com"], 14, fetch=lambda h, a: seen.append((h, a)) or certificate(60, self.now),
                              now=self.now)
        self.assertEqual(seen, [("a.example.com", monitor.TRAEFIK)])

    def test_errors(self):
        fallback = ssl.SSLCertVerificationError("autofirmato")
        fallback.verify_code, fallback.verify_message = 18, "self-signed certificate"
        expired = ssl.SSLCertVerificationError("scaduto")
        expired.verify_code, expired.verify_message = 10, "certificate has expired"
        cases = [
            (fallback, "a.example.com: Traefik non ha un certificato per questo indirizzo"),
            (expired, "a.example.com: certificato non valido (certificate has expired)"),
            (ssl.SSLError(1, "sslv3 alert handshake failure"), "a.example.com: Traefik non presenta un certificato"),
            (ConnectionRefusedError("rifiutata"), "a.example.com: Traefik non raggiungibile (rifiutata)"),
        ]
        for error, expected in cases:
            with self.subTest(error=type(error).__name__):
                [problem] = self.check(failing(error))
                self.assertTrue(problem.startswith(expected), problem)


class ContainerProblemsTest(unittest.TestCase):
    def test_problems(self):
        def c(name, project, state="running", status="Up 2 hours", oneoff="False"):
            return {"Names": [f"/{name}"], "State": state, "Status": status,
                    "Labels": {"com.docker.compose.project": project, "com.docker.compose.oneoff": oneoff}}
        containers = [
            c("tp-api-1", "tp"),
            c("tp-backup-1", "tp", status="Up 3 days (unhealthy)"),
            c("tp-caddy-1", "tp", state="restarting"),
            c("tp-backup-run-1", "tp", status="Up (unhealthy)", oneoff="True"),
            c("tp-vecchio-1", "tp", state="exited", status="Exited (0)"),
            c("altro-1", "altro", status="Up (unhealthy)"),
        ]
        self.assertEqual(monitor.container_problems(containers, "tp"),
                         ["tp-backup-1: non sano (healthcheck)", "tp-caddy-1: si riavvia di continuo"])


class AlertingTest(unittest.TestCase):
    plan = {"default": ["monitoring-admin"], "groups": {"esempio": ["esempio-admin", "monitoring-admin"],
                                                        "vuoto": ["nessuno"]}}

    def test_overrides_only_when_different(self):
        emails = {"monitoring-admin": {"a@x.it"}, "esempio-admin": {"b@x.it"}}
        text, resolved = monitor.alerting_yaml(self.plan, emails, "from@x.it", False)
        self.assertEqual(resolved["esempio"], ["a@x.it", "b@x.it"])
        self.assertEqual(resolved["vuoto"], ["a@x.it"])
        self.assertIn('to: "a@x.it"', text)
        self.assertIn('- group: "esempio"', text)
        self.assertNotIn('group: "vuoto"', text)
        self.assertIn('password: "${SMTP_PASSWORD}"', text)
        self.assertNotIn("insecure", text)

    def test_fallback_address(self):
        text, resolved = monitor.alerting_yaml(self.plan, {}, "from@x.it", True)
        self.assertEqual(resolved["(predefiniti)"], ["from@x.it"])
        self.assertIn("insecure: true", text)

    def test_gatus_key(self):
        self.assertEqual(monitor.gatus_key("homelab-edge", "Spazio su disco"), "homelab-edge_spazio-su-disco")
        self.assertEqual(monitor.gatus_key("immich", "Immich (foto)"), "immich_immich-(foto)")


if __name__ == "__main__":
    unittest.main()
