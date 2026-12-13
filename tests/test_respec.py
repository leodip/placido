import io
import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from placido import cli, github, prbody, respec, runlog, spec, vet
from tests.test_spec import AGREEMENT, SLICES, settings

EARLIER = AGREEMENT.replace(
    "## Decisions\n1. **Greet each occurrence.** Literal reading. Rejected: dedupe, because the issue never asks.\n",
    "## Decisions\n1. **Greet each occurrence.** Literal reading.\n"
    "2. **`recover` makes a public client confidential.** The way back for installs already broken.\n"
    "   1. A nested list is no decision of its own.\n"
    "3. **Translate the refusal.** Every built-in language.\n\n"
    "### Assumed, not asked\n- **Names are ASCII.** Settled by: the issue.\n",
)

CHANGES = (
    "\n## Changes from the earlier agreement\n"
    "- Decision 1: kept (now decision 1).\n"
    "- **Decision 2:** dropped: it was the way back for a public client; decision 2 now covers it.\n"
    "- Decision 3: changed: English only.\n"
)


class RespecCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runs = self.root / "runs"
        self.tree = self.root / "tree"
        self.tree.mkdir()
        self.old = runlog.Run.create(self.runs, "sandbox", "02-many-names", {
            "issue_source": "https://github.com/o/r/issues/2", "issue_number": 2, "base": "main",
            "branch": "placido/02-many-names", "repo": str(self.root / "repo"),
        })
        (self.old.path / "issue.md").write_text("Greet several names.\n")
        self.folder = spec.issue_dir(self.old.path)
        (self.folder / "agreement.md").write_text(EARLIER)
        (self.folder / "slices.json").write_text(json.dumps(SLICES))
        self.old.event("run.start", project="sandbox", issue="02-many-names")
        self.old.event("worktree.created", path=str(self.tree), branch="placido/02-many-names", workspace="w4",
                       pane="w4:p1")
        self.old.event("run.ready", worktree=str(self.tree))
        spec.seal(self.folder, self.old)
        self.old.event("slice.committed", slice=1, commit="a" * 40)
        self.old.event("review.done", outcome="passed", rounds=2)
        self.old.event("pr.opened", url="https://github.com/o/r/pull/9", number=9)
        self.old.event("release_notes.posted", url="https://github.com/o/r/pull/9#issuecomment-1", on="pr 9")
        self.old.event("comments.pass", **{"pass": 1}, head="b" * 40, threads=1, texts=1)
        self.old.event("comments.settled", **{"pass": 1}, answers=[{"comment": 11, "outcome": "fixed"}])
        self.old.event("comments.read", **{"pass": 1}, threads=[11], reviews=[21])
        self.old.event("comments.passed", **{"pass": 1}, fixed=1)
        self.old.event("comments.pass", **{"pass": 2}, head="c" * 40, threads=1, texts=0)  # under way: not carried
        self.old.event("comments.followups", **{"pass": 1}, items=[{"id": "C1-R1-1"}])

    def begin(self, words: str = "Drop the recover commands", **kwargs) -> runlog.Run:
        return respec.begin(self.old.path, words, self.runs, **kwargs)


class BeginTest(RespecCase):
    def test_a_new_run_takes_over_the_worktree_branch_and_pull_request(self):
        new = self.begin(issue_text="Greet several names, now edited.\n")
        record = runlog.read_record(new.path)
        self.assertEqual(record["respec_of"], f"02-many-names/{self.old.path.name}")
        self.assertEqual((record["branch"], record["issue_number"]), ("placido/02-many-names", 2))
        self.assertNotEqual(record["run_id"], self.old.path.name)
        self.assertEqual((new.path / "issue.md").read_text(), "Greet several names, now edited.\n")
        kinds = [e["event"] for e in runlog.read_events(new.path)]
        self.assertEqual(kinds, ["run.start", "worktree.created", "pr.opened", "release_notes.posted",
                                 "comments.pass", "comments.settled", "comments.read", "comments.passed", "run.ready"])
        start = runlog.last_event(new.path, "run.start")
        self.assertEqual((start["respec_of"], start["direction"]),
                         (f"02-many-names/{self.old.path.name}", "Drop the recover commands"))
        self.assertEqual(runlog.last_event(new.path, "pr.opened")["number"], 9)
        self.assertEqual(runlog.last_event(new.path, "worktree.created")["carried_from"], self.old.path.name)
        # nothing it built or checked counts for the new agreement
        for kind in ("slice.committed", "review.done", "spec.sealed", "comments.followups"):
            self.assertIsNone(runlog.last_event(new.path, kind), kind)
        self.assertEqual(runlog.active_runs(self.runs, "sandbox"), [new.path])

    def test_the_earlier_run_ends_respecified_and_closed(self):
        new = self.begin()
        self.assertEqual(runlog.outcome(self.old.path), "respecified")
        self.assertEqual(runlog.last_event(self.old.path, "run.closed")["superseded_by"], new.path.name)

    def test_the_earlier_agreement_is_set_aside_with_the_direction(self):
        new = self.begin()
        aside = respec.earlier(new.path)
        self.assertEqual(aside, self.folder / "superseded" / self.old.path.name)
        self.assertEqual((aside / "agreement.md").read_text(), EARLIER)
        self.assertTrue((aside / "slices.json").is_file() and (aside / "seal.json").is_file())
        self.assertTrue((aside / spec.SEALED_COPY / "agreement.md").is_file())  # no restore brings it back
        self.assertEqual(respec.direction(new.path), "Drop the recover commands")
        self.assertFalse((self.folder / "agreement.md").exists())
        self.assertFalse(spec.sealed(self.folder))
        self.assertEqual(spec.restore(self.folder, new), [])

    def test_refusals(self):
        with self.assertRaisesRegex(respec.RespecError, "say what changes"):
            self.begin("  ")
        with self.assertRaisesRegex(respec.RespecError, "no longer open"):
            self.begin(is_open=lambda number: False)
        (self.folder / "seal.json").unlink()
        with self.assertRaisesRegex(respec.RespecError, "no sealed agreement yet"):
            self.begin()
        self.assertEqual(runlog.active_runs(self.runs, "sandbox"), [self.old.path])  # nothing was started
        spec.seal(self.folder, self.old)
        self.old.event("run.end", outcome="deferred", reason="later")
        with self.assertRaisesRegex(respec.RespecError, "deferred"):
            self.begin()
        self.old.event("run.closed")
        with self.assertRaisesRegex(respec.RespecError, "closed"):
            self.begin()


