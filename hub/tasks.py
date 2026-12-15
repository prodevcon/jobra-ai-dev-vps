"""Task board store: schema, board actions, project order and the dispatch hand-over.

Workflow of a card: inbox -> working (phase work or fix) -> review (second agent)
-> human (person checks) -> done. Review findings go back to the same work thread
as a fix round, at most MAX_REVIEWS reviews per cycle; then the person decides.

Hand-over: a card that needs an agent gets `pending_action` and,
when delivered, a fresh random `dispatch_id`. The hand-over identifies
(taskId, dispatchId, attempt). The dispatcher must claim that dispatch. The first claim
wins; duplicate and stale claims get no work. Network calls never run inside a
write transaction.
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import threading
import time
from contextlib import contextmanager

import uploads

SCHEMA_VERSION = 5
STATUSES = ("inbox", "working", "review", "human", "done")
PRIORITIES = ("low", "normal", "high")
WORKSPACES = ("worktree", "root")
T3_WAITING = "Bitte Rückfrage oder Freigabe in T3 prüfen."
T3_MODEL_MISSING = "Ausgewähltes Modell nicht verfügbar. Warte auf Verbindung."
T3_CAPACITY = "Anbieter-Limit oder Überlastung. Der Agent wurde gestoppt."
ACCESS = ("auto", "approval", "full")
MAX_REVIEWS = 2
TITLE_LIMIT, PROMPT_LIMIT, TEXT_LIMIT, LINE_LIMIT = 200, 20000, 4000, 300
THREAD_ID = re.compile(r"^[A-Za-z0-9:._-]{8,200}$")
DISPATCH_ID = re.compile(r"^[0-9a-f]{32}$")
REF = re.compile(r"^[A-Za-z0-9._/@+-]{1,200}$")
REF_PATH = re.compile(r"^refs/[A-Za-z0-9._/-]+$")
COMMIT = re.compile(r"^[0-9a-f]{7,64}$")

# Synthetic default catalog: three simulated providers with one model each.
DEFAULT_CATALOG = {
    "models": [
        {"id": "A1", "provider": "a", "label": "Modell A1", "efforts": ["low", "medium", "high"], "effort": "medium"},
        {"id": "B1", "provider": "b", "label": "Modell B1", "efforts": ["low", "medium", "high"], "effort": "medium"},
        {"id": "C1", "provider": "c", "label": "Modell C1", "efforts": ["low", "medium", "high"], "effort": "medium"},
    ],
    # Automatic review uses another provider: A -> B, B -> A, C -> B.
    "autoReviewers": {"a": "B1", "b": "A1", "c": "B1"},
}

TASK_COLUMNS = """
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL,
  priority TEXT NOT NULL, status TEXT NOT NULL, phase TEXT,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, done_at INTEGER, archived_at INTEGER,
  human_since INTEGER,
  model TEXT NOT NULL, effort TEXT NOT NULL, workspace TEXT NOT NULL, access TEXT NOT NULL,
  reviewer TEXT NOT NULL DEFAULT 'auto', review_round INTEGER NOT NULL DEFAULT 0,
  review_verdict TEXT, review_result TEXT, review_thread_id TEXT,
  question TEXT, summary TEXT, progress TEXT, thread_id TEXT,
  base_commit TEXT, work_ref TEXT, branch TEXT, result_commit TEXT,
  pending_action TEXT, pending_message TEXT,
  dispatch_id TEXT, dispatch_state TEXT, dispatch_error TEXT, dispatch_at INTEGER,
  claimed_at INTEGER, attempts INTEGER NOT NULL DEFAULT 0
"""
SCHEMA_INDEXES = [
    "CREATE INDEX IF NOT EXISTS tasks_archive ON tasks(archived_at)",
    "CREATE INDEX IF NOT EXISTS tasks_recent ON tasks(project, created_at)",
    "CREATE INDEX IF NOT EXISTS tasks_active ON tasks(status, id) WHERE archived_at IS NULL",
    "CREATE INDEX IF NOT EXISTS tasks_pending ON tasks(dispatch_at, id) "
    "WHERE pending_action IS NOT NULL AND claimed_at IS NULL AND archived_at IS NULL",
]
SCHEMA_V2 = [
    "CREATE TABLE IF NOT EXISTS tasks (" + TASK_COLUMNS + ")",
    """CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
      at INTEGER NOT NULL, actor TEXT NOT NULL, type TEXT NOT NULL, text TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS events_task ON events(task_id, id)",
    """CREATE TABLE IF NOT EXISTS project_order (
      id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL,
      project_order TEXT NOT NULL, favorites TEXT NOT NULL, favorite_order TEXT NOT NULL,
      group_order TEXT NOT NULL, updated_at INTEGER NOT NULL)""",
    *SCHEMA_INDEXES,
]


class TaskError(Exception):
    """Carry an HTTP status, client message and optional details for a rejected action."""
    def __init__(self, status, message, extra=None):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra or {}


def now_ms():
    return int(time.time() * 1000)


_GEN_LOCK = threading.Lock()
_DB_GENERATION = 0


def db_generation():
    """Return the process-local commit counter used to invalidate board snapshots."""
    return _DB_GENERATION


def _bump_generation():
    global _DB_GENERATION
    with _GEN_LOCK:
        _DB_GENERATION += 1


@contextmanager
def transaction(conn):
    """Commit a complete transition on success and roll back if its body raises."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    _bump_generation()


def ensure_indexes(conn):
    """Ensure non-breaking query indexes exist on migrated databases."""
    for statement in SCHEMA_INDEXES:
        conn.execute(statement)


def migrate(conn, current):
    """Bring schema `current` to SCHEMA_VERSION inside the caller's transaction."""
    if current == 1:
        for statement in SCHEMA_V2:
            conn.execute(statement)
    else:
        ensure_indexes(conn)
    if current < 3:
        conn.execute("ALTER TABLE tasks ADD COLUMN ponytail INTEGER NOT NULL DEFAULT 0 CHECK (ponytail IN (0,1))")
        # Existing tasks were created with Full enabled.
        conn.execute("UPDATE tasks SET ponytail=1")
    if current < 4:
        # Bind only threads whose environment is known at launch. Never guess an old association.
        conn.execute("""CREATE TABLE thread_links (
            task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
            environment TEXT NOT NULL, thread_id TEXT NOT NULL, change_id TEXT, run_id TEXT, run_at INTEGER,
            UNIQUE(environment,thread_id))""")
        # Cover single and bulk edits in the same transaction, even if T3 is offline.
        conn.execute("""CREATE TRIGGER sync_archive AFTER UPDATE OF archived_at ON tasks
            WHEN OLD.archived_at IS NOT NEW.archived_at
            BEGIN
              UPDATE thread_links SET change_id=lower(hex(randomblob(16))) WHERE task_id=NEW.id;
            END""")
    if current < 5:
        conn.execute("ALTER TABLE tasks ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]'")
        conn.execute("UPDATE meta SET value=? WHERE key='schema'", (str(SCHEMA_VERSION),))


