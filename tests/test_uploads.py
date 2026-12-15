"""Exercise prompt attachments with synthetic files and an isolated Hub store."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from test_board import Base, ORIGIN, app

CREATE = dict(action="create", project="G1/p01", prompt="Prüfe die Dateien.")
HEADERS = {**ORIGIN, "content-type": app.UPLOAD_TYPE}


class PromptUploadTest(Base):
    def setUp(self):
        super().setUp()
        self.directory = Path(self.tmp.name, "inputs")
        self.directory.mkdir()
        self.cfg["attachments"] = str(self.directory)

    def upload(self, files, payload=CREATE, headers=HEADERS):
        """Send the browser's JSON header and exact binary body without an HTTP listener."""
        manifest = [{"name": name, "size": len(data)} for name, data in files]
        header = json.dumps({**payload, "uploads": manifest}, ensure_ascii=False).encode()
        body = header + b"\n" + b"".join(data for _, data in files)
        return app.handle(self.cfg, "POST", "/api/tasks", "hub", 1, headers, body)

    def claim(self):
        status, data = self.internal("claim", taskId=1, dispatchId=self.last_dispatch())
        self.assertEqual(status, 200, data)
        return data["pending"]

    def test_draft_edit_archive_delete_and_cross_card_removal(self):
        files = [("Plan.md", b"# Plan"), ("Plan.md", b"Version 2")]
        self.assertEqual(self.upload(files)[0], 200)
        first, second = self.task()["attachments"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(list(self.directory.iterdir())), 2)
        self.act(action="create", project="G2/p02", prompt="Andere Karte")
        self.act(action="update", id=2, draftVersion=self.task(2)["draftVersion"], removeAttachments=[first["id"]])
        foreign = dict(action="remove_attachment", id=2, attachmentId=first["id"])
        self.assertEqual(self.post("/api/tasks", foreign)[0], 400)
        self.act(action="update", id=1, draftVersion=self.task()["draftVersion"], prompt="Geänderte Aufgabe")
        self.assertEqual(self.task()["attachments"], [first, second])
        self.assertEqual(self.upload([("info.txt", b"info")],
                                     dict(action="update", id=1, draftVersion=self.task()["draftVersion"],
                                          removeAttachments=[first["id"]]))[0], 200)
        self.assertEqual(sorted(p.read_bytes() for p in self.directory.iterdir()), [b"Version 2", b"info"])
        self.act(action="archive", id=1)
        self.assertEqual(self.upload(files, dict(action="update", id=1, removeAttachments=[second["id"]]))[0], 409)
        self.assertEqual(len(list(self.directory.iterdir())), 2)
        self.act(action="delete", id=1)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_two_tabs_replace_the_same_draft_attachment(self):
        self.assertEqual(self.upload([("alt.txt", b"alt")])[0], 200)
        task = self.task()
        edit = dict(action="update", id=1, draftVersion=task["draftVersion"],
                    removeAttachments=[task["attachments"][0]["id"]])
        self.assertEqual(self.upload([("eins.txt", b"one")], edit)[0], 200)
        self.assertEqual(self.upload([("zwei.txt", b"two")], dict(edit, start=True))[0], 409)
        self.assertEqual([p.read_bytes() for p in self.directory.iterdir()], [b"one"])
        self.assertFalse(self.recorder.sent)
        edit["draftVersion"] = self.task()["draftVersion"]
        self.assertEqual(self.upload([("zwei.txt", b"two")], edit)[0], 200)
        self.assertEqual([item["name"] for item in self.task()["attachments"]], ["eins.txt", "zwei.txt"])

    def test_save_and_start_commit_fields_and_files_together(self):
        self.assertEqual(self.upload([("alt.txt", b"old")])[0], 200)
        task = self.task()
        edit = dict(action="update", id=1, draftVersion=task["draftVersion"], start=True,
                    project="G2/p02", prompt="Neu", access="approval", workspace="worktree",
                    removeAttachments=[task["attachments"][0]["id"]])
        files = [("neu.txt", b"new")]
        with patch("tasks.git_head", return_value=None):
            self.assertEqual(self.upload(files, edit)[0], 409)
        self.assertEqual(self.task(), task)
        self.assertEqual([p.read_bytes() for p in self.directory.iterdir()], [b"old"])
        with patch("tasks.git_head", return_value="b" * 40) as head:
            self.assertEqual(self.upload(files, edit)[0], 200)
            head.assert_called_once_with(str(Path(self.base) / "G2/p02"))
        self.assertEqual(len(self.recorder.sent), 1)
        pending = self.claim()
        self.assertEqual((pending["project"], pending["access"], pending["baseCommit"]),
                         ("G2/p02", "approval", "b" * 40))
        self.assertTrue(pending["prompt"].startswith("Neu"))
        self.assertIn("/neu-", pending["prompt"])
        self.assertEqual([p.read_bytes() for p in self.directory.iterdir()], [b"new"])

    @patch("tasks.now_ms", return_value=123456789)
    def test_discard_failed_message_offline_after_retry(self, _clock):
        self.cfg["catalog"] = {**self.cfg["catalog"], "live": True, "environmentId": "test"}
        self.run_start(reviewer="none")
        self.cfg["dispatcher"] = None
        self.assertEqual(self.upload([("info.txt", b"info")], dict(action="message", id=1, text="Info"))[0], 200)
        task = self.task()
        remove = dict(action="remove_attachment", id=1, attachmentId=task["attachments"][0]["id"])
        self.assertEqual(self.post("/api/tasks", remove)[0], 409)
        cancel = dict(action="move", id=1, to="human", cancelMessage=task["dispatch"]["cancelVersion"])
        self.act(action="retry", id=1)
        self.cfg["catalog"] = app.live.offline()
        self.assertEqual(self.post("/api/tasks", cancel)[0], 409)
        self.act(**{**cancel, "cancelMessage": self.task()["dispatch"]["cancelVersion"]})
        self.assertIsNone(self.task()["pending"])
        self.assertEqual(self.post("/api/tasks", dict(action="move", id=1, to="working", note="Neu"))[0], 409)
        self.act(**remove)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_prompt_follow_up_review_and_rework_urls(self):
        files = [("Maße #1.md", b"# Test"), ("Bild.PNG", b"\x89PNG\r\n\x1a\n\x00\xff")]
        self.assertEqual(self.upload(files, {**CREATE, "start": True})[0], 200)
        self.assertEqual(self.task()["prompt"], CREATE["prompt"])
        start = self.claim()["prompt"]
        self.assertRegex(start, r"/masse-1-[0-9a-f]{12}\.md")
        self.assertNotIn("Maße", start)
        urls = [line for line in start.splitlines() if line.startswith("file:///data/task-files/")]
        self.assertEqual(len(urls), 2)
        for url, (_, contents) in zip(urls, files):
            name = Path(unquote(urlsplit(url).path)).relative_to("/data/task-files")
            self.assertEqual((self.directory / name).read_bytes(), contents)
        self.internal("bind", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread")
        self.assertEqual(self.upload([("Antwort.txt", b"Ja")], dict(action="message", id=1, text="Hier"))[0], 200)
        message = self.claim()["message"]
        self.assertIn("/antwort-", message)
        self.assertNotIn(urls[0], message)
        self.internal("sent", taskId=1, dispatchId=self.last_dispatch())
        self.internal("result", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread", text="Fertig")
        review = self.claim()["prompt"]
        self.assertIn(urls[0], review)
        self.assertIn("/antwort-", review)
        self.internal("verdict", taskId=1, dispatchId=self.last_dispatch(), threadId="review-thread",
                      verdict="ok", text="OK")
        note = dict(action="move", id=1, to="working", note="Bitte ergänzen")
        self.assertEqual(self.upload([("Details.pdf", b"%PDF-1.7\n")], note)[0], 200)
        self.assertIn("/details-", self.claim()["message"])

    def test_normalized_names_collisions_and_removal_after_dispatch(self):
        files = [("Größe & Maße ①.PDF", b"%PDF-1.7"), ("Groesse--Masse_1.pdf", b"%PDF-1.5"),
                 ("Ä Ö U\u0308 ß Café  + #.TXT", b"data"), ("📋.md", b"test")]
        self.assertEqual(self.upload(files, {**CREATE, "start": True})[0], 200)
        items = self.task()["attachments"]
        self.assertEqual([item["name"] for item in items], [name for name, _ in files])
        for item, stem in zip(items, ["groesse-masse-1", "groesse-masse-1", "ae-oe-ue-ss-cafe", "datei"]):
            self.assertEqual(item["filename"], stem + "-" + item["sha256"][:12] + Path(item["name"]).suffix.lower())
        paths = [self.directory / item["filename"] for item in items]
        self.assertEqual([path.read_bytes() for path in paths], [data for _, data in files])
        remove = dict(action="remove_attachment", id=1, attachmentId=items[0]["id"])
        self.assertEqual(self.post("/api/tasks", remove)[0], 409)
        self.assertEqual(self.claim()["prompt"].count("/groesse-masse-1-"), 2)
        self.internal("bind", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread")
        self.act(**remove)
        self.assertFalse(paths[0].exists())
        self.assertEqual(paths[1].read_bytes(), files[1][1])
        self.assertEqual(self.task()["attachments"], items[1:])
        self.internal("result", taskId=1, dispatchId=self.last_dispatch(), threadId="work-thread", text="Fertig")
        self.assertNotIn(items[0]["filename"], self.claim()["prompt"])

    def test_content_hash_reuse_and_last_reference(self):
        file = ("Prüfung.txt", b"Original")
        self.assertEqual(self.upload([file, file])[0], 200)
        original, = self.task()["attachments"]
        digest = hashlib.sha256(file[1]).hexdigest()
        self.assertEqual(original["filename"], "pruefung-" + digest[:12] + ".txt")
        self.assertEqual(original["sha256"], digest)
        self.assertEqual(self.upload([file, (file[0], b"Version 2")])[0], 200)
        shared, changed = self.task(2)["attachments"]
        self.assertEqual(original["filename"], shared["filename"])
        self.assertNotEqual(shared["sha256"], changed["sha256"])
        self.assertNotEqual(shared["filename"], changed["filename"])
        self.assertEqual(len(list(self.directory.iterdir())), 2)
        self.act(action="archive", id=1)
        self.assertEqual(self.upload([file], dict(action="update", id=1))[0], 409)
        self.act(action="update", id=2, draftVersion=self.task(2)["draftVersion"], removeAttachments=[shared["id"]])
        path = self.directory / original["filename"]
        self.assertEqual(path.read_bytes(), file[1])
        self.act(action="delete", id=1)
        self.assertFalse(path.exists())
        # Never share or overwrite an existing file merely because its short hash matches.
        path.write_bytes(b"Modified")
        self.assertEqual(self.upload([file])[0], 400)
        self.assertEqual(path.read_bytes(), b"Modified")

    def test_interrupted_upload_does_not_block_a_retry(self):
        file = ("Test.txt", b"Full text")
        target = self.directory / ("test-" + hashlib.sha256(file[1]).hexdigest()[:12] + ".txt")
        partial = target.with_name("." + target.name + ".part")

        def interrupted(source, destination):
            self.assertEqual(destination, target)
            self.assertFalse(target.exists())
            self.assertEqual(source.read_bytes(), file[1])
            raise OSError("interrupted")

        with patch.object(Path, "replace", interrupted):
            self.assertEqual(self.upload([file])[0], 503)
        self.assertEqual(list(self.directory.iterdir()), [])
        # A hard stop would skip exception cleanup.
        partial.write_bytes(file[1][:3])
        self.assertEqual(self.upload([file])[0], 200)
        self.assertEqual(list(self.directory.iterdir()), [target])
        self.assertEqual(target.read_bytes(), file[1])

    def test_concurrent_identical_uploads_keep_one_copy(self):
        file = ("Test.txt", b"Shared content")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(self.upload, [[file]] * 4))
        self.assertEqual([status for status, _ in results], [200] * 4)
        self.assertEqual([p.read_bytes() for p in self.directory.iterdir()], [file[1]])
        self.act(action="archive_many", ids=[1, 2, 3, 4])
        for task_id in range(1, 5):
            self.act(action="delete", id=task_id)
            self.assertEqual(len(list(self.directory.iterdir())), int(task_id < 4))

    def test_reject_invalid_batch_without_creating_files_or_cards(self):
        good = ("ok.txt", b"Text")
        for invalid in [("../x.md", b"abc"), ("a\nb.md", b"abc"), ("x.pdf", b"fake"), ("image.png", b"html"),
                        ("x.html", b"text"), ("x.txt", b"\xff"), ("x.md", b"a\0"), ("e.txt", b"")]:
            with self.subTest(name=invalid[0]):
                self.assertEqual(self.upload([good, invalid])[0], 400)
        self.assertEqual(self.upload([good] * 9)[0], 400)
        self.assertEqual(self.upload([good], headers={**HEADERS, "origin": "https://elsewhere.invalid"})[0], 403)
        self.assertEqual(self.upload([good], {**CREATE, "prompt": ""})[0], 400)
        self.assertEqual(self.post("/api/tasks", {**CREATE, "attachments": ["file:///fake"]})[0], 400)
        for size in (True, -1, 1, 5, app.uploads.MAX_FILE + 1):
            header = json.dumps({**CREATE, "uploads": [{"name": "a.txt", "size": size}]}).encode()
            self.assertEqual(app.handle(self.cfg, "POST", "/api/tasks", "hub", 1, HEADERS, header + b"\nText")[0], 400)
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(app.handle(self.cfg, "GET", "/api/tasks", "hub", 1)[1]["tasks"], [])
