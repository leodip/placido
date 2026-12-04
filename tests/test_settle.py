import json
import tempfile
import unittest
from pathlib import Path

from placido import config, followups, github, prbody, runlog, settle, summary
from tests.test_comments import PR, CommentsCase, sh
from tests.test_review import finding

DRAFT = """# Move the audit comment

Labels: `go`, `gone`
Left out because: it predates this change.
Searched: `gh issue list --search "audit comment"`: nothing.

The comment sits above the wrong branch.

Done when: it sits above the branch it describes.
"""


class Hub:
    """GitHub as settling sees it: on top of the comments stage's, labels and issues."""

    def __init__(self, base) -> None:
        self._base = base
        self.repo = "o/r"
        self.known = {"o/r": {"go", "bug"}, "o/tool": {"bug"}}
        self.filed: list[tuple[str, str, list[str], str]] = []
        self.fail_filing = False

    def __getattr__(self, name):
        return getattr(self._base, name)

    def labels(self, repo: str) -> set[str]:
        return self.known[repo]

    def file_issue(self, repo: str, title: str, labels: list[str], body: Path) -> str:
        if self.fail_filing:
            raise github.GitHubError("gh issue create: HTTP 502")
        self.filed.append((repo, title, labels, body.read_text()))
        return f"https://github.com/{repo}/issues/{460 + len(self.filed)}"


class SettleCase(CommentsCase):
    CONFIG = ""

    def setUp(self) -> None:
        super().setUp()
        cfg = self.tmp / "settle.toml"
        cfg.write_text("[review]\nfinal_rounds = 2\n" + self.CONFIG)
        self.settings = config.load(cfg)
        (self.run.path.parent / "followup-chi.md").unlink()
        self.hub = Hub(self.hub)

    def follow_up(self, key: str, title: str = "Move the audit comment", url: str = "") -> None:
        """A follow-up the review left, drafted in full."""

        items = [*((runlog.last_event(self.run.path, "review.followups") or {}).get("items", [])),
                 {"id": key, "title": title, "description": "what", "why": "it predates this change"}]
        self.run.event("review.followups", items=items)
        folder = followups.folder(self.run.path)
        folder.mkdir(exist_ok=True)
        (folder / f"{key}.md").write_text(DRAFT.replace("Move the audit comment", title))

    def issue(self, number: int) -> None:
        """The run worked on this issue of o/r."""

        record = {**runlog.read_record(self.run.path), "issue_number": number,
                  "issue_source": f"https://github.com/o/r/issues/{number}"}
        (self.run.path / "run.json").write_text(json.dumps(record))

    def judged(self, *entries: dict, findings: int = 0) -> None:
        self.runner.reviews.append({"findings": [finding(n, "minor") for n in range(1, findings + 1)],
                                    "items": list(entries)})

    def settle(self, outcome: str = "green") -> str:
        return settle.settle(self.ctx(), self.hub, 450, "placido/450-x", self.ci, outcome)

    def comment(self) -> str:
        return self.hub.bodies[self.events("followups.posted")[0]["url"]]


class CheckTest(unittest.TestCase):
    def check(self, data: dict, fix: bool = True) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "findings.json"
            path.write_text(json.dumps(data))
            items = [settle.Item(n, f"F{n}", followups.Draft("t", "b")) for n in (1, 2, 3)]
            return settle.check_items(path, items, fix)

    def test_every_follow_up_once_and_every_finding_from_one(self):
        good = {"findings": [finding(1, "minor")], "items": [
            {"item": 1, "verdict": "fix here", "why": "small and near", "finding": "R1-1"},
            {"item": 2, "verdict": "file", "why": "a design of its own", "repo": "o/tool"},
            {"item": 3, "verdict": "skip", "why": "done in a1b2c3d"},
        ]}
        self.assertEqual(self.check(good), [])
        bad = {"findings": [finding(1, "minor"), finding(2, "minor")], "followups": [{"id": "F1"}], "items": [
            {"item": 1, "verdict": "fix here", "why": "x", "finding": "R1-9"},
            {"item": 1, "verdict": "later", "why": "x"},
            {"item": 2, "verdict": "skip", "why": "", "finding": "R1-1", "repo": "o/tool"},
            {"item": 7, "verdict": "file", "why": "x"},
        ]}
        problems = self.check(bad)
        for part in ("'R1-9' is not in findings.json", "verdict 'later'", "needs a non-empty 'why'",
                     "has a finding, which only an item to fix here has", "'repo' goes with the verdict file only",
                     "has item 7", "item 1 needs exactly one entry, not 2", "item 3 needs exactly one entry, not 0",
                     "finding R1-1 comes from no item", 'leave "followups" empty'):
            self.assertTrue(any(part in p for p in problems), (part, problems))

    def test_a_pass_that_may_not_fix_takes_no_fix_here(self):
        data = {"findings": [finding(1, "minor")], "items": [
            {"item": 1, "verdict": "fix here", "why": "small", "finding": "R1-1"},
            {"item": 2, "verdict": "file", "why": "big"}, {"item": 3, "verdict": "skip", "why": "done"},
        ]}
        self.assertTrue(any("the passes that fix are spent" in p for p in self.check(data, fix=False)))

    def test_a_comment_left_out_by_placidos_rule_is_never_built_here(self):
        items = [settle.Item(1, "C3-R1-1", followups.Draft("t", "b", file_only=True)),
                 settle.Item(2, "F2", followups.Draft("t", "b"))]

        def check(entries: list[dict], findings: int) -> list[str]:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "findings.json"
                path.write_text(json.dumps({"findings": [finding(n, "minor") for n in range(1, findings + 1)],
                                            "items": entries}))
                return settle.check_items(path, items, True)

        built = check([{"item": 1, "verdict": "fix here", "why": "small", "finding": "R1-1"},
                       {"item": 2, "verdict": "fix here", "why": "small", "finding": "R1-2"}], 2)
        self.assertEqual([p for p in built if "cannot be fixed here" in p],
                         [f"items entry 1 (item 1) cannot be fixed here: {settle.FILE_ONLY} File it or skip it."])
        self.assertEqual(check([{"item": 1, "verdict": "skip", "why": "a form the tree never writes"},
                                {"item": 2, "verdict": "fix here", "why": "small", "finding": "R1-1"}], 1), [])


