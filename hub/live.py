"""T3 integration. SQLite owns the queue, and only the workspace holds T3 credentials."""
import json
import re
import socket
import threading
import time
from contextlib import closing
from urllib.parse import quote

import artifacts
import tasks
import reviews


class BridgeError(Exception):
    """Represent an operation rejected by the workspace bridge."""
    pass


def request(**message):
    """Exchange one JSON message over a private Unix socket.

    Args:
        **message: Operation name and its operation-specific fields.

    Returns:
        The result decoded from the bounded response.

    Raises:
        BridgeError: Connection failed before sending or the workspace returned an error.
        OSError: The socket failed or timed out. Delivery may have succeeded.
        ValueError: The response could not be decoded as JSON.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(55)
        try:
            client.connect("/run/pairing/board.sock")
        except OSError as exc:
            # Only a failed connect proves that no part of the request was sent.
            raise BridgeError("preflight") from exc
        client.sendall(json.dumps(message, ensure_ascii=False).encode())
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as stream:
            # Base64 needs four bytes per three input bytes, plus room for the JSON wrapper.
            limit = 4 * ((artifacts.MAX_BYTES + 2) // 3) + 128 if message.get("op") == "artifact" else 2_000_000
            response = json.loads(stream.read(limit))
    if "error" in response:
        raise BridgeError(response["error"])
    return response["result"]


def offline(reason="Verbindung wird hergestellt"):
    """Return an empty live catalog so stale model choices cannot start work."""
    return dict(live=True, online=False, models=[], autoReviewers={}, providers=[],
                inventory=[], gateway=None, reason=reason)


class Live:
    """Coordinate catalog refresh, queued dispatches and thread synchronization."""
    def __init__(self, rpc=request):
        self.rpc = rpc
        self.catalog = offline()
        self.sessions = (None, None)
        self.project_info = (None, {})
        self.projects_version = 0
        self.wake = threading.Event()
        self.reconciled = set()

    def _set_catalog(self, next_catalog):
        """Publish a new catalog only when its contents change."""
        if next_catalog != self.catalog:
            self.catalog = next_catalog

    def refresh(self):
        """Resolve review rules against a fresh catalog or publish an offline snapshot."""
        try:
            data = reviews.apply_rules(self.rpc(op="catalog"))
            if not all(isinstance(data[k], list) for k in ("models", "providers", "inventory")):
                raise ValueError()
            self._set_catalog({**data, "live": True, "online": True})
        except BridgeError as exc:
            code = str(exc)
            if not re.fullmatch(r"[a-zA-Z0-9.-]{1,60}", code):
                code = "unavailable"
            self._set_catalog(offline("T3-Verbindung wird erneut versucht (" + code + ")"))
        except Exception:
            self._set_catalog(offline("T3 derzeit nicht erreichbar"))

    def start(self, db):
        """Start daemon workers using the database path instead of sharing a connection."""
        threading.Thread(target=self._monitor, args=(db,), daemon=True).start()
        threading.Thread(target=self._refresh_loop, daemon=True).start()
        threading.Thread(target=self._sync_loop, args=(db,), daemon=True).start()

    def _refresh_loop(self):
        while True:
            self.refresh()
            time.sleep(15 if self.catalog["online"] else 5)

    def deliver(self, conn, task_id, token, attempt):
        """Leave dispatch to the monitor after the caller marks the hand-over as sent."""
        # The caller records dispatch_state='sent' before calling notify().
        pass

    def notify(self):
        """Wake the monitor early. SQLite retains the work if notifications coalesce."""
        # Wake the monitor only after mark_delivery has committed dispatch_state='sent'.
        self.wake.set()

    def _monitor(self, db):
        """Poll after a notification or timeout and reopen the database after failures."""
        conn = None
        while True:
            self.wake.wait(4)
            self.wake.clear()
            try:
                if conn is None:
                    conn = tasks.connect(db)
                self.poll(conn)
            except Exception:
                # Reopen the database after a transient failure. Never log payloads.
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
                continue

    def _status_item(self, row):
        """Identify a dispatch eligible for a status read, excluding unsent work."""
        review = row["status"] == "review"
        thread = row["review_thread_id"] if review else row["thread_id"]
        token = row["dispatch_id"]
        if row["pending_action"]:
            return {"dispatchId": token, "threadId": thread} if row["claimed_at"] else None
        if not thread:
            return None
        if row["dispatch_state"] == "done" or (row["dispatch_state"] == "failed" and token not in self.reconciled):
            return {"dispatchId": token, "threadId": thread}
        return None

    def _sync_loop(self, db):
        # Large archive batches must not delay dispatches or result polling.
        while True:
            try:
                with closing(tasks.connect(db)) as conn:
                    self.synchronize(conn)
            except Exception:
                self._sessions(None, None)
            time.sleep(4)

    def _projects(self, environment, projects):
        """Notify open boards when project membership or presentation changes in T3."""
        if self.project_info != (environment, projects):
            self.project_info = (environment, projects)
            self.projects_version += 1

    def _sessions(self, environment, items):
        """Publish a new session snapshot when visibility or the environment changes."""
        if not environment:
            self._projects(None, {})
        if self.sessions != (environment, items):
            self.sessions = (environment, items)

    def synchronize(self, conn):
        """Reconcile linked work threads with the current environment.

        Direct continuations take precedence over pending archive changes.
        Clear only the acknowledged change ID so a newer edit survives the RPC.
        """
        environment = self.catalog.get("environmentId")
        if not environment or not self.catalog["online"]:
            self._sessions(None, None)
            return
        try:
            snapshot = self.rpc(op="threads")
            if snapshot["environmentId"] != environment or not isinstance(snapshot.get("projects"), dict):
                raise BridgeError("environment")
            threads = {item["threadId"]: item for item in snapshot["threads"]}
        except Exception:
            self._sessions(None, None)
            return
        self._projects(environment, snapshot["projects"])
        self._sessions(environment, [t for t in threads.values()
                                     if t["active"] and not t["threadId"].startswith("hub-")])
        rows = conn.execute("""SELECT t.*, l.change_id, l.run_id, l.run_at FROM tasks t
            JOIN thread_links l ON l.task_id=t.id AND l.thread_id=t.thread_id
            WHERE l.environment=? AND (l.change_id IS NOT NULL OR t.status IN ('human','done')
            OR t.phase='direct') ORDER BY t.id""", (environment,)).fetchall()
        for row in rows:
            item = threads.get(row["thread_id"])
            if item and item["project"] != row["project"]:
                continue
            if item and self._continuation(conn, row, item):
                continue
            change = row["change_id"]
            if not change or (item and item["active"]):
                continue
            if not conn.execute("SELECT 1 FROM thread_links WHERE task_id=? AND change_id=?",
                                (row["id"], change)).fetchone():
                continue
            # Never retry a blind write. The bridge first reads the actual archive state.
            try:
                result = self.rpc(op="archive", environmentId=environment, threadId=row["thread_id"],
                                  project=row["project"], archived=bool(row["archived_at"]), changeId=change,
                                  observedRun=item.get("runId") if item else None)
            except Exception:
                continue
            if result.get("synced"):
                with tasks.transaction(conn):
                    conn.execute("UPDATE thread_links SET change_id=NULL WHERE task_id=? AND change_id=?",
                                 (row["id"], change))

    @staticmethod
    def _continuation(conn, row, item):
        """Return True when a direct run or a concurrent edit supersedes archive processing."""
        # A renamed thread, an old run, or a review is not new work. No dispatch is created here.
        run = item.get("runId")
        if not run or row["pending_action"]:
            return False
        direct = row["phase"] == "direct"
        if not direct and (row["status"] not in ("human", "done") or run == row["run_id"] or
                           item.get("background") or (item.get("requestedAt") or 0) <=
                           (row["run_at"] or row["done_at"] or row["human_since"] or row["updated_at"])):
            return False
        active = item["active"]
        if not active and item["status"] not in ("completed", "failed", "interrupted", "cancelled", "rolled_back"):
            return False
        if active:
            text = (tasks.T3_WAITING if item["status"] == "waiting"
                    else "Direkt in T3 fortgesetzt")
        else:
            text = ("In T3 abgeschlossen. Ergebnis im Arbeits-Thread prüfen." if item["status"] == "completed"
                    else "T3-Lauf beendet. Bitte im Arbeits-Thread prüfen.")
        if direct and active and row["progress"] == text and run == row["run_id"]:
            return True
        ident = row["id"]
        with tasks.transaction(conn):
            current = conn.execute("SELECT * FROM tasks WHERE id=?", (ident,)).fetchone()
            if not current or any(current[k] != row[k] for k in current.keys()):
                return True
            tasks.update(conn, ident, status="working" if active else "human", phase="direct" if active else None,
                         done_at=None, archived_at=None, progress=text if active else None,
                         summary=None if active else text, question=None, review_verdict=None, review_result=None,
                         review_round=0, result_commit=None, dispatch_id=None, dispatch_state=None,
                         dispatch_at=None, dispatch_error=None, claimed_at=None, attempts=0)
            conn.execute("UPDATE thread_links SET run_id=?,run_at=?,change_id=NULL WHERE task_id=?",
                         (run, item.get("requestedAt"), ident))
            tasks.event(conn, ident, "T3", "continuation", text)
        return True

    def poll(self, conn):
        """Advance eligible cards, falling back to individual reads if batching fails."""
        if not self.catalog["online"]:
            return
        rows = conn.execute("""SELECT * FROM tasks WHERE archived_at IS NULL
            AND status IN ('working','review') AND dispatch_id IS NOT NULL
            AND dispatch_state IN ('sent','claimed','done','failed') ORDER BY id""").fetchall()
        # Prefetch statuses in one bridge round-trip when multiple active tasks need polling.
        prefetched = {}
        batch_items = [item for row in rows if (item := self._status_item(row)) is not None]
        if len(batch_items) >= 2:
            try:
                batch = self.rpc(op="status_batch", items=batch_items)
                if isinstance(batch, dict) and isinstance(batch.get("results"), list):
                    for entry in batch["results"]:
                        if isinstance(entry, dict) and "dispatchId" in entry:
                            prefetched[entry["dispatchId"]] = entry
            except Exception:
                prefetched = {}
        models = tasks.model_by_id(self.catalog)
        active_failed = set()
        for row in rows:
            if not self.catalog["online"]:
                return
            if not row["pending_action"] and row["dispatch_state"] == "failed":
                active_failed.add(row["dispatch_id"])
            try:
                self._step(conn, row, models, prefetched.get(row["dispatch_id"]))
            except tasks.TaskError:
                continue  # A simultaneous edit can invalidate this dispatch.
            except Exception:
                self._note(conn, row, "T3-Status unklar. Automatische Prüfung läuft, kein Doppelstart.")
        # Keep only tokens for currently active failed runs so the set never grows unbounded.
        if self.reconciled:
            self.reconciled.intersection_update(active_failed)

    def _mode_changed(self, conn, row):
        """Stop automatic delivery when a changed access mode makes a retry ambiguous."""
        text = "Zugriff in T3 geändert und Zustellung unklar. Bitte die letzte Nachricht im Arbeits-Thread prüfen."
        with tasks.transaction(conn):
            current = tasks.get_row(conn, row["id"])
            if current["dispatch_id"] != row["dispatch_id"] or current["pending_action"] != row["pending_action"]:
                return
            tasks.update(conn, row["id"], status="human", phase="blocked", progress=text,
                         pending_action=None, pending_message=None, dispatch_state="failed", dispatch_error=text)
            tasks.event(conn, row["id"], "T3", "progress", text)

    def _note(self, conn, row, text, *, rejected=False, terminal=False, review_detail=None):
        """Record progress for the same dispatch, releasing the claim only on rejection."""
        with tasks.transaction(conn):
            current = tasks.get_row(conn, row["id"])
            if (current["dispatch_id"] != row["dispatch_id"] or current["status"] != row["status"]
                    or (current["progress"] == text and not rejected)):
                return
            values = {"progress": text}
            if rejected:
                # Only safe for errors known to precede any launch.
                values.update(dispatch_state="failed", claimed_at=None, dispatch_error=text)
            if terminal:
                values.update(dispatch_state="failed", dispatch_error=text)
                if row["status"] == "review":
                    values.update(status="human", phase=None, review_result=review_detail or text)
            tasks.update(conn, row["id"], **values)
            tasks.event(conn, row["id"], "T3", "progress", text)

    def _running(self, conn, row, result):
        """Record each public update once for this delivery, using T3's event times."""
        ident = row["id"]
        with tasks.transaction(conn):
            current = tasks.get_row(conn, ident)
            if (current["dispatch_id"] != row["dispatch_id"] or current["status"] != row["status"]
                    or current["pending_action"]):
                return
            # The same thread can have many turns. Never reuse the previous turn's clock.
            recent = conn.execute("""SELECT type,at,text FROM events WHERE task_id=? AND type IN
                ('bind','sent','running','commentary') ORDER BY id DESC LIMIT 1""", (ident,)).fetchone()
            changed = False
            if not recent or recent["type"] in ("bind", "sent"):
                tasks.event(conn, ident, "T3", "running", "T3 arbeitet …", at=result.get("startedAt"))
                changed = True
            text, at = result.get("commentary"), result.get("commentaryAt")
            if text and (changed or recent["type"] != "commentary" or recent["text"] != text
                         or (at and recent["at"] != at)):
                tasks.event(conn, ident, "Review" if row["status"] == "review" else "Agent",
                            "commentary", text, at=at)
                changed = True
            if changed or current["progress"] != "T3 arbeitet …":
                tasks.update(conn, ident, progress="T3 arbeitet …")

    def _step(self, conn, row, models=None, prefetched=None):
        """Advance one dispatch from a database snapshot.

        Args:
            conn: Monitor connection used for short state transitions.
            row: Task snapshot identifying the dispatch and its phase.
            models: Optional model index shared across a polling pass.
            prefetched: Optional batch response for this dispatch, including errors.

        Raises:
            BridgeError: Delivery or status could not be confirmed.
            tasks.TaskError: The store rejected a claim or state transition.
        """
        catalog = self.catalog
        if models is None:
            models = tasks.model_by_id(catalog)
        ident, token = row["id"], row["dispatch_id"]
        if row["thread_id"]:
            link = conn.execute("SELECT environment FROM thread_links WHERE task_id=?", (ident,)).fetchone()
            if link and link["environment"] != catalog.get("environmentId"):
                return
        payload = {"taskId": ident, "dispatchId": token}
        review = row["status"] == "review"
        action = row["pending_action"]
        thread = row["review_thread_id"] if review else row["thread_id"]

        def fetch_status():
            if prefetched is not None:
                if "error" in prefetched:
                    raise BridgeError(prefetched["error"])
                return prefetched
            return self.rpc(op="status", dispatchId=token, threadId=thread)

        if action:
            mode = {"auto": "auto", "full": "full-access"}.get(row["access"], "approval-required")
            if row["claimed_at"]:
                # A crash may have lost the acknowledgement. Only observe the original message.
                result = fetch_status()
                if result["status"] == "missing":
                    if action in ("message", "resume") and result.get("runtimeMode") and result["runtimeMode"] != mode:
                        return self._mode_changed(conn, row)
                    raise BridgeError("missing")
            else:
                if row["dispatch_state"] != "sent":
                    return
                model = tasks.reviewer_for(catalog, row, models) if review else row["model"]
                if model not in models:
                    self._note(conn, row, tasks.T3_MODEL_MISSING)
                    return
                pending = tasks.claim(conn, catalog, ident, token)["pending"]
                pending["environmentId"] = catalog.get("environmentId")
                if not review and tasks.reviewer_for(catalog, row):
                    field = "prompt" if action == "start" else "message"
                    pending[field] += (
                        "\n\n## Rückmeldung an den Hub\nBeginne die abschließende Antwort mit einer eigenen Zeile "
                        "HUB_READY nur bei vollständig erledigtem, prüfbarem Auftrag. Bei einer Blockade, "
                        "Rückfrage oder noch fehlenden Arbeit stattdessen HUB_BLOCKED. "
                        "Schreibe darunter den Bericht oder was du zum Fortfahren brauchst."
                    )
                pending["runtimeMode"] = mode
                try:
                    result = self.rpc(op="launch", pending=pending)
                except BridgeError as exc:
                    if str(exc) in ("mode", "waiting") and action in ("message", "resume"):
                        text = ("T3 ist noch beschäftigt oder wartet auf eine Freigabe." if str(exc) == "waiting" else
                                "T3 konnte den Zugriff noch nicht bestätigen.")
                        self._note(conn, row, text + " Nachricht gespeichert. Erneut senden ist möglich.", rejected=True)
                        return
                    if str(exc) == "preflight":
                        self._note(conn, row, "T3-Daten nicht abrufbar. Erneut senden ist möglich.", rejected=True)
                        return
                    if str(exc) not in ("model", "effort", "project", "thread", "waiting", "auth",
                                        "rpc-server.getConfig", "rpc-projects.mutate"):
                        raise
                    self._note(conn, row, "T3-Übergabe abgelehnt (" + str(exc) + ")", rejected=True)
                    return
            if action in ("message", "resume"):
                # A recovered run proves delivery, but T3 only exposes the mutable thread mode.
                # Without the original acknowledgement, never infer broader access from it.
                effective = "approval-required" if row["claimed_at"] else result.get("runtimeMode")
                payload.update(runtimeMode=effective, modeAdjusted=result.get("modeAdjusted"))
            tasks.agent_update(conn, catalog, "bind" if action in ("start", "review") else "sent",
                               {**payload, "threadId": result["threadId"]})
            return
        if not thread:
            return
        # Recover late final answers and provider limits once after a restart or adapter update.
        if row["dispatch_state"] == "failed":
            if token in self.reconciled:
                return
            result = fetch_status()
            self.reconciled.add(token)
            if result["status"] != "capacity" and not (result["status"] == "completed" and result.get("text")):
                return
        elif row["dispatch_state"] == "done":
            result = fetch_status()
        else:
            return
        status = result["status"]
        if status == "capacity":
            self._note(conn, row, tasks.T3_CAPACITY, terminal=True)
        elif status in ("failed", "interrupted", "cancelled", "rolled_back", "canceled"):
            self._note(conn, row, "Lauf beendet (" + status + "). Bitte in T3 prüfen.", terminal=True)
        elif status == "completed":
            text = result.get("text", "").strip()
            verdict = text.split("\n")[0].strip().lower()
            if not text or (review and verdict not in ("ok", "changes")):
                self._note(conn, row, "Kein eindeutiges Ergebnis. Bitte in T3 prüfen.", terminal=True,
                           review_detail=text[:tasks.TEXT_LIMIT] if review else None)
                return
            follow = tasks.agent_update(conn, catalog, "verdict" if review else "result",
                                        {**payload, "threadId": thread, "text": text, "verdict": verdict,
                                         "runId": result.get("runId"), "requestedAt": result.get("requestedAt")})
            self.reconciled.discard(token)
            if follow:
                tasks.deliver(conn, follow, self)
        elif status == "running":
            self._running(conn, row, result)
        else:
            note = {"waiting": tasks.T3_WAITING, "queued": "Eingereiht · wartet auf Start",
                    "preparing": "T3 bereitet den Lauf vor …", "starting": "T3 startet …",
                    "missing": "Warte auf Bestätigung der Nachricht in T3."}.get(status, "T3 arbeitet …")
            self._note(conn, row, note)


