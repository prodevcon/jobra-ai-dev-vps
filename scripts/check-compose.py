#!/usr/bin/env python3
"""Reject a resolved compose config that could reach outside its own installation.

Usage: docker compose config --format json | scripts/check-compose.py
Exits non-zero and lists every violation.
"""
import argparse
import json
import os
from pathlib import Path
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# File-backed secrets and configs may only come from these repo subdirectories.
ALLOWED_FILE_DIRS = {"secrets": "secrets", "configs": "config"}

# Remote access goes through Serve, never a published host port.
ALLOWED_PORT_HOSTS = {"127.0.0.1", "::1"}
PROJECTS = "/data/projects"
PROJECT_ACCESS = {"hub": True, "workspace": False}  # read_only


def prepare_projects(cfg, repo=REPO):
    """Create only the private, host-owned directories needed by local Compose."""
    uid, gid = os.getuid(), os.getgid()
    if not uid or not gid:
        raise ValueError("run as the non-root project owner")
    for service in ("hub", "timer", "workspace"):
        args = cfg["services"].get(service, {}).get("build", {}).get("args", {})
        if (args.get("AIDEV_UID"), args.get("AIDEV_GID")) != (str(uid), str(gid)):
            raise ValueError(f"{service}: set AIDEV_UID={uid} and AIDEV_GID={gid} in .env")
    path = Path(repo).resolve()
    for part in ("data", "projects"):
        path /= part
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
        if path.is_symlink() or info.st_uid != uid or info.st_mode & 0o022:
            raise ValueError(f"{path}: expected an unlinked directory writable only by its owner")
        if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            raise ValueError(f"{path}: project owner needs read, write and search permissions")


