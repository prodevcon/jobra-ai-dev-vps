"""Verify board state transitions, claim exclusivity, review caps, ordering and migrations."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "hub"))
import app  # noqa: E402
import tasks  # noqa: E402

TOKEN = "t" * 40
ORIGIN = {"origin": "http://hub", "sec-fetch-site": "same-origin", "content-type": "application/json"}


class Recorder:
    """Capture dispatched hand-overs without launching agents."""

    def __init__(self):
        self.sent = []

    def deliver(self, conn, task_id, dispatch_id, attempt):
        self.sent.append((task_id, dispatch_id, attempt))


def make_repo(path):
    """Create a minimal synthetic Git repository."""
    os.makedirs(path)
    subprocess.run(["git", "init", "-q", path], check=True)
    subprocess.run(["git", "-C", path, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "x"], check=True)


class Base(unittest.TestCase):
    """Isolated Hub fixture with two synthetic repositories and a temporary SQLite store."""

    env = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.join(self.tmp.name, "projects")
        make_repo(os.path.join(self.base, "G1", "p01"))
        make_repo(os.path.join(self.base, "G2", "p02"))
        token_file = os.path.join(self.tmp.name, "token")
        with open(token_file, "w") as f:
            f.write(TOKEN + "\n")
        self.cfg = app.load_config({
            "HUB_PROJECTS_DIR": self.base,
            "HUB_STATE_DIR": os.path.join(self.tmp.name, "s"),
            "HUB_ALLOWED_HOSTS": "hub",
            "HUB_INTERNAL_TOKEN_FILE": token_file,
            **self.env,
        })
        self.recorder = Recorder()
        if not self.env.get("HUB_DISPATCHER"):
            self.cfg["dispatcher"] = self.recorder
        app.init_state(self.cfg["state"])

    def tearDown(self):
        self.tmp.cleanup()

    def post(self, path, payload, headers=None):
        return app.handle(self.cfg, "POST", path, "hub", 1, headers or ORIGIN, json.dumps(payload).encode())

    def act(self, **payload):
        status, body = self.post("/api/tasks", payload)
        self.assertEqual(status, 200, body)
        return body

    def internal(self, op, **payload):
        return self.post("/internal/" + op, payload,
                         {"content-type": "application/json", "authorization": "Bearer " + TOKEN})

    def task(self, task_id=1):
        _, body = app.handle(self.cfg, "GET", f"/api/tasks?archive=1&detail={task_id}", "hub", 1)
        return next(t for t in body["tasks"] if t["id"] == task_id)

    def last_dispatch(self):
        return self.recorder.sent[-1][1]

    def run_start(self, reviewer="auto"):
        self.act(action="create", project="G1/p01", prompt="Prüfe den Zeilenumbruch.", model="A1",
                 reviewer=reviewer, start=True)
        self.assertEqual(self.internal("claim", taskId=1, dispatchId=self.last_dispatch())[0], 200)
        self.assertEqual(self.internal("bind", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread-1")[0], 200)


class BoardStoreTest(Base):
    def test_concurrent_claim_single_winner(self):
        self.act(action="create", project="G1/p01", prompt="x", start=True)
        token = self.last_dispatch()
        results = []
        workers = [threading.Thread(target=lambda: results.append(self.internal("claim", taskId=1, dispatchId=token)))
                   for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(sorted(r[0] for r in results), [200] + [409] * 7)
        self.assertTrue(all(r[1]["pending"] is None for r in results if r[0] == 409))

    def test_stale_dispatch_redelivery_and_late_delivery(self):
        self.act(action="create", project="G1/p01", prompt="x", start=True)
        old = self.last_dispatch()
        with sqlite3.connect(self.cfg["db"]) as db:
            db.execute("UPDATE tasks SET dispatch_at = dispatch_at - 200000")
        self.assertEqual(self.internal("tick")[1]["delivered"], [1])
        self.assertEqual(self.internal("tick")[1]["delivered"], [])
        new = self.last_dispatch()
        self.assertNotEqual(old, new)
        self.assertEqual(self.internal("claim", taskId=1, dispatchId=old)[0], 409)
        self.assertEqual(self.internal("claim", taskId=1, dispatchId=new)[0], 200)
        # Claimed dispatches must never be re-sent or downgraded by a late delivery error.
        with sqlite3.connect(self.cfg["db"]) as db:
            db.execute("UPDATE tasks SET dispatch_at = dispatch_at - 2000000")
        self.assertEqual(self.internal("tick")[1]["delivered"], [])
        conn = tasks.connect(self.cfg["db"])
        try:
            tasks.mark_delivery(conn, 1, new, "late error")
        finally:
            conn.close()
        self.assertEqual(self.task()["dispatch"]["state"], "claimed")
        self.assertEqual(self.post("/api/tasks", {"action": "retry", "id": 1})[0], 409)

    def test_report_authorization(self):
        self.act(action="create", project="G1/p01", prompt="x", reviewer="auto", start=True)
        first = self.last_dispatch()
        report = dict(taskId=1, threadId="work-thread-1", text="First")
        # Unclaimed and tokenless reports must be rejected.
        self.assertEqual(self.internal("result", **report, dispatchId=first)[0], 409)
        self.internal("claim", taskId=1, dispatchId=first)
        self.assertEqual(self.internal("result", **report)[0], 409)
        self.internal("bind", taskId=1, dispatchId=first, threadId="work-thread-1")
        # Foreign thread cannot report; worker thread cannot judge its own work.
        self.assertEqual(self.internal("result", taskId=1, dispatchId=first, threadId="other-thread-9", text="x")[0], 403)
        self.assertEqual(self.internal("result", **report, dispatchId=first)[0], 200)
        review_token = self.last_dispatch()
        self.internal("claim", taskId=1, dispatchId=review_token)
        self.assertEqual(self.internal("verdict", taskId=1, dispatchId=review_token,
                                       threadId="work-thread-1", verdict="ok", text="self")[0], 403)
        # Stale dispatch IDs remain rejected across subsequent dispatches.
        self.assertEqual(self.internal("progress", **report, dispatchId=first)[0], 409)

    def test_review_loop_cap_and_rework(self):
        self.run_start()
        self.internal("question", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread-1", text="Frage?")
        self.act(action="message", id=1, text="Antwort")
        self.internal("claim", taskId=1, dispatchId=self.last_dispatch())
        self.internal("sent", taskId=1, dispatchId=self.last_dispatch())
        self.assertEqual((self.task()["threadId"], self.task()["question"]), ("work-thread-1", None))

        self.internal("result", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread-1", text="V1")
        self.assertEqual(self.task()["status"], "review")
        self.internal("claim", taskId=1, dispatchId=self.last_dispatch())
        self.internal("bind", taskId=1, dispatchId=self.last_dispatch(), threadId="review-thread-1")
        self.internal("verdict", taskId=1, dispatchId=self.last_dispatch(),
                      threadId="review-thread-1", verdict="changes", text="Fix 1")
        self.assertEqual((self.task()["status"], self.task()["phase"], self.task()["pending"]),
                         ("working", "fix", "message"))

        self.internal("claim", taskId=1, dispatchId=self.last_dispatch())
        self.internal("sent", taskId=1, dispatchId=self.last_dispatch())
        self.internal("result", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread-1", text="V2")
        self.assertEqual((self.task()["status"], self.task()["reviewRound"]), ("review", 2))
        # Second negative verdict hits MAX_REVIEWS and hands over to human instead of looping.
        self.internal("claim", taskId=1, dispatchId=self.last_dispatch())
        self.assertEqual(self.internal("verdict", taskId=1, dispatchId=self.last_dispatch(),
                                       threadId="review-thread-2", verdict="changes", text="Still open")[0], 200)
        self.assertEqual((self.task()["status"], self.task()["reviewVerdict"], self.task()["pending"]),
                         ("human", "changes", None))
        # Late verdict after leaving review must not mutate the decision.
        self.internal("verdict", taskId=1, dispatchId=self.last_dispatch(),
                      threadId="review-thread-2", verdict="ok", text="late")
        self.assertEqual(self.task()["reviewVerdict"], "changes")
        # Manual rework starts a fresh cycle on the same work thread.
        self.act(action="move", id=1, to="working", note="Nachbessern")
        self.assertEqual((self.task()["status"], self.task()["phase"], self.task()["reviewRound"], self.task()["threadId"]),
                         ("working", "fix", 0, "work-thread-1"))

    def test_lifecycle_validation_and_atomic_archive(self):
        for bad in ({"action": "create", "project": "G9/x", "prompt": "a"},
                    {"action": "create", "project": "G1/p01", "prompt": "a\x00"},
                    {"action": "create", "project": "G1/p01", "prompt": "a", "extra": 1},
                    {"action": "archive_many", "ids": []},
                    {"action": "archive_many", "ids": [1, 1]}):
            self.assertEqual(self.post("/api/tasks", bad)[0], 400)
        self.assertEqual(self.post("/api/tasks", {"action": "archive", "id": 99})[0], 404)

        self.act(action="create", project="G1/p01", prompt="a", ponytail=True)
        self.act(action="create", project="G1/p01", prompt="b")
        self.act(action="create", project="G1/p01", prompt="c", start=True)
        # Active card in bulk archive must roll back the entire batch.
        self.assertEqual(self.post("/api/tasks", {"action": "archive_many", "ids": [1, 3]})[0], 409)
        self.assertIsNone(self.task(1)["archivedAt"])
        self.act(action="archive_many", ids=[1, 2])
        # Archived cards cannot move; delete is only allowed from archive and never dispatches.
        sent = len(self.recorder.sent)
        status, conflict = self.post("/api/tasks", {"action": "move", "id": 1, "to": "working"})
        self.assertEqual(status, 409)
        self.assertIn("tasks", conflict)
        self.assertEqual(self.post("/api/tasks", {"action": "delete", "id": 3})[0], 409)
        self.act(action="restore", id=1)
        self.act(action="archive", id=1)
        self.act(action="delete", id=1, deleteThread=False)
        self.assertEqual(len(self.recorder.sent), sent)

    def test_board_scopes_archive_history_and_cache_tags(self):
        self.act(action="create", project="G1/p01", prompt="Active")
        self.act(action="create", project="G2/p02", prompt="Archived")
        self.act(action="archive", id=2)
        with sqlite3.connect(self.cfg["db"]) as db:
            for i in range(60):
                tasks.event(db, 2, "Agent", "result", f"History {i}")
        snapshot = self.act(action="update", id=1, draftVersion=self.task()["draftVersion"], title="Changed")
        self.assertEqual([t["id"] for t in snapshot["tasks"]], [1])
        self.assertEqual(snapshot["archivedCount"], 1)
        self.assertEqual({r["project"] for r in snapshot["recentProjects"]}, {"G1/p01", "G2/p02"})
        self.assertNotIn("History", json.dumps(snapshot))
        self.assertEqual(snapshot["tasks"][0]["events"], [])
        archive = "/api/tasks?archive=1"
        status, body = app.handle(self.cfg, "GET", archive, "hub", 1, {"if-none-match": app._board_etag(self.cfg)})
        self.assertEqual(status, 200)
        self.assertEqual(len(body["tasks"]), 2)
        self.assertNotIn("History", json.dumps(body))
        detail = archive + "&detail=2"
        status, body = app.handle(self.cfg, "GET", detail, "hub", 1, {"if-none-match": app._board_etag(self.cfg, archive)})
        self.assertEqual(status, 200)
        self.assertEqual(body["tasks"][0]["events"], [])
        self.assertEqual([e["text"] for e in body["tasks"][1]["events"]], [f"History {i}" for i in range(10, 60)])
        self.assertEqual(app.handle(self.cfg, "GET", detail, "hub", 1,
                                    {"if-none-match": app._board_etag(self.cfg, detail)})[0], 304)
        status, body = self.post(archive, dict(action="restore", id=2))
        self.assertEqual((status, body["archivedCount"]), (200, 0))

    def test_order_optimistic_concurrency(self):
        first = self.post("/api/order", {"revision": 0, "favorites": ["G1/p01"]})
        self.assertEqual((first[0], first[1]["revision"]), (200, 1))
        stale = self.post("/api/order", {"revision": 0, "projectOrder": ["G2/p02", "G1/p01"]})
        self.assertEqual((stale[0], stale[1]["revision"], stale[1]["favorites"]), (409, 1, ["G1/p01"]))
        self.assertEqual(self.post("/api/order", {"revision": 1, "favorites": ["G9/none"]})[0], 400)

    def test_schema_migrations_and_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hub.db")
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.executemany("INSERT INTO meta VALUES (?, ?)", [("schema", "1"), ("boots", "7")])
            db.commit()
            db.close()
            _, boots = app.init_state(tmp)
            self.assertEqual(boots, 8)
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0], "5")
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            self.assertTrue({"events_task", "tasks_active", "tasks_pending"} <= indexes)
            db.close()

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hub.db")
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO meta VALUES ('schema', '2')")
            for stmt in tasks.SCHEMA_V2:
                db.execute(stmt)
            db.execute("INSERT INTO tasks (project,title,prompt,priority,status,created_at,updated_at,"
                       "model,effort,workspace,access) VALUES ('G1/p01','T','Text','normal','inbox',"
                       "1,1,'A1','high','worktree','approval')")
            db.commit()
            db.close()
            app.init_state(tmp)
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT prompt,ponytail FROM tasks").fetchone(), ("Text", 1))
            db.execute("UPDATE tasks SET ponytail=0")
            db.commit()
            db.close()
            app.init_state(tmp)
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT ponytail FROM tasks").fetchone()[0], 0)
            db.close()

        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(os.path.join(tmp, "hub.db"))
            db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO meta VALUES ('schema', '99')")
            db.commit()
            db.close()
            with self.assertRaises(app.ConfigError):
                app.init_state(tmp)


if __name__ == "__main__":
    unittest.main()
