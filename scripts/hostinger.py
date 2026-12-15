"""Build private images and deploy one explicitly configured Hostinger project."""
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import stat
import subprocess
import sys
import time

try:
    import yaml
except ImportError:
    sys.exit("PyYAML fehlt. Installiere das Python-Paket PyYAML.")

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ("hub", "workspace", "tailscale")
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DOMAIN = rf"{LABEL}(?:\.{LABEL})+"
FIELDS = {
    "HOSTINGER_VPS_ID": r"0|[1-9][0-9]*",
    "AIDEV_INSTANCE": LABEL,
    "AIDEV_FQDN": rf"{LABEL}\.{LABEL}\.ts\.net",
    "AIDEV_HUB_USERS": rf"[A-Za-z0-9_+.-]+@{DOMAIN}",
    "AIDEV_REGISTRY": rf"{DOMAIN}(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)+",
    "AIDEV_TAG": r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}",
    "AIDEV_PLATFORM": r"linux/(amd64|arm64)",
    "AIDEV_UID": r"[1-9][0-9]{0,8}",
    "AIDEV_GID": r"[1-9][0-9]{0,8}",
}


def read_config(path, dry_run, *, build_only=False):
    """Read literal KEY=value lines without shell expansion or ambient defaults."""
    cfg = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key not in FIELDS or key in cfg or not re.fullmatch(FIELDS[key], value):
            raise ValueError(f"Ungültiger oder doppelter Eintrag in {path}, Zeile {number}.")
        cfg[key] = value
    missing = FIELDS.keys() - cfg.keys()
    if missing:
        raise ValueError("Fehlende Einstellungen: " + ", ".join(sorted(missing)))
    if cfg["AIDEV_FQDN"].split(".")[0] != cfg["AIDEV_INSTANCE"]:
        raise ValueError("Der Gerätename in AIDEV_FQDN muss AIDEV_INSTANCE entsprechen.")
    if cfg["AIDEV_TAG"].lower() == "latest":
        raise ValueError("Bitte einen eigenen Tag pro Version verwenden.")
    example_target = (cfg["HOSTINGER_VPS_ID"] == "0" or cfg["AIDEV_FQDN"].endswith(".example.ts.net")
                      or cfg["AIDEV_HUB_USERS"].endswith(".invalid"))
    if not dry_run and (cfg["AIDEV_REGISTRY"].split("/")[0].endswith(".invalid")
                        or (not build_only and example_target)):
        raise ValueError("Beispielwerte sind nur mit --dry-run erlaubt.")
    return cfg


def image_names(cfg):
    """Return the same versioned registry references for both entry points."""
    return {s: f"{cfg['AIDEV_REGISTRY']}/aidev-{s}:{cfg['AIDEV_TAG']}" for s in SERVICES}


def build(cfg, push, dry_run):
    """Build for the VPS architecture, pushing only after all local builds succeed."""
    services = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
    base = services["tailscale"]["build"]["args"]["TAILSCALE_IMAGE"]
    if not re.fullmatch(r".+@sha256:[a-f0-9]{64}", base):
        raise ValueError("Das Tailscale-Basisimage braucht einen festen Digest.")
    names = image_names(cfg)
    commands = []
    for service, image in names.items():
        args = [f"AIDEV_UID={cfg['AIDEV_UID']}", f"AIDEV_GID={cfg['AIDEV_GID']}"]
        if service == "tailscale":
            args = [f"TAILSCALE_IMAGE={base}"]
        cmd = ["docker", "build", "--platform", cfg["AIDEV_PLATFORM"], "--tag", image]
        for arg in args:
            cmd.extend(["--build-arg", arg])
        commands.append(cmd + [services[service]["build"]["context"]])
    if push:
        commands.extend(["docker", "push", image] for image in names.values())
    env = os.environ.copy()
    if not dry_run:
        env["DOCKER_HOST"] = subprocess.check_output(
            ["sh", "-ec", '. ./scripts/local-docker.sh; printf "%s" "$DOCKER_HOST"'], cwd=ROOT, text=True)
        env.pop("DOCKER_CONTEXT", None)
        env.pop("BUILDX_BUILDER", None)
    for command in commands:
        print(shlex.join(command), flush=True)
        if not dry_run:
            subprocess.run(command, check=True, cwd=ROOT, env=env)


