import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from placido import runlog, status


class StatusTest(unittest.TestCase):
    def test_text_starts_with_its_state(self):
        self.assertEqual(status.text(status.YOU, "answer in implement-slice-2"), "you · answer in implement-slice-2")
        self.assertEqual(status.text(status.DONE), "done")

    def test_label_drops_the_step_number(self):
        self.assertEqual(status.label("02-implement-slice-1"), "implement-slice-1")
        self.assertEqual(status.label("spec"), "spec")

    def test_a_placido_command_working_in_a_worktree_is_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(status.working_in(tmp))
            child = __import__("subprocess").Popen(
                ["python3", "-c", "import time; time.sleep(30)", "placido", "run"], cwd=tmp)
            try:
                self.assertFalse(status.working_in(tmp))  # placido is not the program it runs
            finally:
                child.kill()
                child.wait()
            fake = Path(tmp) / "bin" / "placido"
            fake.parent.mkdir()
            fake.write_text("import sys, time\ntime.sleep(30)\n")
            for command, seen in (("status", False), ("run", True)):
                child = __import__("subprocess").Popen(["python3", str(fake), command], cwd=tmp)
                try:
                    for _ in range(50):  # until the child has replaced its command line
                        if Path(f"/proc/{child.pid}/cmdline").read_bytes().split(b"\0")[1:2] == [str(fake).encode()]:
                            break
                        time.sleep(0.02)
                    self.assertEqual(status.working_in(tmp), seen, command)
                finally:
                    child.kill()
                    child.wait()

    def test_kept_in_the_run_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            status.show(Path(tmp), "working · slice 1/2")
            self.assertEqual(status.read(Path(tmp)), "working · slice 1/2")
            self.assertEqual(status.read(Path(tmp) / "missing"), "")


class BoardTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.live = True  # whether a placido process works in each run's worktree
        patched = mock.patch.object(status, "working_in", lambda worktree: self.live)
        patched.start()
        self.addCleanup(patched.stop)
        self.root = Path(tmp.name) / "runs"
        self.trees = Path(tmp.name) / "trees"

    def run_of(self, project: str, issue: str, shown: str | None, *events: str) -> runlog.Run:
        run = runlog.Run.create(self.root, project, issue, {})
        tree = self.trees / issue
        tree.mkdir(parents=True)
        run.event("worktree.created", path=str(tree), workspace="w2")
        for kind in events:
            run.event(kind, outcome="passed")
        if shown is not None:
            status.show(run.path, shown)
        return run

    def test_issues_that_need_you_come_first(self):
        self.run_of("goiabada", "439-rate-limit", "working · slice 2/3")
        self.run_of("sandbox", "04-farewell", "you · answer in implement-slice-1")
        self.run_of("sandbox", "02-many-names", None, "run.end")
        closed = self.run_of("sandbox", "01-shout", "done · review passed", "run.closed")
        lines = status.board(self.root, now=time.time()).splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("sandbox   04-farewell     you · answer in implement-slice-1  ("))
        self.assertIn("goiabada  439-rate-limit  working · slice 2/3", lines[1])
        self.assertIn("sandbox   02-many-names   done · passed · placido close when finished", lines[2])
        self.assertNotIn(closed.path.parent.name, "\n".join(lines))

    def test_a_deferred_issue_is_at_rest_and_says_when_to_start(self):
        self.run_of("goiabada", "494-drop-nolintlint", "done · deferred: start once tool 2.16.0 is out", "run.end")
        self.run_of("goiabada", "439-rate-limit", "working · slice 2/3")
        lines = status.board(self.root, now=time.time()).splitlines()
        self.assertIn("goiabada  494-drop-nolintlint  done · deferred: start once tool 2.16.0 is out"
                      " · placido close when finished", lines[1])

    def test_a_retried_worktree_shows_only_its_newest_run(self):
        old = self.run_of("goiabada", "331-strip", "stopped · setup failed")
        os.utime(old.path / "run.json", (1, 1))
        new = runlog.Run.create(self.root, "goiabada", "331-strip", {})
        new.event("worktree.created", path=str(self.trees / "331-strip"), workspace="w2")
        status.show(new.path, "ready · run placido spec")
        self.assertEqual(status.board(self.root).count("331-strip"), 1)
        self.assertIn("ready · run placido spec", status.board(self.root))

    def test_a_run_that_says_it_works_but_whose_placido_has_ended_has_stopped(self):
        self.run_of("goiabada", "1135-writes", "working · 9 slices built")
        self.live = False
        self.assertIn("1135-writes  stopped · placido is not running; it last said: working · 9 slices built",
                      status.board(self.root))
        self.run_of("goiabada", "1151-roles", "you · answer in spec")  # at rest: it needs no process
        self.assertIn("1151-roles   you · answer in spec", status.board(self.root))

    def test_nothing_in_progress(self):
        self.assertEqual(status.board(self.root), "No issues in progress.\n")
