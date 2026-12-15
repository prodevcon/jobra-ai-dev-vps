"""Turn links in stored agent reports into task-scoped, read-only file references."""
import base64
import hashlib
import re
import threading
from dataclasses import dataclass
from urllib.parse import quote, unquote

ROUTE = re.compile(r"/api/tasks/([1-9][0-9]{0,14})/files/([0-9a-f]{32})(/download|/source)?")
LINK = re.compile(r"\]\(<?((?:file://)?/data/[^<>\r\n)]{1,4096})>?\)", re.I)
LOCATION = re.compile(r"(?:#L[0-9]+(?:-L?[0-9]+)?|:[0-9]+(?::[0-9]+)?)$")
IMAGE = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
         "gif": "image/gif", "webp": "image/webp"}
TEXT = {"html", "htm", "css", "js", "mjs", "ts", "tsx", "jsx", "py", "md", "txt"}
MAX_BYTES = 5 * 1024 * 1024
SLOTS = threading.BoundedSemaphore(2)
UNAVAILABLE = (404, {"error": "Datei für diese Aufgabe nicht verfügbar."})


def prepare(task):
    """Rewrite report links in the public task copy and return the private key-to-path map.

    Only agent reports and corresponding history entries contribute file references.
    User prompts and replies never authorize reads."""
    paths, files = {}, []

    def replace(match):
        raw = match[1].removeprefix("file://")
        location = LOCATION.search(raw)
        try:
            path = unquote(LOCATION.sub("", raw), errors="strict")
        except UnicodeError:
            return "](#datei)"
        name = path.rsplit("/", 1)[-1]
        ext = name.rpartition(".")[2].lower()
        if (not path.startswith(("/data/projects/", "/data/work-state/t3/projects/", "/data/work-state/t3/worktrees/",
                                 "/data/work-state/t3/userdata/providers/antigravity/")) or
                re.search(r"[\\\x00-\x1f\x7f]", path) or len(name) > 255 or
                any(not part or part.startswith(".") for part in path[1:].split("/")) or
                (ext not in IMAGE and ext not in TEXT)):
            return "](#datei)"
        key = hashlib.sha256(path.encode()).hexdigest()[:32]
        url = f"/api/tasks/{task['id']}/files/{key}"
        if key not in paths:
            if len(paths) >= 32:
                return "](#datei)"
            paths[key] = path
            files.append(dict(url=url, name=name, kind="image" if ext in IMAGE else
                              "html" if ext in ("html", "htm") else "text"))
        return "](" + url + ("/source" if location and ext in TEXT else "") + ")"

    for key in ("summary", "reviewResult", "question"):
        if task.get(key):
            task[key] = LINK.sub(replace, task[key])
    for event in reversed(task["events"]):
        if event["type"] in ("result", "verdict", "question"):
            event["text"] = LINK.sub(replace, event["text"])
    if files:
        task["files"] = files
    return paths


@dataclass
class File:
    """Hold the response bytes and headers for a preview or download."""
    data: bytes
    mime: str
    disposition: str

    def send(self, handler, headers):
        """Apply the preview sandbox and suppress the response body for HEAD."""
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(self.data)))
        handler.send_header("Content-Type", self.mime)
        handler.send_header("Content-Disposition", self.disposition)
        handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for key, value in headers.items():
            if key == "Content-Security-Policy":
                value = ("sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                         "font-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            handler.send_header(key, value)
        handler.end_headers()
        if handler.command != "HEAD":
            handler.wfile.write(self.data)


def preview(path, data, action):
    """Select download or inline headers. Text previews must decode as UTF-8."""
    name = path.rsplit("/", 1)[-1]
    ext = name.rpartition(".")[2].lower()
    filename = "; filename*=UTF-8''" + quote(name, safe="")
    if action == "/download":
        return File(data, "application/octet-stream", "attachment" + filename)
    if ext in IMAGE:
        return File(data, IMAGE[ext], "inline" + filename)
    data.decode("utf8")  # Refuse binary content with a text extension.
    return File(data, "text/plain; charset=utf-8", "inline" + filename)


def fetch(conn, dispatcher, match):
    """Resolve a report reference again at read time.

    Args:
        conn: Hub database connection for the task and its recent events.
        dispatcher: Live adapter for the currently connected environment.
        match: Route match containing the task ID, file key and optional action.

    Returns:
        An HTTP status and file or error payload. A busy reader pool yields 503.
        The caller handles bridge failures and invalid encoded content.
    """
    task_id, key, action = match.groups()
    row = conn.execute("""SELECT t.id,t.project,t.thread_id,t.summary,t.review_result,t.question,l.environment
        FROM tasks t JOIN thread_links l ON l.task_id=t.id AND l.thread_id=t.thread_id WHERE t.id=?""",
                       (int(task_id),)).fetchone()
    if not row or not row["environment"] or row["environment"] != dispatcher.catalog.get("environmentId"):
        return UNAVAILABLE
    events = conn.execute("SELECT type,text FROM events WHERE task_id=? ORDER BY id DESC LIMIT 50",
                          (row["id"],)).fetchall()
    task = dict(id=row["id"], summary=row["summary"], reviewResult=row["review_result"],
                question=row["question"], events=[dict(e) for e in reversed(events)])
    path = prepare(task).get(key)
    if not path:
        return UNAVAILABLE
    if not SLOTS.acquire(timeout=5):
        return 503, {"error": "Bitte Datei erneut öffnen."}
    try:
        result = dispatcher.rpc(op="artifact", threadId=row["thread_id"], environmentId=row["environment"],
                                project=row["project"], path=path)
        data = base64.b64decode(result["base64"], validate=True)
        if len(data) > MAX_BYTES:
            return UNAVAILABLE
        return 200, preview(path, data, action)
    finally:
        SLOTS.release()