def connect(path):
    """Open the state database for one request; caller closes it. Autocommit mode."""
    conn = sqlite3.connect(path, timeout=5, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn


# --- Model catalog ---------------------------------------------------------------------

def load_catalog(path=None):
    """Use the synthetic catalog only when no path is set. Invalid files raise errors."""
    if not path:
        return DEFAULT_CATALOG
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    models = data.get("models")
    ok = isinstance(models, list) and models and all(
        isinstance(m, dict) and isinstance(m.get("id"), str) and REF.match(m["id"])
        and isinstance(m.get("provider"), str) and isinstance(m.get("label"), str)
        and isinstance(m.get("efforts"), list) and m.get("effort") in m["efforts"]
        for m in models)
    reviewers = data.get("autoReviewers", {})
    ids = {m["id"] for m in models} if ok else set()
    if not ok or not isinstance(reviewers, dict) or any(v not in ids for v in reviewers.values()):
        raise ValueError("invalid model catalog")
    return {"models": models, "autoReviewers": reviewers}


def model_by_id(catalog):
    """Index the current catalog for reuse across cards in a single snapshot."""
    return {m["id"]: m for m in catalog["models"]}


def reviewer_for(catalog, row, models=None):
    """Reviewer model id, or None without agent review."""
    if row["reviewer"] == "none":
        return None
    if models is None:
        models = model_by_id(catalog)
    if row["reviewer"] in models or (catalog.get("live") and row["reviewer"] != "auto"):
        return row["reviewer"]
    model = models.get(row["model"], {})
    return model.get("autoReviewer", catalog["autoReviewers"].get(model.get("provider")))


# --- Validation ------------------------------------------------------------------------

def clean_text(value, label, limit, single_line=False, required=True):
    """Normalize a task field before applying its character limit.

    Args:
        value: Submitted string, or None for an omitted optional field.
        label: Field name shown in validation errors.
        limit: Maximum character count after normalization.
        single_line: Collapse whitespace runs into single spaces.
        required: Reject missing or blank input.

    Returns:
        Normalized text, or None for an empty optional field.

    Raises:
        TaskError: Invalid type, length, required value or control character.
    """
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise TaskError(400, label + " fehlt")
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if single_line:
        value = " ".join(value.split())
    if required and not value:
        raise TaskError(400, label + " fehlt")
    if len(value) > limit:
        raise TaskError(400, "%s ist zu lang (höchstens %d Zeichen)" % (label, limit))
    if any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in value):
        raise TaskError(400, label + " enthält Steuerzeichen")
    return value or None


def clean_fields(catalog, payload, known_projects, partial=False, current=None):
    """Validate the editable task fields; unknown keys are rejected by the caller."""
    fields = {}
    models = model_by_id(catalog)

    def given(key):
        return key in payload or not partial

    if given("project"):
        if not isinstance(payload.get("project"), str) or payload["project"] not in known_projects:
            raise TaskError(400, "Projekt nicht gefunden")
        fields["project"] = payload["project"]
    if given("ponytail"):
        enabled = payload.get("ponytail", False)
        if type(enabled) is not bool:
            raise TaskError(400, "Ponytail Full muss ein Wahrheitswert sein")
        fields["ponytail"] = enabled
    if given("prompt"):
        fields["prompt"] = clean_text(payload.get("prompt"), "Aufgabentext", PROMPT_LIMIT)
    if given("title"):
        title = clean_text(payload.get("title"), "Titel", TITLE_LIMIT, single_line=True, required=False)
        if not title:
            text = " ".join((fields.get("prompt") or current["prompt"]).split())
            title = text if len(text) <= 80 else text[:79].rstrip() + "…"
        fields["title"] = title
    if given("model") or "effort" in payload:
        if not models:
            raise TaskError(503, "Kein angemeldetes Modell verfügbar")
        model_id = payload.get("model", current["model"] if partial else catalog["models"][0]["id"])
        model = models.get(model_id) if isinstance(model_id, str) else None
        if model is None:
            raise TaskError(400, "Unbekanntes Modell")
        effort = payload.get("effort") or model["effort"]
        if effort not in model["efforts"]:
            raise TaskError(400, "Stärke passt nicht zum Modell")
        fields["model"], fields["effort"] = model["id"], effort
    for key, allowed, default in (
        ("workspace", WORKSPACES, "worktree"),
        ("access", ACCESS, "full"),
        ("priority", PRIORITIES, "normal"),
        ("reviewer", ("auto", "none", *models), "auto"),
    ):
        if given(key):
            value = payload.get(key, default)
            if value not in allowed:
                raise TaskError(400, "Ungültiger Wert für " + key)
            fields[key] = value
    if catalog.get("live") and fields.get("reviewer") == "auto":
        model = models.get(fields.get("model") or current["model"], {})
        if model.get("autoReviewError"):
            raise TaskError(409, model["autoReviewError"] + ". Review-Modell wählen oder Review ausschalten.")
        reviewer = model.get("autoReviewer", catalog["autoReviewers"].get(model.get("provider")))
        if not reviewer:
            raise TaskError(409, "Kein zweiter Anbieter verfügbar. Review-Modell wählen oder Review ausschalten.")
        fields["reviewer"] = reviewer
    return fields


def task_id_from(payload, key="id"):
    """Require a positive integer below one billion, excluding JSON booleans."""
    value = payload.get(key)
    if type(value) is not int or not 0 < value < 10**9:
        raise TaskError(400, "Aufgabennummer fehlt")
    return value


# --- Rows, events, snapshot ------------------------------------------------------------

def get_row(conn, task_id):
    """Return the stored task or raise TaskError with status 404."""
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise TaskError(404, "Aufgabe #%d nicht gefunden" % task_id)
    return row


def event(conn, task_id, actor, kind, text, *, at=None):
    """Append an event using the supplied epoch milliseconds or the local receipt time."""
    if type(at) is not int or not 0 < at <= 8640000000000000:
        at = now_ms()
    # These two events supply the review prompt. Their validated body already
    # has a limit, and the display label must not consume any of it.
    if kind not in ("message", "rework"):
        text = text[:TEXT_LIMIT]
    conn.execute("INSERT INTO events (task_id, at, actor, type, text) VALUES (?, ?, ?, ?, ?)",
                 (task_id, at, actor, kind, text))


