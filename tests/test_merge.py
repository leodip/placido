from placido import github, merge, runlog
from tests.test_comments import PR, thread
from tests.test_settle import SettleCase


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
        self.run.event("comments.passed", **{"pass": 1}, left=1)
        found = self.problems()
        for part in ("conflicts with its base", "holds commits the run did not push", "CI failed: build",
                     "CI still runs: data", "1 follow-up not settled", "1 review comment left for you"):
            self.assertTrue(any(part in p for p in found), (part, found))

    def test_a_pull_request_checked_before_its_base_moved_is_not_merged(self):
        self.hub.lacking = 2  # another pull request was merged since CI ran on this one
        self.assertEqual(self.problems(), [
            "pull request #450 was checked without 2 commits main has gained since; `placido run` takes them in"
            " and checks it again"])
        self.hub.lacking = github.GitHubError("git fetch: no route")
        self.assertIn("cannot tell whether pull request #450 holds every commit of main", self.problems()[0])
        self.hub.lacking, self.hub.conflict = 2, True  # a conflict says it once
        self.assertEqual(len(self.problems()), 1)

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
        self.assertTrue(any("1 follow-up left for you: Tool defect" in p for p in found), found)
        self.assertTrue(any("1 review comment not answered yet" in p for p in found), found)

    def test_a_closed_or_merged_pull_request_is_not_merged(self):
        self.hub.open = False
        self.assertEqual(self.problems(), ["pull request #450 is not open"])
