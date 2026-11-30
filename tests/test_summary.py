import json
import tempfile
import unittest
from pathlib import Path

from placido import runlog, summary

SLICES = {"slices": [
    {"id": 1, "title": "Option parsing", "delivers": "a", "blocked_by": [], "gates": []},
    {"id": 2, "title": "Languages", "delivers": "b", "blocked_by": [1], "gates": []},
]}
RESULT = (
    "Build slice 1\n\nWhat.\n\n## Evidence\n- ok\n\n## Follow-ups\n- Cache the table.\n"
    "- Nothing mentions `--bye`. The agreement chose\n  this (decision 2).\n- None\n"
)


class SummaryTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run = runlog.Run.create(Path(tmp.name), "proj", "03-x", {
            "issue_title": "Greet in three languages", "issue_source": "owner/repo#3",
            "branch": "placido/03-x", "base": "main", "base_commit": "646c2ffd4c5d",
        })
        (self.run.path.parent / "slices.json").write_text(json.dumps(SLICES))

    def test_a_run_in_progress(self):
        self.run.event("run.start")
        text = summary.write(self.run.path)
        self.assertTrue(text.startswith("# Greet in three languages\n"))
        self.assertIn("- **State:** in progress", text)
        self.assertIn("- **Issue:** owner/repo#3", text)
        self.assertIn("- **Branch:** `placido/03-x`, from `main` at 646c2ff", text)
        self.assertIn("- 1. Option parsing: not built", text)
        self.assertIn("## Review\n\nNot run yet.", text)
        self.assertEqual((self.run.path / "summary.md").read_text(), text)

    def test_a_stopped_run_says_how_to_resume(self):
        self.run.event("run.start")
        text = summary.write(self.run.path, stopped="gave-up")
        self.assertIn("- **State:** stopped (gave-up); run placido again to resume", text)

    def test_a_deferred_run_says_when_to_start_and_where_it_was_posted(self):
        self.run.event("run.start")
        self.run.event("spec.deferred", trigger="start once tool 2.16.0 is out", result="/r/01-spec/result.md")
        self.run.event("deferral.posted", issue=494, url="https://github.com/o/r/issues/494#issuecomment-1")
        self.run.event("run.end", outcome="deferred", reason="start once tool 2.16.0 is out")
        text = summary.write(self.run.path)
        self.assertIn("- **State:** deferred, nothing built: start once tool 2.16.0 is out\n"
                      "- **Deferral:** why, in /r/01-spec/result.md; posted on"
                      " https://github.com/o/r/issues/494#issuecomment-1\n", text)

    def test_last_gates_failing_from_outside_the_change_say_why(self):
        self.run.event("run.start")
        self.run.event("checks.unchanged", what="the last gates", why="main fails them too.")
        self.run.event("last_gates.gave_up", gates=["e2e"])
        self.assertIn(f"- **Last gates:** fail after placido's fixes (e2e); logs in {self.run.path / 'last-gates'}."
                      " Nothing in this change causes it: main fails them too.\n", summary.write(self.run.path))

    def test_a_finished_run(self):
        self.run.event("run.start")
        self.run.event("step.start", step="01-implement-slice-1")
        self.run.event("slice.failed", slice=1, outcome="invalid")
        self.run.event("step.start", step="02-implement-slice-1")
        self.run.event("slice.committed", slice=1, commit="abcdef1234")
        self.run.event("agent.fallback", role="implement", reason="refusal", message="flagged",
                       **{"from": "claude opus high", "to": "codex gpt-daybreak-blue-latest max"})
        self.run.event("slice.committed", slice=2, commit="1234567abc")
        self.run.event("run.end", outcome="passed")
        step = self.run.step_dir(2, "implement-slice-1")
        (step / "result.md").write_text(RESULT)
        (self.run.path / "review.md").write_text("# Review: passed\n\n## Rounds\n\n- Round 1: no new findings.\n")
        (self.run.path.parent / "decisions.md").write_text(
            "## D1 · 09-implement-slice-1 · 2026-10-01\n**Question:** old run\n**Decision:** x\n**Why:** y\n\n"
            "## D2 · 02-implement-slice-1 · 2026-10-02\n**Question:** Which store?\n"
            "**Decision:** Redis.\n**Why:** It is authoritative.\n"
        )
        text = summary.write(self.run.path)
        self.assertIn("- **State:** passed", text)
        self.assertIn("- 1. Option parsing: `abcdef1` (after 1 failed attempt: invalid)", text)
        self.assertIn("- 2. Languages: `1234567`", text)
        self.assertIn("## Decisions you made\n\n- **D2 · 02-implement-slice-1 · 2026-10-02**\n"
                      "  **Question:** Which store?\n  **Decision:** Redis.", text)
        self.assertNotIn("old run", text)  # another run's decision
        self.assertIn("## Review: passed\n\n### Rounds", text)
        self.assertIn(
            "## Follow-ups from the slices\n\n- Slice 1: Cache the table.\n"
            "- Slice 1: Nothing mentions `--bye`. The agreement chose this (decision 2).\n\n", text,
        )
        self.assertIn("- implement moved from claude opus high to codex gpt-daybreak-blue-latest max"
                      " after a refusal: flagged", text)


