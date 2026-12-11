import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from placido import checks, config, driver, implement, prbody, runlog, summary
from placido.step import StepResult

RESULT = "Fix the final gates: add ok.txt\n\nThe gate needs it.\n\n## Evidence\n- passes\n"


def sh(cwd: Path, *argv: str) -> str:
    return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class FakeFixer:
    """Each fix either repairs what the gate checks (a file ok.txt) or changes something else."""

    def __init__(self, run: runlog.Run, worktree: Path) -> None:
        self.run, self.worktree = run, worktree
        self.repairs: list[bool] = []
        self.prompts: list[str] = []
        self.unchanged: str | None = None  # a result saying nothing in the change causes the failure
        self.touch = False  # and a file written all the same
        self.stops: list[str] = []  # steps that end without a result, with half a fix in the worktree

    def __call__(self, role, agent, task, name=None, check=None, ask=None, **kwargs):
        self.prompts.append(task)
        folder = self.run.step_dir(len(self.prompts), name)
        if self.stops:
            (self.worktree / "half.txt").write_text("x\n")
            return StepResult(self.stops.pop(0), folder)
        if self.unchanged is not None:
            if self.touch:
                (self.worktree / "try.txt").write_text("x\n")
            (folder / "result.md").write_text(self.unchanged)
        else:
            repair = self.repairs.pop(0) if self.repairs else True
            (self.worktree / ("ok.txt" if repair else f"try-{len(self.prompts)}.txt")).write_text("x\n")
            (folder / "result.md").write_text(RESULT)
        self.problems = check(folder / "result.md")
        return StepResult("invalid" if self.problems else "success", folder)


class FinalGatesTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        sh(self.repo, "git", "init", "-q", "-b", "main")
        sh(self.repo, "git", "config", "user.name", "t")
        sh(self.repo, "git", "config", "user.email", "t@t")
        (self.repo / "README").write_text("hi\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-qm", "init")
        self.run = runlog.Run.create(self.tmp / "runs", "repo", "03-x", {})
        self.fixer = FakeFixer(self.run, self.repo)

    def ctx(self, final: str = "full", last: str = "") -> driver.Context:
        cfg = self.tmp / "config.toml"
        cfg.write_text(
            '[commands.full]\nrun = "test -f ok.txt"\n'
            f'[gates]\nfinal = [{f"{chr(34)}{final}{chr(34)}" if final else ""}]\n'
            f'last = [{f"{chr(34)}{last}{chr(34)}" if last else ""}]\n'
        )
        return driver.Context(self.run, self.fixer, None, config.load(cfg),
                              config.AgentSpec("claude", "opus", "high"), self.repo, {})

    def events(self) -> list[str]:
        return [e["event"] for e in runlog.read_events(self.run.path)]

    def test_no_final_gates(self):
        self.assertEqual(checks.final_gates(self.ctx(final=""), config.AgentSpec("claude", "opus", "high")), "none")

    def test_passing_gates(self):
        (self.repo / "ok.txt").write_text("x\n")
        self.assertEqual(checks.final_gates(self.ctx(), config.AgentSpec("claude", "opus", "high")), "passed")
        self.assertEqual(self.fixer.prompts, [])

    def test_a_failure_is_fixed_and_committed(self):
        outcome = checks.final_gates(self.ctx(), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(outcome, "passed")
        self.assertIn("Fix the final gates", self.fixer.prompts[0])
        self.assertIn("final-gates/1/gates/full.log", self.fixer.prompts[0])
        self.assertIn(str(checks.SKILL), self.fixer.prompts[0])
        body = sh(self.repo, "git", "log", "-1", "--format=%B")
        self.assertIn("Placido-Check-Fix: final-gates-1", body)
        self.assertEqual(self.events().count("final_gates.failed"), 1)
        self.assertIn("final_gates.passed", self.events())
        self.assertEqual(self.events().count("gate.start"), 2)  # the failure, and the fix's check; not again

    def test_a_fixer_that_stops_without_its_result_gets_one_fresh_session(self):
        self.fixer.stops = ["no-result"]
        outcome = checks.final_gates(self.ctx(), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(outcome, "passed")
        self.assertEqual(len(self.fixer.prompts), 2)
        self.assertIn("checks.fresh_session", self.events())
        self.assertFalse((self.repo / "half.txt").exists())  # set aside: the second starts clean
        self.assertIn("failed (no-result", sh(self.repo, "git", "stash", "list"))

    def test_a_fixer_that_stops_twice_fails_the_fix(self):
        self.fixer.stops = ["no-result", "no-result"]
        outcome = checks.final_gates(self.ctx(), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(outcome, "failed")
        self.assertEqual(len(self.fixer.prompts), 2)
        self.assertEqual(self.events().count("checks.fix_failed"), 1)

    def test_gives_up_after_the_fixes(self):
        self.fixer.repairs = [False, False]
        outcome = checks.final_gates(self.ctx(), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(outcome, "failed")
        self.assertEqual(len(self.fixer.prompts), 1)  # its fix fails the gate again, so nothing is committed
        self.assertEqual(sh(self.repo, "git", "log", "--format=%s"), "init")
        self.assertEqual(self.events().count("checks.fix_failed"), 1)

    def two_gates(self) -> driver.Context:
        """Final gates `full` (needs ok.txt) and `slow` (always passes), in that order."""

        cfg = self.tmp / "config.toml"
        cfg.write_text('[commands.full]\nrun = "test -f ok.txt"\n[commands.slow]\nrun = "true"\n'
                       '[gates]\nfinal = ["full", "slow"]\n')
        return driver.Context(self.run, self.fixer, None, config.load(cfg),
                              config.AgentSpec("claude", "opus", "high"), self.repo, {})

    def started(self) -> list[str]:
        return [e["gate"] for e in runlog.read_events(self.run.path) if e["event"] == "gate.start"]

    def test_the_first_failing_gate_ends_the_pass_and_the_fix_is_checked_with_all_of_them(self):
        self.assertEqual(checks.final_gates(self.two_gates(), config.AgentSpec("claude", "opus", "high")), "passed")
        # `slow` did not run on the code that failed `full`; the fix's check ran both.
        self.assertEqual(self.started(), ["full", "full", "slow"])

    def test_with_nothing_fixed_the_gates_after_the_failed_one_still_run_before_a_pass(self):
        self.fixer.unchanged = "No code changes: nothing in the change causes this.\n\n## Evidence\n- read the log\n"
        ctx = self.two_gates()
        ran = implement.run_gates

        def flaky(names, *args, **kwargs):
            if self.fixer.prompts:
                (self.repo / "ok.txt").write_text("x\n")  # the second try of `full` passes, as a flaky test does
                sh(self.repo, "git", "add", "-A")
            return ran(names, *args, **kwargs)

        with mock.patch.object(checks.implement, "run_gates", flaky):
            outcome = checks.final_gates(ctx, config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(outcome, "passed")
        self.assertEqual(self.started(), ["full", "full", "slow"])  # `slow` ran before placido called it passed

    def test_a_resumed_run_does_not_run_them_again(self):
        self.run.event("final_gates.passed", attempt=1)
        self.assertEqual(checks.final_gates(self.ctx(), config.AgentSpec("claude", "opus", "high")), "passed")
        self.assertNotIn("gate.start", self.events())

    def test_no_last_gates(self):
        self.assertEqual(checks.last_gates(self.ctx(), config.AgentSpec("claude", "opus", "high")), "none")

    def test_a_failing_last_gate_is_fixed_and_committed(self):
        outcome = checks.last_gates(self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(outcome, "passed")
        self.assertIn("Fix the last gates", self.fixer.prompts[0])
        self.assertIn("last-gates/1/gates/full.log", self.fixer.prompts[0])
        self.assertIn(implement.subject_line(), self.fixer.prompts[0])
        self.assertIn("Placido-Check-Fix: last-gates-1", sh(self.repo, "git", "log", "-1", "--format=%B"))
        self.assertIn("last_gates.passed", self.events())
        self.assertEqual(self.events().count("gate.start"), 2)

    def test_the_last_gates_do_not_run_again_on_a_run_reopened_for_a_conflict(self):
        ctx, agent = self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high")
        (self.repo / "ok.txt").write_text("x\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-qm", "the change")
        self.assertEqual(checks.last_gates(ctx, agent), "passed")
        self.run.event("run.end", outcome="passed")
        self.run.event("run.reopened", reason="pull request #987 conflicts with main")
        (self.repo / "README").write_text("the base, taken in\n")
        sh(self.repo, "git", "commit", "-qam", "Merge main")
        self.assertEqual(checks.last_gates(ctx, agent), "passed")  # other code, and they do not run on it
        self.assertEqual(checks.last_gates(ctx, agent), "passed")
        self.assertEqual((self.events().count("last_gates.start"), self.events().count("last_gates.kept")), (1, 1))
        self.run.event("run.end", outcome="passed")
        self.run.event("run.reopened", reason="1 follow-up of pull request #987 is not settled")
        (self.repo / "README").write_text("a follow-up, settled in code\n")
        sh(self.repo, "git", "commit", "-qam", "settle a follow-up")
        self.assertEqual(checks.last_gates(ctx, agent), "passed")  # reopened for something else: they run
        self.assertEqual(self.events().count("last_gates.start"), 2)

    def test_the_last_gates_run_again_only_on_code_they_have_not_seen(self):
        (self.repo / "ok.txt").write_text("x\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-qm", "the change")
        ctx, agent = self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high")
        self.assertIsNone(checks.last_outcome(ctx))
        self.assertEqual(checks.last_gates(ctx, agent), "passed")
        self.assertEqual((checks.last_outcome(ctx), self.events().count("last_gates.start")), ("passed", 1))
        self.assertEqual(checks.last_gates(ctx, agent), "passed")  # the same code: their outcome holds
        self.assertEqual(self.events().count("last_gates.start"), 1)
        (self.repo / "README").write_text("a fix made after them\n")
        sh(self.repo, "git", "commit", "-qam", "answer a review comment")
        self.assertIsNone(checks.last_outcome(ctx))
        self.assertEqual(checks.last_gates(ctx, agent), "passed")  # other code: they run on it
        starts = [e for e in runlog.read_events(self.run.path) if e["event"] == "last_gates.start"]
        self.assertEqual([e["turn"] for e in starts], [1, 2])
        self.assertTrue((self.run.path / "last-gates" / "2-1").is_dir())

    def test_an_outcome_logged_without_its_tree_holds_for_the_run(self):
        self.run.event("last_gates.passed", attempt=1)  # as placido logged it before 2026-11-30
        ctx = self.ctx(final="", last="full")
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "passed")
        self.assertNotIn("gate.start", self.events())

    def test_a_later_pass_clears_an_earlier_failure_in_the_description(self):
        self.run.event("last_gates.gave_up", gates=["full"], tree="a")
        self.assertIn(prbody.LAST_GATES_FAIL, prbody.build(self.run.path, []))
        self.run.event("last_gates.passed", attempt=1, tree="b")
        self.assertNotIn(prbody.LAST_GATES_FAIL, prbody.build(self.run.path, []))
        self.assertNotIn("**Last gates:** fail", summary.write(self.run.path))

    def test_last_gates_that_still_fail_are_not_run_again(self):
        self.fixer.repairs = [False, False]
        ctx = self.ctx(final="", last="full")
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "failed")
        gave_up = [e for e in runlog.read_events(self.run.path) if e["event"] == "last_gates.gave_up"]
        self.assertEqual(gave_up[0]["gates"], ["full"])
        runs = self.events().count("gate.start")
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "failed")
        self.assertEqual(self.events().count("gate.start"), runs)  # a resumed delivery keeps the outcome

    def test_a_gate_with_arguments_is_not_its_bare_command(self):
        (self.repo / "ok.txt").write_text("x\n")  # full passes; full with an argument cannot
        ctx = self.ctx(final="", last='full", "full x')
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "failed")
        gave_up = [e for e in runlog.read_events(self.run.path) if e["event"] == "last_gates.gave_up"]
        self.assertEqual(gave_up[0]["gates"], ["full x"])

    def test_a_fixer_that_finds_the_cause_outside_the_change_changes_nothing(self):
        self.fixer.unchanged = ("No code changes\n\nmain fails the same e2e tests:\n#620 changed them.\n\n"
                                "## Evidence\n- the same failures on main\n")
        ctx = self.ctx(final="", last="full")
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "failed")
        self.assertEqual(self.fixer.problems, [])
        self.assertEqual(len(self.fixer.prompts), 1)
        # The fixer's check runs nothing (the gates failed on this very tree); placido then
        # runs the failed gates once more before it gives up.
        self.assertEqual(self.events().count("gate.start"), 2)
        self.assertTrue((self.run.path / "last-gates" / "2" / "gates" / "full.log").is_file())
        self.assertEqual(sh(self.repo, "git", "rev-list", "--count", "HEAD"), "1")
        self.assertEqual(checks.outside(self.run.path, "the last gates"), "main fails the same e2e tests: #620 changed them.")
        self.assertEqual(self.events()[-2:], ["last_gates.failed", "last_gates.gave_up"])

    def test_the_reason_holds_for_the_commit_the_fixer_looked_at(self):
        self.fixer.unchanged = "No code changes\n\nmain fails them too.\n\n## Evidence\n- x\n"
        checks.last_gates(self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high"))
        head = sh(self.repo, "git", "rev-parse", "HEAD")
        self.assertEqual(runlog.last_event(self.run.path, "checks.unchanged")["commit"], head[:12])
        self.assertEqual(checks.outside(self.run.path, "the last gates", head), "main fails them too.")
        (self.repo / "later.txt").write_text("x\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-qm", "a later fix")
        self.assertIsNone(checks.outside(self.run.path, "the last gates", sh(self.repo, "git", "rev-parse", "HEAD")))
        self.assertEqual(checks.outside(self.run.path, "the last gates"), "main fails them too.")

    def test_a_flaky_gate_the_fixer_leaves_passes_when_run_once_more(self):
        self.fixer.unchanged = "No code changes\n\nA flaky test.\n\n## Evidence\n- x\n"
        flag = self.tmp / "ran-once"  # outside the worktree, which the fixer must leave as it was
        cfg = self.tmp / "flaky.toml"
        cfg.write_text(f'[commands.flaky]\nrun = "test -f {flag} || {{ touch {flag}; exit 1; }}"\n'
                       '[gates]\nlast = ["flaky"]\n')
        ctx = driver.Context(self.run, self.fixer, None, config.load(cfg),
                             config.AgentSpec("claude", "opus", "high"), self.repo, {})
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "passed")
        self.assertEqual(len(self.fixer.prompts), 1)
        passed = [e for e in runlog.read_events(self.run.path) if e["event"] == "last_gates.passed"]
        self.assertEqual([(e["attempt"], e.get("by")) for e in passed], [(2, "rerun")])
        self.assertNotIn("last_gates.gave_up", self.events())

    def test_a_fix_the_fixer_names_outside_the_change_is_kept_as_a_follow_up(self):
        self.fixer.unchanged = ("No code changes\n\nThe SSH tunnel to Mailpit dropped.\n\n## Follow-up\n"
                                "Keep the e2e tunnel alive\n\nlib.sh opens it with no keepalive:\nadd one.\n\n"
                                "## Evidence\n- x\n")
        checks.last_gates(self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(checks.outside(self.run.path, "the last gates"), "The SSH tunnel to Mailpit dropped.")
        event = runlog.last_event(self.run.path, "checks.unchanged")
        self.assertEqual(event["label"], "last-gates-1")
        self.assertEqual(event["followup"], {"title": "Keep the e2e tunnel alive",
                                             "description": "lib.sh opens it with no keepalive:\nadd one."})

    def test_a_follow_up_section_needs_a_title_and_what_to_fix(self):
        self.fixer.unchanged = "No code changes\n\nmain's.\n\n## Follow-up\nOnly a title\n\n## Evidence\n- x\n"
        checks.last_gates(self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(self.fixer.problems,
                         ["the '## Follow-up' section needs a title on its first line, then what to fix and where."])
        self.fixer.unchanged = "No code changes\n\nmain's.\n\n## Evidence\n- x\n"
        self.assertNotIn("followup", runlog.last_event(self.run.path, "checks.unchanged") or {})

    def flaky_ctx(self, script: str, final: str = "", last: str = "e2e") -> driver.Context:
        (self.tmp / "e2e.sh").write_text(script)
        cfg = self.tmp / "flaky.toml"
        quoted = lambda name: f'"{name}"' if name else ""  # noqa: E731
        cfg.write_text(f'[commands.e2e]\nrun = "sh {self.tmp / "e2e.sh"}"\n'
                       f"[gates]\nfinal = [{quoted(final)}]\nlast = [{quoted(last)}]\n")
        return driver.Context(self.run, self.fixer, None, config.load(cfg),
                              config.AgentSpec("claude", "opus", "high"), self.repo, {})

    def test_tests_a_passing_last_gate_says_passed_only_on_a_rerun_reach_the_pull_request(self):
        # Goiabada's e2e gate reruns its failed tests once and passes when they do, saying
        # FLAKY in a log nobody reads (2026-11-21).
        script = ("echo '1 failed'\necho 'FLAKY: passed on the rerun:'\necho '  [webkit] a.spec.ts:7 › one'\n"
                  "echo '  b `two`'\n")
        ctx = self.flaky_ctx(script)
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "passed")
        (note,) = runlog.last_event(self.run.path, "last_gates.passed")["flaky"]
        log = self.run.path / "last-gates" / "1" / "gates" / "e2e.log"
        self.assertEqual((note["gate"], note["tests"], note["count"], note["log"]),
                         ("e2e", ["[webkit] a.spec.ts:7 › one", "b `two`"], 2, str(log)))
        self.assertIn("## Flaky tests\n\nThe last gate `e2e` passed only once it ran these tests again, which failed"
                      " on its first run. Its log: `last-gates/1/gates/e2e.log`, in the run's folder.\n\n"
                      "- `[webkit] a.spec.ts:7 › one`\n- `` b `two` ``\n", prbody.build(self.run.path, []))
        self.assertIn("- **Flaky tests:** the last gate `e2e` passed only on a rerun of `[webkit] a.spec.ts:7 › one`;"
                      f" `` b `two` ``; log {log}\n", summary.write(self.run.path))

    def test_a_gate_that_says_no_flaky_test_adds_nothing(self):
        checks.last_gates(self.flaky_ctx('echo "968 passed"\n'), config.AgentSpec("claude", "opus", "high"))
        self.assertNotIn("flaky", runlog.last_event(self.run.path, "last_gates.passed"))
        self.assertNotIn("Flaky tests", prbody.build(self.run.path, []))

    def test_many_flaky_tests_are_bounded(self):
        script = 'echo "FLAKY:"\nfor i in $(seq 25); do echo "  test_$i"; done\n'
        checks.last_gates(self.flaky_ctx(script), config.AgentSpec("claude", "opus", "high"))
        (note,) = runlog.last_event(self.run.path, "last_gates.passed")["flaky"]
        self.assertEqual((len(note["tests"]), note["count"]), (20, 25))
        body = prbody.build(self.run.path, [])
        self.assertIn("- `test_20`\n- … and 5 more, in the log.\n", body)
        self.assertNotIn("test_21", body)

    def test_a_gate_passing_on_its_fix_names_the_fix_s_log(self):
        script = 'test -f ok.txt || exit 1\necho "FLAKY: test_tunnel"\n'
        self.assertEqual(checks.last_gates(self.flaky_ctx(script), config.AgentSpec("claude", "opus", "high")),
                         "passed")
        (note,) = runlog.last_event(self.run.path, "last_gates.passed")["flaky"]
        self.assertEqual(note["tests"], ["test_tunnel"])
        self.assertEqual(Path(note["log"]).relative_to(self.run.path).parts[-2:], ("gates", "e2e.log"))
        self.assertTrue(Path(note["log"]).relative_to(self.run.path).parts[1].endswith("fix-last-gates-1"))

    def test_a_last_gate_reused_from_the_final_one_is_said_once(self):
        ctx = self.flaky_ctx('echo "FLAKY: test_a"\n', final="e2e", last="e2e")
        checks.final_gates(ctx, config.AgentSpec("claude", "opus", "high"))
        checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high"))
        self.assertIn("gate.reused", self.events())
        final, last = (runlog.last_event(self.run.path, f"{k}_gates.passed")["flaky"][0] for k in ("final", "last"))
        self.assertEqual(last["log"], final["log"])  # the log of the pass it reused
        self.assertEqual(prbody.build(self.run.path, []).count("`test_a`"), 1)

    def two_last_gates(self, e2e: str, full: str) -> driver.Context:
        (self.tmp / "e2e.sh").write_text(e2e)
        (self.tmp / "full.sh").write_text(full)
        cfg = self.tmp / "two.toml"
        cfg.write_text(f'[commands.e2e]\nrun = "sh {self.tmp / "e2e.sh"}"\n'
                       f'[commands.full]\nrun = "sh {self.tmp / "full.sh"}"\n'
                       '[gates]\nfinal = []\nlast = ["e2e", "full"]\n')
        return driver.Context(self.run, self.fixer, None, config.load(cfg),
                              config.AgentSpec("claude", "opus", "high"), self.repo, {})

    def test_a_gate_that_passes_beside_one_that_fails_still_names_its_flaky_tests(self):
        # Codex, reviewing 488fcc3: the pull request opens flagged when a last gate keeps
        # failing, and the flaky tests of the one that passed went unsaid.
        self.fixer.unchanged = "No code changes\n\nmain fails it too.\n\n## Evidence\n- x\n"
        ctx = self.two_last_gates('echo "FLAKY: test_browser"\n', "exit 1\n")
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "failed")
        gave_up = runlog.last_event(self.run.path, "last_gates.gave_up")
        self.assertEqual((gave_up["gates"], [n["gate"] for n in gave_up["flaky"]]), (["full"], ["e2e"]))
        body = prbody.build(self.run.path, [])
        self.assertIn("> **The last gates fail after placido's fixes (full).**", body)
        self.assertIn("The last gate `e2e` passed only once it ran these tests again", body)

    def test_placido_s_rerun_keeps_the_logs_of_the_tree_it_ran_on(self):
        # Codex, reviewing 488fcc3: a fix that was not taken ran e2e on its own tree, and
        # its log, the latest, was the one read once placido's rerun of full passed.
        flag = self.tmp / "full-ran"
        e2e = 'if [ -f try.txt ]; then echo "FLAKY: candidate_test"; else echo "FLAKY: original_test"; fi\n'
        full = f'[ -f try.txt ] && exit 1\ntest -f {flag} || {{ touch {flag}; exit 1; }}\n'
        ctx = self.two_last_gates(e2e, full)

        def rejected_fix(role, agent, task, name=None, check=None, **kwargs):
            folder = self.run.step_dir(1, name)
            (self.repo / "try.txt").write_text("x\n")  # a candidate that fails full
            (folder / "result.md").write_text(RESULT)
            problems = check(folder / "result.md")
            (self.repo / "try.txt").unlink()  # and is set aside
            return StepResult("invalid" if problems else "success", folder)

        ctx = driver.Context(self.run, rejected_fix, None, ctx.settings, ctx.agent, self.repo, {})
        self.assertEqual(checks.last_gates(ctx, config.AgentSpec("claude", "opus", "high")), "passed")
        passed = runlog.last_event(self.run.path, "last_gates.passed")
        self.assertEqual(passed["by"], "rerun")
        (note,) = passed["flaky"]
        self.assertEqual((note["tests"], note["log"]),
                         (["original_test"], str(self.run.path / "last-gates" / "1" / "gates" / "e2e.log")))

    def test_only_the_stage_s_latest_outcome_is_said(self):
        # A pass interrupted before its outcome was recorded leaves no note behind.
        note = {"gate": "e2e", "tests": ["test_a"], "count": 1, "log": "/r/last-gates/1/gates/e2e.log"}
        events = [{"event": "last_gates.passed", "attempt": 1, "flaky": [note]},
                  {"event": "last_gates.passed", "attempt": 1}]
        self.assertEqual(prbody.flaky(events), [])
        self.assertEqual(prbody.flaky(events[:1]), [{**note, "kind": "last"}])

    def test_the_reason_is_kept_whole(self):
        # #420's and #492's were cut at 500 characters, so their summaries stopped mid-word.
        why = (
            "The one e2e failure was a WebKit navigation that never reached the server: the test's second"
            " `page.goto` sent its request, which never got an answer, until the 60-second test timeout. The"
            " VPS's nginx logged no request from the test machine for that whole minute. This branch changes"
            " only Go repository guards, `core/pkgload`, docs and two comments in the servers' `server.go`;"
            " it touches nothing the admin console serves (`src/*/web` and `e2e/` are unchanged). The same"
            " test passed on chromium and firefox at both viewports, and on webkit at 1440x900, in this run."
        )
        self.assertGreater(len(why), 500)
        self.fixer.unchanged = f"No code changes\n\n{why}\n\n## Evidence\n- x\n"
        checks.last_gates(self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high"))
        self.assertEqual(runlog.last_event(self.run.path, "checks.unchanged")["why"], why)
        self.assertEqual(checks.outside(self.run.path, "the last gates"), why)
        self.assertIn(f"Nothing in this change causes it: {why}\n", summary.write(self.run.path))
        self.assertIn(f"Nothing in this change causes it: {why}\n", prbody.build(self.run.path, []))

    def test_the_reason_may_follow_on_the_first_line(self):
        result = self.tmp / "result.md"
        result.write_text("No code changes: main fails them too.\n\n## Evidence\n- x\n")
        self.assertEqual(checks.unchanged(result), "main fails them too.")
        result.write_text(RESULT)
        self.assertIsNone(checks.unchanged(result))

    def test_a_result_of_no_changes_beside_changes_is_sent_back(self):
        self.fixer.unchanged, self.fixer.touch = "No code changes\n\nmain's.\n", True
        self.assertEqual(checks.last_gates(self.ctx(final="", last="full"), config.AgentSpec("claude", "opus", "high")),
                         "failed")
        self.assertIn("the result says 'No code changes', but the worktree changed", self.fixer.problems[0])
        self.assertIsNone(checks.outside(self.run.path, "the last gates"))

    def test_the_fixer_is_given_the_projects_fix_notes(self):
        notes = self.repo / ".placido" / "notes" / "fix.md"
        notes.parent.mkdir(parents=True)
        notes.write_text("# Fixing\n")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-qm", "notes")
        checks.final_gates(self.ctx(), config.AgentSpec("claude", "opus", "high"))
        self.assertIn(f"- **Project notes for this role:** {notes}", self.fixer.prompts[0])