def update(conn, task_id, **values):
    """Update trusted internal column names; all values are bound parameters.

    Changing pending_action starts or ends a hand-over and invalidates its old claim.
    Never forward HTTP payload keys directly to this helper.
    """
    if "pending_action" in values:
        values.update(claimed_at=None, attempts=0)
        # Keep the completed hand-over ID for reports until the next run starts.
        if values["pending_action"]:
            values.update(dispatch_id=None, dispatch_at=None)
    values["updated_at"] = now_ms()
    if "status" in values:
        values["human_since"] = values["updated_at"] if values["status"] == "human" else None
    conn.execute("UPDATE tasks SET " + ", ".join(k + " = ?" for k in values) + " WHERE id = ?",
                 (*values.values(), task_id))


def _cancel_version(row):
    """Bind recovery to one unclaimed rejection or wait for a missing model."""
    missing = row["dispatch_state"] == "sent" and row["progress"] == T3_MODEL_MISSING
    if (row["pending_action"] and not row["claimed_at"] and row["dispatch_id"]
            and (row["dispatch_state"] == "failed" or missing)):
        return hashlib.sha256(row["dispatch_id"].encode()).hexdigest()
    return None


def _draft_version(row):
    """Identify the exact editable snapshot, including changes within one millisecond."""
    values = [row[key] for key in ("id", "updated_at", "attachments", *sorted(EDITABLE))]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def public(catalog, row, events=(), models=None):
    """Build a card with display labels and dispatch state, omitting the claim token."""
    if models is None:
        models = model_by_id(catalog)
    model = models.get(row["model"], {})
    reviewer = reviewer_for(catalog, row, models)
    return {
        "id": row["id"], "title": row["title"], "project": row["project"], "prompt": row["prompt"],
        "draftVersion": _draft_version(row) if row["status"] == "inbox" else None,
        "model": row["model"], "modelLabel": model.get("label", row["model"]), "provider": model.get("provider"),
        "effort": row["effort"], "workspace": row["workspace"], "access": row["access"],
        "ponytail": bool(row["ponytail"]), "attachments": json.loads(row["attachments"]),
        "priority": row["priority"], "status": row["status"], "phase": row["phase"],
        "runtime": {"state": "capacity"} if row["status"] == "working" and row["dispatch_error"] == T3_CAPACITY else None,
        "waitingForUser": row["status"] in ("working", "review") and row["progress"] == T3_WAITING,
        "threadId": row["thread_id"], "reviewThreadId": row["review_thread_id"],
        "threadUrl": None, "reviewThreadUrl": None,
        "progress": row["progress"], "question": row["question"], "summary": row["summary"],
        "reviewer": row["reviewer"], "reviewerModel": reviewer,
        "reviewerLabel": models.get(reviewer, {}).get("label", reviewer) if reviewer else None,
        "reviewRound": row["review_round"], "maxReviews": MAX_REVIEWS,
        "reviewVerdict": row["review_verdict"], "reviewResult": row["review_result"],
        "baseCommit": row["base_commit"], "workRef": row["work_ref"], "branch": row["branch"],
        "commit": row["result_commit"], "pending": row["pending_action"],
        "dispatch": {"state": row["dispatch_state"], "error": row["dispatch_error"], "at": row["dispatch_at"],
                     "claimed": bool(row["claimed_at"]), "attempts": row["attempts"], "cancelVersion": _cancel_version(row)},
        "createdAt": row["created_at"], "updatedAt": row["updated_at"],
        "doneAt": row["done_at"], "archivedAt": row["archived_at"],
        "events": [{"at": e["at"], "actor": e["actor"], "type": e["type"], "text": e["text"]} for e in events],
    }


def _board_events(conn, row, detail):
    """Read at most 50 indexed events for the open card or a live status preview."""
    if row["id"] != detail and row["status"] not in ("working", "review"):
        return ()
    events = conn.execute("""SELECT at, actor, type, text FROM events
        WHERE task_id=? ORDER BY id DESC LIMIT 50""", (row["id"],))
    if row["id"] == detail:
        return reversed(events.fetchall())
    # The timer and excerpt need only the latest commentary and its run boundary.
    preview = []
    for event_row in events:
        kind = event_row["type"]
        if kind in ("running", "bind", "sent"):
            preview.append(event_row)
            break
        if kind == "commentary" and not preview:
            preview.append(event_row)
    return reversed(preview)


def board(conn, catalog, dispatcher_ready, *, archive=False, detail=None):
    """Include archived cards only in the archive view and history only for the selected ID."""
    query = "SELECT * FROM tasks" + ("" if archive else " WHERE archived_at IS NULL")
    rows = conn.execute(query + " ORDER BY id")
    models = model_by_id(catalog)
    recent = conn.execute("SELECT project, max(created_at) AS createdAt FROM tasks GROUP BY project")
    return {
        "archivedCount": conn.execute("SELECT COUNT(*) FROM tasks WHERE archived_at IS NOT NULL").fetchone()[0],
        "recentProjects": [dict(item) for item in recent],
        "tasks": [public(catalog, row, _board_events(conn, row, detail), models=models) for row in rows],
        "models": catalog["models"],
        "autoReviewers": catalog["autoReviewers"],
        "maxReviews": MAX_REVIEWS,
        "dispatcherReady": dispatcher_ready,
    }


# --- Board actions ---------------------------------------------------------------------

def _read_regular_file(path, limit=256):
    """Read a small regular file without following a symlink on the target itself."""
    try:
        meta = os.lstat(path)
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > limit:
            return None
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except (OSError, UnicodeError):
        return None


def _fast_git_head(path):
    """Resolve loose or detached HEAD directly; return False to fall back to git."""
    git_dir = os.path.join(path, ".git")
    try:
        if not stat.S_ISDIR(os.lstat(git_dir).st_mode):
            return False
    except OSError:
        return False
    head = _read_regular_file(os.path.join(git_dir, "HEAD"))
    if not head:
        return False
    if COMMIT.match(head):
        return head
    if not head.startswith("ref:"):
        return False
    ref = head[4:].strip()
    if not REF_PATH.match(ref) or ".." in ref or ref.endswith("/"):
        return False
    cur = git_dir
    parts = ref.split("/")
    for part in parts[:-1]:
        cur = os.path.join(cur, part)
        try:
            if not stat.S_ISDIR(os.lstat(cur).st_mode):
                return False
        except OSError:
            return False
    target = _read_regular_file(os.path.join(cur, parts[-1]))
    return target if target and COMMIT.match(target) else False


