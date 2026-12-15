"""Exercise the guided setup on temporary files with synthetic engine responses."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import installation as wizard
from test_board import app
from test_security import check

INFO = {"ID": "demo-engine", "ServerVersion": "28.0.1", "SecurityOptions": [], "OSType": "linux"}


class WizardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(wizard, "ROOT", self.root))
        self.enterContext(patch.object(wizard, "ENV", self.root / ".env"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_diagnosis_checks_the_real_t3_project_directory(self):
        with patch.object(wizard.subprocess, "run", return_value=Mock(returncode=0)) as run:
            wizard.report_project_path({"AIDEV_PROJECT_GROUP": "demo"})
        self.assertEqual(run.call_args.args[0][-4:],
                         ["test", "/data/work-state/t3/projects", "-ef", "/data/projects/demo"])
        self.assertIn(str(self.root / "data/projects/demo"), wizard.sys.stdout.getvalue())

    def test_demo_setup_creates_two_stable_checkout_ids(self):
        seed = Path(__file__).resolve().parents[1] / "workspace" / "seed-demo.sh"
        projects = self.root / "projects"
        # A failed marker write after the first commit must not publish the checkout.
        failed = subprocess.run(["sh", seed, projects, self.root / "absent"], capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse((projects / "client_01/project_a").exists())
        ids = ["client_01/project_a", "client_02/project_b"]
        for expected in (ids, ids[1:], []):
            new = subprocess.check_output(["sh", seed, projects, self.root], text=True)
            self.assertEqual(new.split(), expected)
            entries = app.scan_catalog(projects)
            self.assertEqual([p["id"] for p in entries], ids)
            self.assertTrue(all(p["head"] for p in entries))
            # Simulate a restart after only the first registration was acknowledged.
            if expected:
                (self.root / (".pending-" + expected[0].split("/")[1])).unlink()
        self.assertIn("def wrap", (projects / "client_01/project_a/wrap.py").read_text())
        self.assertIn("Kunde 02", (projects / "client_02/project_b/README.md").read_text())

    def test_demo_update_preserves_legacy_paths(self):
        seed = Path(__file__).resolve().parents[1] / "workspace" / "seed-demo.sh"
        projects = self.root / "projects"
        for path in ("Kunde #1/Projekt A", "Kunde #2/Projekt B"):
            (projects / path / ".git").mkdir(parents=True)
        self.assertEqual(subprocess.check_output(["sh", seed, projects, self.root]), b"")
        self.assertEqual(sorted(p.name for p in projects.iterdir()), ["Kunde #1", "Kunde #2"])

    @unittest.skipUnless(shutil.which("node"), "Node required for the workspace adapter")
    def test_t3_repository_is_discovered_in_the_selected_host_group(self):
        projects = self.root / "host"
        projects.mkdir()
        profile = self.root / "profile"
        profile.mkdir()
        subprocess.run(["node", "--input-type=module", "-e",
                        "import {prepareProjects} from './workspace/project-folders.mjs';"
                        "prepareProjects(process.argv[1], process.argv[2], 'kunden');",
                        projects, profile], cwd=Path(__file__).resolve().parents[1], check=True)
        repo = profile / "projects" / "new-site"
        subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
        self.assertEqual([item["id"] for item in app.scan_catalog(projects)], ["kunden/new-site"])
        self.assertTrue(repo.samefile(projects / "kunden/new-site"))

    def test_existing_repositories_require_confirmation_and_skip_demo(self):
        repo = self.root / "data/projects/team/p01"
        # Match the installation's private folder permissions even under a group-writable umask.
        subprocess.run(["git", "init", "-q", repo], check=True)
        for path in (self.root / "data", *list(repo.parents)[:2], repo, repo / ".git"):
            path.chmod(0o700)
        with patch("builtins.input", return_value="n"), self.assertRaises(wizard.Problem):
            wizard.configure(INFO)
        self.assertFalse(wizard.ENV.exists())
        with patch.object(wizard, "check_name"), patch.object(wizard, "credentials", return_value=b"dummy"), \
                patch.object(wizard, "write_config"), patch("builtins.input", side_effect=["j", "", "", "", "", "j"]):
            values, ids = wizard.configure(INFO)
        self.assertEqual(ids, ["team/p01"])
        self.assertEqual(values["AIDEV_SEED_DEMO"], "0")
        self.assertNotIn("team/p01", str(values))
        with patch.object(wizard.subprocess, "run", return_value=Mock(stdout="1")) as run:
            wizard.import_projects(ids)
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), ids)
        self.assertFalse((repo / "README.md").exists())
        (repo.parent / "linked").symlink_to(repo)
        with self.assertRaises(wizard.Problem):
            wizard.project_candidates(fresh=True)
        self.assertEqual(wizard.project_candidates(), ids)

    def test_local_setup_creates_verifier_but_never_writes_password(self):
        secret = "synthetic-only-value"
        with patch.object(wizard, "check_name"), patch.object(wizard, "hidden", return_value=secret), \
                patch("builtins.input", side_effect=["", "", "", "", "a:b", "team-1", "j"]):
            values, ids = wizard.configure(INFO)
        self.assertEqual(ids, [])
        self.assertIn("AIDEV_LOCAL_USER=team-1\n", wizard.ENV.read_text())
        self.assertEqual(values["COMPOSE_FILE"], wizard.LOCAL_FILES)
        self.assertNotIn("COMPOSE_PROFILES", values)
        self.assertNotIn("AIDEV_T3_URL", values)
        self.assertNotEqual(values["AIDEV_LOCAL_PORT"], values["AIDEV_LOCAL_T3_PORT"])
        self.assertEqual(values["AIDEV_UID"], str(os.getuid()))
        self.assertNotIn(secret, wizard.ENV.read_text())
        self.assertEqual(wizard.ENV.stat().st_mode & 0o777, 0o600)
        saved = bytes.fromhex((self.root / "secrets/local_password").read_text())
        self.assertEqual(saved[16:], hashlib.pbkdf2_hmac("sha256", secret.encode(), saved[:16], 600000))
        self.assertNotIn(secret, wizard.sys.stdout.getvalue())

    def test_tailscale_setup_separates_key_from_environment(self):
        key = "tskey-auth-" + "synthetic-only"
        with patch.object(wizard, "check_name"), patch.object(wizard, "hidden", return_value=key), \
                patch("builtins.input", side_effect=["aidev-new", "../bad", "kunden", "n", "2", "demo.ts.net", "a@example.invalid", "j"]):
            values, ids = wizard.configure(INFO)
        self.assertEqual(ids, [])
        self.assertEqual(wizard.address(values), "https://aidev-new.demo.ts.net")
        self.assertEqual(values["AIDEV_PROJECT_GROUP"], "kunden")
        self.assertEqual(values["AIDEV_SEED_DEMO"], "0")
        self.assertEqual(values["COMPOSE_PROFILES"], "tailscale")
        self.assertNotIn("COMPOSE_FILE", values)
        self.assertNotIn(key, wizard.ENV.read_text())
        self.assertEqual((self.root / "secrets/ts_authkey").read_text().strip(), key)

    def test_cancel_before_credentials_and_reject_existing_target(self):
        with patch.object(wizard, "check_name"), patch.object(wizard, "hidden") as hidden, \
                patch("builtins.input", side_effect=["", "", "", "", "", "n"]), self.assertRaises(wizard.Problem):
            wizard.configure(INFO)
        hidden.assert_not_called()
        self.assertFalse(list(self.root.iterdir()))
        with patch.object(wizard, "output", return_value="existing-container"), self.assertRaises(wizard.Problem):
            wizard.check_name("demo")
        wizard.ENV.write_text("manual")
        with self.assertRaises(FileExistsError):
            wizard.write_config({}, ("local_password", "unused"))
        self.assertEqual(wizard.ENV.read_text(), "manual")
        self.assertFalse((self.root / "secrets/local_password").exists())
        with self.assertRaisesRegex(wizard.Problem, "Manuelle"):
            wizard.existing(INFO)
        wizard.ENV.write_text("AIDEV_ENGINE_ID=other")
        with self.assertRaisesRegex(wizard.Problem, "Andere Docker"):
            wizard.existing(INFO)

    def test_local_requires_modern_engine_and_empty_project_directory(self):
        with self.assertRaisesRegex(wizard.Problem, "28"):
            wizard.require_version({**INFO, "ServerVersion": "27.5"}, {"AIDEV_LOCAL_PORT": "8170"})
        (self.root / "data").symlink_to(self.root)
        with self.assertRaises(wizard.Problem):
            wizard.configure(INFO)

    def test_copied_setup_refuses_to_target_original_installation(self):
        values = wizard.settings(INFO["ID"], "demo", False, ports=["8170", "8171"])
        wizard.ENV.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
        with patch.object(wizard, "ROOT", self.root / "copy"), patch.object(wizard, "output") as run:
            with self.assertRaisesRegex(wizard.Problem, "Installationsordner"):
                wizard.existing(INFO)
            run.assert_not_called()

    def test_tailscale_requires_running_connection_and_matching_dns(self):
        values = wizard.settings("demo", "demo", False, login="a@example.invalid", tailnet="demo.ts.net")
        rows = [{"Service": s, "State": "running", "Health": "healthy"}
                for s in ("hub", "workspace", "tailscale", "timer")]
        for state, dns, message in (("NeedsLogin", "demo.demo.ts.net.", "verbunden"),
                                    ("Running", "other.demo.ts.net.", "Gerätenamen"),
                                    ("Running", "demo.demo.ts.net.", "")):
            status = {"BackendState": state, "Self": {"DNSName": dns}}
            with patch.object(wizard, "output", side_effect=[json.dumps(rows), json.dumps(status)]):
                result = wizard.ready(values)
                if message:
                    self.assertIn(message, result)
                else:
                    self.assertEqual(result, "")

    def test_timeout_and_missing_config_use_the_calling_shell(self):
        for caller, doctor, setup in (
                ("", "./doctor.sh", "./setup.sh"),
                ("1", r".\setup.ps1 -Distribution Ubuntu -Action doctor", r".\setup.ps1 -Distribution Ubuntu")):
            with self.subTest(caller=caller), patch.dict(os.environ, {"JOBRA_POWERSHELL": caller, "WSL_DISTRO_NAME": "Ubuntu"}):
                with patch.object(wizard, "ready", return_value="Hub startet."), patch("subprocess.run"), \
                        patch("time.monotonic", side_effect=[0, 181]), self.assertRaises(wizard.Problem) as error:
                    wizard.start({})
                self.assertIn(doctor, str(error.exception))
                with self.assertRaises(wizard.Problem) as missing:
                    wizard.existing(INFO)
                self.assertIn(setup, str(missing.exception))

    def test_tailscale_setup_adopts_actual_name_once_and_doctor_is_read_only(self):
        values = wizard.settings(INFO["ID"], "demo", False, login="a@example.invalid", tailnet="demo.ts.net")
        wizard.write_config(values, ("ts_authkey", "fixture"))
        with wizard.ENV.open("a") as stream:
            stream.write("# Keep this comment\n")
        original = wizard.ENV.read_bytes()
        status = json.dumps({"BackendState": "Running", "Self": {"DNSName": "demo-1.demo.ts.net."}})
        with patch.object(wizard, "output", return_value=status), patch("subprocess.run") as run, \
                patch.dict(os.environ, {"JOBRA_POWERSHELL": "1", "WSL_DISTRO_NAME": "Ubuntu"}):
            message = wizard.check_tailscale(values, sync_dns=False)
            self.assertIn("demo-1.demo.ts.net", message)
            self.assertIn("demo.demo.ts.net", message)
            self.assertIn(r".\setup.ps1 -Distribution Ubuntu", message)
            self.assertEqual(wizard.ENV.read_bytes(), original)
            run.assert_not_called()
            self.assertTrue(wizard.check_tailscale(values, sync_dns=True))
            self.assertEqual(wizard.check_tailscale(values, sync_dns=True), "")
            run.assert_called_once_with(["docker", "compose", "up", "-d", "--no-deps", "hub"], check=True)
        self.assertEqual(wizard.address(values), "https://demo-1.demo.ts.net")
        self.assertEqual(values["AIDEV_HUB_HOSTS"], "hub,demo-1.demo.ts.net")
        self.assertEqual(wizard.ENV.read_bytes(), original.replace(b"demo.demo.ts.net", b"demo-1.demo.ts.net"))
        self.assertEqual(wizard.ENV.stat().st_mode & 0o777, 0o600)

    def test_tailscale_never_adopts_untrusted_names_or_overwrites_custom_configuration(self):
        values = wizard.settings(INFO["ID"], "demo", False, login="a@example.invalid", tailnet="demo.ts.net")
        wizard.write_config(values, ("ts_authkey", "fixture"))
        original = wizard.ENV.read_bytes()
        with patch.object(wizard, "output") as status, patch("subprocess.run") as run:
            for dns in ("", None, "bad\nHOST=x.demo.ts.net", "demo.other.ts.net.", "demo-1.demo.ts.net."):
                status.return_value = json.dumps({"BackendState": "Running", "Self": {"DNSName": dns}})
                if dns == "demo.other.ts.net.":
                    with self.assertRaisesRegex(wizard.Problem, "Tailnet"):
                        wizard.check_tailscale(values, sync_dns=True)
                elif dns == "demo-1.demo.ts.net.":
                    with self.assertRaisesRegex(wizard.Problem, "Konfiguration"):
                        wizard.check_tailscale({**values, "AIDEV_HUB_HOSTS": "hub,extra"}, sync_dns=True)
                else:
                    self.assertIn("MagicDNS", wizard.check_tailscale(values, sync_dns=True))
                self.assertEqual(wizard.ENV.read_bytes(), original)
            run.assert_not_called()

    def test_diagnostics_require_correct_running_services_and_challenge(self):
        values = wizard.settings("demo", "demo", False, ports=["8170", "8171"])
        rows = [{"Service": s, "State": "running", "Health": "healthy"}
                for s in ("hub", "workspace", "local-access", "timer")]
        with patch.object(wizard, "output") as output, patch("http.client.HTTPConnection") as client:
            output.return_value = json.dumps(rows[:-1])
            self.assertIn("timer", wizard.ready(values))
            output.return_value = "\n".join(map(json.dumps, rows))
            hub, t3 = Mock(), Mock()
            client.side_effect = lambda host, port, timeout: {8170: hub, 8171: t3}[port]
            response = hub.getresponse.return_value
            t3.getresponse.return_value.status = 200
            response.status = 200
            self.assertTrue(wizard.ready(values))
            response.status = 401
            response.getheader.return_value = "Basic test"
            self.assertEqual(wizard.ready(values), "")
            t3.request.assert_called_with("GET", "/welcome", headers={"Host": "t3.localhost:8171"})
            t3.getresponse.return_value.status = 421
            self.assertIn("t3.localhost", wizard.ready(values))


class LocalAccessTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("docker"), "Requires offline Compose CLI")
    def test_resolved_profiles_and_closed_host_ports(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": os.environ["PATH"], "DOCKER_HOST": "unix:///unused.sock"}
            if subprocess.run(["docker", "compose", "version"], env=env, capture_output=True).returncode:
                self.skipTest("Compose not installed")
            for opts in (dict(ports=["8170", "8171"]), dict(ports=["8200", "8201"]),
                         dict(login="p@example.invalid", tailnet="demo.ts.net")):
                values = wizard.settings(INFO["ID"], "aidev-demo", True, **opts)
                if values.get("AIDEV_LOCAL_T3_PORT") == "8201":
                    values["AIDEV_PROJECT_GROUP"] = "kunden"
                    # Earlier setup versions pinned the browser URL in .env.
                    values["AIDEV_T3_URL"] = "http://127.0.0.1:8201"
                path = Path(home) / "settings"
                path.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
                stack = json.loads(subprocess.check_output(
                    ["docker", "compose", "--env-file", str(path), "config", "--format", "json"],
                    env=env, cwd=wizard.ROOT))
                self.assertEqual(check.violations(stack), [])
                services = stack["services"]
                self.assertEqual(services["workspace"]["environment"]["AIDEV_PROJECT_GROUP"],
                                 values.get("AIDEV_PROJECT_GROUP", "projekte"))
                self.assertEqual(set(services), {"hub", "timer", "workspace", "local-access" if "ports" in opts else "tailscale"})
                if "ports" not in opts:
                    self.assertEqual(services["hub"]["environment"]["HUB_T3_URL"], "https://aidev-demo.demo.ts.net:8443")
                    continue
                hub_env = services["hub"]["environment"]
                self.assertEqual(hub_env["HUB_T3_URL"], "http://t3.localhost:" + opts["ports"][1])
                valid = hub_env["HUB_T3_URL"]
                hub_env["HUB_T3_URL"] = valid.replace("t3.localhost", "127.0.0.1")
                self.assertTrue(check.violations(stack))
                hub_env["HUB_T3_URL"] = valid
                self.assertEqual(set(stack["secrets"]), {"hub_internal_token", "local_password"})
                for target in ("hub", "workspace", "timer"):
                    self.assertFalse(services[target].get("ports"))
                gateway = services["local-access"]
                self.assertEqual({p["host_ip"] for p in gateway["ports"]}, {"127.0.0.1"})
                services["tailscale"] = {}
                self.assertTrue(check.violations(stack))
                del services["tailscale"]
                gateway["ports"][0]["host_ip"] = "0.0.0.0"
                self.assertTrue(check.violations(stack))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.env = dict(HUB_PROJECTS_DIR=temp.name, HUB_STATE_DIR=temp.name, HUB_DISPATCHER="t3",
                        HUB_ALLOWED_HOSTS="hub,127.0.0.1", HUB_T3_URL="http://t3.localhost:8171",
                        HUB_LOCAL_ORIGIN="http://127.0.0.1:8170", HUB_PAIRING="1")
        self.cfg = app.load_config(self.env)

    def test_no_http_fallback_on_remote_or_shared_access(self):
        for change in ({"HUB_LOCAL_ORIGIN": ""}, {"HUB_ALLOWED_USERS": "p@example.invalid"},
                       {"HUB_T3_URL": "http://127.0.0.1:8171"}, {"HUB_T3_URL": "http://t3.localhost:8170"},
                       {"HUB_T3_URL": "http://other.localhost:8171"}, {"HUB_T3_URL": "http://t3.localhost:65536"},
                       {"HUB_T3_URL": "http://other.invalid:8171"}, {"HUB_T3_URL": self.cfg["local"]}):
            with self.assertRaises(app.ConfigError):
                app.load_config({**self.env, **change})

    @patch("app.socket.gethostbyname", return_value="192.0.2.1")
    def test_local_ingress_and_origin_are_both_required(self, resolve):
        host = "127.0.0.1:8170"
        headers = {"content-type": "application/json", "origin": self.cfg["local"]}
        for peer, authority in (("127.0.0.1", host), ("192.0.2.1", "hub"), ("192.0.2.1", "127.0.0.1:99")):
            self.assertEqual(app.handle(self.cfg, "GET", "/api/config", authority, 1, peer=peer)[0], 403)
        self.assertTrue(app.handle(self.cfg, "GET", "/api/config", host, 1, peer="192.0.2.1")[1]["pairing"])
        for origin in ("", self.cfg["t3_url"], "https://demo.example.ts.net"):
            for route in ("/api/pair", "/api/tasks"):
                self.assertEqual(app.handle(self.cfg, "POST", route, host, 1, {**headers, "origin": origin},
                                            b"{}", peer="192.0.2.1")[0], 403)
        self.assertEqual(app.handle(self.cfg, "POST", "/api/first-project", host, 1, headers,
                                    b"{}", peer="192.0.2.1")[0], 405)
        resolve.assert_called_with("local-access")
