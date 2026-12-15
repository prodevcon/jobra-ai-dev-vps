"""Guided first install, local diagnostics and fast-forward updates for one checkout.

The wizard never reads a shell script from the configuration file. Compose resolves
the actual settings. Manual and managed installations remain separate.
"""
import argparse
import getpass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import warnings

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
LOCAL_FILES = "compose.yaml:compose.local.yaml"
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
TAILSCALE_NAME = rf"{LABEL}\.{LABEL}\.ts\.net"
DOCKER_HELP = "Docker Engine mit Compose installieren: https://docs.docker.com/engine/install/"
WSL_HELP = "Docker Desktop starten und die Distribution unter Settings → Resources → WSL Integration aktivieren."


class Problem(Exception):
    """A failure with a safe, actionable diagnostic."""


def command_hint(action):
    """Render the next command for the shell that launched the wizard."""
    if os.environ.get("JOBRA_POWERSHELL") != "1":
        return "./setup.sh --import-projects" if action == "import" else f"./{action}.sh"
    command = r".\setup.ps1"
    distro = os.environ.get("WSL_DISTRO_NAME", "")
    if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", distro):
        command += " -Distribution " + distro
    if action != "setup":
        command += " -Action " + action
    return "in PowerShell " + command


def output(*command, timeout=30):
    """Capture stdout only. Docker diagnostics may contain private project settings."""
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=timeout, text=True).stdout.strip()


def ask(label, default, pattern):
    """Read validated non-secret input, never evaluating shell expressions."""
    while True:
        value = input(label + (f" [{default}]" if default else "") + ": ").strip() or default
        if re.fullmatch(pattern, value):
            return value
        print("Bitte die Eingabe prüfen.")


def yes(label, default=False):
    """Require an explicit yes for changes unless a harmless default is indicated."""
    return ask(label, "j" if default else "n", "(?i)j|ja|n|nein").lower().startswith("j")