class CheckTest(RespecCase):
    def write(self, agreement: str) -> list[str]:
        new = self.begin()
        (self.folder / "agreement.md").write_text(agreement)
        (self.folder / "slices.json").write_text(json.dumps(SLICES))
        return respec.check(self.folder, respec.earlier(new.path))

    def test_the_earlier_decisions_are_its_numbered_ones(self):
        self.assertEqual(respec.decisions(EARLIER), [1, 2, 3])

    def test_every_earlier_decision_is_kept_changed_or_dropped(self):
        self.assertEqual(self.write(AGREEMENT + CHANGES), [])

    def test_a_decision_left_out_is_named(self):
        (problem,) = self.write(AGREEMENT + CHANGES.replace("- Decision 3: changed: English only.\n", ""))
        self.assertIn("does not say what happens to decision 3 of", problem)

    def test_without_the_section(self):
        (problem,) = self.write(AGREEMENT)
        self.assertIn("has no '## Changes from the earlier agreement' section", problem)

    def test_a_run_that_respecifies_nothing_has_nothing_to_check(self):
        self.assertEqual(respec.check(self.folder, None), [])

    def test_the_interview_s_check_includes_it(self):
        new = self.begin()
        (self.folder / "agreement.md").write_text(AGREEMENT)
        (self.folder / "slices.json").write_text(json.dumps(SLICES))
        check = vet.spec_check(self.folder, settings(), lambda: ["vetted"], respec.earlier(new.path))
        (problem,) = check(self.root / "result.md")
        self.assertIn("Changes from the earlier agreement", problem)
        (self.folder / "agreement.md").write_text(AGREEMENT + CHANGES)
        self.assertEqual(check(self.root / "result.md"), ["vetted"])


class PromptTest(RespecCase):
    def test_the_interview_and_the_vet_are_told_what_it_replaces(self):
        new = self.begin()
        aside = respec.earlier(new.path)
        task = spec.prompt(new.path, self.tree, settings())
        self.assertIn(f"The earlier agreement is {aside / 'agreement.md'}", task)
        self.assertIn("https://github.com/o/r/pull/9", task)
        self.assertIn(f"The user's direction is in {aside / 'direction.md'}", task)
        self.assertIn("## Changes from the earlier agreement", task)
        checked = vet.prompt(new.path, self.tree, self.root)
        self.assertIn(f"It replaces an earlier agreement:** {aside / 'agreement.md'}", checked)

    def test_a_first_interview_is_told_nothing_of_it(self):
        self.assertNotIn("Respecifying", spec.prompt(self.old.path, self.tree, settings()))
        self.assertNotIn("replaces an earlier agreement", vet.prompt(self.old.path, self.tree, self.root))