def git_head(path):
    """Read HEAD without changing Git's repository ownership checks."""
    fast = _fast_git_head(path)
    if fast is not False:
        return fast
    try:
        out = subprocess.run(["git", "-C", path, "rev-parse", "--verify", "HEAD"],
                             capture_output=True, text=True, timeout=3,
                             env={"PATH": "/usr/bin:/bin:/usr/local/bin", "GIT_OPTIONAL_LOCKS": "0", "HOME": "/nonexistent"})
    except (OSError, subprocess.SubprocessError):
        return None
    head = out.stdout.strip()
    return head if out.returncode == 0 and COMMIT.match(head) else None


def start_values(head, workspace):
    """Request a new work thread; the base commit anchors the later review diff."""
    if workspace == "worktree" and not head:
        raise TaskError(409, "Kein Ausgangscommit gefunden. „Im Projekt“ wählen oder ersten Commit erstellen.")
    return {"status": "working", "phase": "work", "pending_action": "start", "pending_message": None,
            "dispatch_state": "pending", "dispatch_error": None, "review_round": 0,
            "review_verdict": None, "review_result": None, "base_commit": head}


EDITABLE = {"title", "project", "prompt", "model", "effort", "workspace", "access", "priority", "reviewer", "ponytail"}
ALLOWED_KEYS = {
    "create": {"action", "start", *EDITABLE},
    "update": {"action", "id", "removeAttachments", "draftVersion", "start", *EDITABLE},
    "remove_attachment": {"action", "id", "attachmentId"},
    "move": {"action", "id", "to", "note", "cancelMessage", "cancelDispatch", "draftVersion"},
    "message": {"action", "id", "text"},
    "resume": {"action", "id", "model", "effort"},
    "retry": {"action", "id"},
    "archive": {"action", "id"},
    "archive_many": {"action", "ids"},
    "restore": {"action", "id"},
    "delete": {"action", "id", "deleteThread"},
}


def _save_draft(conn, task_id, catalog, payload, known_projects, head_of, batch):
    """Commit an edit and optional launch together, or start the exact draft shown on the board."""
    action = payload["action"]
    start = payload.get("start", action == "move")
    if type(start) is not bool or (action == "move" and (batch.added or {"cancelMessage", "cancelDispatch"} & payload.keys())):
        raise TaskError(400, "Ungültiger Startauftrag")
    draft = get_row(conn, task_id)
    if draft["status"] != "inbox" or draft["archived_at"] or payload.get("draftVersion") != _draft_version(draft):
        raise TaskError(409, "Entwurf geändert. Bitte die Aufgabe erneut öffnen und prüfen.")
    fields = clean_fields(catalog, {k: v for k, v in payload.items() if k in EDITABLE},
                          known_projects, partial=True, current=draft)
    if batch.added or "removeAttachments" in payload:
        fields["attachments"] = batch.merge(draft["attachments"], payload.get("removeAttachments", []))
    if start:
        effective = {**draft, **fields}
        if catalog.get("live"):
            if effective["project"] not in known_projects:
                raise TaskError(409, "Projekt nicht verfügbar")
            clean_fields(catalog, {k: effective[k] for k in ("model", "effort", "reviewer")},
                         known_projects, partial=True, current=effective)
        # Git may block. Recheck the snapshot under the write lock after reading HEAD.
        fields.update(start_values(head_of(effective["project"]), effective["workspace"]))
    with transaction(conn):
        if get_row(conn, task_id) != draft:
            raise TaskError(409, "Entwurf geändert. Bitte die Aufgabe erneut öffnen und prüfen.")
        if fields:
            update(conn, task_id, **fields)
            if action == "update":
                event(conn, task_id, "Board", "update", "Bearbeitet")
            if start:
                event(conn, task_id, "Board", "start", "Gestartet")
    return task_id if start else None