def hidden(prompt):
    """Do not fall back to visible secret input on redirected terminals."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise Problem("Bitte in einem interaktiven Terminal starten.") from None


def password_record(password):
    """Return a random salt and PBKDF2 verifier matching config/local/main.go."""
    salt = secrets.token_bytes(16)
    return (salt + hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)).hex()


def credentials(local):
    """Prompt only after confirmation. No credentials enter the Compose environment."""
    if local:
        while True:
            value = hidden("Neues Hub-Passwort (mindestens 12 Zeichen): ")
            if len(value.strip()) >= 12 and value == hidden("Passwort wiederholen: "):
                return "local_password", password_record(value)
            print("Das Passwort ist zu kurz oder stimmt nicht überein.")
    print("Einmaligen Schlüssel für ein dauerhaftes Gerät unter https://login.tailscale.com/admin/settings/keys erstellen.")
    key = hidden("Tailscale-Schlüssel: ").strip()
    if not re.fullmatch(r"tskey-auth-[A-Za-z0-9_-]{12,}", key):
        raise Problem("Ungültiges Format für einen Tailscale-Anmeldeschlüssel.")
    return "ts_authkey", key


def free_ports():
    """Pick two non-privileged loopback ports. Docker checks again at bind time."""
    available = []
    for port in range(8170, 8270):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            available.append(str(port))
            if len(available) == 2:
                return available
    raise Problem("Keine zwei freien lokalen Ports zwischen 8170 und 8269.")


def installation_id(engine, name):
    """Detect a copied configuration before targeting the same Compose resources."""
    return hashlib.sha256(f"{engine}\0{ROOT}\0{name}".encode()).hexdigest()


def settings(engine, name, demo, *, ports=None, login=None, tailnet=None):
    """Build non-secret settings for exactly one ingress."""
    values = dict(AIDEV_ENGINE_ID=engine, AIDEV_INSTALL_ID=installation_id(engine, name),
                  AIDEV_INSTANCE=name, AIDEV_UID=str(os.getuid()),
                  AIDEV_GID=str(os.getgid()), AIDEV_SEED_DEMO=str(int(demo)), AIDEV_PAIRING="1")
    if ports:
        hub, workspace = ports
        # compose.local.yaml derives the T3 browser origin from the published port.
        values.update(COMPOSE_FILE=LOCAL_FILES, AIDEV_LOCAL_PORT=hub, AIDEV_LOCAL_T3_PORT=workspace,
                      AIDEV_HUB_HOSTS="hub,127.0.0.1")
    else:
        fqdn = f"{name}.{tailnet}"
        values.update(COMPOSE_PROFILES="tailscale", AIDEV_TS_HOSTNAME=name, AIDEV_HUB_HOSTS="hub," + fqdn,
                      AIDEV_T3_URL=f"https://{fqdn}:8443", AIDEV_HUB_USERS=login,
                      AIDEV_TAILSCALE_PROXY="http://workspace-egress:1055")
    return values


def address(values):
    """Return the public browser origin without any credentials."""
    if values.get("AIDEV_LOCAL_PORT"):
        return "http://127.0.0.1:" + values["AIDEV_LOCAL_PORT"]
    return values.get("AIDEV_T3_URL", "").removesuffix(":8443")


def write_config(values, secret):
    """Create new private files exclusively. Roll back only files created here."""
    folder = ROOT / "secrets"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or any(folder.iterdir()):
        raise Problem("Vorhandenes Secret-Verzeichnis prüfen. Keine Dateien ersetzt.")
    folder.chmod(0o700)
    filename, value = secret
    files = ((folder / filename, value + "\n"), (ENV, "".join(f"{k}={v}\n" for k, v in values.items())))
    created = []
    try:
        for path, text in files:
            with path.open("x", encoding="utf-8") as stream:
                created.append(path)
                path.chmod(0o600)
                stream.write(text)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def docker_target():
    """Select only the local Unix socket used by up.sh and identify its engine."""
    if sys.platform != "linux":
        raise Problem("Bitte auf Linux oder unter Windows mit WSL 2 starten. Siehe docs/windows.md.")
    if os.getuid() == 0 or os.getgid() == 0:
        raise Problem("Bitte als regulärer Benutzer starten, ohne sudo.")
    if ROOT.as_posix().startswith("/mnt/") and "microsoft" in os.uname().release.lower():
        raise Problem("In der WSL-Distribution unter ~/src installieren. Unter Windows bitte setup.ps1 aufrufen.")
    if any(k.startswith(("AIDEV_", "COMPOSE_")) for k in os.environ):
        raise Problem("Bitte ein Terminal ohne exportierte AIDEV_* oder COMPOSE_* Variablen öffnen.")
    help_text = WSL_HELP if "microsoft" in os.uname().release.lower() else DOCKER_HELP
    if not shutil.which("docker"):
        raise Problem(help_text)
    try:
        host = output("sh", "-ec", '. ./scripts/local-docker.sh; printf "%s" "$DOCKER_HOST"')
        os.environ.pop("DOCKER_CONTEXT", None)
        os.environ["DOCKER_HOST"] = host
        output("docker", "compose", "version")
        raw = output("docker", "info", "--format", "{{json .}}")
        info = json.loads(raw)
    except (subprocess.CalledProcessError, ValueError):
        raise Problem("Lokale Docker Engine oder Compose nicht erreichbar. " + help_text) from None
    if (info.get("OSType") != "linux" or not re.fullmatch(r"[\w:-]+", info.get("ID", "")) or
            any("rootless" in s or "userns" in s for s in info.get("SecurityOptions", []))):
        raise Problem("Linux-Container ohne Rootless-Modus und ohne userns-remap erforderlich.")
    print(f"✓ Docker {info['ServerVersion']} und Compose · {host}")
    return info


def check_profile(info, install=False):
    """Offer the existing pinned profile installer only on a compatible Linux host."""
    if not any("name=apparmor" in opt for opt in info.get("SecurityOptions", [])):
        return
    profile = Path("/etc/apparmor.d/aidev-workspace-v1")
    if profile.is_file() and profile.read_bytes() == (ROOT / "config/sandbox" / profile.name).read_bytes():
        return
    if "microsoft" in os.uname().release.lower():
        raise Problem("AppArmor auf dem Docker-Host prüfen. Siehe docs/windows.md.")
    if not install or not yes("Workspace-Profil mit sudo installieren? (j/n)"):
        raise Problem("Das AppArmor-Profil fehlt oder weicht ab. Siehe docs/installation.md.")
    subprocess.run(["sudo", "./scripts/install-workspace-profile.sh"], check=True)


def check_name(name):
    """Reject collisions, including stopped projects and retained named volumes."""
    label = f"label=com.docker.compose.project={name}"
    for kind in ("container", "network", "volume"):
        args = ["docker", kind, "ls", "--filter", label, "--format", "{{.ID}}" if kind == "container" else "{{.Name}}"]
        if kind == "container":
            args.append("--all")
        if output(*args):
            raise Problem("Dieser Projektname wird schon verwendet. Bitte einen anderen Namen wählen.")
    for kind in ("network", "volume"):
        if any(n.startswith(name + "_") for n in output("docker", kind, "ls", "--format", "{{.Name}}").splitlines()):
            raise Problem("Netz oder Volume mit diesem Projektnamen vorhanden. Bitte einen freien Namen wählen.")


def require_version(info, values):
    """Older Docker releases cannot guarantee localhost-only port publishing."""
    if values.get("AIDEV_LOCAL_PORT") and int(info["ServerVersion"].split(".")[0]) < 28:
        raise Problem("Für lokalen Zugriff Docker Engine auf Version 28 oder neuer aktualisieren.")


def project_candidates(*, fresh=False):
    """List only owner-controlled Git checkouts in the installation's two-level layout.

    A fresh setup must not mount unexpected content. On an existing system users
    can keep unrelated files beside repositories without importing those files.
    """
    data = ROOT / "data"
    projects = data / "projects"

    def safe_dir(path):
        if path.is_symlink() or not path.is_dir():
            return False
        info = path.stat()
        return info.st_uid == os.getuid() and not info.st_mode & 0o022

    def allowed(path):
        return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._# -]{0,63}(?<! )", path.name) and safe_dir(path)

    if fresh:
        for folder, expected in ((ROOT / "secrets", set()), (data, {projects})):
            if folder.is_symlink() or folder.exists() and (not safe_dir(folder) or set(folder.iterdir()) - expected):
                raise Problem("Vorhandene Daten gefunden. Bitte ein neues Installationsverzeichnis verwenden.")
    for path in (data, projects):
        if not path.exists() and not path.is_symlink():
            return []
        if not safe_dir(path):
            raise Problem("Projektablage und Eigentümer prüfen. Verknüpfungen sind nicht erlaubt.")
    found = []
    for group in sorted(projects.iterdir()):
        if not allowed(group):
            if fresh:
                raise Problem("Unter data/projects nur eigene, gültige Bereichsordner ablegen.")
            continue
        for repo in sorted(group.iterdir()):
            git = repo / ".git"
            if not (allowed(repo) and safe_dir(git) and not (git / "HEAD").is_symlink() and (git / "HEAD").is_file()):
                if fresh:
                    raise Problem("Unter data/projects/Bereich nur eigene Git-Projekte mit echtem .git-Ordner ablegen.")
                continue
            found.append(f"{group.name}/{repo.name}")
    return found


def confirm_import(ids):
    """Display the exact candidates before granting the workspace access."""
    print("Git-Projekte in data/projects:")
    for project in ids:
        print("  ", project)
    print("Alle Agenten dieser Installation erhalten Zugriff. Bereits in T3 bekannte Pfade werden übersprungen.")
    return yes("Diese Projekte in T3 einlesen? (j/n)")


def import_projects(ids):
    """Send only confirmed relative paths to the running installation. Never replay on update."""
    if not ids:
        return
    try:
        response = subprocess.run(["docker", "compose", "exec", "-T", "workspace", "node", "/opt/import-projects.mjs"],
                                  input=json.dumps(ids), text=True, capture_output=True,
                                  timeout=45 + 20 * len(ids), check=True)
        added = int(response.stdout.strip())
    except (subprocess.SubprocessError, ValueError):
        raise Problem(f"Import nicht abgeschlossen. Projekte in T3 prüfen und bei Bedarf {command_hint('import')} ausführen.") from None
    print(f"✓ Neu in T3: {added} · Übersprungen: {len(ids) - added}")


def configure(info):
    """Return the new installation settings and the once-only list of confirmed imports."""
    ids = project_candidates(fresh=True)
    if ids and not confirm_import(ids):
        raise Problem("Abgebrochen. Keine Konfiguration geschrieben.")
    name = ask("Name der Installation (Kleinbuchstaben, Ziffern und Bindestriche)", "aidev", LABEL)
    check_name(name)
    group = ask("Ordner für neue T3-Projekte unter data/projects", "projekte",
                r"[a-z0-9][a-z0-9_-]{0,63}")
    demo = not ids and yes("Zwei Beispielprojekte anlegen? (j/n)", True)
    local = ask("Zugriff · 1 nur dieser PC · 2 Tailscale für weitere Geräte", "1", "[12]") == "1"
    if local:
        values = settings(info["ID"], name, demo, ports=free_ports())
        # Same pattern as config/local/main.go. A colon would break Basic Auth.
        values["AIDEV_LOCAL_USER"] = ask("Benutzername für den Hub", "aidev", r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
    else:
        print("MagicDNS und HTTPS aktivieren. Den Namen deines Tailnets findest du unter https://login.tailscale.com/admin/dns.")
        tailnet = ask("Tailnet-Domain (z. B. beispiel.ts.net)", "", LABEL + r"\.ts\.net")
        login = ask("Erlaubter Tailscale-Login (E-Mail-Adresse)", "", r"[a-zA-Z0-9+_.-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]+")
        values = settings(info["ID"], name, demo, login=login, tailnet=tailnet)
    values["AIDEV_PROJECT_GROUP"] = group
    require_version(info, values)
    destination = address(values) if local else f"Tailscale im Tailnet {tailnet}"
    print(f"\n{name} · {destination} · Neue Projekte in {ROOT / 'data/projects' / group}")
    print("Agenten teilen alle Projekte und Anmeldungen. Neue Aufgaben haben standardmäßig Vollzugriff.")
    if not yes("Installation starten? (j/n)"):
        raise Problem("Abgebrochen. Keine Konfiguration geschrieben.")
    check_profile(info, install=True)
    secret = credentials(local)
    check_name(name)
    write_config(values, secret)
    return values, ids


def existing(info, *, manual=False):
    """Require the original engine for changes and check the resolved Compose plan."""
    if not ENV.is_file() or ENV.is_symlink():
        raise Problem(f"Keine reguläre .env gefunden. Bitte {command_hint('setup')} ausführen.")
    values = dict(line.split("=", 1) for line in ENV.read_text().splitlines()
                  if re.match(r"^[A-Z][A-Z0-9_]*=", line))
    engine = values.get("AIDEV_ENGINE_ID")
    if not engine and not manual:
        raise Problem("Manuelle Installation erkannt. .env bleibt erhalten. Siehe docs/betrieb.md.")
    if engine and engine != info["ID"]:
        raise Problem("Andere Docker Engine erkannt. Ziel prüfen.")
    if engine and values.get("AIDEV_INSTALL_ID") != installation_id(engine, values.get("AIDEV_INSTANCE")):
        raise Problem("Installationsordner oder Name geändert. Bitte im ursprünglichen Verzeichnis starten.")
    require_version(info, values)
    plan = output("docker", "compose", "config", "--format", "json")
    cfg = json.loads(plan)
    if not cfg.get("name") or cfg["name"] != values.get("AIDEV_INSTANCE"):
        raise Problem("Der Compose-Projektname ist nicht eindeutig.")
    subprocess.run(["python3", "scripts/check-compose.py"] +
                   (["--local-ui"] if "compose.dev.yaml" in values.get("COMPOSE_FILE", "") else []),
                   input=plan, text=True, check=True)
    for secret in cfg.get("secrets", {}).values():
        path = Path(secret["file"])
        if path.name != "hub_internal_token" and (not path.is_file() or path.is_symlink() or not path.stat().st_size):
            raise Problem(f"Zugangsdatei {path.name} fehlt oder ist ungültig.")
    return values


def sync_tailscale_name(values, configured, actual):
    """Apply the connected node's DNS name to the two wizard-managed Hub settings.

    Only a name inside the configured tailnet may replace the predicted address.
    Keep the Compose identity, requested hostname and unrelated settings intact.
    """
    if (not values.get("AIDEV_INSTALL_ID") or values.get("AIDEV_HUB_HOSTS") != "hub," + configured
            or ENV.is_symlink() or not ENV.is_file()):
        raise Problem("Eigene Tailscale-Konfiguration erkannt. AIDEV_HUB_HOSTS und AIDEV_T3_URL in .env prüfen.")
    changes = {"AIDEV_HUB_HOSTS": "hub," + actual, "AIDEV_T3_URL": f"https://{actual}:8443"}
    original = ENV.read_bytes()
    lines = set(original.splitlines())
    if any(f"{key}={value}".encode() not in lines for key, value in values.items()):
        raise Problem(".env wurde während der Einrichtung geändert. Bitte erneut prüfen.")
    updated = original
    for key, value in changes.items():
        pattern = rb"(?m)^" + key.encode() + rb"=[^\r\n]*"
        if re.findall(pattern, original) != [f"{key}={values[key]}".encode()]:
            raise Problem("Unerwartete Einträge in .env. Adressen wurden nicht geändert.")
        updated = re.sub(pattern, f"{key}={value}".encode(), updated)
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
            if ENV.is_symlink() or ENV.read_bytes() != original:
                raise Problem(".env wurde während der Einrichtung geändert. Bitte erneut prüfen.")
            temp.replace(ENV)
        finally:
            temp.unlink(missing_ok=True)
    values.update(changes)
    print(f"Tailscale hat {actual} zugewiesen. Hub-Adresse und T3-Link werden angepasst.", flush=True)
    # Only the Hub consumes these variables. Keep the connected Tailscale node running.
    try:
        subprocess.run(["docker", "compose", "up", "-d", "--no-deps", "hub"], check=True)
    except subprocess.CalledProcessError:
        raise Problem(f".env wurde aktualisiert. Zum Starten des Hubs bitte {command_hint('setup')} erneut ausführen.") from None


def check_tailscale(values, *, sync_dns):
    """Compare only this Compose node's MagicDNS name with the configured T3 origin."""
    try:
        status = json.loads(output("docker", "compose", "exec", "-T", "tailscale", "tailscale",
                                   "--socket=/tmp/tailscaled.sock", "status", "--json"))
    except (subprocess.CalledProcessError, ValueError):
        return "Tailscale noch nicht verbunden."
    if not isinstance(status, dict) or status.get("BackendState") != "Running":
        return "Tailscale noch nicht verbunden."
    node = status.get("Self")
    dns = node.get("DNSName") if isinstance(node, dict) else None
    actual = dns.removesuffix(".").lower() if isinstance(dns, str) else ""
    if not re.fullmatch(TAILSCALE_NAME, actual):
        return "Tailscale meldet noch keinen gültigen DNS-Namen. MagicDNS prüfen."
    match = re.fullmatch(rf"https://({TAILSCALE_NAME}):8443", values.get("AIDEV_T3_URL", ""))
    if not match:
        return "T3-Adresse in AIDEV_T3_URL prüfen."
    configured = match[1]
    if actual == configured:
        return ""
    message = f"Tailscale-Gerätenamen prüfen. Tailscale meldet {actual}. In .env steht {configured}."
    if actual.partition(".")[2] != configured.partition(".")[2]:
        raise Problem(message + " Das Tailnet weicht ab. Die Konfiguration bleibt unverändert.")
    if not sync_dns:
        if values.get("AIDEV_INSTALL_ID"):
            return message + f" Zum Abgleich bitte {command_hint('setup')} ausführen."
        return message + " AIDEV_HUB_HOSTS und AIDEV_T3_URL in .env prüfen."
    sync_tailscale_name(values, configured, actual)
    return "Hub übernimmt den Tailscale-Gerätenamen."


