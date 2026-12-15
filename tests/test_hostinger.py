"""Exercise the managed deployment with synthetic settings and no Docker daemon or API."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, call, patch

try:
    import yaml
except ImportError:
    yaml = None
else:
    from scripts import hostinger as host


@unittest.skipIf(yaml is None, "PyYAML required for managed deployment")
class HostingerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.example = host.ROOT / ".env.hostinger.example"
        self.cfg = host.read_config(self.example, dry_run=True)
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))

    def containers(self):
        """Return Docker Compose v2 names with the health checks from the template."""
        names = host.image_names(self.cfg)
        names["timer"] = names["hub"]
        return [{"name": f"{self.cfg['AIDEV_INSTANCE']}-{s}-1", "image": image, "state": "running",
                 "health": "" if s == "timer" else "healthy"} for s, image in names.items()]

    def test_cli_dry_runs_need_no_token_or_docker(self):
        for script, mode in (("build-images", "--push"), ("deploy-hostinger", "--create"),
                             ("deploy-hostinger", "--update"), ("deploy-hostinger", "--status")):
            result = subprocess.run(
                [host.ROOT / f"scripts/{script}.sh", "--config", self.example, "--dry-run", mode],
                env={"PATH": os.environ["PATH"], "HOME": str(self.root), "DOCKER_HOST": "tcp://invalid"},
                cwd=self.root, capture_output=True, text=True, check=True)
            for image in host.image_names(self.cfg).values():
                self.assertIn(image, result.stdout)
        with self.assertRaisesRegex(ValueError, "Beispielwerte"):
            host.read_config(self.example, dry_run=False)

    def test_invalid_config_cannot_execute_or_redirect(self):
        path = self.root / "settings"
        for extra in ("AIDEV_TAG=duplicate", "HOSTINGER_TOKEN=test", "API_URL=https://example.invalid"):
            path.write_text(self.example.read_text() + "\n" + extra)
            with self.assertRaises(ValueError):
                host.read_config(path, True)
        for key, value in (("AIDEV_UID", "0"), ("AIDEV_GID", "-1"), ("AIDEV_TAG", "$(id)"),
                           ("AIDEV_INSTANCE", "../other"), ("AIDEV_HUB_USERS", "a@a.invalid,b@b.invalid"),
                           ("AIDEV_FQDN", "other.example.ts.net"), ("AIDEV_REGISTRY", "user:pass@a.invalid/b")):
            path.write_text("\n".join(f"{k}={v}" for k, v in {**self.cfg, key: value}.items()))
            with self.subTest(key=key), self.assertRaises(ValueError):
                host.read_config(path, True)

    def test_build_commands_and_push_order(self):
        cfg = dict(self.cfg, AIDEV_UID="1234", AIDEV_GID="2345", AIDEV_PLATFORM="linux/arm64")
        with patch.object(host.subprocess, "check_output", return_value="unix:///unused"), \
                patch.object(host.subprocess, "run") as run:
            host.build(cfg, push=True, dry_run=False)
            commands = [c.args[0] for c in run.call_args_list]
            self.assertEqual([c[1] for c in commands], ["build"] * 3 + ["push"] * 3)
            for cmd, image, push in zip(commands, host.image_names(cfg).values(), commands[3:]):
                self.assertIn(image, cmd)
                self.assertIn("linux/arm64", cmd)
                self.assertEqual(push, ["docker", "push", image])
            for cmd in commands[:2]:
                self.assertIn("AIDEV_UID=1234", cmd)
                self.assertIn("AIDEV_GID=2345", cmd)
            base = yaml.safe_load((host.ROOT / "compose.yaml").read_text())["services"]["tailscale"]
            self.assertIn("TAILSCALE_IMAGE=" + base["build"]["args"]["TAILSCALE_IMAGE"], commands[2])
            run.reset_mock()
            run.side_effect = [None, subprocess.CalledProcessError(1, "docker")]
            with self.assertRaises(subprocess.CalledProcessError):
                host.build(cfg, push=True, dry_run=False)
            self.assertEqual(run.call_count, 2)

    def test_build_cli_defaults_to_local_builds_and_rejects_remote_docker(self):
        path = self.root / "settings"
        path.write_text(self.example.read_text().replace("registry.example.invalid", "registry.example.org"))
        docker = self.root / "docker"
        docker.write_text('#!/bin/sh\necho "$1" >> "$HOME/calls"\n')
        docker.chmod(0o700)
        env = dict(HOME=str(self.root), PATH=f"{self.root}:{os.environ['PATH']}", DOCKER_HOST="tcp://invalid")
        args = [host.ROOT / "scripts/build-images.sh", "--config", path]
        self.assertNotEqual(subprocess.run(args, env=env, capture_output=True).returncode, 0)
        self.assertFalse((self.root / "calls").exists())
        env["DOCKER_HOST"] = "unix:///unused.sock"
        subprocess.run(args, env=env, capture_output=True, check=True)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["build"] * 3)

    def test_first_install_and_key_removal(self):
        for create in (True, False):
            p = host.project_payload(self.cfg, create)
            self.assertLessEqual(len(p["content"].encode()), 8192)
            self.assertNotIn("AIDEV_ENROLL_KEY", str(p))
            self.assertNotIn("HOSTINGER_", str(p))
            services = yaml.safe_load(p["content"])["services"]
            for service, item in services.items():
                self.assertFalse({"ports", "build", "secrets", "configs"} & item.keys())
                mounts = [v for v in item["volumes"] if isinstance(v, dict)]
                for m in mounts:
                    self.assertFalse(m["bind"]["create_host_path"])
                if service in ("hub", "workspace"):
                    self.assertEqual(mounts[0]["source"], "/srv/aidev/aidev-demo/data/projects")
                    self.assertEqual(mounts[0].get("read_only", False), service == "hub")
                elif service == "tailscale" and create:
                    self.assertEqual(mounts[0]["source"], "/srv/aidev/aidev-demo/secrets/ts_authkey")
                    self.assertTrue(mounts[0]["read_only"])
                    self.assertEqual(item["environment"]["TS_AUTHKEY"], "file:" + mounts[0]["target"])
                else:
                    self.assertFalse(mounts)
                    self.assertNotIn("TS_AUTHKEY", item["environment"])

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose CLI not installed")
    def test_compose_interpolation_offline(self):
        env = dict(HOME=str(self.root), PATH=os.environ["PATH"], DOCKER_HOST="unix:///unused.sock")
        if subprocess.run(["docker", "compose", "version"], env=env, capture_output=True).returncode:
            self.skipTest("Docker Compose plugin not installed")
        for create in (True, False):
            p = host.project_payload(self.cfg, create)
            (self.root / "compose.yaml").write_text(p["content"])
            (self.root / ".env").write_text(p["environment"])
            stack = json.loads(subprocess.check_output(
                ["docker", "compose", "config", "--format", "json"], cwd=self.root, env=env))
            self.assertEqual(stack["name"], p["project_name"])
            services = stack["services"]
            for service, image in host.image_names(self.cfg).items():
                self.assertEqual(services[service]["image"], image)
            self.assertEqual(services["timer"]["image"], services["hub"]["image"])
            self.assertIn("seccomp=/srv/aidev/aidev-demo/seccomp.json", services["workspace"]["security_opt"])
            self.assertEqual(services["hub"]["environment"]["HUB_T3_URL"], "https://aidev-demo.example.ts.net:8443")

    def test_no_overwrite_or_implicit_create(self):
        old = host.project_payload(self.cfg, True)
        moved = old["content"].replace("aidev-demo/data/projects", "aidev-demo/data/projects-old", 1)
        for mode, reply in (("create", [{"name": old["project_name"]}]), ("create", [{}]),
                            ("update", {}), ("update", dict(old, content="other")),
                            ("update", dict(old, content=moved)),
                            ("update", dict(old, environment=old["environment"].replace("UID=1000", "UID=1")))):
            api = Mock(return_value=reply)
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                host.deploy(api, self.cfg, mode)
            self.assertEqual(api.call_count, 1)
            self.assertEqual(len(api.call_args.args), 1)

    @patch("time.sleep")
    def test_create_and_update_wait_for_action_and_new_images(self, sleep):
        for mode in ("create", "update"):
            before = [] if mode == "create" else host.project_payload(self.cfg, True)
            stale = self.containers()
            stale[0]["image"] = "old"
            api = Mock(side_effect=[before, {"id": 7}, {"id": 7, "state": "started"},
                                    {"id": 7, "state": "success"}, stale, self.containers()])
            self.assertTrue(host.deploy(api, self.cfg, mode))
            self.assertEqual(api.call_args_list, [
                call("docker" if mode == "create" else "docker/aidev-demo"),
                call("docker", host.project_payload(self.cfg, mode == "create")),
                call("actions/7"), call("actions/7"),
                call("docker/aidev-demo/containers"), call("docker/aidev-demo/containers")])
        self.assertEqual(sleep.call_count, 4)

    def test_status_is_read_only_and_requires_healthy_containers(self):
        for field, value in (("state", "exited"), ("health", "starting"), ("health", "unhealthy"),
                             ("health", None), ("name", "wrong"), ("image", "old")):
            rows = self.containers()
            rows[0][field] = value
            api = Mock(return_value=rows)
            self.assertFalse(host.deploy(api, self.cfg, "status"))
            api.assert_called_once_with("docker/aidev-demo/containers")

    def test_unsuccessful_actions_never_repeat_post(self):
        for replies in ([{}], [{"id": 1}, {"id": 1, "state": "error"}],
                        [{"id": 1}, {"id": 1, "state": "success"}, []]):
            api = Mock(side_effect=[[], *replies])
            with self.assertRaises(ValueError):
                host.deploy(api, self.cfg, "create")
            self.assertEqual(sum(len(c.args) == 2 for c in api.call_args_list), 1)
        with patch("time.monotonic", side_effect=[0, 601]), self.assertRaisesRegex(ValueError, "Zeitlimit"):
            host.deploy(Mock(side_effect=[[], {"id": 1}]), self.cfg, "create")

    @patch("http.client.HTTPSConnection")
    def test_deploy_cli_reads_api_responses_without_leaking_token(self, connection):
        config = self.root / "settings"
        self.cfg.update(HOSTINGER_VPS_ID="123", AIDEV_FQDN="aidev-demo.demo.ts.net",
                        AIDEV_REGISTRY="ghcr.io/example", AIDEV_HUB_USERS="person@example.org")
        config.write_text("\n".join(f"{k}={v}" for k, v in self.cfg.items()))
        token = self.root / "token"
        token.write_text("synthetic-test-value")
        token.chmod(0o600)
        api = connection.return_value
        reply = api.getresponse.return_value
        reply.status = 200
        reply.read.side_effect = [json.dumps(data).encode() for data in
                                  ([], {"id": 7}, {"id": 7, "state": "success"}, self.containers())]
        with patch("sys.argv", ["hostinger.py", "deploy", "--create", "--config", str(config),
                                "--token-file", str(token)]):
            host.main()
        calls = api.request.call_args_list
        self.assertEqual([c.args[0] for c in calls], ["GET", "POST", "GET", "GET"])
        self.assertEqual(json.loads(calls[1].args[2]), host.project_payload(self.cfg, True))
        self.assertNotIn(token.read_text(), self.output.getvalue())

    @patch("http.client.HTTPSConnection")
    def test_token_is_private_and_never_forwarded_on_redirect(self, connection):
        path = self.root / "token"
        path.write_text("synthetic-test-value\n")
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            host.read_token(path)
        path.chmod(0o600)
        token = host.read_token(path)
        api = connection.return_value
        reply = api.getresponse.return_value
        reply.status = 307
        with self.assertRaisesRegex(ValueError, "HTTP 307") as caught:
            host.request("123", token, "docker", {"content": "demo"})
        connection.assert_called_once_with("developers.hostinger.com", timeout=30)
        api.request.assert_called_once()
        method, url, body, headers = api.request.call_args.args
        self.assertEqual((method, url), ("POST", "/api/vps/v1/virtual-machines/123/docker"))
        self.assertEqual(headers["Authorization"], "Bearer " + token)
        self.assertEqual(json.loads(body), {"content": "demo"})
        reply.read.assert_not_called()
        self.assertNotIn(token, str(caught.exception) + self.output.getvalue())
