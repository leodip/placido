import json
import tempfile
import unittest
from unittest import mock
from dataclasses import replace
from pathlib import Path

from placido import comments, config, followups, growth, review, runlog, settle
from tests.test_comments import BOT, PR, CommentsCase, thread
from tests.test_review import LoopTestCase, finding, sh
from tests.test_settle import SettleCase


def grow(case, lines: int, event: str) -> str:
    """Commit `lines` new lines in the worktree, logged as `event` with its commit."""

    path = case.repo / "greet.py"
    path.write_text(path.read_text() + "".join(f"# {event} {n}\n" for n in range(lines)))
    sh(case.repo, "git", "commit", "-qam", event)
    sha = sh(case.repo, "git", "rev-parse", "HEAD").strip()
    case.run.event(event, commit=sha)
    return sha


def sliced(case, lines: int = 4) -> None:
    """The run's base is the repository's first commit, and its one slice adds `lines`."""

    base = sh(case.repo, "git", "rev-parse", "HEAD").strip()
    record = {**runlog.read_record(case.run.path), "base_commit": base}
    (case.run.path / "run.json").write_text(json.dumps(record))
    grow(case, lines, "slice.committed")


class MeasureTest(LoopTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings = replace(self.settings, growth_limit=50, growth_floor=1)

    def test_the_fixes_after_the_slices_are_counted_against_the_slices(self):
        sliced(self)
        self.assertEqual((growth.planned(self.run.path, self.repo), growth.added(self.run.path, self.repo)), (4, 0))
        grow(self, 2, "review.committed")
        grow(self, 9, "checks.committed")  # making CI pass is not growth
        grow(self, 1, "settle.committed")
        self.assertEqual(growth.added(self.run.path, self.repo), 3)
        self.assertEqual(growth.over(self.run.path, self.repo, self.settings), {"slices": 4, "added": 3, "limit": 2})

    def test_the_floor_the_switch_and_a_run_with_no_slices(self):
        self.assertEqual(growth.over(self.run.path, self.repo, self.settings), {})  # nothing to measure against
        sliced(self)
        grow(self, 3, "comments.committed")
        self.assertTrue(growth.over(self.run.path, self.repo, self.settings))
        self.assertEqual(growth.over(self.run.path, self.repo, replace(self.settings, growth_floor=3)), {})
        self.assertEqual(growth.over(self.run.path, self.repo, replace(self.settings, growth_limit=0)), {})
        self.assertEqual(growth.limit(replace(self.settings, growth_floor=300), 2105), 1052)  # #995's slices

    def test_what_is_built_whatever_the_growth(self):
        self.assertTrue(growth.must_build(finding(1, "blocking")))
        self.assertTrue(growth.must_build(finding(1, "significant", security=True)))
        self.assertFalse(growth.must_build(finding(1, "significant")))
        self.assertFalse(growth.must_build(finding(1, "minor", security=True)))

    def test_the_defaults_and_the_project_s_own(self):
        self.assertEqual((config.load(None, {}).growth_limit, config.load(None, {}).growth_floor), (50, 300))
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "c.toml"
            cfg.write_text("[review]\ngrowth_limit = 0\ngrowth_floor = 80\n")
            loaded = config.load(cfg, {})
            self.assertEqual((loaded.growth_limit, loaded.growth_floor), (0, 80))
            self.assertRegex(config.describe(loaded, Path(tmp)), r"review.growth_limit +off")
            cfg.write_text("[review]\ngrowth_limit = 0.5\n")
            with self.assertRaisesRegex(config.ConfigError, "review.growth_limit: must be int"):
                config.load(cfg, {})


class LoopTest(LoopTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.loop.settings = replace(self.settings, growth_limit=50, growth_floor=1)
        sliced(self)
        grow(self, 3, "review.committed")  # an earlier round's fixes: past the limit of 2

    def test_past_the_limit_only_blocking_and_serious_security_findings_are_built(self):
        self.runner.reviews = [
            {"findings": [finding(1, "blocking"), finding(2, "significant"),
                          finding(3, "significant", security=True), finding(4, "minor")]},
            {"findings": [], "verdicts": [{"id": "R1-1", "verdict": "resolved"}, {"id": "R1-3", "verdict": "resolved"}]},
        ]
        self.runner.fixes = [{"answers": {"R1-1": "fixed", "R1-3": "fixed"}, "change": "code"}]
        account = self.loop()
        self.assertEqual(account.outcome, "passed")
        handed = json.loads((Path(account.rounds[0]["folder"]) / "open-findings.json").read_text())
        self.assertEqual([f["id"] for f in handed["findings"]], ["R1-1", "R1-3"])
        self.assertEqual([(f["id"], f["held"]) for f in account.followups], [("R1-2", True), ("R1-4", True)])
        self.assertTrue(account.followups[0]["why"].startswith(
            "The fixes made since the slices have changed 3 lines, past the 2 placido allows this change"
            " (50% of the 4 its slices changed, and at least 1)"), account.followups[0]["why"])
        self.assertEqual(self.decisions()[0], (1, "leave out", "the change outgrew its limit"))
        over = [e for e in runlog.read_events(self.run.path) if e["event"] == "growth.over"]
        self.assertEqual([(e["stage"], e["added"], e["limit"]) for e in over], [("review", 3, 2)])  # once a run
        items = review.followup_items(account)
        self.assertEqual([i.get("file_only") for i in items], [True, True])  # filed or skipped, never built

    def test_with_nothing_left_to_build_no_fixer_runs(self):
        self.runner.reviews = [{"findings": [finding(1, "significant"), finding(2, "minor")]}]
        account = self.loop()
        self.assertEqual([c[1] for c in self.runner.calls], ["review"])
        self.assertEqual([f["id"] for f in account.followups], ["R1-1", "R1-2"])

    def test_under_the_limit_everything_is_built_as_before(self):
        self.loop.settings = replace(self.loop.settings, growth_floor=300)
        self.runner.reviews = [{"findings": [finding(1, "minor")]}]
        self.runner.fixes = [{"answers": {"R1-1": "fixed"}, "change": "code"}]
        account = self.loop()
        self.assertEqual((account.followups, account.unverified), ([], ["R1-1"]))


class FollowUpsTest(SettleCase):
    def test_past_the_limit_follow_ups_are_filed_or_skipped(self):
        self.settings = replace(self.settings, growth_limit=50, growth_floor=1)
        sliced(self)
        grow(self, 3, "comments.committed")
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "a design of its own"})
        self.settle()
        task = self.runner.tasks[0]
        self.assertIn("**Verdicts:** file or skip only. The fixes made since the slices have changed 3 lines", task)
        self.assertIn("growth.over", [e["event"] for e in runlog.read_events(self.run.path)])
        self.assertIn("the change outgrew its limit", self.herdr.notes[-1])

    def test_a_fix_here_past_the_limit_is_sent_back_with_the_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "findings.json"
            path.write_text(json.dumps({"findings": [finding(1, "minor")], "items": [
                {"item": 1, "verdict": "fix here", "why": "small", "finding": "R1-1"}]}))
            items = [settle.Item(1, "F1", followups.Draft("t", "b"))]
            problems = settle.check_items(path, items, False, "The change outgrew its limit")
        self.assertIn("items entry 1 (item 1) cannot be fixed here: The change outgrew its limit. File it or skip it.",
                      problems)