class DeliverTest(RespecCase):
    def test_the_earlier_release_notes_comment_is_edited_not_posted_again(self):
        new = self.begin()
        (self.folder / "agreement.md").write_text(AGREEMENT.replace(
            "## Decisions", "## Release notes\n- Rotate the secret first.\n\n## Decisions") + CHANGES)
        hub = mock.Mock()
        github._post_release_notes(hub, new, 9)
        hub.comment.assert_not_called()
        hub.edit_comment.assert_called_once()
        url, body = hub.edit_comment.call_args.args
        self.assertEqual(url, "https://github.com/o/r/pull/9#issuecomment-1")
        self.assertIn("Rotate the secret first.", body.read_text())
        self.assertTrue(runlog.last_event(new.path, "release_notes.posted")["edited"])
        github._post_release_notes(hub, new, 9)  # once
        self.assertEqual(hub.edit_comment.call_count, 1)

    def test_notes_that_no_longer_apply_are_said_to(self):
        new = self.begin()
        (self.folder / "agreement.md").write_text(AGREEMENT + CHANGES)
        hub = mock.Mock()
        github._post_release_notes(hub, new, 9)
        self.assertIn("no longer apply", hub.edit_comment.call_args.args[1].read_text())

    def test_the_pull_request_shows_what_became_of_each_earlier_decision(self):
        new = self.begin()
        (self.folder / "agreement.md").write_text(AGREEMENT + CHANGES)
        body = prbody.build(new.path, [])
        self.assertIn("## Changes from the earlier agreement", body)
        self.assertIn("- **Decision 2:** dropped: it was the way back for a public client", body)
        self.assertNotIn("Changes from the earlier", prbody.build(self.old.path, []))


class StopTest(RespecCase):
    def test_nothing_to_stop(self):
        with mock.patch("placido.driver.holder", return_value=None):
            self.assertIsNone(respec.stop(self.old.path))

    def test_the_working_placido_is_interrupted_as_ctrl_c_does_and_waited_for(self):
        holders = iter([4242, 4242, 4242, None])
        sent = []
        with mock.patch("placido.driver.holder", side_effect=lambda run: next(holders)), \
                mock.patch("os.getpgid", return_value=4240), \
                mock.patch("os.killpg", side_effect=lambda group, sig: sent.append((group, sig))):
            self.assertEqual(respec.stop(self.old.path, sleep=lambda s: None), 4242)
        self.assertEqual(sent, [(4240, signal.SIGINT)])

    def test_one_that_does_not_stop_is_said(self):
        with mock.patch("placido.driver.holder", return_value=4242), mock.patch("os.getpgid", return_value=1), \
                mock.patch("os.killpg"):
            with self.assertRaisesRegex(respec.RespecError, "still working"):
                respec.stop(self.old.path, wait=3, sleep=lambda s: None)

    def test_a_real_process_is_stopped(self):
        code = "import sys, time\ntry:\n print('ready', flush=True)\n time.sleep(30)\nexcept KeyboardInterrupt:\n pass\n"
        child = subprocess.Popen(["python3", "-c", code], stdout=subprocess.PIPE, text=True, start_new_session=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "ready")
            with mock.patch("placido.driver.holder", side_effect=lambda run: child.pid if child.poll() is None else None):
                self.assertEqual(respec.stop(self.old.path, sleep=lambda s: time.sleep(0.05)), child.pid)
            self.assertEqual(child.wait(5), 0)  # it took the interrupt as Ctrl+C, and ended cleanly
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()


class CommandTest(RespecCase):
    def test_respec_ends_the_run_and_interviews_on_the_new_one(self):
        repo = Path(runlog.read_record(self.old.path)["repo"])
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        calls = []
        with mock.patch.dict(os.environ, {"PLACIDO_RUNS_DIR": str(self.runs)}), \
                mock.patch.object(Path, "cwd", return_value=repo), \
                mock.patch.object(cli.start, "find_run", return_value=self.old.path), \
                mock.patch.object(cli.start, "origin_repo", return_value=None), \
                mock.patch.object(cli.config, "load", return_value=settings()), \
                mock.patch.object(cli.config, "find_config", return_value=None), \
                mock.patch.object(cli, "_specify", side_effect=lambda *a: calls.append(a) or 0), \
                redirect_stdout(io.StringIO()) as out:
            code = cli.main(["respec", "02", "Drop", "the", "recover", "commands"])
        self.assertEqual(code, 0)
        (args, _, path, created), = calls
        self.assertEqual(args.run, str(path))
        self.assertEqual(runlog.read_record(path)["respec_of"], f"02-many-names/{self.old.path.name}")
        self.assertEqual(created["path"], str(self.tree))
        self.assertEqual(respec.direction(path), "Drop the recover commands")
        self.assertIn("ended respecified", out.getvalue())

    def test_a_refused_respec_stops_nothing(self):
        (self.folder / "seal.json").unlink()
        err = io.StringIO()
        with mock.patch.object(cli.start, "project_root", return_value=self.root), \
                mock.patch.object(cli.start, "find_run", return_value=self.old.path), \
                mock.patch.object(cli.start, "origin_repo", return_value=None), \
                mock.patch.object(cli.config, "load", return_value=settings()), \
                mock.patch.object(cli.config, "find_config", return_value=None), \
                mock.patch.object(respec, "stop") as stop, mock.patch("sys.stderr", err):
            self.assertEqual(cli.main(["respec", "02", "Drop", "it"]), 1)
        stop.assert_not_called()
        self.assertIn("no sealed agreement yet", err.getvalue())


if __name__ == "__main__":
    unittest.main()
