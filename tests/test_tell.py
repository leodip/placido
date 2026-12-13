"""The hooks to programs outside placido: the answer command and the notify command."""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from placido import ask, config, runlog, tell


class Hooks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.run_dir = self.tmp / "runs" / "proj" / "42-issue" / "2026-01-01T000000"
        self.step = self.run_dir / "steps" / "01-spec"
        self.step.mkdir(parents=True)
        self.user = self.tmp / "user.toml"

    def configure(self, text: str):
        self.user.write_text(text, encoding="utf-8")
        self.enterContext(mock.patch.dict(os.environ, {
            "PLACIDO_USER_CONFIG": str(self.user), "PLACIDO_RUN_DIR": str(self.run_dir),
            "PLACIDO_STEP_DIR": str(self.step),
        }))

    def script(self, name: str, body: str) -> Path:
        path = self.tmp / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def ask(self, question: str) -> tuple[int, str]:
        file = self.tmp / "q.md"
        file.write_text(question, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ask.main(str(file))
        return code, out.getvalue()

    def events(self) -> list[dict]:
        return list(runlog.read_events(self.run_dir))

    def test_the_user_config_takes_both_commands_and_refuses_an_unknown_key(self):
        self.configure('[questions]\ncommand = "~/bin/answer"\n[notify]\ncommand = "tell"\n')
        user = config.load_user()
        self.assertEqual((user.ask_command, user.notify_command), ("~/bin/answer", "tell"))
        self.user.write_text('[questions]\ncomand = "x"\n', encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            config.load_user()

    def test_without_an_answer_command_the_agent_is_told_to_ask_the_user(self):
        self.configure("")
        code, out = self.ask("Which one?")
        self.assertEqual(code, 2)
        self.assertIn("ask as your skill says", out)

    def test_the_answer_is_printed_kept_and_logged_and_not_asked_twice(self):
        calls = self.tmp / "calls"
        answer = self.script("answer", f'cat > /dev/null; echo "$PLACIDO_ASK_ID $PLACIDO_ISSUE" >> {calls}; echo "B. Decided by: deputy"\n')
        self.configure(f'[questions]\ncommand = "{answer}"\n')
        code, out = self.ask("# Which store?\n\nOptions: A, B")
        self.assertEqual((code, out.strip()), (0, "B. Decided by: deputy"))
        kinds = [event["event"] for event in self.events()]
        self.assertEqual(kinds, ["agent.asked", "agent.answered"])
        self.assertEqual(self.events()[0]["question"], "Which store?")
        self.assertEqual((self.run_dir / "status").read_text(encoding="utf-8").split(" · ")[0], "working")
        again, out = self.ask("# Which store?\n\nOptions: A, B")
        self.assertEqual((again, out.strip()), (0, "B. Decided by: deputy"))
        self.assertEqual(len(calls.read_text(encoding="utf-8").splitlines()), 1)
        self.assertTrue(calls.read_text(encoding="utf-8").strip().endswith(" 42-issue"))

    def test_an_answer_that_is_not_in_yet_says_to_ask_again_with_the_same_id(self):
        ids = self.tmp / "ids"
        answer = self.script("answer", f'cat > /dev/null; echo "$PLACIDO_ASK_ID" >> {ids}; exit 3\n')
        self.configure(f'[questions]\ncommand = "{answer}"\n')
        first, out = self.ask("Wait for me?")
        second, _ = self.ask("Wait for me?")
        self.assertEqual((first, second), (3, 3))
        self.assertIn("STILL WAITING", out)
        seen = ids.read_text(encoding="utf-8").split()
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])
        self.assertEqual([event["event"] for event in self.events()], ["agent.asked"])
        self.assertEqual((self.run_dir / "status").read_text(encoding="utf-8").split(" · ")[0], "waiting")

    def test_while_it_waits_the_step_is_marked_as_asking_and_not_after(self):
        seen = self.tmp / "seen"
        answer = self.script("answer", f'cat > /dev/null; ls "$PLACIDO_STEP_DIR" > {seen}; echo "Yes."\n')
        self.configure(f'[questions]\ncommand = "{answer}"\n')
        code, _ = self.ask("Mark me?")
        self.assertEqual(code, 0)
        self.assertTrue(any(name.startswith("ask-") and name.endswith(".pid") for name in seen.read_text().split()))
        self.assertEqual(list(self.step.glob("ask-*.pid")), [])  # gone once the answer is in
        self.assertFalse(ask.pending(self.step))

    def test_a_failing_answer_command_sends_the_agent_back_to_the_user(self):
        answer = self.script("answer", 'cat > /dev/null; echo "no route" >&2; exit 5\n')
        self.configure(f'[questions]\ncommand = "{answer}"\n')
        code, out = self.ask("Anyone?")
        self.assertEqual(code, 1)
        self.assertIn("no route", out)
        self.assertIn("Ask the user as your skill says", out)
        self.assertEqual(self.events()[-1]["event"], "agent.ask_failed")

    def test_the_notify_command_is_told_milestones_and_nothing_else(self):
        seen = self.tmp / "seen"
        notify = self.script("tell", f"cat >> {seen}\n")
        self.configure(f'[notify]\ncommand = "{notify}"\n')
        run = runlog.Run(self.run_dir)
        run.event("gate.start", gate="unit")
        run.event("pr.opened", url="https://example.invalid/pull/1")
        run.event("pr.opened", url="https://example.invalid/pull/1", carried_from="2026-12-08T171706")  # a respec's copy
        tell.told(self.run_dir, {"event": "notify", "title": "CI is red", "body": "see the log"})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and (not seen.is_file() or len(seen.read_text().splitlines()) < 2):
            time.sleep(0.05)
        told = [json.loads(line) for line in seen.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(sorted(item["event"] for item in told), ["notify", "pr.opened"])
        self.assertEqual({item["issue"] for item in told}, {"42-issue"})
        self.assertEqual({item["project"] for item in told}, {"proj"})

    def test_an_event_that_ends_something_says_how_long_it_took(self):
        at = iter(datetime(2026, 1, 1, 9, minute, tzinfo=timezone.utc) for minute in range(0, 60, 5))
        run = runlog.Run(self.run_dir, clock=lambda: next(at))
        run.event("run.start")  # 09:00
        run.event("run.ready")  # 09:05
        run.event("slice.start", slice=1)  # 09:10, an attempt that fails
        run.event("slice.start", slice=1)  # 09:15
        run.event("slice.start", slice=2)  # 09:20, out of order on purpose
        sliced = run.event("slice.committed", slice=1)  # 09:25
        other = run.event("slice.committed", slice=2)  # 09:30
        ended = run.event("run.end", outcome="passed")  # 09:35
        run.event("run.reopened", reason="CI turned red")  # 09:40
        again = run.event("run.end", outcome="passed")  # 09:45
        self.assertEqual(tell.took(self.run_dir, sliced), 900.0)  # from the slice's first attempt
        self.assertEqual(tell.took(self.run_dir, other), 600.0)
        self.assertEqual(tell.took(self.run_dir, ended), 2100.0)  # the whole run
        self.assertEqual(tell.took(self.run_dir, again), 2700.0)  # still from its start
        self.assertIsNone(tell.took(self.run_dir, {"event": "pr.opened", "ts": ended["ts"]}))  # it ends nothing
        self.assertIsNone(tell.took(self.run_dir, {"event": "ci.result", "ts": ended["ts"]}))  # no wait was seen

    def test_the_notify_command_is_told_how_long_a_step_took(self):
        seen = self.tmp / "seen"
        notify = self.script("tell", f"cat >> {seen}\n")
        self.configure(f'[notify]\ncommand = "{notify}"\n')
        at = iter(datetime(2026, 1, 1, 9, minute, tzinfo=timezone.utc) for minute in (0, 15))
        run = runlog.Run(self.run_dir, clock=lambda: next(at))
        run.event("slice.start", slice=1)
        run.event("slice.committed", slice=1)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (seen.is_file() and seen.read_text().strip()):
            time.sleep(0.05)
        self.assertEqual(json.loads(seen.read_text(encoding="utf-8"))["took"], 900.0)

    def test_a_notify_command_that_cannot_start_never_stops_an_event(self):
        self.configure('[notify]\ncommand = "/no/such/command"\n')
        runlog.Run(self.run_dir).event("run.end", outcome="done")
        self.assertEqual(self.events()[-1]["event"], "run.end")


if __name__ == "__main__":
    unittest.main()