class JudgeTest(CommentsCase):
    def test_the_comments_are_judged_on_their_own_role(self):
        self.settings = config.load(None, {"review": {"agent": "codex", "model": "gpt-6.2-sol", "effort": "xhigh"},
                                           "comments": {"agent": "claude", "model": "claude-opus-5-5", "effort": "xhigh"}})
        self.settings = replace(self.settings, review_comments=replace(self.settings.review_comments, accounts=(BOT,)))
        self.hub.threads = [thread(101), thread(102)]
        self.runner.reviews = [{"findings": [], "comments": [
            {"source": "T1", "title": "Rename x", "verdict": "not valid", "reply": "The glossary names it x."},
            {"source": "T2", "title": "Fold Unicode letters", "verdict": "not worth it",
             "reply": "The templates write ASCII attribute names only; teaching the guard Unicode would cost 200 lines."},
        ]}]
        self.answer()
        self.assertEqual(self.runner.models[0], ("comments", "claude-opus-5-5"))
        replies = dict(self.hub.replies)
        self.assertTrue(replies[102].startswith("Not changed. The templates write ASCII"), replies[102])
        passed = [e for e in runlog.read_events(self.run.path) if e["event"] == "comments.passed"]
        self.assertEqual((passed[0]["not-changed"], passed[0]["not-worth-it"]), (2, 1))

    def test_the_comments_role_follows_the_reviewer_unless_set(self):
        loaded = config.load(None, {"review": {"agent": "codex", "model": "gpt-6.2-sol", "effort": "xhigh"}})
        self.assertEqual(loaded.roles["comments"].agent, loaded.roles["review"].agent)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {"PLACIDO_USER_CONFIG": f"{tmp}/c.toml"}):
            row = next(r for r in config.models(None) if r["role"] == "comments")
        self.assertEqual(row["source"], "follows review")

    def test_a_reply_says_whether_it_is_not_valid_or_not_worth_it(self):
        found = [comments.Comment("T1", 1, BOT, "", ""), comments.Comment("T2", 2, BOT, "", "")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "findings.json"
            path.write_text(json.dumps({"findings": [finding(1, "minor")], "comments": [
                {"source": "T1", "title": "a", "verdict": "maybe", "reply": "why"},
                {"source": "T2", "title": "b", "verdict": "not worth it", "finding": "R1-1"},
            ]}))
            problems = comments.check_comments(path, found)
        self.assertEqual(sum("'verdict' goes with a reply only, as not valid or not worth it" in p for p in problems), 2)


if __name__ == "__main__":
    unittest.main()
