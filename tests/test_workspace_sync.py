"""Verify workspace skill, instruction and MCP synchronization invariants."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[1] / "workspace"


class WorkspaceSyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def run_sync(self, *args, check=True, package=WORKSPACE):
        return subprocess.run([sys.executable, str(package / "sync-tools.py"), *args], check=check,
                              env={"HOME": str(self.home), "PATH": os.defpath}, capture_output=True)

    def mcp_profiles(self):
        return (tomllib.loads((self.home / ".codex/config.toml").read_text())["mcp_servers"],
                json.loads((self.home / ".claude.json").read_text())["mcpServers"],
                json.loads((self.home / ".gemini/config/mcp_config.json").read_text())["mcpServers"])

    def test_new_providers_are_opt_in_and_user_choice_survives_restart(self):
        self.run_sync("--startup")
        settings = self.home / "t3/userdata/settings.json"
        saved = json.loads(settings.read_text())
        self.assertEqual(saved["defaultRuntimeMode"], "full-access")
        self.assertEqual(saved["providerInstances"], {
            "codex": {"driver": "codex", "enabled": False},
            "claudeAgent": {"driver": "claudeAgent", "enabled": False},
        })
        saved["providerInstances"]["codex"]["enabled"] = True
        settings.write_text(json.dumps(saved))
        self.run_sync("--startup")
        self.assertEqual(json.loads(settings.read_text()), saved)

    def test_skills_and_runtime_default(self):
        # Independent provider copies and custom edits survive startup; defaultRuntimeMode seeds once.
        skill = WORKSPACE / "skills/t3-sol-loop"
        claude_copy = self.home / ".claude/skills" / skill.name
        shutil.copytree(skill, claude_copy)
        settings = self.home / "t3/userdata/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text('{"other":true}')

        self.run_sync("--startup")
        self.assertEqual(json.loads(settings.read_text()), {"other": True, "defaultRuntimeMode": "full-access"})
        self.assertFalse(claude_copy.is_symlink())
        self.assertTrue((self.home / ".gemini/config/skills" / skill.name).is_symlink())

        custom_skill = self.home / ".agents/skills" / skill.name / "SKILL.md"
        custom_skill.write_text("custom")
        settings.write_text('{"defaultRuntimeMode":"approval-required"}')
        self.run_sync("--startup")
        self.assertEqual(custom_skill.read_text(), "custom")
        self.assertEqual(json.loads(settings.read_text())["defaultRuntimeMode"], "approval-required")

    def test_instructions_master_and_symlink_safety(self):
        package = self.home / "package"
        (package / "skills").mkdir(parents=True)
        shutil.copy(WORKSPACE / "sync-tools.py", package)
        template = package / "global-instructions.md"
        master = self.home / ".agents/AGENTS.md"
        own_claude = self.home / ".claude/CLAUDE.md"
        own_claude.parent.mkdir()
        own_claude.write_text("personal")

        for release in ("v1", "v2"):
            template.write_text(release)
            self.run_sync(package=package)
            self.assertEqual(master.read_text(), release)
            self.assertEqual(own_claude.read_text(), "personal")
            self.assertTrue((self.home / ".codex/AGENTS.md").samefile(master))

        # Local edits to master must not be overwritten by later template updates.
        master.write_text("local")
        template.write_text("v3")
        self.run_sync(package=package)
        self.assertEqual(master.read_text(), "local")

        # Symlinked master or stamp file must abort without touching the symlink target.
        other = self.home / "other"
        other.write_text("private")
        for name in ("AGENTS.md", ".instructions.sha256"):
            target = self.home / ".agents" / name
            target.unlink(missing_ok=True)
            target.symlink_to(other)
            self.assertNotEqual(self.run_sync(check=False, package=package).returncode, 0)
            self.assertEqual(other.read_text(), "private")
            target.unlink()

    def test_mcp_sync_removal_and_codex_plugins(self):
        codex = self.home / ".codex/config.toml"
        codex.parent.mkdir()
        prefix = '# custom\n[mcp_servers.other]\ncommand = "/bin/true"\n'
        codex.write_text(prefix)
        claude = self.home / ".claude.json"
        claude.write_text('{"custom": 1, "mcpServers": {"private": {}}}')

        self.run_sync()
        catalog = self.home / ".agents/mcp/servers.json"
        self.assertEqual(set(json.loads(catalog.read_text())["mcpServers"]), {"context7"})

        # Codex-appended plugin tables inside the managed block are relocated safely if bytes match.
        end = "# END shared MCP servers\n"
        plugin = '\n[marketplaces.aidev-local]\nsource_type = "local"\n\n[plugins."ponytail@aidev-local"]\nenabled = true\n'
        codex.write_text(codex.read_text().replace(end, plugin + end))
        self.run_sync()
        self.assertTrue(codex.read_text().endswith(end + plugin))

        # Updating and removing shared servers preserves unrelated private entries across all clients.
        catalog.write_text('{"mcpServers":{"docs":{"url":"https://example.invalid/mcp"}}}')
        self.run_sync()
        a, b, c = self.mcp_profiles()
        self.assertEqual((a["docs"]["url"], b["docs"]["type"], c["docs"]["serverUrl"]),
                         ("https://example.invalid/mcp", "http", "https://example.invalid/mcp"))
        catalog.write_text('{"mcpServers":{}}')
        self.run_sync()
        self.assertEqual(self.mcp_profiles(), ({"other": {"command": "/bin/true"}}, {"private": {}}, {}))
        self.assertTrue(codex.read_text().startswith(prefix))
        self.assertEqual(json.loads(claude.read_text())["custom"], 1)

    def interrupt_mcp_sync(self, stop_before):
        """Fail at one atomic file boundary using an isolated provider home."""
        with patch.dict(os.environ, HOME=str(self.home)):
            sync = runpy.run_path(str(WORKSPACE / "sync-tools.py"))["sync_mcp"]
        write = sync.__globals__["write"]

        def interrupted(path, text):
            if path.name == stop_before and (stop_before != ".managed.json" or "pending" not in json.loads(text)):
                raise OSError("interrupted")
            write(path, text)

        with patch.dict(sync.__globals__, write=interrupted), self.assertRaisesRegex(OSError, "interrupted"):
            sync()

    def test_mcp_recovers_partial_first_start_and_interrupted_update(self):
        state = self.home / ".agents/mcp/.managed.json"
        self.interrupt_mcp_sync(".claude.json")
        self.assertIn("pending", json.loads(state.read_text()))
        self.assertTrue((self.home / ".codex/config.toml").exists())
        self.assertFalse((self.home / ".claude.json").exists())
        self.run_sync("--startup")
        for profile in self.mcp_profiles():
            self.assertEqual(set(profile), {"context7"})
        catalog = state.with_name("servers.json")
        catalog.write_text('{"mcpServers":{"docs":{"url":"https://example.invalid/mcp"}}}')
        self.interrupt_mcp_sync("mcp_config.json")
        self.interrupt_mcp_sync(".managed.json")
        self.assertNotIn("example.invalid", state.read_text())
        self.run_sync("--startup")
        self.assertNotIn("pending", json.loads(state.read_text()))
        for profile in self.mcp_profiles():
            self.assertEqual(set(profile), {"docs"})

    def test_mcp_recovery_preserves_user_edits(self):
        self.interrupt_mcp_sync(".managed.json")
        codex = self.home / ".codex/config.toml"
        custom = codex.read_text().replace("context7-mcp", "custom")
        codex.write_text(custom)
        self.assertNotEqual(self.run_sync("--startup", check=False).returncode, 0)
        self.assertEqual(codex.read_text(), custom)

    def test_mcp_validation_and_atomic_abort(self):
        claude = self.home / ".claude.json"
        codex = self.home / ".codex/config.toml"
        # Name collision in Claude aborts before writing Codex.
        claude.write_text('{"mcpServers":{"context7":{"command":"/bin/true"}}}')
        self.assertNotEqual(self.run_sync(check=False).returncode, 0)
        self.assertFalse(codex.exists())

        claude.unlink()
        self.run_sync()
        original = codex.read_text()

        # Tampered managed block aborts without overwriting user edits.
        codex.write_text(original.replace("context7-mcp", "custom"))
        self.assertNotEqual(self.run_sync(check=False).returncode, 0)
        self.assertIn("custom", codex.read_text())
        codex.write_text(original)

        # Unsafe catalog entries (non-localhost HTTP, reserved name, relative command) abort.
        catalog = self.home / ".agents/mcp/servers.json"
        for bad in ('{"mcpServers":{"unsafe":{"url":"http://example.invalid/mcp"}}}',
                    '{"mcpServers":{"t3-code":{"command":"/bin/true"}}}',
                    '{"mcpServers":{"rel":{"command":"relative/bin"}}}'):
            catalog.write_text(bad)
            self.assertNotEqual(self.run_sync(check=False).returncode, 0)

        # Symlinked profile config aborts without modifying any other profile.
        catalog.write_text('{"mcpServers":{}}')
        other = self.home / "other"
        claude.rename(other)
        claude.symlink_to(other)
        self.assertNotEqual(self.run_sync(check=False).returncode, 0)
        self.assertEqual(codex.read_text(), original)
        self.assertIn("context7", other.read_text())

    def test_ponytail_plugin_build_generates_antigravity_hooks_and_rejects_drift(self):
        # Build against a synthetic upstream tree matching the bundled Ponytail skills.
        pkg = self.home / "opt"
        shutil.copytree(WORKSPACE / "skills", pkg / "skills")
        shutil.copy(WORKSPACE / "ponytail_plugins.py", pkg / "ponytail_plugins.py")
        upstream = pkg / "ponytail"
        for src in (WORKSPACE / "skills").glob("ponytail*"):
            shutil.copytree(src, upstream / "skills" / src.name)
        shutil.copy(WORKSPACE / "skills/ponytail/LICENSE", upstream / "LICENSE")
        (upstream / "assets").mkdir()
        for icon in ("codex-icon.png", "logo.png"):
            (upstream / "assets" / icon).write_bytes(b"png")
        (upstream / ".codex-plugin").mkdir()
        (upstream / ".codex-plugin/plugin.json").write_text('{"name":"ponytail"}')
        (upstream / ".claude-plugin").mkdir()
        (upstream / ".claude-plugin/plugin.json").write_text(
            '{"name":"ponytail","version":"1","description":"d","author":"a"}')
        (upstream / "hooks").mkdir()
        hooks = {"hooks": {ev: [{"hooks": [{"type": "command", "command": "orig"}]}]
                           for ev in ("SessionStart", "UserPromptSubmit", "SubagentStart")}}
        (upstream / "hooks/claude-codex-hooks.json").write_text(json.dumps(hooks))

        subprocess.run([sys.executable, str(pkg / "ponytail_plugins.py")], check=True, capture_output=True)
        agy_root = pkg / "marketplace/agy/ponytail"
        self.assertEqual(json.loads((agy_root / "plugin.json").read_text()), {"name": "ponytail"})
        agy_hooks = json.loads((agy_root / "hooks.json").read_text())["ponytail"]
        self.assertEqual(set(agy_hooks), {"SessionStart", "PreInvocation"})
        self.assertIn("ponytail-hook.mjs agy PreInvocation", agy_hooks["PreInvocation"][0]["command"])

        # Unexpected upstream lifecycle hooks must fail the build.
        shutil.rmtree(pkg / "marketplace")
        hooks["hooks"]["ExtraEvent"] = [{"hooks": [{"type": "command", "command": "evil"}]}]
        (upstream / "hooks/claude-codex-hooks.json").write_text(json.dumps(hooks))
        self.assertNotEqual(subprocess.run([sys.executable, str(pkg / "ponytail_plugins.py")],
                                           capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