class SettleTest(SettleCase):
    def test_a_small_follow_up_is_built_verified_pushed_and_marked_fixed(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "fix here", "why": "one comment, in a file the change touched",
                     "finding": "R1-1"}, findings=1)
        self.runner.fixes = [{"answers": {"R1-1": "fixed"}, "change": "code"}]
        self.runner.reviews.append({"findings": [], "verdicts": [{"id": "R1-1", "verdict": "resolved"}]})
        self.assertEqual(self.settle(), "green")
        self.assertEqual(self.events("settle.decision")[0]["reason"],
                         "each follow-up built is verified once, a minor one too")
        # A minor finding's fix is verified all the same: nothing had reviewed that code.
        self.assertEqual([c[2] for c in self.runner.calls],
                         ["settle-1-review-1", "settle-1-fix-1", "settle-1-review-2"])
        self.assertIn("Placido-Follow-Ups: pass 1, round 1", sh(self.repo, "git", "log", "-1", "--format=%B"))
        head = sh(self.repo, "git", "rev-parse", "HEAD")
        outcome = self.events("settle.outcome")[0]
        self.assertEqual((outcome["outcome"], outcome["commit"], outcome["number"]), ("fixed", head, 1))
        self.assertEqual((self.hub.pushes, self.ci_calls), (1, 1))  # pushed, and CI awaited on it
        self.assertIn(f"### 1. Move the audit comment\n\n> **Fixed in this PR at {head[:7]}.** because.", self.comment())
        self.assertIn("Settled so far: 1 fixed in this pull request; each item says what became of it.", self.comment())
        self.assertEqual(self.hub.filed, [])
        self.assertEqual(self.events("settle.passed")[0]["fixed"], 1)
        self.assertIn(f"Settled: 1 fixed in this pull request ({head[:7]}).", prbody.build(self.run.path, []))
        self.assertIn(f"- 1. Move the audit comment: fixed in {head[:7]}", summary.write(self.run.path))

    def test_the_judge_and_the_fixer_are_told_what_follow_ups_are(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "fix here", "why": "small", "finding": "R1-1"}, findings=1)
        self.runner.fixes = [{"answers": {"R1-1": "fixed"}, "change": "code"}]
        self.runner.reviews.append({"findings": [], "verdicts": [{"id": "R1-1", "verdict": "resolved"}]})
        self.settle()
        judge, fixer, verify = self.runner.tasks
        self.assertIn("its section on\n settling follow-ups".replace("\n", ""), judge.replace("\n", ""))
        self.assertIn("**Verdicts:** fix here, file, or skip.", judge)
        items = (self.run.path / "settle" / "1" / "items.md").read_text()
        self.assertIn("## 1. Move the audit comment", items)
        self.assertIn("Done when: it sits above the branch it describes.", items)
        for task in (fixer, verify):
            self.assertIn("## These findings are follow-ups", task)
            self.assertIn(str(self.run.path / "settle" / "1" / "items.md"), task)

    def test_a_big_one_is_filed_with_the_labels_the_repository_has(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "a design of its own"})
        self.assertEqual(self.settle(), "green")
        (repo, title, labels, body), = self.hub.filed
        self.assertEqual((repo, title, labels), ("o/r", "Move the audit comment", ["go"]))  # `gone` is no label there
        self.assertTrue(body.rstrip().endswith(
            "Follow-up filed by Placido from pull request #450.\nLeft out because: it predates this change."), body)
        self.assertEqual(self.events("settle.filed")[0]["dropped"], ["gone"])
        self.assertIn("> **Filed as [#461](https://github.com/o/r/issues/461).**", self.comment())
        self.assertEqual((self.hub.pushes, self.ci_calls), (0, 0))  # no code changed, so nothing to wait for
        self.assertIn("Settled: 1 filed as [#461](https://github.com/o/r/issues/461).", prbody.build(self.run.path, []))

    def test_one_that_no_longer_applies_is_not_filed_and_says_why(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "skip", "why": "Done in a1b2c3d, which moved the comment"})
        self.settle()
        self.assertEqual(self.hub.filed, [])
        self.assertIn("> **Not filed: Done in a1b2c3d, which moved the comment.**", self.comment())

    def test_each_of_several_gets_its_own_outcome(self):
        for key, title in (("F1", "Move the audit comment"), ("F2", "Redesign the limiter"), ("F3", "Rename a test")):
            self.follow_up(key, title)
        self.judged({"item": 1, "verdict": "fix here", "why": "small", "finding": "R1-1"},
                    {"item": 2, "verdict": "file", "why": "a design of its own"},
                    {"item": 3, "verdict": "skip", "why": "covered by #12"}, findings=1)
        self.runner.fixes = [{"answers": {"R1-1": "fixed"}, "change": "code"}]
        self.runner.reviews.append({"findings": [], "verdicts": [{"id": "R1-1", "verdict": "resolved"}]})
        self.settle()
        self.assertEqual([e["outcome"] for e in self.events("settle.outcome")], ["fixed", "filed", "skipped"])
        self.assertIn("Settled so far: 1 fixed in this pull request, 1 filed as an issue, 1 not filed;", self.comment())
        self.assertEqual(settle.open_items(self.run.path), [])

    def test_a_follow_up_the_fixer_finds_too_big_is_filed_as_drafted(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "fix here", "why": "small", "finding": "R1-1"}, findings=1)
        self.runner.fixes = [{"answers": {"R1-1": "deferred"}, "change": None}]
        self.runner.reviews.append({"findings": [], "verdicts": [{"id": "R1-1", "verdict": "accepted-deferral"}]})
        self.settle()
        self.assertEqual(len(self.hub.filed), 1)
        self.assertEqual(self.events("settle.outcome")[0]["outcome"], "filed")
        self.assertEqual(self.events("settle.followups"), [])  # the item itself, not a new follow-up

    def test_one_for_another_repository_is_left_unless_the_project_allows_it(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "a defect in the tool", "repo": "o/tool"})
        self.settle()
        self.assertEqual(self.hub.filed, [])
        self.assertEqual(self.events("settle.outcome")[0]["outcome"], "left")
        self.assertIn("> Left for the maintainer: It belongs to o/tool, where placido does not file", self.comment())
        self.assertIn("placido · 450-x: follow-ups need your decision", self.herdr.notes)

    def test_filing_that_fails_leaves_the_item_for_the_user(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "big"})
        self.hub.fail_filing = True
        self.assertEqual(self.settle(), "green")
        self.assertEqual(self.events("settle.outcome")[0]["outcome"], "left")
        self.assertEqual(len(self.events("settle.file_failed")), 1)

    def test_an_edit_someone_made_to_the_comment_stays(self):
        self.follow_up("F1")
        url = self.post_follow_ups()
        self.hub.bodies[url] = self.hub.bodies[url].replace("## Follow-ups", "## Follow-ups\n\nA note by hand.")
        self.judged({"item": 1, "verdict": "skip", "why": "covered by #12"})
        self.settle()
        self.assertIn("A note by hand.", self.comment())
        self.assertIn("> **Not filed: covered by #12.**", self.comment())

    def test_the_review_thread_a_follow_up_came_from_is_answered(self):
        self.run.event("comments.followups", **{"pass": 1}, items=[
            {"id": "C1-R1-1", "title": "Tidy the helper", "description": "what", "why": "separate work",
             "url": f"{PR}#discussion_r101"}])
        self.judged({"item": 1, "verdict": "file", "why": "separate work"})
        self.settle()
        (comment_id, text), = self.hub.replies
        self.assertEqual((comment_id, text.strip()), (101, "Filed as https://github.com/o/r/issues/461."))
        self.assertIn("Raised in https://github.com/o/r/pull/450#discussion_r101.", self.hub.filed[0][3])

    def test_a_resumed_pass_files_and_marks_nothing_twice(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "big"})
        self.settle()
        edits = len(self.hub.edits)
        self.assertEqual(self.settle(), "green")
        self.assertEqual((len(self.hub.filed), len(self.hub.edits), len(self.events("settle.pass"))), (1, edits, 1))

    def test_a_pass_cut_off_after_its_judgment_goes_on_from_there(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "big"})
        self.hub.fail_filing = True
        self.settle()
        events = [e for e in runlog.read_events(self.run.path)
                  if e["event"] not in ("settle.outcome", "settle.passed", "settle.file_failed", "followups.marked")]
        (self.run.path / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
        self.hub.fail_filing = False
        self.settle()  # no judge is asked again: the runner's script is empty
        self.assertEqual(len(self.hub.filed), 1)
        self.assertEqual(self.events("settle.outcome")[0]["outcome"], "filed")

    def test_a_failed_pass_stops_the_delivery(self):
        self.follow_up("F1")
        self.runner.fail_review = True
        self.assertEqual(self.settle(), settle.FAILED)
        self.assertEqual(len(self.events("settle.pass_failed")), 1)

    def test_nothing_is_settled_on_red_ci_or_with_no_follow_ups(self):
        self.assertEqual(self.settle(), "green")
        self.follow_up("F1")
        self.assertEqual(self.settle("red"), "red")
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(settle.unsettled(self.ctx()), 1)


class SpentTest(SettleCase):
    CONFIG = "[followups]\npasses = 0\nrepos = [\"o/tool\"]\n"

    def test_a_pass_after_the_ones_that_fix_only_files_or_skips(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "a defect in the tool", "repo": "o/tool"})
        self.issue(440)  # another repository gets the issue and the pull request named in full
        self.settle()
        self.assertIn("**Verdicts:** file or skip only.", self.runner.tasks[0])
        self.assertIn("**Other repositories placido may file in:** o/tool", self.runner.tasks[0])
        (repo, _, labels, body), = self.hub.filed
        self.assertEqual((repo, labels), ("o/tool", []))
        self.assertIn(f"Follow-up of o/r#440, filed by Placido from pull request {PR}.\nLeft out because:", body)
        self.assertIn("> **Filed as [o/tool#461](https://github.com/o/tool/issues/461).**", self.comment())