def apply_action(conn, catalog, payload, known_projects, head_of, batch):
    """Apply one board action atomically. Returns a task id when a dispatch must be sent."""
    if not isinstance(payload, dict) or not isinstance(payload.get("action"), str):
        raise TaskError(400, "Aktion fehlt")
    action = payload["action"]
    if action not in ALLOWED_KEYS or set(payload) - ALLOWED_KEYS[action]:
        raise TaskError(400, "Ungültige Aktion")
    if batch.added and action not in ("create", "update", "message", "move"):
        raise TaskError(400, "Für diese Aktion sind keine Anhänge möglich.")
    if action == "create":
        fields = clean_fields(catalog, payload, known_projects)
        fields["attachments"] = batch.merge()
        start = payload.get("start", False)
        if type(start) is not bool:
            raise TaskError(400, "Ungültiger Startwert")
        head = head_of(fields["project"]) if start else None  # outside the write lock
        with transaction(conn):
            stamp = now_ms()
            values = {**fields, "status": "inbox", "created_at": stamp, "updated_at": stamp,
                      **(start_values(head, fields["workspace"]) if start else {})}
            cur = conn.execute("INSERT INTO tasks (%s) VALUES (%s)" % (", ".join(values), ", ".join("?" * len(values))),
                               tuple(values.values()))
            event(conn, cur.lastrowid, "Board", "create", "Aufgabe angelegt" + (" und gestartet" if start else ""))
            return cur.lastrowid if start else None
    if action == "archive_many":
        ids = payload.get("ids")
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 200
                or any(type(v) is not int or not 0 < v < 10**9 for v in ids)
                or len(ids) != len(set(ids))):
            raise TaskError(400, "Ungültige Aufgabenliste")
        with transaction(conn):
            stamp = now_ms()
            for tid in ids:
                row = get_row(conn, tid)
                if row["archived_at"]:
                    raise TaskError(409, "Aufgabe ist bereits archiviert")
                if row["status"] not in ("inbox", "done"):
                    raise TaskError(409, "Nur nicht gestartete oder erledigte Aufgaben lassen sich archivieren")
            placeholders = ",".join("?" * len(ids))
            conn.execute("UPDATE tasks SET archived_at = ?, updated_at = ? WHERE id IN (" + placeholders + ")",
                         (stamp, stamp, *ids))
            conn.executemany("INSERT INTO events (task_id, at, actor, type, text) VALUES (?, ?, ?, ?, ?)",
                             [(tid, stamp, "Board", "archive", "Archiviert") for tid in ids])
        return None
    task_id = task_id_from(payload)
    if action == "update" or (action == "move" and payload.get("to") == "working" and "note" not in payload):
        return _save_draft(conn, task_id, catalog, payload, known_projects, head_of, batch)
    with transaction(conn):
        row = get_row(conn, task_id)
        status = row["status"]
        if batch.added and action == "move" and (status, payload.get("to")) != ("human", "working"):
            raise TaskError(400, "Anhänge sind hier nur für Nacharbeit möglich.")
        if status in ("working", "review") and row["progress"] == T3_WAITING:
            raise TaskError(409, T3_WAITING)
        if action == "archive":
            if row["archived_at"]:
                raise TaskError(409, "Aufgabe ist bereits archiviert")
            if status not in ("inbox", "done"):
                raise TaskError(409, "Nur nicht gestartete oder erledigte Aufgaben lassen sich archivieren")
            update(conn, task_id, archived_at=now_ms())
            event(conn, task_id, "Board", "archive", "Archiviert")
            return None
        if action == "restore":
            if not row["archived_at"]:
                raise TaskError(409, "Aufgabe ist nicht archiviert")
            update(conn, task_id, archived_at=None)
            event(conn, task_id, "Board", "restore", "Aus dem Archiv geholt")
            return None
        if action == "delete":
            if type(payload.get("deleteThread", False)) is not bool:
                raise TaskError(400, "Ungültige Auswahl zum Löschen des Threads")
            if not row["archived_at"]:
                raise TaskError(409, "Löschen ist nur im Archiv möglich")
            if payload.get("deleteThread"):
                raise TaskError(409, "Löschen von Arbeits-Threads ist nicht eingerichtet")
            if conn.execute("SELECT 1 FROM thread_links WHERE task_id=? AND change_id IS NOT NULL", (task_id,)).fetchone():
                raise TaskError(409, "Bitte zuerst den T3-Archivabgleich abwarten.")
            batch.discard(json.loads(row["attachments"]))
            conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return None
        if row["archived_at"]:
            raise TaskError(409, "Archivierte Aufgaben zuerst wiederherstellen")
        if action == "remove_attachment":
            # A pending dispatch may already contain the URL or be in flight to T3.
            if row["pending_action"]:
                raise TaskError(409, "Bitte zuerst die Übergabe an T3 abwarten.")
            items = batch.merge(row["attachments"], [payload.get("attachmentId")], reply=True)
            update(conn, task_id, attachments=items)
            event(conn, task_id, "Board", "update", "Anhang entfernt")
            return None
        if action == "retry":
            if row["claimed_at"]:
                raise TaskError(409, "Verteiler hatte die Übergabe übernommen. Erst den Lauf prüfen; kein automatischer Doppelstart.")
            if row["dispatch_state"] != "failed" or not row["pending_action"]:
                raise TaskError(409, "Für diese Aufgabe steht keine Übergabe aus")
            update(conn, task_id, dispatch_state="pending", dispatch_error=None)
            event(conn, task_id, "Board", "retry", "Übergabe erneut angestoßen")
            return task_id
        if action == "move" and (row["pending_action"] or "cancelMessage" in payload or "cancelDispatch" in payload):
            # Cancellation is local. A retry, claim or acknowledgement invalidates the displayed action.
            version = _cancel_version(row)
            key = "cancelMessage" if row["pending_action"] == "message" else "cancelDispatch"
            target = "inbox" if row["pending_action"] == "start" else "human"
            if payload.get("to") != target or not version or payload.get(key) != version:
                raise TaskError(409, "Übergabe geändert. Bitte zuerst den aktuellen Stand prüfen.")
        elif row["thread_id"] and catalog.get("live") and action in ("message", "resume", "move"):
            link = conn.execute("SELECT environment,change_id FROM thread_links WHERE task_id=?", (task_id,)).fetchone()
            if link and (link["environment"] != catalog.get("environmentId") or link["change_id"]):
                raise TaskError(409, "T3-Zuordnung oder Wiederherstellung noch nicht bestätigt")
        if action == "message":
            text = clean_text(payload.get("text"), "Nachricht", TEXT_LIMIT)
            if status != "working" or not row["thread_id"]:
                raise TaskError(409, "Nachrichten gehen nur an laufende Threads")
            # Even a rejected message belongs to its sender until retried or explicitly discarded.
            if row["pending_action"]:
                raise TaskError(409, "Vorherige Übergabe noch offen. Bitte zuerst den aktuellen Stand prüfen.")
            update(conn, task_id, question=None, phase="work" if row["phase"] == "direct" else row["phase"],
                   attachments=batch.merge(row["attachments"], reply=True),
                   pending_action="message", pending_message=uploads.with_urls(text, batch.added),
                   dispatch_state="pending", dispatch_error=None, progress="Antwort wird übergeben …")
            event(conn, task_id, "Board", "message", ("Antwort: " if row["question"] else "Nachricht: ") + text)
            return task_id
        if action == "resume":
            # The dispatcher must confirm a failed, inactive last run before it continues.
            if status != "working" or not row["thread_id"] or row["pending_action"]:
                raise TaskError(409, "Nur ein ruhender Arbeits-Thread lässt sich fortsetzen")
            if catalog.get("live") and row["dispatch_state"] != "failed":
                raise TaskError(409, "Der T3-Lauf ist noch aktiv")
            fields = clean_fields(catalog, {"model": payload.get("model"), "effort": payload.get("effort")},
                                  known_projects, partial=True, current=row)
            update(conn, task_id, **fields, pending_action="resume", dispatch_state="pending", dispatch_error=None,
                   pending_message="Setze die bestehende Aufgabe fort. Wiederhole keine bereits erledigten Schritte.",
                   progress="Fortsetzung wartet auf den Verteiler")
            event(conn, task_id, "Board", "resume", "Fortsetzung angefordert: " + fields["model"])
            return task_id
        # All pending hand-overs must have passed the cancellation check above.
        target = payload.get("to")
        if target not in STATUSES:
            raise TaskError(400, "Unbekannte Spalte")
        if (status, target) == ("working", "inbox") and not row["thread_id"]:
            update(conn, task_id, status="inbox", phase=None, pending_action=None, pending_message=None, progress=None,
                   dispatch_state=None, dispatch_error=None)
            event(conn, task_id, "Board", "move", "Zurück zu den Aufgaben")
            return None
        if (status, target) in (("working", "human"), ("review", "human")) and row["thread_id"]:
            update(conn, task_id, status="human", phase=None, progress=None, question=None, pending_action=None,
                   pending_message=None, dispatch_state=None, dispatch_error=None)
            event(conn, task_id, "Board", "move",
                  "Agent-Review übersprungen" if status == "review" else "Von Hand zur Prüfung gegeben")
            return None
        if (status, target) == ("human", "done"):
            update(conn, task_id, status="done", done_at=now_ms())
            event(conn, task_id, "Board", "done", "Als erledigt markiert")
            return None
        if (status, target) == ("done", "human"):
            # Reopen the human check only; results and threads stay, no agent starts.
            update(conn, task_id, status="human", done_at=None)
            event(conn, task_id, "Board", "reopen", "Erneut zur Prüfung geöffnet")
            return None
        if (status, target) == ("human", "working") and row["thread_id"]:
            note = clean_text(payload.get("note"), "Anmerkung", TEXT_LIMIT)
            update(conn, task_id, status="working", phase="fix", review_round=0, review_verdict=None,
                   attachments=batch.merge(row["attachments"], reply=True),
                   pending_action="message", pending_message="Anmerkung vom Benutzer:\n\n" + uploads.with_urls(note, batch.added),
                   dispatch_state="pending", dispatch_error=None, progress="Anmerkung wird übergeben …")
            event(conn, task_id, "Board", "rework", "Nacharbeit angefordert: " + note)
            return task_id
        raise TaskError(409, "Diese Verschiebung ist nicht möglich")