def ready(values, *, sync_dns=False):
    """Check services and ingress. Only a confirmed setup may reconcile the Tailscale name."""
    raw = output("docker", "compose", "ps", "--all", "--format", "json")
    rows = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines()]
    rows = {row["Service"]: row for row in rows}
    expected = ["hub", "workspace", "timer"]
    if values.get("AIDEV_LOCAL_PORT"):
        expected.append("local-access")
    elif "tailscale" in values.get("COMPOSE_PROFILES", "").split(","):
        expected.append("tailscale")
    for name in expected:
        row = rows.get(name, {})
        if row.get("State") != "running" or (name in ("hub", "workspace") and row.get("Health") != "healthy"):
            return f"{name} ist noch nicht bereit."
    if "local-access" in expected:
        client = http.client.HTTPConnection("127.0.0.1", int(values["AIDEV_LOCAL_PORT"]), timeout=3)
        try:
            client.request("GET", "/")
            response = client.getresponse()
            if response.status != 401 or not response.getheader("WWW-Authenticate", "").startswith("Basic "):
                return "Lokale Anmeldung nicht bestätigt."
        except (OSError, http.client.HTTPException):
            return "Lokaler Zugang noch nicht erreichbar."
        finally:
            client.close()
        # WSL need not resolve browser-only .localhost names. Check the exact
        # authority that the browser will use via the local Docker binding.
        port = int(values["AIDEV_LOCAL_T3_PORT"])
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            client.request("GET", "/welcome", headers={"Host": f"t3.localhost:{port}"})
            if client.getresponse().status != 200:
                return "T3-Einrichtung unter t3.localhost nicht erreichbar. Bitte die Installation aktualisieren."
        except (OSError, http.client.HTTPException):
            return "Lokaler T3-Zugang noch nicht erreichbar."
        finally:
            client.close()
    elif "tailscale" in expected:
        return check_tailscale(values, sync_dns=sync_dns)
    return ""


