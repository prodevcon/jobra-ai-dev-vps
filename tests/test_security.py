"""Verify Compose isolation, managed template bounds, Hub access control and artifact boundaries."""
import base64
from contextlib import closing
import gzip
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

try:
    import yaml
except ImportError:
    yaml = None

from test_board import Base, ORIGIN, app, tasks

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("check_compose", ROOT / "scripts/check-compose.py")
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)

REPO = "/srv/repo"
IMAGE = "/data/work-state/t3/userdata/providers/antigravity/" + "a" * 64 + "/antigravity-acp/brain/" + "b" * 36 + "/design.jpg"
PAGE = "/data/work-state/t3/worktrees/Project A/work/index.html"


def cfg(**extra):
    return {"name": "t", "services": {}, **extra}


def project_mount(read_only, repo=REPO):
    return {"type": "bind", "source": repo + "/data/projects", "target": "/data/projects",
            "read_only": read_only, "bind": {"create_host_path": False}}


class ComposeAndTemplateSecurityTest(unittest.TestCase):
    def test_compose_isolation(self):
        safe = {"volumes": [{"type": "volume", "source": "v", "target": "/d"}],
                "ports": [{"published": "8080", "host_ip": "127.0.0.1"}]}
        self.assertEqual(check.violations(cfg(services={"s": safe})), [])
        for change in ({"privileged": True}, {"network_mode": "host"},
                       {"ports": [{"published": "80", "host_ip": ""}]},
                       {"volumes": [{"type": "bind", "source": "/tmp", "target": "/d"}]},
                       {"volumes": [{"type": "volume", "source": "v", "target": "/var/run/docker.sock"}]}):
            with self.subTest(change=change):
                self.assertTrue(check.violations(cfg(services={"s": {**safe, **change}})))

        # Project mounts: exact path, RO on hub, RW on workspace, forbidden on other services.
        for name, ro in (("workspace", False), ("hub", True)):
            mount = project_mount(ro)
            svc = {"read_only": True, "volumes": [mount]}
            self.assertFalse(check.violations(cfg(services={name: svc}), REPO))
            resolved_v2 = {**svc, "volumes": [{**mount, "bind": {}}]}
            self.assertFalse(check.violations(cfg(services={name: resolved_v2}), REPO))
            for change in ({"read_only": not ro}, {"source": REPO + "/secrets"},
                           {"type": "volume", "source": "projects"}, {"bind": {"create_host_path": True}},
                           {"bind": None}, {"bind": {"propagation": "shared"}}):
                self.assertTrue(check.violations(cfg(services={name: {**svc, "volumes": [{**mount, **change}]}}), REPO))
            self.assertTrue(check.violations(cfg(services={"timer": svc}), REPO))

        # Symlinked project root or parent must be denied without touching the target.
        for part in ("data", "data/projects"):
            with tempfile.TemporaryDirectory() as repo:
                target = Path(repo) / "elsewhere"
                target.mkdir()
                link = Path(repo) / part
                link.parent.mkdir(exist_ok=True)
                link.symlink_to(target)
                svc = {"read_only": True, "volumes": [project_mount(False, repo)]}
                self.assertTrue(check.violations(cfg(services={"workspace": svc}), repo))

        # File-backed secrets/configs, project-scoped resources, sandbox and network separation.
        self.assertEqual(check.violations(cfg(secrets={"k": {"file": f"{REPO}/secrets/k"}},
                                              configs={"s": {"file": f"{REPO}/config/s.json"}}), REPO), [])
        for bad in (cfg(secrets={"k": {"file": f"{REPO}/secrets/../.env"}}),
                    cfg(secrets={"k": {"external": True}}),
                    cfg(configs={"s": {"file": "/etc/passwd"}}),
                    cfg(volumes={"data": {"name": "other_data"}}),
                    cfg(networks={"net": {"name": "t_net", "external": True}})):
            self.assertTrue(check.violations(bad, REPO))

        env = {"HUB_ALLOWED_USERS": "person@example.invalid"}
        services = {
            "tailscale": {},
            "hub": {"read_only": True, "environment": env, "networks": {"internal": None},
                    "volumes": [project_mount(True)]},
            "workspace": {"read_only": True, "networks": {"egress": None}, "volumes": [project_mount(False)],
                          "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true",
                          "apparmor=aidev-workspace-v1", "seccomp=./config/sandbox/seccomp.json"]},
        }
        self.assertFalse(check.violations(cfg(services=services), REPO))
        services["workspace"]["networks"]["internal"] = None
        self.assertTrue(check.violations(cfg(services=services), REPO))
        del services["workspace"]["networks"]["internal"]
        services["tailscale"]["environment"] = {"TS_OUTBOUND_HTTP_PROXY_LISTEN": ":1056"}
        self.assertTrue(check.violations(cfg(services=services), REPO))
        services["tailscale"]["environment"] = {}
        env["HUB_ALLOWED_USERS"] = " , "
        self.assertTrue(check.violations(cfg(services=services), REPO))

        # Local UI override is allowed only for a read-only hub with --local-ui.
        dev_mount = {"type": "bind", "source": REPO + "/hub/static", "target": "/app/static", "read_only": True}
        hub = {"read_only": True, "environment": {"HUB_UI_DEV": "1"}, "volumes": [project_mount(True), dev_mount]}
        self.assertTrue(check.violations(cfg(services={"hub": hub}), REPO))
        self.assertFalse(check.violations(cfg(services={"hub": hub}), REPO, local_ui=True))
        hub["volumes"] = [project_mount(True), {**dev_mount, "read_only": False}]
        self.assertTrue(check.violations(cfg(services={"hub": hub}), REPO, local_ui=True))

    @unittest.skipUnless(os.getuid() and os.getgid(), "requires an unprivileged Linux account")
    def test_prepare_projects(self):
        args = {"AIDEV_UID": str(os.getuid()), "AIDEV_GID": str(os.getgid())}
        stack = cfg(services={name: {"build": {"args": args}} for name in ("hub", "timer", "workspace")})
        with tempfile.TemporaryDirectory() as repo:
            path = Path(repo) / "data/projects"
            check.prepare_projects(stack, repo)
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            (path / "existing").write_text("original")
            check.prepare_projects(stack, repo)
            self.assertEqual((path / "existing").read_text(), "original")
            path.chmod(0o777)
            with self.assertRaises(ValueError):
                check.prepare_projects(stack, repo)
            path.chmod(0o700)
            args["AIDEV_UID"] = "0"
            with self.assertRaises(ValueError):
                check.prepare_projects(stack, repo)

    @unittest.skipIf(yaml is None, "PyYAML required for managed deployment")
    def test_managed_template(self):
        # Local compose keeps pairing opt-in.
        local = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
        self.assertEqual(local["hub"]["environment"]["HUB_PAIRING"], "${AIDEV_PAIRING:-0}")
        self.assertEqual(local["workspace"]["environment"]["AIDEV_PAIRING"], "${AIDEV_PAIRING:-0}")

        content = runpy.run_path(str(ROOT / "scripts/render-managed.py"))["render"]()
        self.assertLessEqual(len(content.encode()), 8192)
        stack = yaml.safe_load(content)
        services = stack["services"]
        self.assertEqual(set(services), {"hub", "timer", "workspace", "tailscale"})
        self.assertNotIn("configs", stack)
        self.assertNotIn("secrets", stack)
        self.assertTrue(set(services["workspace"]["networks"]).isdisjoint(services["hub"]["networks"]))
        self.assertNotIn("hub-auth", str(services["workspace"]))
        for stack_services in (local, services):
            self.assertIn("task-files:/data/task-files", stack_services["hub"]["volumes"])
            self.assertIn("task-files:/data/task-files:ro", stack_services["workspace"]["volumes"])
        self.assertIn(":?", services["hub"]["environment"]["HUB_ALLOWED_USERS"])
        for name, svc in services.items():
            self.assertTrue(svc["read_only"])
            self.assertFalse({"build", "ports", "secrets", "configs", "profiles"} & set(svc))
            self.assertIn(":?", svc["image"])
            self.assertEqual("AIDEV_ENROLL_KEY" in str(svc), name == "tailscale")
            binds = [m for m in svc["volumes"] if isinstance(m, dict)]
            expected = {"type": "bind", "source": "./data/projects", "target": "/data/projects",
                        "bind": {"create_host_path": False}}
            if name == "hub":
                expected["read_only"] = True
            self.assertEqual(binds, [expected] if name in ("hub", "workspace") else [])