def project_payload(cfg, create):
    """Render the manager request, excluding local credentials and the VPS token."""
    name = cfg["AIDEV_INSTANCE"]
    host_dir = f"/srv/aidev/{name}"
    render = runpy.run_path(str(ROOT / "scripts/render-managed.py"))["render"]
    content = render(host_dir=host_dir, enroll=create)
    # Keep the owner IDs with the project to reject incompatible updates.
    env = {k: cfg[k] for k in ("AIDEV_INSTANCE", "AIDEV_UID", "AIDEV_GID", "AIDEV_FQDN", "AIDEV_HUB_USERS")}
    env["WORKSPACE_SECCOMP"] = f"{host_dir}/seccomp.json"
    env.update({s.upper() + "_IMAGE": image for s, image in image_names(cfg).items()})
    return {"project_name": name, "content": content,
            "environment": "".join(f"{k}={v}\n" for k, v in env.items())}


def read_token(path):
    """Read a single bearer token from a private, user-owned regular file."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Die Token-Datei muss dir gehören und privat sein (chmod 600).")
    token = path.read_text(encoding="ascii").rstrip("\r\n")
    if not re.fullmatch(r"[!-~]+", token):
        raise ValueError("Ungültige Token-Datei.")
    return token


def request(vps, token, path, payload=None):
    """Call Hostinger once. Never follow redirects, retry writes or print response bodies."""
    api = http.client.HTTPSConnection("developers.hostinger.com", timeout=30)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": "Jobra-AI-Dev"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    try:
        api.request("GET" if body is None else "POST", f"/api/vps/v1/virtual-machines/{vps}/{path}", body, headers)
        response = api.getresponse()
        if not 200 <= response.status < 300:
            raise ValueError(f"Hostinger meldet HTTP {response.status} für {path}.")
        return json.loads(response.read())
    except (http.client.HTTPException, OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("Keine gültige Hostinger-Antwort. Vor dem nächsten Versuch den Status prüfen.") from None
    finally:
        api.close()


def check_target(api, cfg, create):
    """Guard the create-or-replace endpoint against accidental project takeover."""
    name = cfg["AIDEV_INSTANCE"]
    if create:
        projects = api("docker")
        if not isinstance(projects, list) or any(
            not isinstance(p, dict) or not isinstance(p.get("name"), str) or not p["name"] for p in projects
        ):
            raise ValueError("Ungültige Projektliste.")
        if any(p["name"] == name for p in projects):
            raise ValueError("Projekt besteht bereits. Ziel prüfen und ggf. --update verwenden.")
    else:
        old = api(f"docker/{name}")
        if not isinstance(old, dict) or not isinstance(old.get("environment"), str):
            raise ValueError("Projektkonfiguration fehlt.")
        lines = old["environment"].splitlines()
        for key in ("AIDEV_INSTANCE", "AIDEV_UID", "AIDEV_GID", "AIDEV_FQDN"):
            if [line for line in lines if line.startswith(key + "=")] != [f"{key}={cfg[key]}"]:
                raise ValueError(f"Projektzuordnung weicht ab ({key}). Update abgebrochen.")
        # Check both actual mounts. A path in a comment or a similar prefix is not enough.
        content = old.get("content")
        if not isinstance(content, str) or len(content.encode()) > 8192:
            raise ValueError("Gespeicherte Compose-Datei fehlt oder ist zu groß.")
        stack = yaml.safe_load(content)
        services = stack.get("services") if isinstance(stack, dict) else None
        if not isinstance(services, dict) or set(services) != {*SERVICES, "timer"}:
            raise ValueError("Unerwartete Dienste. Update abgebrochen.")
        for service in ("hub", "workspace"):
            item = services[service]
            mounts = item.get("volumes") if isinstance(item, dict) else None
            if not isinstance(mounts, list) or not any(
                isinstance(m, dict) and m.get("type") == "bind" and m.get("target") == "/data/projects"
                and m.get("source") == f"/srv/aidev/{name}/data/projects" for m in mounts
            ):
                raise ValueError("Projektpfad weicht ab. Update abgebrochen.")


def containers_ready(rows, cfg):
    """Check all four Compose names, exact image tags and the three defined health checks."""
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("Ungültige Containerliste.")
    if not rows:
        raise ValueError("Keine Container gefunden. Projekt und Bereitstellung im Docker Manager prüfen.")
    expected = image_names(cfg)
    expected["timer"] = expected["hub"]
    ready = len(rows) == len(expected)
    if not ready:
        print(f"{len(rows)} Container gefunden, {len(expected)} erwartet.")
    for service, image in expected.items():
        name = f"{cfg['AIDEV_INSTANCE']}-{service}-1"
        matches = [r for r in rows if r.get("name") == name]
        if len(matches) != 1:
            print(f"{service}: fehlt oder ist mehrfach vorhanden")
            ready = False
            continue
        row = matches[0]
        state, health = row.get("state"), row.get("health")
        correct = row.get("image") == image
        healthy = health == "healthy" or (service == "timer" and not health)
        if state not in ("created", "running", "restarting", "exited", "paused", "dead", "stopping"):
            state = "unbekannt"
        detail = health if health in ("healthy", "starting", "unhealthy") else "kein Healthcheck"
        print(f"{service}: {state} / {detail}" + ("" if correct else " / anderes Image"))
        ready &= state == "running" and correct and healthy
    return ready


def deploy(api, cfg, mode):
    """Submit at most one change, then wait up to ten minutes for action and services."""
    containers = f"docker/{cfg['AIDEV_INSTANCE']}/containers"
    if mode == "status":
        return containers_ready(api(containers), cfg)
    create = mode == "create"
    payload = project_payload(cfg, create)
    check_target(api, cfg, create)
    action = api("docker", payload)
    if not isinstance(action, dict) or type(action.get("id")) is not int or action["id"] < 1:
        raise ValueError("Aktions-ID fehlt. Vor einem neuen Versuch den Status prüfen.")
    action_id = action["id"]
    print(f"Hostinger-Aktion {action_id} gestartet.", flush=True)
    deadline = time.monotonic() + 600
    finished = False
    while time.monotonic() < deadline:
        if not finished:
            status = api(f"actions/{action_id}")
            if not isinstance(status, dict) or status.get("id") != action_id:
                raise ValueError("Unerwartete Antwort zur Hostinger-Aktion.")
            finished = status.get("state") == "success"
            if not finished and status.get("state") not in ("created", "sent", "delayed", "started"):
                raise ValueError(f"Hostinger-Aktion {action_id} fehlgeschlagen oder unbekannter Status.")
        if finished and containers_ready(api(containers), cfg):
            return True
        time.sleep(10)
    raise ValueError("Zeitlimit erreicht. Mit --status prüfen, bevor du erneut bereitstellst.")


def main():
    """Parse the selected shell entry point and run only the requested operation."""
    if sys.argv[1:2] not in (["build"], ["deploy"]):
        sys.exit("Bitte build-images.sh oder deploy-hostinger.sh verwenden.")
    command = sys.argv[1]
    parser = argparse.ArgumentParser(prog="build-images.sh" if command == "build" else "deploy-hostinger.sh",
                                     allow_abbrev=False)
    parser.add_argument("--config", type=Path, default=ROOT / ".env.hostinger", help="Datei mit KEY=value-Zeilen")
    parser.add_argument("--dry-run", action="store_true", help="Nur lokal prüfen, ohne Docker, Token oder API")
    if command == "build":
        parser.add_argument("--push", action="store_true", help="Alle drei Images nach dem Build hochladen")
    else:
        group = parser.add_mutually_exclusive_group(required=True)
        for mode, help_text in (("create", "Neu anlegen und Tailscale anmelden"),
                                ("update", "Bestehendes Projekt ohne Anmeldeschlüssel aktualisieren"),
                                ("status", "Nur Containerstatus abfragen")):
            group.add_argument("--" + mode, action="store_const", const=mode, dest="mode", help=help_text)
        parser.add_argument("--token-file", type=Path, default=Path.home() / ".config/jobra-ai-dev/hostinger-token",
                            help="Private Datei mit dem Hostinger-API-Token")
    args = parser.parse_args(sys.argv[2:])
    cfg = read_config(args.config, args.dry_run, build_only=command == "build")
    if command == "build":
        build(cfg, args.push, args.dry_run)
        return
    vps, name = cfg["HOSTINGER_VPS_ID"], cfg["AIDEV_INSTANCE"]
    print(f"VPS {vps} · Projekt {name} · {args.mode} · {cfg['AIDEV_TAG']}", flush=True)
    if args.dry_run:
        if args.mode != "status":
            payload = project_payload(cfg, args.mode == "create")
            print(f"Compose: {len(payload['content'].encode())} Bytes · /srv/aidev/{name}")
        print(*image_names(cfg).values(), sep="\n")
        return
    token = read_token(args.token_file)
    if not deploy(lambda *a: request(vps, token, *a), cfg, args.mode):
        raise ValueError("Der erwartete Stand ist noch nicht betriebsbereit.")
    if args.mode == "create":
        print("Tailscale prüfen, dann mit --update den Schlüssel aushängen und die Datei auf dem VPS löschen.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError, yaml.YAMLError) as error:
        sys.exit(str(error) if not isinstance(error, yaml.YAMLError) else "Ungültige Compose-Datei.")