def report_project_path(values):
    """Compare the live T3 directory with the configured mount by device and inode."""
    group = values.get("AIDEV_PROJECT_GROUP") or "projekte"
    alias = "/data/work-state/t3/projects"
    target = f"/data/projects/{group}"
    result = subprocess.run(["docker", "compose", "exec", "-T", "workspace", "test", alias, "-ef", target])
    if result.returncode == 0:
        print(f"✓ Gemeinsame Projektablage · {alias} → {target}")
        print("Host →", ROOT / "data/projects" / group)
    else:
        print("Hinweis: Gemeinsame Projektablage nicht bestätigt. T3-Profil und Projektordner prüfen. "
              "Siehe docs/workspace.md.")


def start(values):
    """Build, wait for the installation and run the existing model-free sandbox check."""
    print("Images bauen und Dienste starten …", flush=True)
    subprocess.run(["./scripts/up.sh"], check=True)
    deadline = time.monotonic() + 180
    while message := ready(values, sync_dns=True):
        if time.monotonic() >= deadline:
            raise Problem(message + f" Bitte {command_hint('doctor')} ausführen.")
        time.sleep(3)
    with (ROOT / "tests/sandbox.sh").open("rb") as script:
        subprocess.run(["docker", "compose", "exec", "-T", "workspace", "sh"], stdin=script, check=True, timeout=90)
    print("✓ Container und Sandbox geprüft")
    report_project_path(values)
    if values.get("AIDEV_LOCAL_PORT"):
        print(f"Anmeldung mit Benutzer {values.get('AIDEV_LOCAL_USER', 'aidev')} und deinem Hub-Passwort.")
        print("T3 über die Verbindungshilfe im Hub mit t3.localhost koppeln, auch beim Wechsel von 127.0.0.1.")
    print("Hub öffnen →", address(values))
    if values.get("COMPOSE_PROFILES") == "tailscale":
        print("T3-Adresse →", values["AIDEV_T3_URL"])