# --- Dispatch hand-over ----------------------------------------------------------------

FIRST_RETRY_MS, NEXT_RETRY_MS = 180_000, 900_000


def _due(row, now):
    # Use the shorter delay for the first retry and the longer interval thereafter.
    delay = FIRST_RETRY_MS if row["attempts"] < 2 else NEXT_RETRY_MS
    return row["dispatch_at"] is None or now - row["dispatch_at"] >= delay


def prepare_delivery(conn, task_id, only_if_due=False):
    """Issue a fresh dispatch id for an unclaimed hand-over. Returns (id, attempt) or None."""
    with transaction(conn):
        row = get_row(conn, task_id)
        if not row["pending_action"] or row["claimed_at"] or row["archived_at"]:
            return None
        if only_if_due and not _due(row, now_ms()):
            return None  # a concurrent timer run already re-sent it
        token, attempt = secrets.token_hex(16), row["attempts"]
        conn.execute("UPDATE tasks SET dispatch_id=?, attempts=?, dispatch_state='pending', dispatch_at=? WHERE id=?",
                     (token, attempt + 1, now_ms(), task_id))
        event(conn, task_id, "Board", "dispatch", "Verteiler %s angefordert (Versuch %d)"
              % ("primär" if attempt % 2 == 0 else "Ausweichweg", attempt + 1))
        return token, attempt


