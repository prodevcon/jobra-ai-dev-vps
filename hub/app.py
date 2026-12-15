"""Hub: static UI, project catalog, task board API and the internal hand-over API.

Tests can call `handle()` without starting the HTTP listener. Pairing and live
workspace operations can still use Unix sockets. `serve()` runs the HTTP loop.
`python3 app.py timer` runs the per-minute timer that calls the hub's internal
tick endpoint; the hub stays the only writer of its database.
"""
import gzip
import hashlib
import hmac
import html
import json
import os
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import artifacts
import dispatch
import live
import tasks
import uploads

SCHEMA_VERSION = tasks.SCHEMA_VERSION
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._# -]{0,63}(?<! )\Z")
REQUIRED = ("HUB_PROJECTS_DIR", "HUB_STATE_DIR", "HUB_ALLOWED_HOSTS")
MAX_BODY = 131072  # Byte limit on the JSON body, separate from character limits on task fields.
UPLOAD_TYPE = "application/vnd.hub.task"
# The Hub has a 256 MiB memory limit. Bound simultaneous binary bodies separately from JSON.
_UPLOAD_SLOTS = threading.BoundedSemaphore(2)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
STATIC = {
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    # The same explicit list controls module delivery and development reloads.
    **{f"/static/{name}": (name, "text/javascript; charset=utf-8") for name in (
        "app.js", "projects.js", "board.js", "tasks.js", "task-form.js", "task-inputs.js",
        "models.js", "ui.js", "reports.js", "vendor/markdown-it.min.js",
    )},
    "/static/logo.svg": ("logo.svg", "image/svg+xml"),
}
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                               "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
INTERNAL_OPS = ("claim", "bind", "sent", "fail", "progress", "question", "result", "verdict", "tick")
COMPRESSIBLE_TYPES = ("text/", "application/json", "image/svg+xml")
_STATIC_CACHE = {}
_INDEX_CACHE = None
_TOKEN_CACHE = {}
_CATALOG_LOCK = threading.Lock()
_CATALOG_INFLIGHT = {}


class ConfigError(Exception):
    """Signal a startup configuration or state schema the Hub cannot use."""
    pass


def load_config(env):
    """Build the Hub configuration without starting background workers.

    Args:
        env: Environment mapping for this installation.

    Returns:
        Paths, access settings, catalog and the selected dispatcher.

    Raises:
        ConfigError: Required settings are missing or the URL, catalog or
            dispatcher configuration is invalid.
    """
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        raise ConfigError("Missing required configuration: " + ", ".join(missing))
    t3_url = env.get("HUB_T3_URL", "")
    local = env.get("HUB_LOCAL_ORIGIN", "")
    if local:
        # Only T3 uses the dedicated browser hostname for device sign-in.
        for host, url in (("127.0.0.1", local), ("t3.localhost", t3_url)):
            match = re.fullmatch("http://" + re.escape(host) + r":([1-9][0-9]{3,4})", url)
            if not match or not 1024 <= int(match[1]) <= 65535:
                raise ConfigError("Local access requires explicit loopback ports")
        if (urlsplit(local).port == urlsplit(t3_url).port or env.get("HUB_ALLOWED_USERS") or
                env["HUB_ALLOWED_HOSTS"] != "hub,127.0.0.1"):
            raise ConfigError("Local access and Tailscale must be configured separately")
    elif t3_url and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]+)?/?", t3_url):
        raise ConfigError("HUB_T3_URL must be a plain https origin")
    try:
        if env.get("HUB_DISPATCHER") == "t3":
            dispatcher = live.Live()
            catalog = dispatcher.catalog
        else:
            catalog = tasks.load_catalog(env.get("HUB_MODELS_FILE"))
            dispatcher = dispatch.make_dispatcher(env.get("HUB_DISPATCHER", ""), catalog)
    except (OSError, ValueError) as e:
        raise ConfigError(str(e)) from None
    return {
        "projects": env["HUB_PROJECTS_DIR"],
        "state": env["HUB_STATE_DIR"],
        "attachments": env.get("HUB_ATTACHMENTS_DIR"),
        "db": os.path.join(env["HUB_STATE_DIR"], "hub.db"),
        "hosts": {h.strip().lower() for h in env["HUB_ALLOWED_HOSTS"].split(",") if h.strip()},
        "users": {u.strip() for u in env.get("HUB_ALLOWED_USERS", "").split(",") if u.strip()},
        "token_file": env.get("HUB_INTERNAL_TOKEN_FILE", ""),
        "brand": env.get("HUB_BRAND", "").strip()[:60] or "Jobra AI-Dev",
        "t3_url": t3_url,
        "local": local,
        "pairing": env.get("HUB_PAIRING") == "1",
        "ui_dev": env.get("HUB_UI_DEV") == "1",
        "catalog": catalog,
        "dispatcher": dispatcher,
        "port": int(env.get("HUB_PORT", "8080")),
    }