def main():
    """Run the explicitly chosen action. Diagnostics never start or update services."""
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["setup", "doctor", "update"])
    parser.add_argument("--import-projects", action="store_true")
    args = parser.parse_args()
    if args.import_projects and args.command != "setup":
        parser.error("--import-projects ist nur mit setup möglich")
    command = "import" if args.import_projects else args.command
    os.chdir(ROOT)
    print("Jobra AI-Dev · " + {"setup": "Einrichtung", "doctor": "Diagnose", "update": "Update", "import": "Projektimport"}[command])
    info = docker_target()
    if command == "setup" and not ENV.exists() and not ENV.is_symlink():
        values, ids = configure(info)
        start(values)
        import_projects(ids)
        return
    values = existing(info, manual=command == "doctor")
    if command == "import":
        if message := ready(values):
            raise Problem(message)
        ids = project_candidates()
        if not ids:
            print("Keine geeigneten Git-Projekte gefunden.")
        elif confirm_import(ids):
            import_projects(ids)
        return
    check_profile(info, install=command == "setup")
    if command == "doctor":
        if message := ready(values):
            raise Problem(message)
        report_project_path(values)
        print("✓ Dienste bereit", address(values))
        return
    if command == "update":
        if output("git", "status", "--porcelain"):
            raise Problem("Lokale Änderungen zuerst prüfen. Es wurde kein Update gestartet.")
        try:
            upstream = output("git", "rev-parse", "--abbrev-ref", "@{upstream}")
        except subprocess.CalledProcessError:
            raise Problem("Kein verknüpfter Git-Branch gefunden. Bitte mit git status --short --branch prüfen.") from None
        if not yes(f"Aufträge beendet und Daten gesichert? {values['AIDEV_INSTANCE']} von {upstream} aktualisieren? (j/n)"):
            return
        subprocess.run(["git", "pull", "--ff-only"], check=True)
        # Continue with the new entry point and recheck its settings before restarting.
        os.execv("./setup.sh", ["./setup.sh"])
    elif yes(f"{values['AIDEV_INSTANCE']} mit vorhandenen Einstellungen neu bauen und starten? (j/n)"):
        start(values)


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nAbgebrochen.")
    except Problem as error:
        sys.exit(str(error))
    except (OSError, ValueError, subprocess.SubprocessError, KeyError):
        guide = "windows" if os.environ.get("JOBRA_POWERSHELL") == "1" else "installation"
        sys.exit(f"Prüfung oder Befehl fehlgeschlagen. Docker-Ziel, Git und Konfiguration prüfen. Hilfe unter docs/{guide}.md")
