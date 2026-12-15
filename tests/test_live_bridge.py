"""Verify live T3 orchestration, crash recovery, access caps, review policy and thread sync."""
from contextlib import closing
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from test_board import Base, app, tasks


class LiveBridgeTest(Base):
    env = {"HUB_DISPATCHER": "t3", "HUB_T3_URL": "https://workspace.invalid:8443"}

    def setUp(self):
        super().setUp()
        self.live = self.cfg["dispatcher"]
        self.snapshot = {**tasks.load_catalog(), "providers": [], "inventory": [], "environmentId": "test"}
        self.live.rpc = Mock(return_value=self.snapshot)
        self.live.refresh()
        self.projects = {"G1/p01": {}, "G2/p02": {}}
        self.live._projects("test", self.projects)

    def poll(self, result):
        self.live.rpc = Mock(return_value=result)
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        return self.live.rpc

    def sync(self, *threads, environment="test", result=None):
        self.live.rpc = Mock(side_effect=[dict(environmentId=environment, threads=threads, projects=self.projects),
                                         result if result is not None else {"synced": True}])
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.synchronize(db)
        return [c.kwargs for c in self.live.rpc.call_args_list]

    def test_worktree_requires_commit_before_dispatch(self):
        create = dict(action="create", project="G1/p01", prompt="Test", workspace="worktree")
        with patch.object(tasks, "git_head", return_value=None):
            self.assertEqual(self.post("/api/tasks", dict(create, start=True))[0], 409)
            self.act(**create)
            version = self.task()["draftVersion"]
            self.assertEqual(self.post("/api/tasks", dict(action="move", id=1, to="working", draftVersion=version))[0], 409)
            self.assertEqual(self.task()["status"], "inbox")
            self.act(action="update", id=1, workspace="root", draftVersion=version)
            self.act(action="move", id=1, to="working", draftVersion=self.task()["draftVersion"])

    @patch("tasks.now_ms", return_value=123456789)
    def test_stale_draft_cannot_save_or_start_even_with_same_timestamp(self, _clock):
        self.act(action="create", project="G1/p01", prompt="A", access="approval")
        version = self.task()["draftVersion"]
        self.act(action="update", id=1, draftVersion=version, prompt="B", access="full")
        for action in (dict(action="update", prompt="C"), dict(action="update", start=True),
                       dict(action="move", to="working")):
            for stale in ({}, dict(draftVersion=version)):
                self.assertEqual(self.post("/api/tasks", dict(action, id=1, **stale))[0], 409)
        task = self.task()
        self.assertEqual((task["status"], task["prompt"], task["access"]), ("inbox", "B", "full"))
        self.poll({}).assert_not_called()

    def test_project_change_during_git_read_cancels_launch(self):
        self.act(action="create", project="G1/p01", prompt="A")
        version = self.task()["draftVersion"]

        def change_project(project):
            self.assertEqual(project, "G1/p01")
            self.act(action="update", id=1, draftVersion=version, project="G2/p02")
            return "a" * 40

        with patch.object(app, "_head_of", return_value=change_project):
            status, body = self.post("/api/tasks", dict(action="move", id=1, to="working", draftVersion=version))
        self.assertEqual(status, 409)
        card = body["tasks"][0]
        self.assertEqual((card["status"], card["project"], card["baseCommit"]), ("inbox", "G2/p02", None))
        self.poll({}).assert_not_called()

    def test_preflight_failure_allows_manual_retry(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.live.rpc = Mock(side_effect=app.live.BridgeError("preflight"))
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        self.assertFalse(self.task()["dispatch"]["claimed"])
        self.act(action="retry", id=1)
        self.assertEqual(self.poll({"threadId": "work-thread"}).call_args.kwargs["op"], "launch")

    def test_missing_model_can_return_to_inbox_or_reconnect(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True, reviewer="none")
        models = self.live.catalog["models"]
        self.live.catalog["models"] = [m for m in models if m["id"] != "A1"]
        self.poll({}).assert_not_called()
        task = self.task()
        version = task["dispatch"]["cancelVersion"]
        self.assertTrue(version)
        self.act(action="move", id=1, to="inbox", cancelDispatch=version)
        self.assertIsNone(self.task()["progress"])
        self.live.catalog["models"] = models
        self.poll({}).assert_not_called()
        self.act(action="move", id=1, to="working", draftVersion=self.task()["draftVersion"])
        self.live.catalog["models"] = []
        self.poll({}).assert_not_called()
        self.live.catalog["models"] = models
        self.assertEqual(self.poll({"threadId": "work-thread"}).call_args.kwargs["op"], "launch")

    def test_rejected_review_and_resume_can_return_to_manual_review(self):
        for ident, action in enumerate(("review", "resume"), 1):
            with self.subTest(action=action):
                self.act(action="create", project="G1/p01", prompt="Test", start=True)
                self.poll({"threadId": f"work-thread-{ident}"})
                if action == "review":
                    self.poll({"status": "completed", "text": "HUB_READY\nDone"})
                else:
                    self.poll({"status": "capacity"})
                    self.act(action="resume", id=ident, model="B1", effort="high")
                self.live.rpc = Mock(side_effect=app.live.BridgeError("preflight"))
                with closing(tasks.connect(self.cfg["db"])) as db:
                    self.live.poll(db)
                    card = self.task(ident)
                    self.assertEqual(card["pending"], action)
                    cancel = dict(action="move", id=ident, to="human", cancelDispatch=card["dispatch"]["cancelVersion"])
                    self.act(action="retry", id=ident)
                    self.live.poll(db)
                    self.assertEqual(self.post("/api/tasks", cancel)[0], 409)
                    cancel["cancelDispatch"] = self.task(ident)["dispatch"]["cancelVersion"]
                    self.assertTrue(cancel["cancelDispatch"])
                    self.act(**cancel)
                task = self.task(ident)
                self.assertEqual((task["status"], task["pending"]), ("human", None))
                self.poll({}).assert_not_called()

    def test_recovery_cannot_cancel_claimed_or_acknowledged_resume(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.poll({"threadId": "work-thread"})
        self.poll({"status": "capacity"})
        self.act(action="resume", id=1, model="B1", effort="high")
        self.live.catalog["models"] = []
        self.poll({}).assert_not_called()
        cancel = dict(action="move", id=1, to="human", cancelDispatch=self.task()["dispatch"]["cancelVersion"])
        self.assertTrue(cancel["cancelDispatch"])
        self.live.catalog["models"] = self.snapshot["models"]
        self.live.rpc = Mock(side_effect=TimeoutError())
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        self.assertTrue(self.task()["dispatch"]["claimed"])
        self.assertIsNone(self.task()["dispatch"]["cancelVersion"])
        self.assertEqual(self.post("/api/tasks", cancel)[0], 409)
        self.poll({"status": "running", "threadId": "work-thread"})
        self.assertEqual(self.post("/api/tasks", cancel)[0], 409)
        self.assertEqual(self.task()["status"], "working")

    def test_second_tab_cannot_replace_rejected_message(self):
        self.act(action="create", project="G1/p01", prompt="Test", reviewer="none", start=True)
        self.poll({"threadId": "work-thread"})
        self.act(action="message", id=1, text="Erste Nachricht")
        self.live.rpc = Mock(side_effect=app.live.BridgeError("preflight"))
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        before = self.task()
        self.assertTrue(before["dispatch"]["cancelVersion"])
        status, _ = self.post("/api/tasks", dict(action="message", id=1, text="Zweite Nachricht"))
        self.assertEqual(status, 409)
        self.assertEqual(self.task(), before)
        self.act(action="retry", id=1)
        pending = self.poll({"threadId": "work-thread"}).call_args.kwargs["pending"]
        self.assertEqual(pending["message"], "Erste Nachricht")
        self.act(action="message", id=1, text="Zweite Nachricht")

    def test_socket_failure_only_releases_before_sending(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.live.rpc = app.live.request
        with patch.object(app.live.socket, "socket") as sock, closing(tasks.connect(self.cfg["db"])) as db:
            client = sock.return_value.__enter__.return_value
            client.connect.side_effect = FileNotFoundError()
            self.live.poll(db)
            client.sendall.assert_not_called()
            self.assertFalse(self.task()["dispatch"]["claimed"])
            self.act(action="retry", id=1)
            client.connect.side_effect = None
            client.sendall.side_effect = TimeoutError()
            self.live.poll(db)
            self.assertTrue(self.task()["dispatch"]["claimed"])
            self.assertEqual(self.post("/api/tasks", dict(action="retry", id=1))[0], 409)

    def test_capacity_allows_model_change_in_same_thread(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True, reviewer="none")
        self.poll({"threadId": "work-thread"})
        self.poll({"status": "failed"})
        self.assertEqual(self.task()["dispatch"]["state"], "failed")
        self.poll({"status": "capacity"})
        self.assertEqual(self.task()["runtime"]["state"], "capacity")
        self.act(action="resume", id=1, model="B1", effort="high")
        pending = self.poll({"threadId": "work-thread"}).call_args.kwargs["pending"]
        self.assertEqual((pending["threadId"], pending["model"]), ("work-thread", "B1"))
        self.assertNotEqual(self.task().get("runtime"), {"state": "capacity"})

    def test_order_preserves_archived_projects_and_groups(self):
        a, b = self.projects
        initial = dict(projectOrder=[a, b], groupOrder=["G1", "G2"], favorites=[a], favoriteOrder=[a, b])
        self.assertEqual(self.post("/api/order", dict(initial, revision=0))[0], 200)
        self.live._projects("test", {b: {}})
        status, saved = self.post("/api/order", dict(revision=1, projectOrder=[b], groupOrder=["G2"],
                                                    favorites=[b], favoriteOrder=[b]))
        self.assertEqual(status, 200)
        self.assertEqual(saved, dict(revision=2, projectOrder=[a, b], groupOrder=["G1", "G2"],
                                     favorites=[a, b], favoriteOrder=[a, b]))

    def test_restored_favorite_survives_stale_catalog(self):
        a, b = self.projects
        def star(revision, project, selected):
            return self.post("/api/order", dict(revision=revision, favorite=dict(id=project, selected=selected)))

        self.assertEqual(star(0, a, True)[0], 200)
        self.live._projects("test", {b: {}})
        self.assertEqual(star(1, a, False)[0], 409)
        self.live._projects("test", self.projects)
        self.assertEqual(self.post("/api/order", dict(revision=1, favorites=[b]))[0], 409)
        status, saved = star(1, b, True)
        self.assertEqual((status, saved["favorites"]), (200, [a, b]))
        for key, ids in (("projectOrder", [b]), ("favoriteOrder", [b]), ("groupOrder", ["G2"])):
            self.assertEqual(self.post("/api/order", {"revision": 2, key: ids})[0], 409)
        self.assertEqual(star(1, b, False)[0], 409)
        self.assertEqual(star(2, b, False)[1]["favorites"], [a])

    def test_public_progress_per_delivery(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True, reviewer="none")
        self.poll({"threadId": "work-thread"})
        update = dict(status="running", startedAt=1000, commentaryAt=2000, commentary="Prüfe")
        self.poll(update)
        self.poll(update)
        self.poll(dict(update, commentaryAt=3000, commentary="Teste"))
        self.act(action="message", id=1, text="Noch einmal")
        self.poll({"threadId": "work-thread"})
        self.poll(dict(update, startedAt=4000, commentaryAt=5000))
        self.assertEqual([(e["at"], e["text"]) for e in self.task()["events"]
                          if e["type"] in ("running", "commentary")],
                         [(1000, "T3 arbeitet …"), (2000, "Prüfe"), (3000, "Teste"),
                          (4000, "T3 arbeitet …"), (5000, "Prüfe")])

    def test_review_includes_delivered_changes_without_the_report(self):
        self.act(action="create", project="G1/p01", prompt="Original", start=True)
        self.poll({"threadId": "work-thread"})
        self.act(action="message", id=1, text="Breite 12")
        self.poll({"threadId": "work-thread"})
        self.poll({"status": "completed", "text": "HUB_READY\nGeheimer Bericht"})
        prompt = self.poll({"threadId": "review-thread"}).call_args.kwargs["pending"]["prompt"]
        self.assertIn("Breite 12", prompt)
        self.assertNotIn("Geheimer Bericht", prompt)
        self.poll({"status": "completed", "text": "OK\nGut"})
        self.act(action="move", id=1, to="working", note="Breite 15")
        self.poll({"threadId": "work-thread"})
        self.poll({"status": "completed", "text": "HUB_READY\nErneut"})
        prompt = self.poll({"threadId": "review-thread-2"}).call_args.kwargs["pending"]["prompt"]
        self.assertLess(prompt.index("Breite 12"), prompt.index("Breite 15"))

    def test_review_keeps_full_length_message_and_rework(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.poll({"threadId": "work-thread"})
        for n, action in enumerate(("message", "rework")):
            note = action[0] * (tasks.TEXT_LIMIT - 9) + "NO DELETE"
            if action == "message":
                self.act(action=action, id=1, text=note)
            else:
                self.act(action="move", id=1, to="working", note=note)
            self.poll({"threadId": "work-thread"})
            self.poll({"status": "completed", "text": "HUB_READY\nDone"})
            review = self.poll({"threadId": f"review-thread-{n}"})
            self.assertTrue(review.call_args.kwargs["pending"]["prompt"].endswith(note))
            self.poll({"status": "completed", "text": "OK\nDone"})

    def test_review_excludes_discarded_notes_and_automatic_fixes(self):
        self.act(action="create", project="G1/p01", prompt="Test")
        with closing(tasks.connect(self.cfg["db"])) as db:
            for kind in ("message", "move", "rework", "sent", "verdict", "sent", "message", "resume", "sent"):
                tasks.event(db, 1, "Board", kind, kind)
            self.assertEqual(tasks._review_notes(db, 1), ["rework"])

    def test_live_workflow_and_waiting_gate(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.assertEqual(self.task()["access"], "full")
        call = self.poll({"threadId": "work-thread"})
        self.assertEqual(call.call_args.kwargs["pending"]["runtimeMode"], "full-access")
        self.assertEqual(self.task()["threadUrl"], "https://workspace.invalid:8443/threads/test/work-thread")

        # Waiting for user blocks manual moves until the run resumes.
        self.poll({"status": "waiting"})
        self.assertTrue(self.task()["waitingForUser"])
        self.assertEqual(self.post("/api/tasks", dict(action="move", id=1, to="human"))[0], 409)
        self.poll({"status": "running"})
        self.assertFalse(self.task()["waitingForUser"])

        self.poll({"status": "completed", "text": "HUB_READY\nBericht"})
        first = self.poll({"threadId": "review-thread"}).call_args.kwargs["pending"]
        self.assertEqual((first["runtimeMode"], first["workThreadId"], first["previousFindings"]),
                         ("full-access", "work-thread", None))
        # Changing review rules mid-task must keep the already-locked reviewer for round 2.
        self.live.rpc = Mock(return_value=self.snapshot)
        with patch.dict(os.environ, HUB_REVIEW_FILE="", HUB_REVIEW_RULES='a = "c/Modell C1"'):
            self.live.refresh()
        self.poll({"status": "completed", "text": "CHANGES\nBitte ergänzen"})
        self.poll({"threadId": "work-thread"})
        self.poll({"status": "completed", "text": "HUB_READY\nErgänzt"})
        second = self.poll({"threadId": "review-thread-2"}).call_args.kwargs["pending"]
        self.assertEqual((second["model"], second["round"]), (first["model"], 2))
        self.assertIn("Bitte ergänzen", second["previousFindings"])
        self.poll({"status": "completed", "text": "OK\nPasst"})
        self.assertEqual((self.task()["status"], self.task()["reviewVerdict"]), ("human", "ok"))

        # Blocked answers never start review; UNKLAR review hands over without rework.
        for i, text in enumerate(("HUB_BLOCKED\nZugriff fehlt", "Ohne Marker", "HUB_READY"), 2):
            self.act(action="create", project="G1/p01", prompt="Test", start=True)
            self.poll({"threadId": f"work-thread-{i}"})
            self.poll({"status": "completed", "text": text})
            self.assertEqual((self.task(i)["status"], self.task(i)["phase"], self.task(i)["reviewRound"]),
                             ("human", "blocked", 0))
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.poll({"threadId": "work-thread-5"})
        self.poll({"status": "completed", "text": "HUB_READY\nFertig"})
        self.poll({"threadId": "review-thread-5"})
        detail = "UNKLAR\nBasis-Commit fehlt."
        self.poll({"status": "completed", "text": detail})
        self.assertEqual((self.task(5)["status"], self.task(5)["reviewVerdict"], self.task(5)["reviewResult"],
                          self.task(5)["pending"]), ("human", None, detail, None))

    def test_crash_recovery_no_double_start(self):
        # Monitor notification must only fire after dispatch_state='sent' is committed.
        observed = []

        def on_notify():
            with closing(tasks.connect(self.cfg["db"])) as db:
                observed.append(tasks.get_row(db, 1)["dispatch_state"])

        self.live.notify = on_notify
        self.act(action="create", project="G1/p01", prompt="Test", start=True, reviewer="none")
        self.assertEqual(observed, ["sent"])

        # Lost launch confirmation observes status on the next poll instead of re-launching.
        self.live.rpc = Mock(side_effect=TimeoutError())
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        call = self.poll({"status": "running", "threadId": "work-thread"})
        self.assertEqual(call.call_args.kwargs["op"], "status")
        self.assertEqual(self.task()["threadId"], "work-thread")

        # Empty completed response marks failed, then reconciles once when text arrives.
        self.poll({"status": "completed", "text": ""})
        self.assertEqual(self.task()["dispatch"]["state"], "failed")
        call = self.poll({"status": "completed", "text": "Erledigt"})
        self.assertEqual(call.call_args.kwargs["op"], "status")
        self.assertEqual((self.task()["status"], self.task()["dispatch"]["error"]), ("human", None))

    def test_recovered_follow_up_caps_review_access(self):
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.poll({"threadId": "work-thread"})
        self.act(action="message", id=1, text="Nachtrag")
        # A lost acknowledgement must not let the next reviewer inherit full access.
        self.live.rpc = Mock(side_effect=TimeoutError())
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        # The thread may have been switched back to full access after the original delivery.
        recovered = self.poll({"status": "completed", "threadId": "work-thread", "runtimeMode": "full-access"})
        self.assertEqual(recovered.call_args.kwargs["op"], "status")
        self.assertEqual(self.task()["access"], "approval")
        self.poll({"status": "completed", "text": "HUB_READY\nErledigt"})
        self.assertEqual(self.poll({"threadId": "review-thread"}).call_args.kwargs["pending"]["runtimeMode"],
                         "approval-required")
        self.poll({"status": "completed", "text": "OK\nPasst"})

    def test_access_mode_cap_and_rejection(self):
        # Stricter thread mode returned on rework caps subsequent reviews.
        self.act(action="create", project="G1/p01", prompt="Test", start=True)
        self.poll({"threadId": "work-thread"})
        self.poll({"status": "completed", "text": "HUB_BLOCKED\nDatei fehlt"})
        self.act(action="move", id=1, to="working", note="Datei ist da")
        # Pre-launch mode rejection releases the claim so retry stays safe.
        self.live.rpc = Mock(side_effect=app.live.BridgeError("mode"))
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        self.assertFalse(self.task()["dispatch"]["claimed"])
        self.act(action="retry", id=1)
        self.poll({"threadId": "work-thread", "runtimeMode": "approval-required", "modeAdjusted": True})
        self.assertEqual(self.task()["access"], "approval")
        self.poll({"status": "completed", "text": "HUB_READY\nErledigt"})
        self.assertEqual(self.poll({"threadId": "review-thread"}).call_args.kwargs["pending"]["runtimeMode"],
                         "approval-required")
        self.poll({"status": "completed", "text": "OK\nPasst"})

        # Timeout followed by 'missing' with a changed runtimeMode must halt without retry.
        self.act(action="create", project="G1/p01", prompt="Test", access="approval", start=True)
        self.poll({"threadId": "work-thread-2"})
        self.act(action="message", id=2, text="Nachtrag")
        self.live.rpc = Mock(side_effect=TimeoutError())
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
        self.poll({"status": "missing", "runtimeMode": "full-access"})
        self.assertEqual((self.task(2)["status"], self.task(2)["pending"], self.task(2)["access"]),
                         ("human", None, "approval"))
        self.poll({}).assert_not_called()

    def test_batch_status_and_partial_fallback(self):
        self.act(action="create", project="G1/p01", prompt="First", start=True, reviewer="none")
        self.act(action="create", project="G2/p02", prompt="Second", start=True, reviewer="none")
        self.live.rpc = Mock(side_effect=[{"threadId": "work-thread-1"}, {"threadId": "work-thread-2"}])
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.poll(db)
            d1, d2 = [r["dispatch_id"] for r in db.execute("SELECT dispatch_id FROM tasks ORDER BY id")]
            # Missing entry in batch triggers a single fallback status call for that dispatch only.
            self.live.rpc = Mock(side_effect=[
                {"results": [{"dispatchId": d1, "status": "running"}]}, {"status": "running"}])
            self.live.poll(db)
            self.live.rpc.assert_called_with(op="status", dispatchId=d2, threadId="work-thread-2")
            self.assertEqual(self.live.rpc.call_count, 2)
            # Full batch completes both in one RPC; reconciled tokens prune after recovery.
            self.live.rpc = Mock(return_value={"results": [
                {"dispatchId": d1, "threadId": "work-thread-1", "status": "completed", "text": "Done 1"},
                {"dispatchId": d2, "threadId": "work-thread-2", "status": "completed", "text": ""},
            ]})
            self.live.poll(db)
            self.assertEqual(self.live.rpc.call_count, 1)
            self.assertEqual((self.task(1)["status"], self.task(2)["dispatch"]["state"]), ("human", "failed"))
            self.live.rpc = Mock(return_value={"status": "completed", "text": "Recovered 2"})
            self.live.poll(db)
            self.assertEqual((self.task(2)["status"], self.live.reconciled), ("human", set()))

    def test_etag_tracks_published_sessions_immediately(self):
        before = app._board_etag(self.cfg)
        self.live.sessions = ("test", [])
        self.assertNotEqual(app._board_etag(self.cfg), before)

    def test_offline_etag_and_review_policy(self):
        # Offline catalog rejects task creation and reconnect invalidates the board ETag.
        self.live.rpc.side_effect = OSError()
        self.live.refresh()
        self.assertEqual(self.post("/api/tasks", dict(action="create", project="G1/p01", prompt="Test"))[0], 503)
        offline_tag = app._board_etag(self.cfg)
        self.live.rpc.side_effect = None
        self.live.refresh()
        status, board = app.handle(self.cfg, "GET", "/api/tasks", "hub", 1, {"if-none-match": offline_tag})
        self.assertEqual((status, len(board["models"])), (200, 3))

        # Model-specific rule beats provider default; invalid/hidden/self rules fail closed.
        path = Path(self.tmp.name) / "reviews.toml"
        with patch.dict(os.environ, HUB_REVIEW_FILE=str(path)):
            path.write_text('a = "b/Modell B1"\n"a/Modell A1" = "c/Modell C1"')
            self.live.refresh()
            self.act(action="create", project="G1/p01", prompt="Test")
            self.assertEqual(self.task()["reviewer"], "C1")

        self.snapshot["models"] = [dict(m, isHidden=m["id"] == "C1") for m in self.snapshot["models"]]
        payload = dict(action="create", project="G1/p01", prompt="Test")
        for bad_rule in ('a = "c/Modell C1"', 'a = "b/missing"', 'a = "a/Modell A1"', 'a = '):
            with patch.dict(os.environ, HUB_REVIEW_FILE="", HUB_REVIEW_RULES=bad_rule):
                self.live.refresh()
                self.assertEqual(self.post("/api/tasks", payload)[0], 409)
                self.act(**payload, reviewer="B1")

        # Missing assigned reviewer is never silently substituted.
        self.act(action="create", project="G1/p01", prompt="Keep", start=True, reviewer="B1")
        tid = self.task(6)["id"]
        self.poll({"threadId": "work-keep"})
        self.live.catalog["models"] = [m for m in self.live.catalog["models"] if m["id"] != "B1"]
        self.poll({"status": "completed", "text": "HUB_READY\nDone"})
        self.poll({}).assert_not_called()
        self.assertEqual((self.task(tid)["reviewerModel"], self.task(tid)["pending"]), ("B1", "review"))

    def test_archive_sync_and_race_protection(self):
        thread = "hub-" + "a" * 32
        self.act(action="create", project="G1/p01", prompt="Test", start=True, reviewer="none")
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.rpc = Mock(side_effect=[{"threadId": thread},
                                              {"status": "completed", "text": "Old", "runId": "r1", "requestedAt": 100}])
            self.live.poll(db)
            self.live.poll(db)
        self.act(action="move", id=1, to="done")
        self.act(action="archive", id=1)
        self.assertTrue(self.task()["syncPending"])

        self.assertEqual(self.post("/api/tasks", dict(action="delete", id=1))[0], 409)

        # Wrong environment, active thread or timeout keep syncPending intact across restarts.
        self.assertEqual(len(self.sync(environment="other")), 1)
        change = self.sync(result=TimeoutError())[1]
        self.assertTrue(change["archived"] and self.task()["syncPending"])
        app.init_state(self.cfg["state"])
        self.assertEqual(self.sync()[1], change)
        self.assertFalse(self.task()["syncPending"])

        # A concurrent restore during an in-flight archive RPC must not be cleared by the late ack.
        self.act(action="restore", id=1)
        self.sync()
        self.act(action="archive", id=1)

        def racing_rpc(op, **kw):
            if op == "threads":
                return {"environmentId": "test", "threads": [], "projects": self.projects}
            self.act(action="restore", id=1)
            return {"synced": True}

        self.live.rpc = racing_rpc
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.synchronize(db)
        self.assertTrue(self.task()["syncPending"])
        self.assertFalse(self.sync()[1]["archived"])
        self.act(action="archive", id=1)
        self.sync()
        self.act(action="delete", id=1)

    def test_catalog_combines_t3_names_with_safe_generated_badges(self):
        def catalog():
            return app.handle(self.cfg, "GET", "/api/catalog", "hub", 1)[1]["entries"]

        assets = Path(self.base, "G1/p01/assets")
        assets.mkdir()
        svg = assets / "icon.svg"
        svg.write_text('<svg><rect width="64" height="64" rx="14" fill="#db2777"/>'
                       '<text x="32" y="32">S0</text><script>private</script></svg>')
        info = {"title": "Shop 03", "linked": True}
        self.live.rpc = Mock(return_value=dict(environmentId="test", threads=[], projects={"G1/p01": info}))
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.synchronize(db)
        first, = catalog()
        self.assertEqual(first["badge"], {"text": "S0", "background": "#db2777"})
        self.assertEqual(first["t3"], info)
        self.assertNotIn("private", str(first))
        self.assertEqual(self.post("/api/tasks", dict(action="create", project="G2/p02", prompt="Test"))[0], 400)
        svg.rename(assets / "other.svg")
        svg.symlink_to("other.svg")
        self.assertIsNone(catalog()[0]["badge"])
        svg.unlink()
        os.mkfifo(svg)
        self.assertIsNone(catalog()[0]["badge"])

        self.sync(environment="other")
        self.assertEqual(catalog(), [])

    def test_project_removal_hides_checkout_but_preserves_tasks(self):
        self.act(action="create", project="G1/p01", prompt="Test")
        previous = app._board_etag(self.cfg)
        self.projects = {}
        self.sync()
        self.assertNotEqual(previous, app._board_etag(self.cfg))
        self.assertEqual(app.handle(self.cfg, "GET", "/api/catalog", "hub", 1)[1]["entries"], [])
        self.assertEqual(self.task()["project"], "G1/p01")

    def test_direct_continuation_and_sessions(self):
        thread = "hub-" + "a" * 32
        self.act(action="create", project="G1/p01", prompt="Test", start=True, reviewer="none")
        with closing(tasks.connect(self.cfg["db"])) as db:
            self.live.rpc = Mock(side_effect=[{"threadId": thread},
                                              {"status": "completed", "text": "Old", "runId": "r1", "requestedAt": 100}])
            self.live.poll(db)
            self.live.poll(db)
        self.act(action="move", id=1, to="done")
        run = dict(threadId=thread, project="G1/p01", status="running", active=True,
                   requestedAt=self.task()["doneAt"] + 1, runId="direct-run")

        # Old, foreign, background or duplicate runs do not reopen the card.
        for ignored in ({"requestedAt": 1}, {"runId": "r1"}, {"project": "G2/p02"}, {"background": True}):
            self.sync({**run, **ignored})
            self.assertEqual(self.task()["status"], "done")

        # Direct continuation supersedes archive and reopens without creating a dispatch.
        self.act(action="archive", id=1)
        self.assertEqual(self.sync(run), [{"op": "threads"}])
        card = self.task()
        self.assertEqual(card["status"], "working")
        self.assertFalse(card["archivedAt"] or card["pending"] or card["syncPending"])
        self.sync({**run, "status": "completed", "active": False})
        self.assertEqual(self.task()["status"], "human")

        # Direct user sessions are transient and omit private message fields.
        other = dict(threadId="user:t1", active=True, status="waiting", project="G2/p02",
                     title="Session", model="m", modelId="B1", text="secret", prompt="secret")
        self.sync(other, {**other, "threadId": "hub-other"}, {**other, "threadId": "idle", "active": False})
        sessions = app.handle(self.cfg, "GET", "/api/tasks", "hub", 1)[1]["t3"]["sessions"]
        self.assertEqual(sessions, [dict(title="Session", project="G2/p02", status="waiting", model="Modell B1",
                                         provider="b", threadUrl="https://workspace.invalid:8443/threads/test/user%3At1")])
        self.sync(environment="other")
        self.assertIsNone(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1)[1]["t3"]["sessions"])


if __name__ == "__main__":
    unittest.main()