class HeldTest(SettleCase):
    def test_the_judge_is_told_which_items_it_may_only_file_or_skip(self):
        # #995: a minor comment left out after the passes that fix review comments was
        # built here, pushed, and brought the next round of comments, twice.
        self.run.event("comments.followups", **{"pass": 3}, items=[
            {"id": "C3-R1-1", "title": "The lint misreads a loop", "description": "what", "why": "It is minor",
             "url": f"{PR}#discussion_r301", "file_only": True},
            {"id": "C3-R1-2", "title": "Stale comment", "description": "what", "why": "out of scope", "url": ""},
        ])
        self.judged({"item": 1, "verdict": "skip", "why": "a form the tree never writes"},
                    {"item": 2, "verdict": "file", "why": "a design of its own"})
        self.settle()
        self.assertIn("**Verdicts:** fix here, file, or skip.", self.runner.tasks[0])
        items = (self.run.path / "settle" / "1" / "items.md").read_text()
        one, two = items.split("## 2. ")
        self.assertIn(f"- **Verdicts:** file or skip only: {settle.FILE_ONLY}", one)
        self.assertNotIn("file or skip only", two)
        self.assertEqual([e["outcome"] for e in self.events("settle.outcome")], ["skipped", "filed"])


class OffTest(SettleCase):
    CONFIG = "[followups]\nsettle = false\n"

    def test_a_project_that_does_not_settle_keeps_its_drafts(self):
        self.follow_up("F1")
        self.assertEqual(self.settle(), "green")
        self.assertEqual((self.runner.calls, settle.unsettled(self.ctx())), ([], 0))


class MarkedTest(SettleCase):
    CONFIG = "[followups]\nlabel = \"follow-up\"\n"

    def test_a_filed_one_names_the_issue_it_came_from_and_gets_the_label(self):
        self.hub.known["o/r"].add("follow-up")
        self.issue(440)
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "a design of its own"})
        self.settle()
        (_, _, labels, body), = self.hub.filed
        self.assertEqual(labels, ["go", "follow-up"])
        self.assertTrue(body.rstrip().endswith(
            "Follow-up of #440, filed by Placido from pull request #450.\nLeft out because: it predates this change."), body)

    def test_a_repository_without_the_label_gets_the_issue_without_it(self):
        self.follow_up("F1")
        self.judged({"item": 1, "verdict": "file", "why": "a design of its own"})
        self.settle()
        self.assertEqual(self.hub.filed[0][2], ["go"])
        self.assertEqual(self.events("settle.filed")[0]["dropped"], ["gone", "follow-up"])
