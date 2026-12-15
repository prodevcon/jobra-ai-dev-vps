"""Package and register native Ponytail plugins from a pinned local source."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parent
UPSTREAM = ROOT / "ponytail"
MARKET = ROOT / "marketplace"
AGY_PLUGIN = MARKET / "agy/ponytail"
NAME = "aidev-local"
PLUGIN = "ponytail@" + NAME


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def build():
    """Build the local marketplace and reject unexpected upstream skills or hooks."""
    # Generate a local package, leaving the upstream tree untouched. Only the
    # three lifecycle events are wired in. No Band, webhook or session import.
    plugin = MARKET / "plugins/ponytail"
    skills = list((UPSTREAM / "skills").glob("*/SKILL.md"))
    if len(skills) != 7:
        raise ValueError("Unexpected upstream skill inventory")
    for src in skills:
        dest = ROOT / "skills" / src.parent.name
        if (src.read_bytes() != (dest / "SKILL.md").read_bytes() or
                (UPSTREAM / "LICENSE").read_bytes() != (dest / "LICENSE").read_bytes()):
            raise ValueError("Bundled skill differs from pinned source: " + src.parent.name)
    shutil.copytree(UPSTREAM / "skills", plugin / "skills")
    shutil.copyfile(UPSTREAM / "LICENSE", plugin / "LICENSE")
    (plugin / "assets").mkdir()
    for name in ("codex-icon.png", "logo.png"):
        shutil.copyfile(UPSTREAM / "assets" / name, plugin / "assets" / name)

    hook_file = "hooks/claude-codex-hooks.json"
    hooks = json.loads((UPSTREAM / hook_file).read_text())
    if set(hooks["hooks"]) != {"SessionStart", "UserPromptSubmit", "SubagentStart"}:
        raise ValueError("Review the new lifecycle hooks")
    for event, groups in hooks["hooks"].items():
        [group] = groups
        [handler] = group["hooks"]
        handler["command"] = f"/usr/local/bin/node /opt/ponytail-hook.mjs {event}"
    save(plugin / hook_file, hooks)
    shutil.copytree(UPSTREAM / ".codex-plugin", plugin / ".codex-plugin")
    manifest = json.loads((UPSTREAM / ".claude-plugin/plugin.json").read_text())
    save(plugin / ".claude-plugin/plugin.json", {
        **{k: manifest[k] for k in ("name", "version", "description", "author")},
        "hooks": ["./" + hook_file],
    })
    save(MARKET / ".agents/plugins/marketplace.json", {
        "name": NAME, "plugins": [{"name": "ponytail", "category": "Productivity",
            "source": {"source": "local", "path": "./plugins/ponytail"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}}]})
    save(MARKET / ".claude-plugin/marketplace.json", {
        "name": NAME, "owner": {"name": "Workspace"}, "plugins": [{
            "name": "ponytail", "source": "./plugins/ponytail", "description": manifest["description"]}]})

    # Native Antigravity plugin requires hooks.json directly at the plugin root.
    shutil.copytree(UPSTREAM / "skills", AGY_PLUGIN / "skills")
    shutil.copyfile(UPSTREAM / "LICENSE", AGY_PLUGIN / "LICENSE")
    save(AGY_PLUGIN / "plugin.json", {"name": manifest["name"]})
    save(AGY_PLUGIN / "hooks.json", {
        "ponytail": {
            "SessionStart": [{
                "type": "command",
                "command": "/usr/local/bin/node /opt/ponytail-hook.mjs agy SessionStart",
                "timeout": 10,
            }],
            "PreInvocation": [{
                "type": "command",
                "command": "/usr/local/bin/node /opt/ponytail-hook.mjs agy PreInvocation",
                "timeout": 10,
            }],
        }
    })


def run(*args):
    """Run a noninteractive installer with its output suppressed."""
    # Never forward CLI output or invoke an interactive trust prompt on boot.
    subprocess.run(args, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True, timeout=35,
                   env={**os.environ, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})


def install():
    """Register missing plugins and return whether Codex registration was needed."""
    home = Path.home()
    codex = tomllib.loads((home / ".codex/config.toml").read_text())
    source = codex.get("marketplaces", {}).get(NAME)
    if source and source.get("source") != str(MARKET):
        raise ValueError("Marketplace conflict")
    if not source:
        run("codex", "plugin", "marketplace", "add", MARKET)
    if PLUGIN not in codex.get("plugins", {}):
        run("codex", "plugin", "add", PLUGIN)

    settings = home / ".claude/settings.json"
    claude = json.loads(settings.read_text()) if settings.exists() else {}
    source = claude.get("extraKnownMarketplaces", {}).get(NAME)
    if source and source.get("source", {}).get("path") != str(MARKET):
        raise ValueError("Marketplace conflict")
    if not source:
        run("claude", "plugin", "marketplace", "add", MARKET)
    if PLUGIN not in claude.get("enabledPlugins", {}):
        run("claude", "plugin", "install", PLUGIN)

    agy = shutil.which("agy") or home / ".local/bin/agy"
    if os.access(agy, os.X_OK) and not (home / ".gemini/config/plugins/ponytail").exists():
        run(agy, "plugin", "install", AGY_PLUGIN)
    return not codex.get("marketplaces", {}).get(NAME) or PLUGIN not in codex.get("plugins", {})


if __name__ == "__main__":
    build()
