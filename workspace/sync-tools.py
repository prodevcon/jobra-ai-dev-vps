#!/usr/bin/python3
"""Publish the installation's common rules, skills and MCP catalog to the CLI profiles."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

HOME = Path.home().resolve()
PACKAGE = Path(__file__).resolve().parent
SKILLS = HOME / ".agents/skills"
MCP = HOME / ".agents/mcp"
NAME = re.compile(r"[a-z][a-z0-9_-]{0,47}")
BEGIN = "# BEGIN shared MCP servers\n"
END = "# END shared MCP servers\n"


def directory(path):
    """Create a private profile directory after rejecting redirected paths."""
    if path.resolve() != path:
        raise ValueError("linked profile")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def read(path, default=""):
    """Read an unlinked profile file or use the default for a missing path."""
    if path.resolve() != path or path.is_symlink():
        raise ValueError("linked configuration")
    return path.read_text() if path.exists() else default


def encode(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def write(path, text):
    """Skip identical content and replace changed files via a sibling temporary file."""
    if read(path) == text:
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def seed_instructions():
    """Refresh unmodified shared instructions and reconcile provider links."""
    master = HOME / ".agents/AGENTS.md"
    directory(master.parent)
    if master.is_symlink() or (master.exists() and not master.is_file()):
        raise ValueError("invalid shared instructions")
    stamp = master.with_name(".instructions.sha256")
    previous = read(stamp).strip()
    template = (PACKAGE / "global-instructions.md").read_bytes()
    digest = hashlib.sha256(template).hexdigest()
    # Update only a pristine installation. A custom master belongs to the user.
    if not master.exists() or hashlib.sha256(master.read_bytes()).hexdigest() in {previous, digest}:
        write(master, template.decode())
        write(stamp, digest + "\n")

    for profile in (".codex/AGENTS.md", ".claude/CLAUDE.md", ".gemini/GEMINI.md"):
        path = HOME / profile
        if path.parent.resolve() != path.parent or path.is_symlink():
            continue
        directory(path.parent)
        target = os.path.relpath(master, path.parent)
        if not path.exists():
            path.symlink_to(target)


def seed_t3_settings():
    """Opt new installations out of T3's enabled providers until users choose one."""
    path = HOME / "t3/userdata/settings.json"
    directory(path.parent)
    # Existing profiles may rely on T3's implicit defaults without storing any
    # providerInstances. Never reinterpret those choices during an upgrade.
    settings = json.loads(read(path, "{}"))
    if not path.exists():
        settings["providerInstances"] = {
            driver: {"driver": driver, "enabled": False}
            for driver in ("codex", "claudeAgent")
        }
    if "defaultRuntimeMode" not in settings:
        settings["defaultRuntimeMode"] = "full-access"
        write(path, encode(settings))


def sync_skills():
    """Publish bundled skills and link missing names into provider profiles."""
    directory(SKILLS)
    bundled = PACKAGE / "skills"
    for source in bundled.iterdir():
        target = SKILLS / source.name
        if target.exists() or target.is_symlink():
            continue
        with tempfile.TemporaryDirectory(dir=SKILLS) as tmp:
            shutil.copytree(source, Path(tmp) / "skill")
            (Path(tmp) / "skill").rename(target)

    for root in (HOME / ".claude/skills", HOME / ".gemini/config/skills"):
        if root.parent.resolve() != root.parent:
            print("Skipping linked provider profile", file=sys.stderr)
            continue
        directory(root.parent)
        if root.is_symlink():
            if root.resolve() != SKILLS:
                print("Skipping custom skills link", file=sys.stderr)
            continue
        directory(root)
        # Keep independent provider skills. Link only names the profile does not have yet.
        for source in SKILLS.iterdir():
            if (source.is_symlink() or not source.is_dir() or (source / "SKILL.md").is_symlink()
                    or not (source / "SKILL.md").is_file()):
                continue
            target = root / source.name
            if not (target.exists() or target.is_symlink()):
                target.symlink_to(source, target_is_directory=True)


def parse_catalog(raw):
    """Validate the shared MCP catalog before updating any profile.

    Args:
        raw: JSON text containing only the mcpServers mapping.

    Returns:
        Server specifications for absolute commands or allowed HTTP endpoints.

    Raises:
        ValueError: Invalid JSON, reserved name, malformed endpoint or unsupported transport.
    """
    value = json.loads(raw)
    if not isinstance(value, dict) or set(value) != {"mcpServers"} or not isinstance(value["mcpServers"], dict):
        raise ValueError("expected mcpServers")
    servers = value["mcpServers"]
    for name, spec in servers.items():
        if (not NAME.fullmatch(name) or name in {"t3-code", "t3-code-direct"}
                or not isinstance(spec, dict)):
            raise ValueError("invalid server")
        if set(spec) == {"url"} and isinstance(spec["url"], str):
            url = urlsplit(spec["url"])
            if (not url.hostname or url.username is not None or url.query or url.fragment
                    or url.scheme not in {"https", "http"} or any(c.isspace() for c in spec["url"])
                    or (url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "::1"})):
                raise ValueError("invalid endpoint")
            _ = url.port
        elif (set(spec) <= {"command", "args"} and isinstance(spec.get("command"), str)
              and spec["command"].startswith("/") and isinstance(spec.get("args", []), list)
              and all(isinstance(arg, str) for arg in spec.get("args", []))):
            if any("\x00" in arg for arg in [spec["command"], *spec.get("args", [])]):
                raise ValueError("invalid argument")
        else:
            raise ValueError("unsupported transport")
    return servers


