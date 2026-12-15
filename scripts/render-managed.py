#!/usr/bin/env python3
"""Render the managed stack with prebuilt images and a host project directory."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def render(*, host_dir=None, enroll=False):
    """Return the managed Compose template with runtime placeholders intact.

    Args:
        host_dir: Absolute installation directory on the VPS. When omitted,
            retain the relative project mount and the legacy enrollment variable.
        enroll: Mount the VPS-local, single-use Tailscale key for the first start.

    Raises:
        ValueError: The encoded template exceeds the API limit of 8192 bytes.
    """
    config = yaml.safe_load((ROOT / "compose.yaml").read_text())
    for key in ("x-hardening", "x-owner", "x-projects", "secrets", "configs"):
        del config[key]
    config["name"] = "${AIDEV_INSTANCE:?missing instance}"
    config["volumes"]["hub-auth"] = {}
    services = config["services"]
    hub, timer, workspace, ts = (services[k] for k in ("hub", "timer", "workspace", "tailscale"))
    for name, service in services.items():
        service.pop("secrets", None)
        service.pop("profiles", None)
        if service.pop("build", None) and name != "tailscale":
            service["image"] = ("${WORKSPACE_IMAGE:?missing workspace image}" if name == "workspace"
                                else "${HUB_IMAGE:?missing hub image}")
        service["cpus"] = "1.5" if name == "workspace" else "0.35"
        service["logging"] = {"driver": "json-file", "options": {"max-size": "5m", "max-file": "2"}}
    for service in (hub, timer):
        service["environment"]["HUB_INTERNAL_TOKEN_FILE"] = "/run/hub-auth/token"
    hub["volumes"].append("hub-auth:/run/hub-auth")
    timer["volumes"] = ["hub-auth:/run/hub-auth:ro"]
    # The timer starts after the Hub's health check. No token goes to the control plane.
    hub["command"] = ["python3", "-c", """import os, secrets
from pathlib import Path
os.umask(0o077)
p = Path(os.environ['HUB_INTERNAL_TOKEN_FILE'])
if not p.exists():
    tmp = p.with_suffix('.tmp')
    tmp.write_text(secrets.token_urlsafe(48))
    tmp.replace(p)
os.execv('/usr/local/bin/python3', ['python3', '/app/app.py'])
"""]
    hub["environment"].update(HUB_ALLOWED_USERS="${AIDEV_HUB_USERS:?missing login}",
                              HUB_ALLOWED_HOSTS="hub,${AIDEV_FQDN:?missing domain}",
                              HUB_T3_URL="https://${AIDEV_FQDN:?missing domain}:8443", HUB_PAIRING="1")
    hub["environment"]["HUB_DISPATCHER"] = "t3"
    workspace["environment"].update(AIDEV_PAIRING="1", AIDEV_SEED_DEMO="1")
    workspace["mem_limit"] = "3g"
    workspace["environment"].update(http_proxy="http://workspace-egress:1055", https_proxy="http://workspace-egress:1055")
    workspace["security_opt"] = [
        "seccomp=${WORKSPACE_SECCOMP:?path to the workspace seccomp profile}" if opt.startswith("seccomp=") else opt
        for opt in workspace["security_opt"]
    ]
    del ts["configs"], hub["configs"], hub["environment"]["HUB_REVIEW_FILE"]
    rules = (ROOT / "config/reviews.toml").read_text(encoding="utf-8")
    hub["environment"]["HUB_REVIEW_RULES"] = rules.replace("$", "$$")
    ts["image"] = "${TAILSCALE_IMAGE:?missing Serve image}"
    ts["environment"].update(TS_HOSTNAME="${AIDEV_INSTANCE:?missing instance}",
                             TS_AUTHKEY="${AIDEV_ENROLL_KEY:-}")
    if host_dir:
        # Manager-controlled Compose directories may change during a redeploy.
        for service in (hub, workspace):
            for mount in service["volumes"]:
                if isinstance(mount, dict) and mount["target"] == "/data/projects":
                    mount["source"] = f"{host_dir}/data/projects"
        del ts["environment"]["TS_AUTHKEY"]
        if enroll:
            # Only the file path travels through the manager API.
            ts["environment"]["TS_AUTHKEY"] = "file:/run/secrets/ts_authkey"
            ts["volumes"].append({
                "type": "bind", "source": f"{host_dir}/secrets/ts_authkey",
                "target": "/run/secrets/ts_authkey", "read_only": True,
                "bind": {"create_host_path": False},
            })
    ts["healthcheck"] = {"test": ["CMD-SHELL", "tailscale --socket=/tmp/tailscaled.sock status >/dev/null 2>&1"],
                         "interval": "30s", "timeout": "5s", "retries": 3}
    content = yaml.safe_dump(config, sort_keys=False, width=200)
    if len(content.encode()) > 8192:
        raise ValueError("Compose API size limit exceeded")
    return content


if __name__ == "__main__":
    print(render(), end="")