if __name__ == "__main__":
    unittest.main()


class WorthALookTest(SummaryTest):
    """What the run decided or let pass without the user, for them to read before a merge."""

    def worth(self) -> str:
        text = summary.write(self.run.path)
        return text.split("## Worth a look\n", 1)[1].split("\n## ", 1)[0] if "## Worth a look" in text else ""

    def test_it_is_left_out_before_there_is_a_pull_request_and_says_nothing_after(self):
        self.run.event("run.start")
        self.assertEqual(self.worth(), "")
        self.run.event("pr.opened", url="https://github.com/o/r/pull/9", number=9)
        self.assertIn("None of it holds the merge up.", self.worth())
        self.assertIn("- Nothing.", self.worth())

    def test_only_what_was_answered_after_the_agreement_was_sealed(self):
        self.run.event("agent.answered", step="01-spec", question="Question 1 of 4", file="/r/a1.md", by="command")
        self.run.event("spec.sealed")
        self.run.event("agent.answered", step="13-settle-1-review-1", question="Confirm follow-up verdict",
                       file="/r/a2.md", by="command")
        self.run.event("agent.answered", step="14-fix", name="fix-w1")  # the user answered in the tab
        found = self.worth()
        self.assertIn("- Decided in your place, in settle-1-review-1: Confirm follow-up verdict. The answer: /r/a2.md.", found)
        self.assertNotIn("Question 1 of 4", found)
        self.assertEqual(found.count("Decided in your place"), 1)

    def test_what_was_declined_or_went_unverified(self):
        self.run.event("comments.settled", **{"pass": 1}, unverified=2, answers=[
            {"outcome": "fixed", "title": "Qualify the sentence", "url": "u1", "text": "done"},
            {"outcome": "not-changed", "title": "Rename the helper", "url": "https://x/r1", "text": "The agreement\nkeeps the name."},
        ])
        self.run.event("settle.settled", **{"pass": 1}, unverified=1)
        self.run.event("settle.outcome", number=2, title="Tidy the table", outcome="skipped", text="covered by #12")
        self.run.event("settle.outcome", number=3, title="Move a comment", outcome="fixed", commit="abc")
        (self.run.path / "review.md").write_text(
            "# Review: passed\n\n## Findings\n\n"
            "- **R1-1** minor · spec · `a.go:3` · Stale comment in runROPC\n  fixed in 1d14667 → not verified\n"
            "- **R1-2** significant · spec · `b.go:9` · The limit is off by one\n  disputed → dispute accepted (round 2)\n"
            "- **R1-3** minor · standards · Missing test\n  fixed in 1d14667 → resolved (round 2)\n"
        )
        found = self.worth()
        for part in (
            "- A review comment was not changed: Rename the helper (https://x/r1). The agreement keeps the name.",
            "- 2 fixes for the review comments of pass 1 had no verifying round.",
            "- 1 fix for the follow-ups of pass 1 had no verifying round.",
            "- Follow-up 2 was neither fixed nor filed: Tidy the table. covered by #12.",
            "- The review's finding R1-1 ended not verified: Stale comment in runROPC.",
            "- The review's finding R1-2 was not changed, on a dispute its reviewer accepted: The limit is off by one.",
        ):
            self.assertIn(part, found)
        for absent in ("Qualify the sentence", "Move a comment", "R1-3"):
            self.assertNotIn(absent, found)

    def test_a_merge_the_fixer_resolved_a_check_left_alone_and_flaky_tests(self):
        self.run.event("base.merged", base="main", commit="91d120de497a", conflicts=["src/handler_token.go"])
        self.run.event("base.merged", base="main", commit="aaaaaaaaaaaa", conflicts=[])  # a clean one is not worth a line
        self.run.event("checks.unchanged", what="the CI checks", why="main fails this test too", label="ci-1")
        self.run.event("last_gates.passed", attempt=1, flaky=[
            {"gate": "e2e", "tests": ["a.spec.ts:340 › finishes"], "count": 1, "log": "/r/e2e.log"}])
        found = self.worth()
        self.assertIn("- `main` was merged in with conflicts in `src/handler_token.go`. The fixer resolved them in"
                      " 91d120d, and no review round read that merge.", found)
        self.assertEqual(found.count("was merged in with conflicts"), 1)
        self.assertIn("- The fixer changed nothing for the CI checks, finding its cause outside the change: main fails"
                      " this test too.", found)
        self.assertIn("- Flaky: the last gate `e2e` passed only on a rerun of `a.spec.ts:340 › finishes`.", found)