def board(conn, catalog, url, sessions=(None, None), *, archive=False, detail=None):
    """Add scoped file links, thread URLs and unassigned active sessions to the board."""
    data = tasks.board(conn, catalog, bool(catalog["models"]), archive=archive, detail=detail)
    data["t3"] = {key: catalog.get(key) for key in ("online", "reason", "providers", "gateway", "inventory", "tools")}
    environment = catalog.get("environmentId")
    query = "SELECT task_id, environment, change_id FROM thread_links"
    if not archive:
        query += " WHERE task_id IN (SELECT id FROM tasks WHERE archived_at IS NULL)"
    links = {link["task_id"]: link for link in conn.execute(query)}
    prefix = url.rstrip("/") + "/threads/" + quote(environment, safe="") + "/" if environment and url else None
    assigned = set()
    for task in data["tasks"]:
        link = links.get(task["id"])
        artifacts.prepare(task)
        task["syncPending"] = bool(link and link["change_id"])
        for key in ("thread", "reviewThread"):
            thread = task[key + "Id"]
            if not thread:
                continue
            assigned.add(thread)
            if prefix and link and link["environment"] == environment and not thread.startswith("sim-"):
                task[key + "Url"] = prefix + quote(thread, safe="")
    data["t3"]["sessions"] = None
    if environment and sessions[0] == environment and sessions[1] is not None:
        models = tasks.model_by_id(catalog)
        visible = []
        for item in sessions[1]:
            thread = item["threadId"]
            if thread in assigned or thread.startswith("hub-") or not item["active"]:
                continue
            model = models.get(item.get("modelId"), {})
            visible.append(dict(title=item["title"], project=item["project"], status=item["status"],
                                model=model.get("label", item["model"]), provider=model.get("provider"),
                                threadUrl=prefix + quote(thread, safe="") if prefix else None))
        data["t3"]["sessions"] = visible
    return data