def init_state(state_dir):
    """Create, open or migrate the state database and record one boot. Returns (path, boots)."""
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, "hub.db")
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = NORMAL")
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            row = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
            if row is None:
                db.execute("INSERT INTO meta VALUES ('schema', '1')")
                row = ("1",)
            current = int(row[0])
            if current > SCHEMA_VERSION or current < 1:
                # Refuse unknown schemas instead of silently overwriting them.
                raise ConfigError("Unsupported state schema %s" % row[0])
            tasks.migrate(db, current)
            db.execute("INSERT OR IGNORE INTO meta VALUES ('boots', '0')")
            db.execute("UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key='boots'")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")
        boots = int(db.execute("SELECT value FROM meta WHERE key='boots'").fetchone()[0])
    finally:
        db.close()
    return path, boots


SKIP_DIRS = {".git", ".cache", "__pycache__", "node_modules", "build", "dist", "target",
             ".next", "coverage", "logs", "log", "runtime", "uploads", "tmp", ".venv"}


def _changed_at(path):
    """Use worktree timestamps, including files that have not been committed yet."""
    try:
        out = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", path,
             "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True, check=True, timeout=5,
            env={"PATH": os.environ.get("PATH", ""), "GIT_OPTIONAL_LOCKS": "0", "HOME": "/nonexistent"},
        )
    except (OSError, subprocess.SubprocessError):
        out = None  # Git unavailable: fall back to a filtered metadata walk.
    latest = None
    if out is not None:
        # Stat the git-filtered file list directly instead of walking ignored trees.
        for raw in out.stdout.split(b"\0"):
            if not raw:
                continue
            rel = os.fsdecode(raw)
            parts = rel.split("/")
            if parts[-1].endswith(".log") or any(part in SKIP_DIRS for part in parts[:-1]):
                continue
            try:
                meta = os.lstat(os.path.join(path, rel))
            except OSError:
                continue
            if stat.S_ISREG(meta.st_mode):
                stamp = meta.st_mtime_ns // 1_000_000
                if latest is None or stamp > latest:
                    latest = stamp
        return latest
    for root, dirs, names in os.walk(path):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
        for name in names:
            if name.endswith(".log"):
                continue
            try:
                meta = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            if stat.S_ISREG(meta.st_mode):
                stamp = meta.st_mtime_ns // 1_000_000
                if latest is None or stamp > latest:
                    latest = stamp
    return latest