def violations(cfg, repo=REPO, *, local_ui=False):
    """Collect isolation violations without creating directories or starting services.

    Args:
        cfg: Resolved JSON from Docker Compose.
        repo: Installation root for checking host paths.
        local_ui: Allow the development UI mounts.

    Returns:
        Diagnostic strings, empty when all checks pass.
    """
    out = []
    for kind, sub in ALLOWED_FILE_DIRS.items():
        allowed = os.path.join(os.path.realpath(repo), sub) + os.sep
        for name, item in (cfg.get(kind) or {}).items():
            if item.get("external"):
                out.append(f"{kind} {name}: external not allowed")
            src = item.get("file")
            if src and not os.path.realpath(src).startswith(allowed):
                out.append(f"{kind} {name}: file {src} outside ./{sub}/")
    project = cfg.get("name") or ""
    if not project:
        out.append("compose project name missing")
    for name, net in (cfg.get("networks") or {}).items():
        if net.get("external"):
            out.append(f"network {name}: external networks not allowed")
    for name, vol in (cfg.get("volumes") or {}).items():
        if vol.get("external"):
            out.append(f"volume {name}: external volumes not allowed")
        if vol.get("driver_opts"):
            out.append(f"volume {name}: driver_opts (bind-backed volumes) not allowed")
    for kind in ("networks", "volumes"):
        for key, resource in (cfg.get(kind) or {}).items():
            if not resource.get("external") and resource.get("name") != f"{project}_{key}":
                out.append(f"{kind} {key}: expected project-scoped name {project}_{key}")
    services = cfg.get("services") or {}
    hub = services.get("hub", {})
    hub_env = hub.get("environment") or {}
    if "local-access" in services or hub_env.get("HUB_LOCAL_ORIGIN"):
        local = services.get("local-access", {})
        ports = local.get("ports", [])
        env = local.get("environment", {})
        first, second = env.get("HUB_PORT", ""), env.get("T3_PORT", "")
        if ("tailscale" in services or hub_env.get("HUB_ALLOWED_USERS") or
                hub_env.get("HUB_ALLOWED_HOSTS") != "hub,127.0.0.1" or
                hub_env.get("HUB_LOCAL_ORIGIN") != f"http://127.0.0.1:{first}" or
                hub_env.get("HUB_T3_URL") != f"http://t3.localhost:{second}" or first == second or
                any(not isinstance(p, str) or not p.isdigit() or not 1024 <= int(p) <= 65535 for p in (first, second)) or
                len(ports) != 2 or {p.get("target"): p.get("published") for p in ports} != {8080: first, 3773: second} or
                any(p.get("host_ip") != "127.0.0.1" or p.get("protocol") != "tcp" for p in ports) or
                not local.get("read_only") or local.get("cap_drop") != ["ALL"] or
                [s.get("source") for s in local.get("secrets", [])] != ["local_password"]):
            out.append("local-access: expected separate password-protected loopback configuration")
    dev = (hub.get("environment") or {}).get("HUB_UI_DEV") == "1"
    if dev != local_ui:
        out.append("local UI mode requires both the development override and --local-ui")
    static = os.path.join(os.path.realpath(repo), "hub", "static")
    projects = os.path.join(os.path.realpath(repo), "data", "projects")
    if "tailscale" in services:
        users = (hub.get("environment") or {}).get("HUB_ALLOWED_USERS") or ""
        if not any(user.strip() for user in users.split(",")):
            out.append("tailscale: set AIDEV_HUB_USERS to the allowed logins")
    if "workspace" in services and "hub" in services:
        if set(hub.get("networks") or ["default"]).intersection(services["workspace"].get("networks") or ["default"]):
            out.append("workspace must not share a network with hub")
    for name, svc in services.items():
        where = f"service {name}"
        env = svc.get("environment") or {}
        if name == "workspace":
            proxy = "http://workspace-egress:1055"
            if any(env.get(k) and (env[k] != proxy or "tailscale" not in services)
                   for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")):
                out.append(f"{where}: outbound proxy requires the private Tailscale service")
            if svc.get("security_opt") and (set(svc["security_opt"]) != {
                "seccomp=./config/sandbox/seccomp.json", "apparmor=aidev-workspace-v1", "no-new-privileges:true"
            } or svc.get("cap_drop") != ["ALL"]):
                out.append(f"{where}: unexpected workspace sandbox configuration")
        if name == "tailscale" and (env.get("TS_SOCKS5_SERVER") or
                                    env.get("TS_OUTBOUND_HTTP_PROXY_LISTEN") not in (None, "127.0.0.1:1056")):
            out.append(f"{where}: unrestricted proxy must stay on loopback")
        if svc.get("privileged"):
            out.append(f"{where}: privileged")
        for key in ("network_mode", "pid", "ipc", "userns_mode", "uts"):
            if str(svc.get(key, "")).startswith(("host", "container:", "service:")):
                out.append(f"{where}: {key}={svc[key]}")
        if svc.get("cap_add"):
            out.append(f"{where}: cap_add {svc['cap_add']}")
        if svc.get("devices"):
            out.append(f"{where}: devices")
        if svc.get("volumes_from"):
            out.append(f"{where}: inherited mounts are not allowed")
        mounts = svc.get("volumes") or []
        if name in PROJECT_ACCESS and sum(m.get("target") == PROJECTS for m in mounts) != 1:
            out.append(f"{where}: exactly one project directory required")
        for m in mounts:
            target = os.path.normpath("/" + m.get("target", "").lstrip("/"))
            if target == PROJECTS:
                # Compose 2.40 omits create_host_path=false from the resolved
                # bind object. Explicit creation and all other options stay forbidden.
                if not (name in PROJECT_ACCESS and svc.get("read_only") is True
                        and m.get("type") == "bind" and m.get("target") == PROJECTS
                        and m.get("source") == projects and os.path.realpath(projects) == projects
                        and m.get("read_only", False) is PROJECT_ACCESS[name]
                        and m.get("bind") in ({}, {"create_host_path": False})):
                    out.append(f"{where}: invalid project mount or access mode")
                continue
            if target.startswith(PROJECTS + "/") or target in ("/", "/data"):
                out.append(f"{where}: overlapping project mount")
            if (local_ui and dev and name == "hub" and svc.get("read_only") is True
                    and m.get("type") == "bind" and m.get("read_only") is True
                    and m.get("source") == static and os.path.realpath(static) == static
                    and m.get("target") == "/app/static"):
                continue
            if m.get("type") != "volume" and m.get("type") != "tmpfs":
                out.append(f"{where}: mount type {m.get('type')} ({m.get('source')})")
            if "docker.sock" in str(m.get("source", "")) + str(m.get("target", "")):
                out.append(f"{where}: docker socket")
        for p in svc.get("ports") or []:
            if name in ("hub", "workspace", "timer", "tailscale"):
                out.append(f"{where}: direct host port forbidden")
            if p.get("host_ip") not in ALLOWED_PORT_HOSTS:
                out.append(f"{where}: port {p.get('published')} bound to {p.get('host_ip') or 'all interfaces'}")
        for opt in svc.get("security_opt") or []:
            if "unconfined" in opt:
                out.append(f"{where}: security_opt {opt}")
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local-ui", action="store_true")
    parser.add_argument("--prepare-projects", action="store_true")
    args = parser.parse_args()
    cfg = json.load(sys.stdin)
    problems = violations(cfg, local_ui=args.local_ui)
    if args.prepare_projects and not problems:
        try:
            prepare_projects(cfg)
        except (OSError, ValueError) as exc:
            problems.append(str(exc))
    for p in problems:
        print("DENY", p, file=sys.stderr)
    if problems:
        sys.exit(1)
    print("compose config ok")


if __name__ == "__main__":
    main()