def mark_delivery(conn, task_id, token, error):
    """Record the delivery result only while this attempt is current and unclaimed."""
    with transaction(conn):
        row = conn.execute("SELECT pending_action, dispatch_id, claimed_at FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None or not row["pending_action"] or row["dispatch_id"] != token or row["claimed_at"]:
            return  # A late answer must not overwrite a claim or a newer attempt.
        state = "failed" if error else "sent"
        conn.execute("UPDATE tasks SET dispatch_state=?, dispatch_error=?, dispatch_at=? WHERE id=?",
                     (state, error, now_ms(), task_id))
        event(conn, task_id, "Board", "dispatch",
              "An den Verteiler übergeben" if not error else "Übergabe fehlgeschlagen: " + error)


def deliver(conn, task_id, dispatcher, only_if_due=False):
    """Send one unclaimed hand-over through the dispatcher, outside any transaction."""
    prepared = prepare_delivery(conn, task_id, only_if_due)
    if prepared is None:
        return None
    token, attempt = prepared
    if dispatcher is None:
        mark_delivery(conn, task_id, token, "Verteiler ist nicht eingerichtet")
        return token
    try:
        dispatcher.deliver(conn, task_id, token, attempt)
    except Exception:  # noqa: BLE001 - any dispatcher fault becomes a visible, sanitized failure
        mark_delivery(conn, task_id, token, "Verteiler nicht erreichbar")
        return token
    mark_delivery(conn, task_id, token, None)
    notify = getattr(dispatcher, "notify", None)
    if callable(notify):
        notify()
    return token


def due_dispatches(conn, now=None):
    """Unclaimed hand-overs whose retry time has come."""
    rows = conn.execute("""
        SELECT id FROM tasks WHERE pending_action IS NOT NULL
          AND claimed_at IS NULL AND archived_at IS NULL
          AND (dispatch_at IS NULL OR dispatch_at + CASE WHEN attempts < 2 THEN ? ELSE ? END <= ?)
        ORDER BY dispatch_at, id LIMIT 10
    """, (FIRST_RETRY_MS, NEXT_RETRY_MS, now_ms() if now is None else now))
    return [row["id"] for row in rows]


def tick(conn, dispatcher):
    """Timer pass: re-send due unclaimed hand-overs; repeated runs converge to the same state."""
    return [task_id for task_id in due_dispatches(conn) if deliver(conn, task_id, dispatcher, only_if_due=True)]


def pending_payload(catalog, row):
    """What a claiming dispatcher may execute; it never contains credentials or host paths."""
    base = {"action": row["pending_action"], "taskId": row["id"], "dispatchId": row["dispatch_id"],
            "requestId": "board-" + row["dispatch_id"], "project": row["project"]}
    if row["pending_action"] in ("start", "review"):
        prompt = uploads.with_urls(row["prompt"], json.loads(row["attachments"]))
    if row["pending_action"] == "start":
        return {**base, "title": "#%d %s" % (row["id"], row["title"]), "prompt": prompt,
                "model": row["model"], "effort": row["effort"], "workspace": row["workspace"],
                "access": row["access"], "ponytail": bool(row["ponytail"]), "baseCommit": row["base_commit"]}
    if row["pending_action"] == "review":
        return {**base, "title": "#%d Review %d" % (row["id"], row["review_round"]),
                "model": reviewer_for(catalog, row), "effort": "high", "round": row["review_round"],
                "maxReviews": MAX_REVIEWS, "prompt": prompt,
                "baseCommit": row["base_commit"], "workRef": row["work_ref"], "branch": row["branch"],
                "commit": row["result_commit"], "workThreadId": row["thread_id"],
                "previousFindings": row["review_result"] if row["review_round"] > 1 else None}
    return {**base, "threadId": row["thread_id"], "message": row["pending_message"],
            "model": row["model"], "effort": row["effort"]}


def _review_notes(conn, task_id):
    """Return up to five confirmed user follow-ups, oldest first, without agent reports."""
    # Only an adjacent acknowledgement in this filtered sequence confirms delivery.
    # A discarded message, automatic fix or resume must never inherit a later 'sent'.
    rows = conn.execute("""SELECT type,text FROM events WHERE task_id=? AND type IN
        ('message','rework','sent','resume','verdict','move','result','continuation')
        ORDER BY id DESC""", (task_id,))
    notes = []
    acknowledged = False
    for row in rows:
        if acknowledged and row["type"] in ("message", "rework"):
            notes.append(row["text"])
            if len(notes) == 5:
                break
        acknowledged = row["type"] == "sent"
    return list(reversed(notes))


def claim(conn, catalog, task_id, token):
    """First matching claim wins; duplicate and stale deliveries cannot launch work."""
    if not isinstance(token, str) or not DISPATCH_ID.match(token):
        raise TaskError(400, "Ungültige Übergabekennung")
    with transaction(conn):
        row = get_row(conn, task_id)
        if not row["pending_action"] or row["claimed_at"] or row["dispatch_id"] != token or row["archived_at"]:
            raise TaskError(409, "Keine offene Übergabe mit dieser Kennung", {"pending": None})
        conn.execute("UPDATE tasks SET claimed_at=?, dispatch_state='claimed' WHERE id=?", (now_ms(), task_id))
        event(conn, task_id, "Verteiler", "claim", "Übergabe beansprucht")
        pending = pending_payload(catalog, get_row(conn, task_id))
        if pending["action"] == "review":
            notes = _review_notes(conn, task_id)
            if notes:
                pending["prompt"] += "\n\n## Zugestellte Ergänzungen zum Auftrag (älteste zuerst)\n\n" + "\n\n".join(notes)
        return {"pending": pending}


def _bind_work(conn, row, thread, catalog):
    """Bind the first thread of a card as its work thread and close the start hand-over."""
    if catalog.get("live") and catalog.get("environmentId"):
        conn.execute("INSERT INTO thread_links(task_id,environment,thread_id) VALUES (?,?,?)",
                     (row["id"], catalog["environmentId"], thread))
    values = {"thread_id": thread, "pending_action": None, "pending_message": None,
              "dispatch_state": "done", "dispatch_error": None}
    if not row["summary"]:
        values["progress"] = "Thread gestartet"
    update(conn, row["id"], **values)
    event(conn, row["id"], "Verteiler", "bind", "Arbeits-Thread gestartet")


def _bind_review(conn, row, thread):
    """Record the review thread separately so fixes still target the work thread."""
    update(conn, row["id"], review_thread_id=thread, pending_action=None, dispatch_state="done", dispatch_error=None)
    event(conn, row["id"], "Verteiler", "bind", "Review-Thread gestartet (Runde %d)" % row["review_round"])


def _thread(value):
    """Validate the thread identifier before storing it on a card."""
    if not isinstance(value, str) or not THREAD_ID.match(value):
        raise TaskError(400, "Ungültige Thread-Kennung")
    return value


def agent_update(conn, catalog, op, payload):
    """Apply one authenticated report from dispatcher, worker or reviewer.

    Returns a task id when a follow-up dispatch must be delivered.
    """
    task_id = task_id_from(payload, "taskId")
    with transaction(conn):
        row = get_row(conn, task_id)
        token = payload.get("dispatchId")
        if not token or token != row["dispatch_id"] or (row["pending_action"] and not row["claimed_at"]):
            raise TaskError(409, "Meldung gehört zu keiner aktuellen beanspruchten Übergabe")
        if op == "bind":
            thread = _thread(payload.get("threadId"))
            if not row["pending_action"] and thread in (row["thread_id"], row["review_thread_id"]):
                return None  # repeated report of the same binding
            if row["pending_action"] == "start" and not row["thread_id"]:
                _bind_work(conn, row, thread, catalog)
            elif row["pending_action"] == "review" and thread != row["thread_id"]:
                _bind_review(conn, row, thread)
            else:
                raise TaskError(409, "Aufgabe #%d wartet nicht auf einen Start" % task_id)
            return None
        if op == "sent":
            if row["pending_action"] not in ("message", "resume"):
                raise TaskError(409, "Keine offene Nachricht")
            # A stricter thread setting also caps subsequent work and reviews.
            access = row["access"]
            if payload.get("runtimeMode") == "approval-required":
                access = "approval"
            elif payload.get("runtimeMode") == "auto" and access == "full":
                access = "auto"
            if access != row["access"] or (payload.get("modeAdjusted") and access != "full"):
                label = {"approval": "Mit Freigaben", "auto": "Auto"}[access]
                event(conn, task_id, "T3", "access", "Zugriff für die Fortsetzung auf „%s“ begrenzt" % label)
            update(conn, task_id, access=access, pending_action=None, pending_message=None, dispatch_state="done",
                   dispatch_error=None, progress="Nachricht an den Thread übergeben")
            event(conn, task_id, "Verteiler", "sent", "Nachricht an den Thread übergeben")
            return None
        if op == "fail":
            text = clean_text(payload.get("text"), "Fehler", LINE_LIMIT, single_line=True)
            if not row["pending_action"]:
                raise TaskError(409, "Übergabe ist nicht mehr aktuell")
            update(conn, task_id, dispatch_state="failed", dispatch_error=text)
            event(conn, task_id, "Verteiler", "fail", "Übergabe fehlgeschlagen: " + text)
            return None
        if op == "verdict":
            thread = _thread(payload.get("threadId"))
            if thread == row["thread_id"]:
                raise TaskError(403, "Arbeits-Thread darf kein Review abgeben")
            if row["review_thread_id"] != thread:
                if row["review_thread_id"] is None and row["pending_action"] == "review" and row["claimed_at"]:
                    _bind_review(conn, row, thread)  # verdict may arrive before the bind report
                    row = get_row(conn, task_id)
                else:
                    raise TaskError(403, "Thread gehört nicht zu diesem Review")
            verdict = payload.get("verdict")
            if verdict not in ("ok", "changes"):
                raise TaskError(400, "Urteil muss ok oder changes sein")
            text = clean_text(payload.get("text"), "Begründung", TEXT_LIMIT)
            if row["status"] != "review":
                event(conn, task_id, "Review", "verdict", "Spätes Review-Ergebnis ohne Wirkung: " + text)
                return None
            values = {"review_verdict": verdict, "review_result": text}
            dispatch = None
            if verdict == "changes" and row["review_round"] < MAX_REVIEWS:
                values.update(status="working", phase="fix", progress="Review-Befunde werden übergeben …",
                              pending_action="message", dispatch_state="pending", dispatch_error=None,
                              pending_message="Befunde aus dem Agent-Review (Runde %d von %d):\n\n%s"
                              % (row["review_round"], MAX_REVIEWS, text))
                dispatch = task_id
            else:
                values.update(status="human", phase=None, pending_action=None)
            update(conn, task_id, **values)
            label = "passt" if verdict == "ok" else "Änderungen nötig"
            suffix = " – Korrektur folgt" if dispatch else (" – bleibt offen, zur Prüfung" if verdict == "changes" else "")
            event(conn, task_id, "Review", "verdict", "Agent-Review Runde %d: %s%s. %s" % (row["review_round"], label, suffix, text))
            return dispatch
        if op not in ("progress", "question", "result"):
            raise TaskError(404, "Unbekannte Operation")
        thread = _thread(payload.get("threadId"))
        if row["thread_id"] != thread:
            if row["thread_id"] is None and row["pending_action"] == "start" and row["claimed_at"]:
                _bind_work(conn, row, thread, catalog)  # fast report before the start confirmation
                row = get_row(conn, task_id)
            else:
                raise TaskError(403, "Thread gehört nicht zu dieser Aufgabe")
        if row["archived_at"] or row["status"] not in ("working",):
            event(conn, task_id, "Agent", op, "Späte Meldung ohne Wirkung")
            return None
        if op == "progress":
            text = clean_text(payload.get("text"), "Zwischenstand", LINE_LIMIT, single_line=True)
            update(conn, task_id, progress=text)
            event(conn, task_id, "Agent", "progress", text)
            return None
        if op == "question":
            text = clean_text(payload.get("text"), "Rückfrage", TEXT_LIMIT)
            update(conn, task_id, question=text, progress=None)
            event(conn, task_id, "Agent", "question", "Rückfrage: " + text)
            return None
        text = clean_text(payload.get("text"), "Ergebnis", TEXT_LIMIT)
        # A completed turn can be a question or a report about a blocker.
        blocked = False
        if catalog.get("live") and reviewer_for(catalog, row):
            marker, _, body = text.partition("\n")
            ready = marker.strip() == "HUB_READY" and bool(body.strip())
            blocked = not ready
            if marker.strip() in ("HUB_READY", "HUB_BLOCKED") and body.strip():
                text = body.strip()
        # Preserve the actual work run across the separate review and manual approval.
        if catalog.get("live") and payload.get("runId") and type(payload.get("requestedAt")) is int:
            conn.execute("UPDATE thread_links SET run_id=?,run_at=? WHERE task_id=?",
                         (payload["runId"], payload["requestedAt"], task_id))
        values = {"summary": text, "progress": None, "question": None, "dispatch_error": None}
        for key, column, pattern in (("branch", "branch", REF), ("workRef", "work_ref", REF), ("commit", "result_commit", COMMIT)):
            value = payload.get(key)
            if value is not None:
                if not isinstance(value, str) or not pattern.match(value) or ".." in value:
                    raise TaskError(400, "Ungültiger Wert für " + key)
                values[column] = value
        dispatch = None
        if blocked:
            values.update(status="human", phase="blocked", pending_action=None, pending_message=None,
                          dispatch_state=None, progress="Kein prüfbares Ergebnis. Arbeitsbericht prüfen.")
        elif reviewer_for(catalog, row) and row["review_round"] < MAX_REVIEWS:
            values.update(status="review", phase=None, review_round=row["review_round"] + 1, review_verdict=None,
                          review_thread_id=None,  # each round binds its own review thread
                          pending_action="review", pending_message=None, dispatch_state="pending", dispatch_error=None)
            dispatch = task_id
        else:
            # A report proves any pending message arrived; never leave it dangling.
            values.update(status="human", phase=None, pending_action=None, pending_message=None, dispatch_state=None)
        update(conn, task_id, **values)
        event(conn, task_id, "Agent", "result", ("Klärung nötig: " if blocked else "Ergebnis gemeldet: ") + text)
        if dispatch:
            event(conn, task_id, "Board", "review", "Agent-Review angefordert (Runde %d von %d)" % (values["review_round"], MAX_REVIEWS))
        return dispatch


# --- Project order and favourites ------------------------------------------------------

ORDER_LISTS = ("projectOrder", "favorites", "favoriteOrder", "groupOrder")
ORDER_COLUMNS = ("project_order", "favorites", "favorite_order", "group_order")


def read_order(conn):
    """Read the shared ordering lists and their revision for conflict detection."""
    row = conn.execute("SELECT * FROM project_order WHERE id = 1").fetchone()
    if row is None:
        return {"revision": 0, **{k: [] for k in ORDER_LISTS}}
    return {"revision": row["revision"], **{k: json.loads(row[c]) for k, c in zip(ORDER_LISTS, ORDER_COLUMNS)}}


def save_order(conn, payload, known):
    """Revisioned save; lists left out keep their stored value. 409 returns the current state."""
    groups = {k.split("/")[0] for k in known}
    if (not isinstance(payload, dict) or set(payload) - {"revision", "favorite", *ORDER_LISTS}
            or type(payload.get("revision")) is not int or payload["revision"] < 0):
        raise TaskError(400, "Ungültige Reihenfolge")
    with transaction(conn):
        current = read_order(conn)
        if current["revision"] != payload["revision"]:
            raise TaskError(409, "Reihenfolge wurde inzwischen geändert", current)
        updated = {**current, "revision": current["revision"] + 1}
        if "favorite" in payload:
            change = payload["favorite"]
            if (not isinstance(change, dict) or set(change) != {"id", "selected"}
                    or not isinstance(change["id"], str) or type(change["selected"]) is not bool
                    or "favorites" in payload):
                raise TaskError(400, "Ungültige Favoritenauswahl")
            project = change["id"]
            if project not in known:
                raise TaskError(409, "Projektliste geändert", current)
            favorites = current["favorites"].copy()
            if change["selected"] and project not in favorites:
                if len(favorites) >= 1000:
                    raise TaskError(400, "Zu viele Favoriten")
                favorites.append(project)
            elif not change["selected"] and project in favorites:
                favorites.remove(project)
            updated["favorites"] = favorites
        # The client can only reorder active T3 entries. Keep hidden IDs in their old slots.
        for key in payload.keys() & set(ORDER_LISTS):
            allowed = groups if key == "groupOrder" else known
            values = payload[key]
            if (not isinstance(values, list) or len(values) > 1000
                    or any(not isinstance(v, str) or v not in allowed for v in values)
                    or len(values) != len(set(values))):
                raise TaskError(400, "Ungültige Reihenfolge")
            # Reordering sends all visible IDs. A newly restored project may
            # still be absent from a stale browser even at the same revision.
            # Older tabs may still post a list of favorites. Only an explicit
            # single-star change may remove a saved favorite.
            required = set(current[key]) & allowed if key == "favorites" else allowed
            if not required.issubset(values):
                raise TaskError(409, "Projektliste geändert", current)
            values = values.copy()
            for index, item in enumerate(current[key]):
                if item not in allowed:
                    values.insert(index, item)
            if len(values) > 1000:
                raise TaskError(400, "Zu viele Einträge in der Reihenfolge")
            updated[key] = values
        conn.execute("INSERT INTO project_order (id, revision, project_order, favorites, favorite_order, group_order, updated_at) "
                     "VALUES (1, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision, "
                     "project_order=excluded.project_order, favorites=excluded.favorites, "
                     "favorite_order=excluded.favorite_order, group_order=excluded.group_order, updated_at=excluded.updated_at",
                     (updated["revision"], *(json.dumps(updated[k]) for k in ORDER_LISTS), now_ms()))
        return updated
