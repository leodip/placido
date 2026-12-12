from placido import decide, github, merge, runlog, settle
from tests.test_comments import PR, thread
from tests.test_settle import SettleCase


def left_answer(comment: int, source: str = "T1", title: str = "Saves write back stale settings") -> dict:
    """A comment's answer as a pass logs it, when the pass left the comment for the user."""

    return {"source": source, "comment": comment, "url": f"{PR}#discussion_r{comment}", "author": "review-bot",
            "title": title, "outcome": "left", "text": "It predates the change; left for the maintainer."}


class MergeHub:
    """GitHub as merging sees it, on top of the settling stage's."""

    def __init__(self, base, head: str) -> None:
        self._base, self.head = base, head
        self.open, self.conflict = True, False
        self.lacking: int | Exception = 0  # commits of the base the head does not hold
        self.check_list = [{"name": "build", "bucket": "pass"}, {"name": "bot", "bucket": "skipping"}]
        self.merged: list[int] = []

    def __getattr__(self, name):
        return getattr(self._base, name)

    def is_open(self, number: int) -> bool:
        return self.open

    def conflicting(self, number: int) -> bool:
        return self.conflict

    def pr_head(self, number: int) -> str:
        return self.head

    def lacks(self, base: str, head: str = "HEAD") -> int:
        if isinstance(self.lacking, Exception):
            raise self.lacking
        return self.lacking

    def checks(self, number: int) -> list[dict]:
        return self.check_list

    def merge(self, number: int) -> None:
        self.merged.append(number)


class MergeTest(SettleCase):
    def setUp(self) -> None:
        super().setUp()
        self.run.event("github.pushed", branch="placido/450-x", commit="a" * 40)
        self.run.event("run.end", outcome="passed", ci="green", pr=PR)
        self.hub = MergeHub(self.hub, "a" * 40)

    def problems(self) -> list[str]:
        return merge.problems(self.run.path, self.settings, self.hub)

    def test_a_finished_pull_request_is_squash_merged(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(merge.merge(self.run, self.hub), PR)
        self.assertEqual(self.hub.merged, [450])
        self.assertEqual(self.events("pr.merged")[0]["url"], PR)

    def test_everything_in_the_way_is_named_at_once(self):
        self.hub.conflict = True
        self.hub.head = "b" * 40
        self.hub.check_list = [{"name": "build", "bucket": "fail"}, {"name": "data", "bucket": "pending"}]
        self.follow_up("F1")
        self.run.event("comments.settled", **{"pass": 1}, answers=[left_answer(301)])
        self.run.event("comments.passed", **{"pass": 1}, left=1)
        found = self.problems()
        for part in ("conflicts with its base", "holds commits the run did not push", "CI failed: build",
                     "CI still runs: data", "1 follow-up not settled", "1 review comment left for you"):
            self.assertTrue(any(part in p for p in found), (part, found))

    def test_a_pull_request_whose_base_moved_since_it_was_checked_still_merges(self):
        self.hub.lacking = 2  # another pull request was merged since CI ran on this one
        self.assertEqual(self.problems(), [])  # several merge in a row; the base's CI is read after the last
        self.hub.conflict = True  # only a conflict sends it back to the run
        self.assertEqual(self.problems(), ["pull request #450 conflicts with its base; `placido run` takes the base in"])

    def test_a_run_that_did_not_pass_or_is_at_work_again_is_not_merged(self):
        self.run.event("run.reopened", reason="pull request #450 conflicts with main")
        self.assertIn("the run has not ended", self.problems()[0])
        self.run.event("run.end", outcome="escalated", ci="green", pr=PR)
        self.assertIn("the run ended escalated, not passed", self.problems()[0])

    def test_a_follow_up_left_for_the_user_and_a_comment_nobody_answered_hold_it(self):
        self.run.event("settle.outcome", ident="F9", number=1, title="Tool defect", outcome="left")
        self.hub._base._base.threads = [thread(101)]
        self.settings = self.settings.__class__(**{**self.settings.__dict__,
                                                   "review_comments": self.settings.review_comments.__class__(("review-bot",))})
        found = self.problems()
        self.assertTrue(any("1 follow-up left for you: F1 Tool defect" in p for p in found), found)
        self.assertTrue(any("1 review comment not answered yet" in p for p in found), found)

    def test_a_comment_left_for_the_user_holds_it_until_a_pass_answers_it_under_their_decision(self):
        self.hub._base._base.threads = [thread(301, replies=("maintainer",))]  # left for them, and replied so
        self.settings = self.settings.__class__(**{**self.settings.__dict__,
                                                   "review_comments": self.settings.review_comments.__class__(("review-bot",))})
        self.run.event("comments.settled", **{"pass": 1}, answers=[left_answer(301)])
        self.run.event("comments.read", **{"pass": 1}, threads=[301], reviews=[])
        self.run.event("comments.passed", **{"pass": 1}, left=1)
        self.assertEqual(self.problems(), ["1 review comment left for you to decide: T1 Saves write back stale"
                                           f" settings. {merge.DECIDE}"])
        decide.record(self.run.path, "T1", "Track it in an issue of its own")
        self.assertEqual(self.problems(), ["1 review comment not answered yet; `placido run` answers them"])
        self.run.event("comments.settled", **{"pass": 2}, answers=[{**left_answer(301), "outcome": "follow-up"}])
        self.run.event("comments.read", **{"pass": 2}, threads=[301], reviews=[])
        self.assertEqual(self.problems(), [])

    def test_a_follow_up_left_for_the_user_is_settled_again_under_their_decision(self):
        self.follow_up("F1", title="Tool defect")
        self.run.event("settle.outcome", ident="F1", number=1, title="Tool defect", outcome="left",
                       text="It belongs to another repository.")
        self.assertIn("1 follow-up left for you: F1 Tool defect", self.problems()[0])
        with self.assertRaises(decide.DecideError):
            decide.record(self.run.path, "F2", "Skip it")
        self.assertIn("Recorded as D1", decide.record(self.run.path, "F1", "I filed it in the tool's repository"))
        self.assertEqual([i.ident for i in settle.open_items(self.run.path)], ["F1"])
        self.assertEqual(self.problems(), ["1 follow-up not settled; `placido run` settles them"])
        self.run.event("settle.outcome", ident="F1", number=1, title="Tool defect", outcome="skipped")
        self.assertEqual(self.problems(), [])

    def test_an_ended_run_reopens_for_a_comment_to_answer(self):
        self.settings = self.settings.__class__(**{**self.settings.__dict__,
                                                   "review_comments": self.settings.review_comments.__class__(("review-bot",))})
        self.assertEqual(github.unfinished(self.ctx(), self.hub), "")
        self.hub._base._base.threads = [thread(301)]  # a reviewer commented after the run ended
        self.assertEqual(github.unfinished(self.ctx(), self.hub),
                         f"1 review comment on pull request #450 is to answer ({PR}#discussion_r301)")

    def test_a_closed_or_merged_pull_request_is_not_merged(self):
        self.hub.open = False
        self.assertEqual(self.problems(), ["pull request #450 is not open"])