def fingerprint(value):
    """Hash canonical key order so JSON formatting changes do not imply user edits."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def json_profile(raw, servers, previous, claude):
    """Return updated profile text and per-server hashes, rejecting ownership conflicts."""
    data = json.loads(raw or "{}")
    current = data.setdefault("mcpServers", {})
    if not isinstance(current, dict):
        raise ValueError("invalid MCP profile")
    desired = {}
    for name, spec in servers.items():
        if claude:
            desired[name] = {"type": "http" if "url" in spec else "stdio", **spec}
        else:
            desired[name] = {"serverUrl": spec["url"]} if "url" in spec else spec
    for name, digest in previous.items():
        if name in current and fingerprint(current[name]) == digest:
            del current[name]
    for name, spec in desired.items():
        if name in current:
            raise ValueError("MCP name collision")
        current[name] = spec
    return encode(data), {k: fingerprint(v) for k, v in desired.items()}


def codex_profile(raw, servers, previous):
    """Return TOML and the new block digest, rejecting edits or competing server names."""
    # Keep unrelated TOML byte-for-byte. Never rewrite an edited managed block.
    before, sep, rest = raw.partition(BEGIN)
    after = ""
    if sep:
        body, end, after = rest.partition(END)
        # Codex inserts plugin tables just before a trailing comment. Move only
        # an appended table outside the block if the old bytes still hash exactly.
        extra = re.search(r"\n\[(marketplaces|plugins)\.", body)
        if extra and fingerprint(body[:extra.start()]) == previous:
            body, after = body[:extra.start()], body[extra.start():] + after
        if not end or BEGIN in rest or END in after or fingerprint(body) != previous:
            raise ValueError("modified MCP block")
    elif END in raw:
        raise ValueError("unmatched marker")
    existing = tomllib.loads(before + after).get("mcp_servers", {})
    if set(existing).intersection(servers):
        raise ValueError("MCP name collision")
    body = "".join(f"[mcp_servers.{name}]\n" +
                   "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in spec.items())
                   for name, spec in servers.items())
    prefix = before + ("\n" if before and not before.endswith("\n") else "")
    result = prefix + BEGIN + body + END + after
    if tomllib.loads(result).get("mcp_servers", {}) != {**existing, **servers}:
        raise ValueError("invalid MCP tables")
    return result, fingerprint(body)


def sync_mcp():
    """Validate all profiles and recover interrupted writes using only paths and hashes."""
    directory(MCP)
    catalog = MCP / "servers.json"
    if not catalog.exists():
        write(catalog, encode({"mcpServers": {
            "context7": {"command": "/usr/local/bin/context7-mcp", "args": ["--transport", "stdio"]},
        }}))
    servers = parse_catalog(read(catalog))
    state = MCP / ".managed.json"
    old = json.loads(read(state, "{}"))
    pending = old.pop("pending", {})
    new = {}
    updates = {}
    claude = HOME / ".claude/.claude.json"
    targets = {"codex": HOME / ".codex/config.toml",
               "claude": claude if claude.exists() else HOME / ".claude.json",
               "antigravity": HOME / ".gemini/config/mcp_config.json"}
    for client, path in targets.items():
        directory(path.parent)
        raw = read(path)
        # Only adopt the exact file we planned to publish. A different profile
        # or a user edit must still pass the normal ownership checks.
        planned = pending.get(client)
        if planned and planned["path"] == str(path.relative_to(HOME)) and planned["digest"] == fingerprint(raw):
            old[client] = planned["owned"]
        if client == "codex":
            updates[path], new[client] = codex_profile(raw, servers, old.get(client))
        else:
            updates[path], new[client] = json_profile(raw, servers, old.get(client, {}), client == "claude")
    # Keep the previous hashes until all replacements succeed. Atomic replacement
    # of the state file makes each restart safe, including during recovery.
    if old != new:
        plan = {client: {"path": str(path.relative_to(HOME)), "digest": fingerprint(updates[path]),
                         "owned": new[client]} for client, path in targets.items()}
        write(state, encode({**old, "pending": plan}))
    for path, text in updates.items():
        write(path, text)
    write(state, encode(new))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:] == ["--startup"]:
            seed_t3_settings()
        sync_skills()
        sync_mcp()
        seed_instructions()
        if (PACKAGE / "marketplace").is_dir():
            from ponytail_plugins import install
            if install():
                sync_mcp()
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, subprocess.SubprocessError):
        sys.exit("Shared tools sync failed. Check catalog, profile conflicts, links and permissions.")