class HubSecurityTest(Base):
    def test_hub_access_and_csrf(self):
        with self.assertRaisesRegex(app.ConfigError, "HUB_PROJECTS_DIR"):
            app.load_config({})
        self.assertEqual(app.handle(self.cfg, "GET", "/api/health", "evil", 1)[0], 421)
        self.assertEqual(app.handle(self.cfg, "POST", "/api/health", "hub", 1)[0], 405)
        self.assertEqual(app.handle(self.cfg, "GET", "/static/../app.py", "hub", 1)[0], 404)

        # Brand injection is HTML-escaped and CSP disallows inline scripts.
        self.cfg["brand"] = "<b>x</b>"
        page = app.handle(self.cfg, "GET", "/", "hub", 1)[1][0]
        self.assertIn(b"&lt;b&gt;x&lt;/b&gt;", page)
        self.assertIn("script-src 'self'", app.SECURITY_HEADERS["Content-Security-Policy"])

        # CSRF, content-type and body limit on browser writes.
        payload = {"action": "create", "project": "G1/p01", "prompt": "x"}
        self.assertEqual(self.post("/api/tasks", payload, {**ORIGIN, "origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post("/api/tasks", payload, {**ORIGIN, "sec-fetch-site": "cross-site"})[0], 403)
        self.assertEqual(self.post("/api/tasks", payload, {k: v for k, v in ORIGIN.items() if k != "origin"})[0], 403)
        self.assertEqual(self.post("/api/tasks", payload, {**ORIGIN, "content-type": "text/plain"})[0], 415)
        big = app.handle(self.cfg, "POST", "/api/tasks", "hub", 1, ORIGIN, b"{" + b" " * app.MAX_BODY + b"}")
        self.assertEqual(big[0], 413)

        # Tailscale login header is trusted only from the resolved tailscale container IP.
        self.assertEqual(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1, peer="192.0.2.1")[0], 403)
        self.cfg["users"] = {"person@example.invalid"}
        with patch("app.socket.gethostbyname", return_value="192.0.2.1"):
            self.assertEqual(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1, {}, peer="192.0.2.1")[0], 403)
            self.assertEqual(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1,
                                        {"tailscale-user-login": "other@example.invalid"}, peer="192.0.2.1")[0], 403)
            self.assertEqual(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1,
                                        {"tailscale-user-login": "person@example.invalid"}, peer="192.0.2.2")[0], 403)
            self.assertEqual(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1,
                                        {"tailscale-user-login": "person@example.invalid"}, peer="192.0.2.1")[0], 200)
        with patch("app.socket.gethostbyname", side_effect=OSError):
            self.assertEqual(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1,
                                        {"tailscale-user-login": "person@example.invalid"}, peer="192.0.2.1")[0], 403)
        self.assertEqual(app.handle(self.cfg, "GET", "/api/health", "hub", 1, peer="192.0.2.9")[0], 200)

        # Internal API requires the configured bearer token.
        self.assertEqual(self.post("/internal/tick", {}, {"content-type": "application/json"})[0], 403)
        self.assertEqual(self.post("/internal/tick", {}, {"content-type": "application/json",
                                                         "authorization": "Bearer " + "x" * 40})[0], 403)
        self.assertEqual(self.internal("tick")[0], 200)
        self.cfg["token_file"] = ""
        self.assertEqual(self.internal("tick")[0], 403)

    def test_pairing_guard(self):
        host, login = "test.example.ts.net", "person@example.invalid"
        self.cfg.update(hosts={host}, t3_url=f"https://{host}:8443", users={login}, pairing=True)
        headers = {**ORIGIN, "origin": "https://" + host, "tailscale-user-login": login}

        def post(**overrides):
            return app.handle(self.cfg, "POST", "/api/pair", host, 1, {**headers, **overrides},
                              b"{}", peer="192.0.2.1")[0]

        with patch("app.socket.gethostbyname", return_value="192.0.2.1"), patch("app.socket.socket") as sock:
            self.assertEqual(post(origin="https://" + host + ":8443"), 403)
            self.assertEqual(post(**{"tailscale-user-login": "other@example.invalid"}), 403)
            self.cfg["users"].add("second@example.invalid")
            self.assertEqual(post(), 403)
            self.cfg["users"] = {login}
            sock.assert_not_called()
            stream = sock.return_value.__enter__.return_value.makefile.return_value.__enter__.return_value
            stream.read.return_value = b"invalid token!"
            self.assertEqual(post(), 503)
            stream.read.return_value = b"t" * 40
            self.assertEqual(post(), 200)
            self.cfg["pairing"] = False
            self.assertEqual(post(), 403)

    def test_catalog_and_git_head(self):
        os.makedirs(os.path.join(self.base, "G1", "plain"))
        os.symlink(os.path.join(self.base, "G1", "p01"), os.path.join(self.base, "G1", "link"))
        r1 = Path(self.base, "G1", "p01")
        r2 = Path(self.base, "G2", "p02")
        # Exercise both packed refs and detached HEAD alongside loose refs.
        subprocess.run(["git", "-C", r2, "pack-refs", "--all"], check=True)
        head1 = subprocess.run(["git", "-C", r1, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["git", "-C", r1, "checkout", "-q", "--detach", head1], check=True)
        (r1 / ".gitignore").write_text("ignored.txt\n")
        (r1 / "tracked.py").write_text("x")
        os.utime(r1 / ".gitignore", (10, 10))
        os.utime(r1 / "tracked.py", (20, 20))
        subprocess.run(["git", "-C", r1, "add", "."], check=True)
        (r1 / "ignored.txt").write_text("ignore")
        os.utime(r1 / "ignored.txt", (90, 90))
        (r1 / "build").mkdir()
        (r1 / "build/out.js").write_text("skip")
        os.utime(r1 / "build/out.js", (80, 80))

        entries = app.scan_catalog(self.base)
        self.assertEqual([e["id"] for e in entries], ["G1/p01", "G2/p02"])
        self.assertEqual(entries[0]["head"], head1[:7])
        self.assertEqual(entries[0]["changedAt"], 20000)
        self.assertEqual(tasks.git_head(str(r2)),
                         subprocess.run(["git", "-C", r2, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip())

    def test_hub_serves_javascript_modules_with_script_mime(self):
        # A missing module or a wrong MIME type prevents the entire entry point from loading.
        page = app.handle(self.cfg, "GET", "/", "hub", 1)[1][0]
        self.assertIn(b'<script type="module" src="/static/app.js">', page)
        root = Path(app.STATIC_DIR)
        for path in root.rglob("*.js"):
            route = "/static/" + path.relative_to(root).as_posix()
            with self.subTest(route=route):
                status, result = app.handle(self.cfg, "GET", route, "hub", 1)
                self.assertEqual(status, 200)
                self.assertEqual(result[1].split(";")[0], "text/javascript")

    def test_http_etag_gzip_and_keepalive(self):
        directory = Path(self.tmp.name, "inputs")
        directory.mkdir()
        cfg = {**self.cfg, "port": 0, "attachments": str(directory)}
        server = app._make_server(cfg, 1, host="127.0.0.1")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            try:
                conn.request("GET", "/static/style.css", headers={"Host": "hub", "Accept-Encoding": "gzip"})
                res = conn.getresponse()
                body = res.read()
                self.assertEqual((res.status, res.getheader("Content-Encoding")), (200, "gzip"))
                self.assertEqual(gzip.decompress(body), Path(app.STATIC_DIR, "style.css").read_bytes())
                sock = conn.sock
                conn.request("GET", "/static/style.css", headers={"Host": "hub", "If-None-Match": res.getheader("ETag")})
                res2 = conn.getresponse()
                self.assertEqual((res2.status, res2.read()), (304, b""))
                self.assertIs(conn.sock, sock)

                conn.request("GET", "/api/tasks", headers={"Host": "hub"})
                res3 = conn.getresponse()
                res3.read()
                self.assertEqual((res3.status, res3.getheader("Cache-Control")), (200, "no-store"))
                conn.request("GET", "/api/tasks", headers={"Host": "hub", "If-None-Match": res3.getheader("ETag")})
                res4 = conn.getresponse()
                self.assertEqual((res4.status, res4.getheader("Cache-Control"), res4.read()), (304, "no-store", b""))
                # A concurrent update must never label an older snapshot with a newer tag.
                for expected, headers in [(304, {"If-None-Match": '"old"'}), (200, {})]:
                    with patch.object(app, "_board_etag", side_effect=['"old"', '"new"']):
                        conn.request("GET", "/api/tasks", headers={"Host": "hub", **headers})
                        changed = conn.getresponse()
                        changed.read()
                        self.assertEqual(changed.status, expected)
                        self.assertEqual(changed.getheader("ETag"), '"old"' if expected == 304 else None)
                # The normal JSON cap must not truncate a larger binary upload.
                data = b"x" * (app.MAX_BODY + 1)
                action = dict(action="create", project="G1/p01", prompt="Test",
                              uploads=[dict(name="Test.txt", size=len(data))])
                conn.request("POST", "/api/tasks", body=json.dumps(action).encode() + b"\n" + data,
                             headers={**ORIGIN, "Host": "hub", "content-type": app.UPLOAD_TYPE})
                upload = conn.getresponse()
                self.assertEqual(upload.status, 200, upload.read())
                self.assertEqual(next(directory.iterdir()).read_bytes(), data)
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()


class ArtifactBoundaryTest(Base):
    env = {"HUB_DISPATCHER": "t3"}

    def test_artifact_read_boundary(self):
        live = self.cfg["dispatcher"]
        live.rpc = Mock(return_value={**tasks.load_catalog(), "providers": [], "inventory": [], "environmentId": "local"})
        live.refresh()
        live._projects("local", {"G1/p01": {}})
        self.act(action="create", project="G1/p01", prompt="[Private](/data/projects/G1/p01/private.txt)")
        thread = "hub-" + "a" * 32
        with closing(tasks.connect(self.cfg["db"])) as db, db:
            encoded = PAGE.replace(" ", "%20")
            tasks.update(db, 1, thread_id=thread, summary=f"[Page](file://{encoded})",
                         review_result=f"[Review]({encoded}:128)")
            db.execute("INSERT INTO thread_links(task_id,environment,thread_id) VALUES(1,'local',?)", (thread,))
            tasks.event(db, 1, "Agent", "result", f"![Image](file://{IMAGE})")
            tasks.event(db, 1, "Board", "message", "[Private](/data/projects/G1/p01/private.txt)")
        contents = b"<script>alert(1)</script>"
        live.rpc = Mock(return_value={"base64": base64.b64encode(contents).decode()})
        card = self.task()
        url = card["files"][0]["url"]
        self.assertEqual([f["name"] for f in card["files"]], ["index.html", "design.jpg"])
        self.assertNotIn(IMAGE, str(card))

        # Old direct links must show source too, even with the sandbox in place.
        for suffix, mime in (("", "text/plain"), ("/source", "text/plain"), ("/download", "application/octet-stream")):
            status, file_obj = app.handle(self.cfg, "GET", url + suffix, "hub", 1)
            self.assertEqual((status, file_obj.data), (200, contents))
            handler = Mock(command="GET")
            file_obj.send(handler, app.SECURITY_HEADERS)
            headers = dict(call.args for call in handler.send_header.call_args_list)
            self.assertIn(mime, headers["Content-Type"])
            self.assertIn("sandbox;", headers["Content-Security-Policy"])
            self.assertNotIn("allow-scripts", headers["Content-Security-Policy"])
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Cache-Control"], "no-store")

        # Prompt-only references, cross-task IDs, traversal, cross-site and wrong env are denied.
        live.rpc.reset_mock()
        private_key = hashlib.sha256(b"/data/projects/G1/p01/private.txt").hexdigest()[:32]
        for path in (url.replace("/1/", "/2/"), "/api/tasks/1/files/" + private_key, "/api/tasks/1/files/../../secret"):
            self.assertEqual(app.handle(self.cfg, "GET", path, "hub", 1)[0], 404)
        self.assertEqual(app.handle(self.cfg, "GET", url, "hub", 1, peer="192.0.2.2")[0], 403)
        self.assertEqual(app.handle(self.cfg, "GET", url, "hub", 1, headers={"sec-fetch-site": "cross-site"})[0], 403)
        live.catalog["environmentId"] = "different"
        self.assertEqual(app.handle(self.cfg, "GET", url, "hub", 1)[0], 404)
        live.rpc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