def _project_badge(path):
    """Read just the color and initials of T3's generated badge, never serve repository SVG."""
    try:
        assets = os.path.join(path, "assets")
        if os.path.realpath(assets) != assets:
            return None
        folder = os.open(assets, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open("icon.svg", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        finally:
            os.close(folder)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 2048:
                return None
            # A checkout can be replaced while the catalog scan is running.
            if os.readlink(f"/proc/self/fd/{fd}") != os.path.join(assets, "icon.svg"):
                return None
            svg = os.read(fd, 2048).decode("utf-8")
        finally:
            os.close(fd)
    except (OSError, UnicodeError):
        return None
    color = re.search(r'<rect width="64" height="64" rx="14" fill="(#[0-9a-fA-F]{6})"', svg)
    text = re.search(r'<text [^>]*>([^<>]{1,4})</text>', svg)
    if color and text and text[1].isalnum():
        return {"background": color[1], "text": text[1]}
    return None


def _scan_repo(item):
    """Enrich one catalog entry with its commit and worktree activity time."""
    group, name, ppath = item
    head = tasks.git_head(ppath)
    return {"id": group + "/" + name, "group": group, "name": name,
            "head": head[:7] if head else None, "changedAt": _changed_at(ppath),
            "badge": _project_badge(ppath)}


def scan_catalog(base, git=True, allowed=None):
    """List `<group>/<project>` directories that contain a git repository.

    Symlinks and names outside NAME_RE are skipped so a catalog entry can never
    point outside the project base.
    """
    repos = []
    try:
        groups = sorted(
            (e.name, e.path) for e in os.scandir(base)
            if NAME_RE.match(e.name) and not e.is_symlink() and e.is_dir(follow_symlinks=False)
        )
    except OSError:
        return []
    for group, gpath in groups:
        try:
            projects = sorted(
                (e.name, e.path) for e in os.scandir(gpath)
                if NAME_RE.match(e.name) and not e.is_symlink() and e.is_dir(follow_symlinks=False)
            )
        except OSError:
            continue
        for name, ppath in projects:
            if allowed is not None and group + "/" + name not in allowed:
                continue
            git_dir = os.path.join(ppath, ".git")
            try:
                if not stat.S_ISDIR(os.lstat(git_dir).st_mode):
                    continue
            except OSError:
                continue
            repos.append((group, name, ppath))
    if not git:
        return [{"id": g + "/" + n, "group": g, "name": n, "head": None, "changedAt": None}
                for g, n, _ in repos]
    if len(repos) <= 1:
        return [_scan_repo(item) for item in repos]
    with ThreadPoolExecutor(max_workers=min(8, len(repos))) as pool:
        return list(pool.map(_scan_repo, repos))


def _scan_catalog_coalesced(base, allowed=None):
    """Share an in-flight catalog scan across concurrent requests without stale caching."""
    key = (base, None if allowed is None else frozenset(allowed))
    with _CATALOG_LOCK:
        slot = _CATALOG_INFLIGHT.get(key)
        if slot is None:
            slot = [threading.Event(), None, None]
            _CATALOG_INFLIGHT[key] = slot
            leader = True
        else:
            leader = False
    if not leader:
        slot[0].wait()
        if slot[2] is not None:
            raise slot[2]
        return slot[1]
    try:
        slot[1] = scan_catalog(base, allowed=allowed)
        return slot[1]
    except BaseException as exc:
        slot[2] = exc
        raise
    finally:
        with _CATALOG_LOCK:
            if _CATALOG_INFLIGHT.get(key) is slot:
                del _CATALOG_INFLIGHT[key]
        slot[0].set()


def _hostname(host):
    """Strip the port while preserving the colons inside a bracketed IPv6 address."""
    host = (host or "").strip().lower()
    if host.startswith("["):  # IPv6 literal
        return host[1:host.find("]")] if "]" in host else ""
    return host.split(":")[0]


def _token(cfg):
    """Return the internal token or None if absent, unreadable or too short."""
    path = cfg["token_file"]
    if not path:
        return None
    try:
        meta = os.stat(path)
        key = (meta.st_mtime_ns, meta.st_size)
        cached = _TOKEN_CACHE.get(path)
        if cached and cached[0] == key:
            return cached[1]
        with open(path, encoding="utf-8") as f:
            token = f.read().strip()
    except OSError:
        _TOKEN_CACHE.pop(path, None)
        return None
    valid = token if len(token) >= 32 else None  # refuse weak or empty tokens
    _TOKEN_CACHE[path] = (key, valid)
    return valid


def _json_body(headers, body):
    """Return an HTTP status and either a JSON object or a validation error."""
    if (headers.get("content-type") or "").split(";")[0].strip().lower() != "application/json":
        return 415, {"error": "JSON erforderlich"}
    if not body or len(body) > MAX_BODY:
        return 413, {"error": "Anfrage zu groß oder leer"}
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError):
        return 400, {"error": "Ungültiges JSON"}
    if not isinstance(payload, dict):
        return 400, {"error": "JSON-Objekt erforderlich"}
    return 200, payload


def _same_origin(cfg, headers):
    """Browser writes must come from an allowed origin of this hub."""
    if cfg.get("local") and headers.get("origin") != cfg["local"]:
        return False
    origin = urlsplit(headers.get("origin") or "")
    if origin.scheme not in ("http", "https") or _hostname(origin.netloc) not in cfg["hosts"]:
        return False
    return (headers.get("sec-fetch-site") or "same-origin") == "same-origin"


def _static_asset(name):
    """Return cached (raw_bytes, gz_bytes_or_None, etag) for a static file."""
    path = os.path.join(STATIC_DIR, name)
    meta = os.stat(path)
    sig = (meta.st_mtime_ns, meta.st_size)
    cached = _STATIC_CACHE.get(name)
    if cached and cached[0] == sig:
        return cached[1]
    with open(path, "rb") as f:
        raw = f.read()
    etag = '"' + hashlib.sha256(raw).hexdigest()[:16] + '"'
    gz = gzip.compress(raw, compresslevel=6) if len(raw) >= 512 else None
    entry = (raw, gz, etag)
    _STATIC_CACHE[name] = (sig, entry)
    return entry


def _ui_version():
    """Watch only the allowlisted UI files, and never follow links into container state."""
    def stamp(name):
        entry = os.lstat(os.path.join(STATIC_DIR, name))
        if not stat.S_ISREG(entry.st_mode):
            raise OSError("Expected a regular UI file")
        return str(entry.st_mtime_ns)

    page = [stamp("index.html")] + [stamp(name) for name, _ in STATIC.values() if name != "style.css"]
    return {"page": "-".join(page), "style": stamp("style.css")}


def _index(cfg):
    """Cache the template before injecting the escaped installation name."""
    global _INDEX_CACHE
    path = os.path.join(STATIC_DIR, "index.html")
    meta = os.stat(path)
    sig = (meta.st_mtime_ns, meta.st_size)
    if _INDEX_CACHE is None or _INDEX_CACHE[0] != sig:
        with open(path, encoding="utf-8") as f:
            _INDEX_CACHE = (sig, f.read())
    return _INDEX_CACHE[1].replace("{{BRAND}}", html.escape(cfg["brand"])).encode()


def _active_projects(cfg):
    """Allow only the current T3 environment in live mode. Offline fixtures use disk discovery."""
    dispatcher = cfg["dispatcher"]
    if not isinstance(dispatcher, live.Live):
        return None
    environment, projects = dispatcher.project_info
    if not environment or environment != dispatcher.catalog.get("environmentId") or not dispatcher.catalog["online"]:
        return {}
    return projects


def _known(cfg):
    """Collect project IDs for write validation without reading Git history."""
    return {e["id"] for e in scan_catalog(cfg["projects"], git=False, allowed=_active_projects(cfg))}


def _head_of(cfg):
    """Build a commit lookup that rejects resolved paths outside the project base."""
    base = os.path.realpath(cfg["projects"])

    def head(project):
        path = os.path.realpath(os.path.join(base, project))
        return tasks.git_head(path) if path.startswith(base + os.sep) else None
    return head


def _board(cfg, conn, path):
    """Select the live snapshot or the configured local catalog for this request."""
    query = parse_qs(path.partition("?")[2])
    archive = query.get("archive") == ["1"]
    value = query.get("detail", [""])[0]
    detail = int(value) if re.fullmatch(r"[1-9][0-9]{0,14}", value) else None
    if isinstance(cfg["dispatcher"], live.Live):
        dispatcher = cfg["dispatcher"]
        data = live.board(conn, dispatcher.catalog, cfg["t3_url"], dispatcher.sessions, archive=archive, detail=detail)
        data["t3"]["projectsVersion"] = dispatcher.projects_version
        return data
    return tasks.board(conn, cfg["catalog"], cfg["dispatcher"] is not None, archive=archive, detail=detail)


def _etag_matches(etag, header):
    """Compare a single server tag against a list of weak or strong client tags."""
    return bool(etag and header) and etag in (tag.strip().removeprefix("W/") for tag in header.split(","))


def _board_etag(cfg, path="/api/tasks"):
    """Compute the board tag from database state and the published T3 snapshots."""
    try:
        st = os.stat(cfg["db"])
    except OSError:
        return None
    try:
        wal = os.stat(cfg["db"] + "-wal")
        wal_sig = (wal.st_mtime_ns, wal.st_size)
    except OSError:
        wal_sig = (0, 0)
    disp = cfg["dispatcher"]
    if isinstance(disp, live.Live):
        # Hash the published snapshots themselves. An independent counter can lag a thread switch.
        cat_sig = ("live", disp.catalog, disp.sessions, disp.projects_version, cfg["t3_url"])
    else:
        cat_sig = ("static", id(cfg["catalog"]), disp is not None, cfg["t3_url"])
    raw = repr((path, tasks.db_generation(), st.st_mtime_ns, st.st_size, wal_sig, cat_sig)).encode()
    return '"b-' + hashlib.sha256(raw).hexdigest()[:16] + '"'


def _allowed_user(cfg, headers, peer, host):
    """Trust only the configured ingress on the private Hub network."""
    if cfg.get("local"):
        try:
            return ("http://" + host == cfg["local"] and
                    peer == socket.gethostbyname("local-access"))
        except OSError:
            return False
    if not cfg["users"]:
        return peer == "127.0.0.1"  # local test client only
    if headers.get("tailscale-user-login") not in cfg["users"]:
        return False
    try:
        # Resolve on each request so a replaced Serve container gets its new address.
        return peer == socket.gethostbyname("tailscale")
    except OSError:
        return False


def _pair_device(cfg, host, headers, body):
    """Restrict pairing to the same single operator."""
    # handle() already checked the password gateway or the single Serve operator.
    tailscale = (len(cfg["users"]) == 1 and cfg["t3_url"] == f"https://{host}:8443"
                 and headers.get("origin") == f"https://{host}")
    if not cfg["pairing"] or not (cfg.get("local") or tailscale) or not _same_origin(cfg, headers):
        return 403, {"error": "Einrichtung nicht erlaubt"}
    if _json_body(headers, body) != (200, {}):
        return 400, {"error": "Ungültige Kopplungsanfrage"}
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(18)
            client.connect("/run/pairing/device.sock")
            with client.makefile("rb") as stream:
                token = stream.read(513)
        if re.fullmatch(rb"[A-Za-z0-9_.~-]{10,512}", token):
            return 200, {"credential": token.decode("ascii")}
    except OSError:
        pass
    return 503, {"error": "Kopplung momentan nicht verfügbar"}


def handle(cfg, method, path, host, boots, headers=None, body=b"", *, peer="127.0.0.1", board_etag=None):
    """Return an HTTP status with JSON data, a static byte pair or an artifact response."""
    if isinstance(cfg["dispatcher"], live.Live):
        cfg = {**cfg, "catalog": cfg["dispatcher"].catalog}
    headers = headers or {}
    if _hostname(host) not in cfg["hosts"]:
        return 421, {"error": "host_not_allowed"}
    route = path.split("?", 1)[0]
    internal = route.startswith("/internal/")
    setup = route == "/api/pair"
    if method not in ("GET", "HEAD") and not (method == "POST" and (internal or setup or route in ("/api/tasks", "/api/order"))):
        return 405, {"error": "method_not_allowed"}
    if route == "/api/health":
        return 200, {"status": "ok", "schema": SCHEMA_VERSION, "boots": boots}
    if not internal and not _allowed_user(cfg, headers, peer, host):
        return 403, {"error": "Kein Zugang für diesen Benutzer"}
    if cfg.get("ui_dev"):
        if route == "/ui-reload.js":
            with open("/run/ui-reload.js", "rb") as script:
                return 200, (script.read(), "text/javascript; charset=utf-8")
        if route in ("/", "/api/ui-version") or route in STATIC:
            try:
                version = _ui_version()
            except OSError:
                return 503, {"error": "ui_unavailable"}
            if route == "/api/ui-version":
                return 200, version
            if route == "/":
                tag = ('<script defer src="/ui-reload.js" data-page="{page}" '
                       'data-style="{style}"></script>').format(**version).encode()
                return 200, (_index(cfg).replace(b"</head>", tag + b"</head>"), "text/html; charset=utf-8")
    if route == "/":
        return 200, (_index(cfg), "text/html; charset=utf-8")
    if route in STATIC:
        name, ctype = STATIC[route]
        raw, _, _ = _static_asset(name)
        return 200, (raw, ctype)
    if route == "/api/config":
        return 200, {"brand": cfg["brand"], "t3Url": cfg["t3_url"] or None,
                     "pairing": cfg["pairing"] and (bool(cfg.get("local")) or len(cfg["users"]) == 1)}
    if setup and method == "POST":
        return _pair_device(cfg, host, headers, body)
    if route == "/api/catalog":
        info = _active_projects(cfg)
        entries = _scan_catalog_coalesced(cfg["projects"], info)
        if info is not None:
            entries = [dict(entry, t3=info[entry["id"]]) for entry in entries]
        return 200, {"scannedAt": int(time.time() * 1000), "entries": entries}
    artifact = artifacts.ROUTE.fullmatch(route)
    if not artifact and route not in ("/api/tasks", "/api/order") and not internal:
        return 404, {"error": "not_found"}

    payload = None
    manifest, content = [], b""
    if method == "POST":
        if internal:
            expected = _token(cfg)
            if expected is None:
                return 403, {"error": "Interne Schnittstelle nicht eingerichtet"}
            given = headers.get("authorization") or ""
            if not hmac.compare_digest(given.encode(), ("Bearer " + expected).encode()):
                return 403, {"error": "Nicht berechtigt"}
        elif not _same_origin(cfg, headers):
            return 403, {"error": "Nur Aufrufe von dieser Website erlaubt"}
        binary = route == "/api/tasks" and headers.get("content-type") == UPLOAD_TYPE
        if binary:
            # One JSON line followed by the exact file bytes keeps a save atomic without
            # expanding files into base64 or leaving uploads behind on dialog cancellation.
            end = body.find(b"\n", 0, MAX_BODY + 1)
            if end < 1 or len(body) - end - 1 > uploads.MAX_TOTAL:
                return 413, {"error": "Ungültige oder zu große Dateiübertragung."}
            content = memoryview(body)[end + 1:]
            body = body[:end]
            headers = {**headers, "content-type": "application/json"}
        status, payload = _json_body(headers, body)
        if status != 200:
            return status, payload
        if binary:
            manifest = payload.pop("uploads", None)
            if not manifest:
                return 400, {"error": "Dateiangaben fehlen."}
    elif internal:
        return 405, {"error": "method_not_allowed"}
    elif route == "/api/tasks" and _etag_matches(board_etag or _board_etag(cfg, path), headers.get("if-none-match")):
        return 304, (b"", "")

    try:
        conn = tasks.connect(cfg["db"])
    except sqlite3.Error:
        return 503, {"error": "Ablage momentan nicht erreichbar"}
    try:
        if artifact:
            if not isinstance(cfg["dispatcher"], live.Live):
                return artifacts.UNAVAILABLE
            if (headers.get("sec-fetch-site", "none") not in ("same-origin", "none") and
                    not (headers.get("sec-fetch-mode") == "navigate" and headers.get("sec-fetch-dest") == "document")):
                return 403, {"error": "Nur aus dem Hub erreichbar"}
            try:
                return artifacts.fetch(conn, cfg["dispatcher"], artifact)
            except (OSError, ValueError, TypeError, KeyError, live.BridgeError):
                return artifacts.UNAVAILABLE
        if route == "/api/order":
            if payload is None:
                return 200, tasks.read_order(conn)
            return 200, tasks.save_order(conn, payload, _known(cfg))
        if route == "/api/tasks":
            if payload is not None:
                action = payload.get("action")
                needs_known = action in ("create", "update") or (action == "move" and payload.get("to") == "working")
                if needs_known and isinstance(cfg["dispatcher"], live.Live) and not cfg["catalog"]["online"]:
                    return 503, {"error": "T3 ist momentan nicht erreichbar."}
                try:
                    with uploads.stage(conn, cfg["attachments"], payload, manifest, content) as batch:
                        follow_up = tasks.apply_action(conn, cfg["catalog"], payload,
                                                       _known(cfg) if needs_known else (), _head_of(cfg), batch)
                except uploads.Invalid as exc:
                    return 400, {"error": str(exc)}
                except OSError:
                    return 503, {"error": "Ablage für Anhänge momentan nicht erreichbar."}
                if follow_up:
                    tasks.deliver(conn, follow_up, cfg["dispatcher"])
            return 200, _board(cfg, conn, path)
        op = route[len("/internal/"):]
        if op not in INTERNAL_OPS:
            return 404, {"error": "not_found"}
        if op == "tick":
            return 200, {"delivered": tasks.tick(conn, cfg["dispatcher"])}
        if op == "claim":
            return 200, tasks.claim(conn, cfg["catalog"], tasks.task_id_from(payload, "taskId"), payload.get("dispatchId"))
        follow_up = tasks.agent_update(conn, cfg["catalog"], op, payload)
        if follow_up:
            tasks.deliver(conn, follow_up, cfg["dispatcher"])
        return 200, {"ok": True}
    except tasks.TaskError as e:
        data = {"error": e.message, **e.extra}
        if route == "/api/tasks" and e.status == 409:
            data.update(_board(cfg, conn, path))  # conflict: hand back the current state
        return e.status, data
    except sqlite3.Error:
        return 503, {"error": "Ablage momentan nicht erreichbar"}
    finally:
        conn.close()


def _accepts_gzip(header):
    """Return True when the client advertises gzip with a non-zero quality."""
    for part in (header or "").lower().split(","):
        token, *params = [p.strip() for p in part.split(";")]
        if token != "gzip":
            continue
        for param in params:
            if param.startswith("q="):
                try:
                    if float(param[2:]) <= 0:
                        return False
                except ValueError:
                    return False
        return True
    return False


class _HubServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _make_server(cfg, boots, host="0.0.0.0"):
    """Bind the HTTP listener without entering the serving loop."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 15  # free idle keep-alive threads cleanly under pids_limit

        def _respond(self):
            binary = (self.command == "POST" and self.path.split("?", 1)[0] == "/api/tasks"
                      and self.headers.get("Content-Type") == UPLOAD_TYPE)
            if not binary:
                return self._handle_request(MAX_BODY)
            if not _UPLOAD_SLOTS.acquire(blocking=False):
                self.close_connection = True
                return self._send(503, {"error": "Es laufen bereits Uploads. Bitte kurz warten."})
            try:
                self._handle_request(MAX_BODY + 1 + uploads.MAX_TOTAL)
            finally:
                _UPLOAD_SLOTS.release()

        def _handle_request(self, limit):
            """Bound the request before reading any bytes into memory."""
            body = b""
            if self.command == "POST":
                try:
                    length = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    length = -1
                if not 0 < length <= limit:
                    self.close_connection = True  # unread body: never reuse this connection
                    return self._send(413, {"error": "Anfrage zu groß oder leer"})
                body = self.rfile.read(length)
                if len(body) != length:
                    self.close_connection = True
                    return self._send(400, {"error": "Unvollständige Anfrage"})
            headers = {k.lower(): v for k, v in self.headers.items()}
            route = self.path.split("?", 1)[0]
            # Never attach a newer version to an earlier snapshot or a 304 decision.
            tag = _board_etag(cfg, self.path) if route == "/api/tasks" and self.command in ("GET", "HEAD") else None
            status, payload = handle(cfg, self.command, self.path, self.headers.get("Host"), boots, headers, body,
                                     peer=self.client_address[0], board_etag=tag)
            if status != 304 and (status != 200 or (tag and tag != _board_etag(cfg, self.path))):
                tag = None
            self._send(status, payload, route=route, headers=headers, etag=tag)

        def _send(self, status, payload, *, route="", headers=None, etag=None):
            """Send the headers for the selected representation even when HEAD omits its body."""
            headers = headers or {}
            static_entry = _static_asset(STATIC[route][0]) if status == 200 and route in STATIC else None
            if static_entry is not None:
                _, gz_static, etag = static_entry
                if _etag_matches(etag, headers.get("if-none-match")):
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Vary", "Accept-Encoding")
                    for key, value in SECURITY_HEADERS.items():
                        if key != "Cache-Control":
                            self.send_header(key, value)
                    self.end_headers()
                    return
                cache_control = "no-cache"
            elif status == 304:
                self.send_response(304)
                if etag is not None:
                    self.send_header("ETag", etag)
                self.send_header("Vary", "Accept-Encoding")
                for key, value in SECURITY_HEADERS.items():
                    self.send_header(key, value)
                self.end_headers()
                return
            else:
                gz_static = None
                cache_control = None

            if isinstance(payload, artifacts.File):
                return payload.send(self, SECURITY_HEADERS)
            if isinstance(payload, tuple):
                data, ctype = payload
            else:
                data = json.dumps(payload, separators=(",", ":")).encode()
                ctype = "application/json; charset=utf-8"

            compressed = False
            if len(data) >= 512 and ctype.startswith(COMPRESSIBLE_TYPES) and _accepts_gzip(headers.get("accept-encoding")):
                data = gz_static if gz_static is not None else gzip.compress(data, compresslevel=5)
                compressed = True

            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            if ctype.startswith(COMPRESSIBLE_TYPES):
                self.send_header("Vary", "Accept-Encoding")
            if etag is not None:
                self.send_header("ETag", etag)
            if cache_control is not None:
                self.send_header("Cache-Control", cache_control)
            for key, value in SECURITY_HEADERS.items():
                if cache_control is not None and key == "Cache-Control":
                    continue
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = _respond

        def log_message(self, fmt, *args):  # no request details in logs
            pass

    return _HubServer((host, cfg["port"]), Handler)


def serve(cfg, boots):
    """Bind the Hub listener and serve requests until shutdown."""
    _make_server(cfg, boots).serve_forever()


def timer(env, once=False):
    """Call the hub's internal tick once a minute; the hub does the actual work."""
    url, token_file = env.get("HUB_URL", ""), env.get("HUB_INTERNAL_TOKEN_FILE", "")
    if not url.startswith(("http://", "https://")) or not token_file:
        sys.exit("hub timer: HUB_URL and HUB_INTERNAL_TOKEN_FILE are required")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while True:
        started = time.monotonic()
        try:
            with open(token_file, encoding="utf-8") as f:
                token = f.read().strip()
            request = urllib.request.Request(url.rstrip("/") + "/internal/tick", data=b"{}", method="POST", headers={
                "Content-Type": "application/json", "Authorization": "Bearer " + token})
            with opener.open(request, timeout=45) as response:
                delivered = json.load(response).get("delivered", [])
            print("hub timer: tick ok, re-sent %d" % len(delivered), flush=True)
        except (OSError, ValueError, urllib.error.URLError) as e:
            # Only the error class: no URLs, tokens or bodies in the log.
            print("hub timer: tick failed (%s)" % type(e).__name__, flush=True)
        if once:
            return
        time.sleep(max(1, 60 - (time.monotonic() - started)))


def main():
    if sys.argv[1:2] == ["timer"]:
        timer(os.environ, once="--once" in sys.argv)
        return
    try:
        cfg = load_config(os.environ)
        _, boots = init_state(cfg["state"])
    except ConfigError as e:
        sys.exit("hub: " + str(e))
    if isinstance(cfg["dispatcher"], live.Live):
        cfg["dispatcher"].start(cfg["db"])
    serve(cfg, boots)


if __name__ == "__main__":
    main()
