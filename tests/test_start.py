import os
import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from placido import cli, doctor, runlog, start, status
from placido import herdr as herdr_module
from placido.herdr import Herdr, HerdrError
from placido.proc import Result


def sh(cwd: Path, *argv: str) -> str:
    return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(root: Path, setup: str = "touch setup-ran", base: str = "main") -> Path:
    repo = root / "proj"
    (repo / "issues").mkdir(parents=True)
    (repo / ".placido").mkdir()
    (repo / ".placido" / "config.toml").write_text(f'[project]\nbase = "{base}"\nsetup = "{setup}"\n')
    (repo / "issues" / "01-shout-flag.md").write_text("# Shout\n")
    (repo / "issues" / "02-many-names.md").write_text("# Many\n")
    (repo / ".gitignore").write_text("setup-ran\n")
    sh(repo, "git", "init", "-q", "-b", "main")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    return repo


class FakeHerdr:
    """Answers herdr commands like the real CLI; worktree create makes a real git worktree."""

    def __init__(self, worktrees: Path) -> None:
        self.worktrees = worktrees
        herdr_module.WORKTREES[0] = worktrees  # where placido makes the checkouts
        self.made = 1  # workspaces made so far, numbered on from w2
        self.calls: list[list[str]] = []
        self.fail: dict[str, Result] = {}
        self.fail_once: dict[str, Result] = {}  # failed the first time only
        self.statuses: list[str] = []  # each status placido kept for the run, in order
        self.workspaces: list[dict] = []  # what `workspace list` answers

    def __call__(self, argv: list[str], timeout: float | None = None) -> Result:
        self.calls.append(argv)
        command = " ".join(argv[1:3])
        if command in self.fail_once:
            return self.fail_once.pop(command)
        if command in self.fail:
            return self.fail[command]
        if command == "tab create":
            return Result(0, json.dumps({"result": {"root_pane": {"pane_id": "w2:p9"}}}))
        if argv[0] == "git":  # placido makes and removes the checkout itself
            done = subprocess.run(argv, capture_output=True, text=True)
            if done.returncode == 0 and argv[3:5] == ["worktree", "add"]:
                self.last_worktree = Path(argv[-2])
            return Result(done.returncode, (done.stdout + done.stderr).strip())
        if command == "workspace create":
            self.made += 1
            name = f"w{self.made}"
            return Result(0, json.dumps({"result": {
                "workspace": {"workspace_id": name}, "tab": {"tab_id": f"{name}:t1"},
                "root_pane": {"pane_id": f"{name}:p1"},
            }}))
        if command in ("workspace report-metadata",):
            return Result(0, "")
        if command == "pane get":
            return Result(0, json.dumps({"result": {"pane": {"pane_id": argv[3], "tab_id": argv[3].split(":")[0] + ":t1"}}}))
        if command == "workspace list":
            return Result(0, json.dumps({"result": {"type": "workspace_list", "workspaces": self.workspaces}}))
        return Result(0, json.dumps({"result": {"type": "ok"}}))

    def tokens(self) -> list[str]:
        return [f"placido={value}" for value in self.statuses]


class StartTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.runs = self.tmp / "runs"
        (self.tmp / "worktrees").mkdir()
        self.fake = FakeHerdr(self.tmp / "worktrees")
        # The suite may run in a Herdr pane, whose id would decide where a run goes on.
        outside = mock.patch.dict(os.environ, {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}, clear=True)
        outside.start()
        self.addCleanup(outside.stop)
        patch = mock.patch.object(doctor, "tool_versions", return_value={"herdr": "0.9.3"})
        patch.start()
        self.addCleanup(patch.stop)
        shown = mock.patch.object(status, "show", side_effect=lambda run_dir, value: self.fake.statuses.append(value))
        shown.start()
        self.addCleanup(shown.stop)

    def start(self, arg: str, repo: Path, cwd: Path | None = None, gh=None, hand_off: bool = False) -> runlog.Run:
        return start.start(
            arg, cwd or repo, herdr=Herdr(self.fake), runs_root=self.runs, gh=gh or self.no_gh, hand_off=hand_off,
        )

    @staticmethod
    def no_gh(argv: list[str]) -> Result:
        raise AssertionError(f"unexpected gh call: {argv}")

    def events(self, run_path: Path) -> list[str]:
        return [event["event"] for event in runlog.read_events(run_path)]


class StartTest(StartTestCase):
    def test_creates_the_worktree_runs_setup_and_logs_it_all(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        self.assertEqual(run.path.parent, self.runs / "proj" / "01-shout-flag")
        self.assertEqual(
            self.events(run.path),
            ["run.start", "worktree.created", "setup.start", "setup.end", "run.ready", "workspace.focused",
             "spec.launched"],
        )
        worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"
        self.assertTrue((worktree / "setup-ran").exists(), "setup runs inside the worktree")
        self.assertFalse((repo / "setup-ran").exists())
        self.assertEqual(sh(worktree, "git", "branch", "--show-current"), "placido/01-shout-flag")
        self.assertEqual(self.fake.tokens(), ["placido=working · setting up", "placido=ready · run placido spec"])

    def test_run_json_records_where_the_run_starts(self):
        repo = make_repo(self.tmp)
        run = self.start("01-shout-flag", repo)
        record = json.loads((run.path / "run.json").read_text())
        self.assertEqual(record["base"], "main")
        self.assertEqual(record["base_commit"], sh(repo, "git", "rev-parse", "HEAD"))
        self.assertEqual(record["branch"], "placido/01-shout-flag")
        self.assertEqual(record["repo"], str(repo))
        self.assertEqual(record["config"], str(repo / ".placido" / "config.toml"))
        self.assertEqual(record["versions"], {"herdr": "0.9.3"})

    def test_worktree_event_names_the_workspace(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        created = next(e for e in runlog.read_events(run.path) if e["event"] == "worktree.created")
        self.assertEqual(created["workspace"], "w2")
        self.assertEqual(created["pane"], "w2:p1")
        self.assertEqual(created["branch"], "placido/01-shout-flag")

    def test_the_issue_text_is_saved_in_the_run(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        self.assertEqual((run.path / "issue.md").read_text(), "# Shout\n")
        record = json.loads((run.path / "run.json").read_text())
        self.assertEqual(record["issue_title"], "Shout")
        self.assertEqual(record["issue_source"], str(repo / "issues" / "01-shout-flag.md"))

    def test_github_issue_from_the_origin_remote(self):
        repo = make_repo(self.tmp)
        sh(repo, "git", "remote", "add", "origin", "git@github.com:leodip/goiabada.git")
        calls = []

        def gh(argv: list[str]) -> Result:
            calls.append(argv)
            return Result(0, json.dumps({
                "number": 439, "title": "Rate limiter split", "body": "Do it.", "labels": [],
                "state": "OPEN", "url": "https://github.com/leodip/goiabada/issues/439", "comments": [],
            }))

        run = self.start("439", repo, gh=gh)
        self.assertEqual(run.path.parent.name, "439-rate-limiter-split")
        self.assertEqual(calls[0][3:6], ["439", "--repo", "leodip/goiabada"])
        self.assertIn("Do it.", (run.path / "issue.md").read_text())
        worktree = self.tmp / "worktrees" / "proj" / "placido-439-rate-limiter-split"
        self.assertEqual(sh(worktree, "git", "branch", "--show-current"), "placido/439-rate-limiter-split")
        first = next(runlog.read_events(run.path))
        self.assertEqual(first["source"], "https://github.com/leodip/goiabada/issues/439")

    def test_project_root_from_inside_a_worktree(self):
        repo = make_repo(self.tmp)
        self.start("01", repo)
        worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"
        self.assertEqual(start.project_root(worktree), repo)
        self.assertEqual(start.project_root(repo / "issues"), repo)

    def test_works_from_a_subfolder(self):
        repo = make_repo(self.tmp)
        run = self.start("02", repo, cwd=repo / "issues")
        self.assertEqual(run.path.parent.name, "02-many-names")

    def test_the_issue_gets_a_checkout_and_a_workspace_of_its_own_named_for_it(self):
        repo = make_repo(self.tmp)
        self.start("01", repo)
        path = str(self.tmp / "worktrees" / "proj" / "placido-01-shout-flag")
        self.assertIn(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "placido/01-shout-flag", path, "main"],
                      self.fake.calls)
        # A workspace of Herdr's own, at the top of the sidebar: never `herdr worktree`, which
        # Herdr lists under the repository's workspace.
        self.assertIn(["herdr", "workspace", "create", "--cwd", path, "--label", "01-shout-flag", "--no-focus"],
                      self.fake.calls)
        self.assertIn(["herdr", "tab", "rename", "w2:t1", "placido"], self.fake.calls)  # its first tab: placido's shell
        self.assertFalse(any(argv[:2] == ["herdr", "worktree"] for argv in self.fake.calls))

    def test_a_numbered_issue_is_labelled_with_the_project_and_its_number(self):
        self.assertEqual(start.workspace_label("goiabada", "908-keep-2fa-refusals-out-wrong", 908), "goiabada #908")
        self.assertEqual(start.workspace_label("proj", "01-shout-flag", None), "01-shout-flag")

    def test_no_setup_command_skips_setup(self):
        repo = make_repo(self.tmp, setup="")
        run = self.start("01", repo)
        self.assertEqual(self.events(run.path), ["run.start", "worktree.created", "run.ready", "workspace.focused", "spec.launched"])
        self.assertEqual(self.fake.tokens(), ["placido=ready · run placido spec"])


class FocusTest(StartTestCase):
    """Once setup is done, Herdr switches the user to the issue's workspace, and
    placido says where the worktree is and what comes next."""

    def test_the_new_workspace_is_focused_after_setup(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        calls = [argv[1:4] for argv in self.fake.calls]
        self.assertEqual(calls[-2], ["workspace", "focus", "w2"])
        self.assertLess(self.events(run.path).index("run.ready"), self.events(run.path).index("workspace.focused"))

    def test_the_interview_starts_in_the_issue_pane(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        self.assertEqual(self.fake.calls[-1][1:], ["pane", "run", "w2:p1", "placido spec"])
        self.assertEqual(runlog.last_event(run.path, "spec.launched")["pane"], "w2:p1")
        worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"
        self.assertEqual(
            start.next_steps(run),
            f"Herdr has switched to the issue's workspace, placido spec is starting in the worktree ({worktree}).\n",
        )

    def test_when_the_interview_cannot_start_it_says_what_to_type(self):
        repo = make_repo(self.tmp)
        self.fake.fail["pane run"] = Result(1, '{"error":{"code":"pane_not_found","message":"gone"}}')
        run = self.start("01", repo)
        self.assertIn("herdr.warning", self.events(run.path))
        self.assertNotIn("spec.launched", self.events(run.path))
        text = start.next_steps(run)
        self.assertIn("Herdr has switched to the issue's workspace", text)
        self.assertIn(f"  cd {self.tmp / 'worktrees' / 'proj' / 'placido-01-shout-flag'}\n  placido spec\n", text)

    def test_a_failed_setup_starts_no_interview(self):
        repo = make_repo(self.tmp, setup="exit 3")
        with self.assertRaises(start.StartError):
            self.start("01", repo)
        self.assertNotIn(["pane", "run"], [argv[1:3] for argv in self.fake.calls])

    def test_a_failed_setup_does_not_move_the_user(self):
        repo = make_repo(self.tmp, setup="exit 3")
        with self.assertRaises(start.StartError):
            self.start("01", repo)
        self.assertNotIn(["workspace", "focus"], [argv[1:3] for argv in self.fake.calls])

    def test_focus_failing_is_only_a_warning(self):
        repo = make_repo(self.tmp)
        self.fake.fail["workspace focus"] = Result(1, '{"error":{"code":"workspace_not_found","message":"gone"}}')
        run = self.start("01", repo)
        self.assertIn("herdr.warning", self.events(run.path))
        self.assertIn("In the issue's workspace in Herdr, placido spec is starting", start.next_steps(run))
        self.fake.fail["pane run"] = Result(1, '{"error":{"code":"pane_not_found","message":"gone"}}')
        unlaunched = self.start("02", repo)
        self.assertIn("The issue's workspace in Herdr has a pane in the worktree.", start.next_steps(unlaunched))

    def test_a_sealed_agreement_means_run_next(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        with mock.patch.object(start.spec, "sealed", return_value=True):
            self.assertTrue(start.next_steps(run).endswith("placido run\n"))


class ReopenTest(StartTestCase):
    """An issue's workspace closed from Herdr's sidebar is reopened on its worktree, so
    the next step has somewhere to open its tab (#404)."""

    def test_a_closed_workspace_is_reopened_and_recorded(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        self.fake.fail["workspace get"] = Result(
            1, '{"error":{"code":"workspace_not_found","message":"workspace w2 not found"}}')
        created = start.ensure_workspace(run.path, Herdr(self.fake))
        self.assertEqual((created["workspace"], created["pane"], created["was"]), ("w3", "w3:p1", "w2"))
        self.assertTrue(created["reopened"])
        opened = [argv for argv in self.fake.calls if argv[1:3] == ["workspace", "create"]][-1]
        self.assertEqual(opened[opened.index("--cwd") + 1], str(self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"))
        self.assertEqual(opened[opened.index("--label") + 1], "01-shout-flag")
        self.assertIn(["herdr", "tab", "rename", "w3:t1", "placido"], self.fake.calls)
        self.assertEqual(start.select_run(repo, self.runs), run.path)  # still the active run

    def test_an_open_workspace_is_left_alone(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        self.assertEqual(start.ensure_workspace(run.path, Herdr(self.fake))["workspace"], "w2")
        self.assertFalse(any(argv[1:3] == ["worktree", "open"] for argv in self.fake.calls))

    def test_other_herdr_errors_are_not_hidden(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        self.fake.fail["workspace get"] = Result(1, '{"error":{"code":"server_down","message":"no server"}}')
        with self.assertRaises(HerdrError):
            start.ensure_workspace(run.path, Herdr(self.fake))


class EnvTest(StartTestCase):
    def test_setup_sees_the_run_variables(self):
        repo = make_repo(self.tmp, setup="env | grep ^PLACIDO_ | grep -v ^PLACIDO_USER_CONFIG= | sort > vars.txt")
        (repo / ".gitignore").write_text("setup-ran\nvars.txt\n")
        sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "ignore")
        run = self.start("01", repo)
        worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"
        self.assertEqual(
            (worktree / "vars.txt").read_text().splitlines(),
            [
                "PLACIDO_ISSUE=01-shout-flag",
                "PLACIDO_ISSUE_NUMBER=",
                "PLACIDO_NAME=proj-01-shout-flag",
                f"PLACIDO_REPO={repo}",
                f"PLACIDO_RUN_DIR={run.path}",
                f"PLACIDO_WORKTREE={worktree}",
            ],
        )
        self.assertEqual(start.env_of(run.path)["PLACIDO_WORKTREE"], str(worktree))
        self.assertEqual(start.env_of(run.path)["PLACIDO_REPO"], str(repo))

    def test_github_issue_name_uses_the_number(self):
        env = start.run_env("Goiabada", "439-rate-limiter", 439, Path("/w"), Path("/r"), Path("/g"))
        self.assertEqual(env["PLACIDO_NAME"], "goiabada-439")
        self.assertEqual(env["PLACIDO_ISSUE_NUMBER"], "439")


class SetupFailureTest(StartTestCase):
    def test_failed_setup_ends_the_run_and_notifies(self):
        repo = make_repo(self.tmp, setup="echo broken; exit 3")
        with self.assertRaisesRegex(start.StartError, "setup failed with exit 3"):
            self.start("01", repo)
        (run,) = (self.runs / "proj" / "01-shout-flag").iterdir()
        self.assertEqual(
            self.events(run), ["run.start", "worktree.created", "setup.start", "setup.end", "run.end"]
        )
        self.assertEqual(runlog.outcome(run), "failed")
        self.assertEqual((run / "setup.log").read_text(), "broken\n")
        self.assertEqual(self.fake.tokens()[-1], "placido=stopped · setup failed")
        self.assertTrue(any(argv[1:3] == ["notification", "show"] for argv in self.fake.calls))


class SetupRetryTest(StartTestCase):
    """A failed setup is fixed on the base, then `placido start` again retries it in
    the same worktree (first seen on Goiabada: a setup script committed without its
    executable bit)."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = make_repo(self.tmp, setup="test -f fixed")
        self.worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"
        with self.assertRaisesRegex(start.StartError, "run `placido start 01` again"):
            self.start("01", self.repo)
        (self.failed,) = (self.runs / "proj" / "01-shout-flag").iterdir()
        os.utime(self.failed / "run.json", (1, 1))  # started before the retry

    def fix_on_main(self) -> str:
        (self.repo / "fixed").write_text("")
        sh(self.repo, "git", "add", "fixed")
        sh(self.repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "fix setup")
        return sh(self.repo, "git", "rev-parse", "HEAD")

    def test_retries_setup_in_the_same_worktree_brought_up_to_the_base(self):
        fixed = self.fix_on_main()
        creates = sum(argv[3:5] == ["worktree", "add"] for argv in self.fake.calls)
        run = self.start("01", self.repo)
        self.assertEqual(sum(argv[3:5] == ["worktree", "add"] for argv in self.fake.calls), creates)
        self.assertEqual(
            self.events(run.path),
            ["run.start", "worktree.created", "setup.start", "setup.end", "run.ready", "workspace.focused",
             "spec.launched"],
        )
        self.assertEqual(runlog.last_event(run.path, "run.start")["retry_of"], f"01-shout-flag/{self.failed.name}")
        created = runlog.last_event(run.path, "worktree.created")
        self.assertTrue(created["reused"])
        self.assertEqual((created["path"], created["workspace"]), (str(self.worktree), "w2"))
        self.assertEqual(sh(self.worktree, "git", "rev-parse", "HEAD"), fixed)
        self.assertEqual(runlog.read_record(run.path)["base_commit"], fixed)
        self.assertEqual(start.select_run(self.repo, self.runs), run.path)
        self.assertEqual(start.select_run(self.worktree, self.runs), run.path)

    def test_a_fix_made_in_the_worktree_itself_also_works(self):
        (self.worktree / "fixed").write_text("")
        run = self.start("01", self.repo)
        self.assertIn("run.ready", self.events(run.path))

    def test_failing_again_can_be_retried_again(self):
        with self.assertRaisesRegex(start.StartError, "setup failed"):
            self.start("01", self.repo)
        for folder in (self.runs / "proj" / "01-shout-flag").iterdir():
            os.utime(folder / "run.json", (1, 1))
        self.fix_on_main()
        run = self.start("01", self.repo)
        self.assertIn("run.ready", self.events(run.path))

    def test_commits_on_the_branch_mean_something_else_happened(self):
        (self.worktree / "work.txt").write_text("")
        sh(self.worktree, "git", "add", "work.txt")
        sh(self.worktree, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "work")
        with self.assertRaisesRegex(start.StartError, "already exists: `placido run` resumes"):
            self.start("01", self.repo)

    def test_a_closed_run_is_not_retried(self):
        runlog.Run(self.failed).event("run.closed")
        with self.assertRaisesRegex(start.StartError, "already exists"):
            self.start("01", self.repo)

    def test_a_branch_whose_setup_passed_is_not_retried(self):
        repo = make_repo(self.tmp / "other")
        self.start("02", repo)
        with self.assertRaisesRegex(start.StartError, "`placido close 02` ends one"):
            self.start("02", repo)

    def test_a_failed_setup_is_closable_but_not_active(self):
        self.assertEqual(runlog.active_runs(self.runs, "proj", str(self.repo)), [])
        self.assertEqual(start.find_run(self.repo, self.runs, "01", unready=True), self.failed)
        self.assertEqual(start.select_run(self.repo, self.runs, unready=True), self.failed)


class RefusalTest(StartTestCase):
    def test_not_a_git_repository(self):
        with self.assertRaisesRegex(start.StartError, "not inside a git repository"):
            self.start("01", self.tmp)

    def test_unknown_issue(self):
        repo = make_repo(self.tmp)
        with self.assertRaisesRegex(start.StartError, "no issue '9'"):
            self.start("9", repo)

    def test_ambiguous_issue(self):
        repo = make_repo(self.tmp)
        with self.assertRaisesRegex(start.StartError, "ambiguous: 01-shout-flag, 02-many-names"):
            self.start("0", repo)

    def test_existing_branch_is_refused_before_any_run_folder(self):
        repo = make_repo(self.tmp)
        sh(repo, "git", "branch", "placido/01-shout-flag")
        with self.assertRaisesRegex(start.StartError, "already exists"):
            self.start("01", repo)
        self.assertFalse(self.runs.exists())

    def test_missing_base(self):
        repo = make_repo(self.tmp, base="develop")
        with self.assertRaisesRegex(start.StartError, "base 'develop' is not a commit"):
            self.start("01", repo)

    def test_herdr_failure_ends_the_run(self):
        repo = make_repo(self.tmp)
        self.fake.fail["workspace create"] = Result(
            1, '{"error":{"code":"server_unavailable","message":"no Herdr server"}}'
        )
        with self.assertRaisesRegex(start.StartError, "no Herdr server"):
            self.start("01", repo)
        (run,) = (self.runs / "proj" / "01-shout-flag").iterdir()
        self.assertEqual(self.events(run), ["run.start", "worktree.failed", "run.end"])
        # With no workspace there is no run: the checkout and its branch are taken away again.
        self.assertFalse((self.tmp / "worktrees" / "proj" / "placido-01-shout-flag").exists())
        self.assertEqual(sh(repo, "git", "branch", "--list", "placido/01-shout-flag"), "")


class SelectRunTest(StartTestCase):
    """Several issues in flight at once: each command must act on the right one."""

    def test_one_run_is_found_from_anywhere(self):
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"
        self.assertEqual(start.select_run(repo, self.runs), run.path)
        self.assertEqual(start.select_run(worktree, self.runs), run.path)

    def test_each_worktree_selects_its_own_run(self):
        repo = make_repo(self.tmp)
        first = self.start("01", repo)
        second = self.start("02", repo)
        trees = self.tmp / "worktrees"
        self.assertEqual(start.select_run(trees / "proj" / "placido-01-shout-flag", self.runs), first.path)
        self.assertEqual(start.select_run(trees / "proj" / "placido-02-many-names", self.runs), second.path)

    def test_the_main_checkout_refuses_to_guess(self):
        repo = make_repo(self.tmp)
        self.start("01", repo)
        self.start("02", repo)
        with self.assertRaisesRegex(start.StartError, "2 issues are in progress") as caught:
            start.select_run(repo, self.runs)
        self.assertIn("01-shout-flag: cd ", str(caught.exception))
        self.assertIn("02-many-names: cd ", str(caught.exception))

    def test_closed_runs_do_not_count(self):
        repo = make_repo(self.tmp)
        first = self.start("01", repo)
        second = self.start("02", repo)
        first.event("run.closed")
        self.assertEqual(start.select_run(repo, self.runs), second.path)

    def test_an_ended_run_stays_selectable_until_closed(self):
        # Its branch may still be tried, reviewed again, or cleaned up with placido close.
        repo = make_repo(self.tmp)
        run = self.start("01", repo)
        run.event("run.end", outcome="passed")
        self.assertEqual(start.select_run(repo, self.runs), run.path)

    def test_a_run_whose_worktree_is_gone_does_not_count(self):
        repo = make_repo(self.tmp)
        self.start("01", repo)
        second = self.start("02", repo)
        sh(repo, "git", "worktree", "remove", "--force",
           str(self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"))
        self.assertEqual(start.select_run(repo, self.runs), second.path)

    def test_a_newer_run_takes_over_the_same_worktree(self):
        # The repository was rebuilt and the issue started again at the same path:
        # only the newer run can still act there.
        repo = make_repo(self.tmp)
        old = self.start("01", repo)
        worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"
        sh(repo, "git", "worktree", "remove", "--force", str(worktree))
        sh(repo, "git", "branch", "-D", "placido/01-shout-flag")
        os.utime(old.path / "run.json", (1, 1))  # started long ago
        new = self.start("01", repo)
        self.assertEqual(start.select_run(repo, self.runs), new.path)
        self.assertEqual(start.select_run(worktree, self.runs), new.path)

    def test_a_worktree_without_a_run(self):
        repo = make_repo(self.tmp)
        sh(repo, "git", "worktree", "add", "-q", "-b", "other", str(self.tmp / "other"))
        with self.assertRaisesRegex(start.StartError, "no active placido run uses this worktree"):
            start.select_run(self.tmp / "other", self.runs)


class PastRunTest(StartTestCase):
    """placido retro looks back on a run, which is often closed by then."""

    def test_with_none_active_the_newest_closed_run(self):
        repo = make_repo(self.tmp)
        self.start("01", repo).event("run.closed")
        second = self.start("02", repo)
        second.event("run.closed")
        with self.assertRaisesRegex(start.StartError, "no active run"):
            start.select_run(repo, self.runs)
        self.assertEqual(start.past_run(repo, self.runs), second.path)

    def test_an_active_run_comes_before_a_newer_closed_one(self):
        repo = make_repo(self.tmp)
        first = self.start("01", repo)
        self.start("02", repo).event("run.closed")
        self.assertEqual(start.past_run(repo, self.runs), first.path)

    def test_an_issue_by_prefix_closed_or_not(self):
        repo = make_repo(self.tmp)
        first = self.start("01", repo)
        first.event("run.closed")
        second = self.start("02", repo)
        self.assertEqual(start.past_run(repo, self.runs, "01"), first.path)
        self.assertEqual(start.past_run(repo, self.runs, "02-many-names"), second.path)
        with self.assertRaisesRegex(start.StartError, "ambiguous: 01-shout-flag, 02-many-names"):
            start.past_run(repo, self.runs, "0")
        with self.assertRaisesRegex(start.StartError, "no run of proj matches '9'"):
            start.past_run(repo, self.runs, "9")

    def test_a_contributor_review_is_left_out(self):
        repo = make_repo(self.tmp)
        with self.assertRaisesRegex(start.StartError, "no run of proj yet"):
            start.past_run(repo, self.runs)
        run = self.start("01", repo)
        run.event("run.closed")
        review = self.runs / "proj" / "pr-7" / "2099-01-01T000000"
        review.mkdir(parents=True)
        (review / "run.json").write_text(json.dumps({"kind": "pr", "repo": str(repo)}))
        self.assertEqual(start.past_run(repo, self.runs), run.path)
        with self.assertRaisesRegex(start.StartError, "no run of proj matches 'pr'"):
            start.past_run(repo, self.runs, "pr")

    def test_the_last_finished_runs_closed_or_not(self):
        repo = make_repo(self.tmp)
        with self.assertRaisesRegex(start.StartError, "no finished run of proj yet"):
            start.last_runs(repo, self.runs, 3)

        def made(issue: str, record: dict, *events: str, age: int) -> Path:
            path = self.runs / "proj" / issue / "2026-01-01T000000"
            path.mkdir(parents=True)
            (path / "run.json").write_text(json.dumps({"repo": str(repo), **record}))
            (path / "events.jsonl").write_text("".join(json.dumps({"event": e}) + "\n" for e in events))
            os.utime(path / "run.json", (age, age))
            return path

        closed = made("05-old", {}, "run.ready", "run.end", "run.closed", age=1000)
        made("06-setup", {}, "run.end", age=2000)  # its setup failed
        made("pr-7", {"kind": "pr"}, "run.ready", "run.end", age=3000)
        ended = self.start("01", repo)
        ended.event("run.end", outcome="passed")
        self.start("02", repo)  # still going
        self.assertEqual(start.last_runs(repo, self.runs, 5), [ended.path, closed])
        self.assertEqual(start.last_runs(repo, self.runs, 1), [ended.path])

    def test_projects_sharing_a_folder_name_do_not_mix(self):
        repo = make_repo(self.tmp)
        self.start("01", repo)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        other = make_repo(elsewhere)  # also called "proj", in another place
        with self.assertRaisesRegex(start.StartError, "no active run for proj"):
            start.select_run(other, self.runs)


class RealHerdrGuardTest(unittest.TestCase):
    def test_the_suite_never_reaches_the_real_herdr(self):
        # tests/__init__.py makes every Herdr built without a runner refuse to run.
        with self.assertRaisesRegex(AssertionError, "a test reached the real herdr: herdr workspace list"):
            Herdr().call("workspace", "list")


class HerdrCallTest(unittest.TestCase):
    def herdr(self, result: Result) -> Herdr:
        return Herdr(lambda argv, timeout=None: result)

    def test_returns_the_result(self):
        self.assertEqual(self.herdr(Result(0, '{"result":{"a":1}}')).call("x", "y"), {"a": 1})

    def test_silent_success(self):
        self.assertEqual(self.herdr(Result(0, "")).call("x", "y"), {})

    def test_json_error(self):
        with self.assertRaisesRegex(HerdrError, "herdr x y: boom"):
            self.herdr(Result(1, '{"error":{"message":"boom"}}')).call("x", "y")

    def test_unreadable_failure(self):
        with self.assertRaisesRegex(HerdrError, "herdr x y: herdr: not found"):
            self.herdr(Result(127, "herdr: not found")).call("x", "y")

    def test_warning_lines_before_the_json_are_skipped(self):
        herdr = self.herdr(Result(0, 'warning: something\n{"result":{"ok":true}}'))
        self.assertEqual(herdr.call("x", "y"), {"ok": True})

    def test_a_workspace_that_will_not_close_is_told_apart_from_a_checkout_git_keeps(self):
        answers = [Result(0, ""), Result(1, '{"error":{"code":"busy","message":"a pane is busy"}}')]
        herdr = Herdr(lambda argv, timeout=None: answers.pop(0))
        with self.assertRaises(HerdrError) as caught:
            herdr.remove_worktree("w9", Path("/r"), Path("/w/p"))
        self.assertEqual(caught.exception.code, "workspace_not_closed")
        dirty = Herdr(lambda argv, timeout=None: Result(128, "fatal: '/w/p' contains modified or untracked files, use --force to delete it"))
        with self.assertRaises(HerdrError) as caught:
            dirty.remove_worktree("w9", Path("/r"), Path("/w/p"))
        self.assertEqual(caught.exception.code, "dirty_worktree_requires_force")


class HandOffTest(StartTestCase):
    """Typed in Herdr outside the issue's worktree, start makes the run and its worktree,
    then hands setup and the interview to the issue's own workspace."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = make_repo(self.tmp, setup="touch setup-ran")
        self.worktree = self.tmp / "worktrees" / "proj" / "placido-01-shout-flag"

    def typed(self) -> list[list[str]]:
        return [argv[3:] for argv in self.fake.calls if argv[1:3] == ["pane", "run"]]

    def test_setup_and_the_interview_go_on_in_the_issues_workspace(self):
        run = self.start("01", self.repo, hand_off=True)
        self.assertEqual(self.typed(), [["w2:p1", "placido start 01 && placido spec"]])
        self.assertEqual(self.fake.calls[-1][1:], ["workspace", "focus", "w2"])
        self.assertFalse((self.worktree / "setup-ran").exists())
        self.assertNotIn("run.ready", self.events(run.path))
        self.assertEqual(
            start.next_steps(run),
            f"Herdr has switched to the issue's workspace, setup goes on in the worktree ({self.worktree}),"
            " then placido spec.\n",
        )

    def test_there_it_sets_up_the_same_run_and_leaves_the_interview_to_the_command(self):
        run = self.start("01", self.repo, hand_off=True)
        again = self.start("01", self.repo, cwd=self.worktree, hand_off=True)
        self.assertEqual(again.path, run.path)
        self.assertTrue((self.worktree / "setup-ran").exists())
        self.assertIn("run.ready", self.events(run.path))
        self.assertEqual(len(self.typed()), 1)  # the interview is the handed command's own `&& placido spec`
        self.assertEqual(start.next_steps(again), "Next, here: placido spec\n")
        self.assertFalse((run.path / "lock").exists())

    def test_typed_again_elsewhere_while_setup_goes_on_only_switches_there(self):
        run = self.start("01", self.repo, hand_off=True)
        (run.path / "lock").write_text(f"{os.getpid()}\n")
        self.start("01", self.repo, hand_off=True)
        self.assertEqual(len(self.typed()), 1)
        self.assertEqual(self.fake.calls[-1][1:], ["workspace", "focus", "w2"])
        self.assertFalse((self.worktree / "setup-ran").exists())

    def test_typed_again_elsewhere_when_nothing_works_on_it_hands_it_over_again(self):
        self.start("01", self.repo, hand_off=True)
        self.start("01", self.repo, hand_off=True)
        self.assertEqual(len(self.typed()), 2)
        self.assertFalse((self.worktree / "setup-ran").exists())

    def test_a_closed_pane_gets_a_new_tab_in_the_workspace(self):
        self.fake.fail_once["pane run"] = Result(1, '{"error":{"code":"pane_not_found","message":"gone"}}')
        run = self.start("01", self.repo, hand_off=True)
        self.assertEqual(self.typed()[-1], ["w2:p9", "placido start 01 && placido spec"])
        self.assertEqual(runlog.last_event(run.path, "run.handed_off")["pane"], "w2:p9")

    def test_when_herdr_cannot_take_it_setup_goes_on_where_it_was_typed(self):
        self.fake.fail["pane run"] = Result(1, '{"error":{"code":"pane_not_found","message":"gone"}}')
        run = self.start("01", self.repo, hand_off=True)
        self.assertTrue((self.worktree / "setup-ran").exists())
        self.assertIn("herdr.warning", self.events(run.path))
        self.assertNotIn("run.handed_off", self.events(run.path))

    def test_the_workspaces_own_pane_counts_as_there(self):
        created = {"pane": "w2:p1", "path": str(self.tmp / "elsewhere")}
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w2:p1"}):
            self.assertTrue(start.stays(created, self.repo))
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w1:p1"}):
            self.assertFalse(start.stays(created, self.repo))
            self.assertFalse(start.stays({"pane": "w2:p1"}, self.repo))  # no worktree recorded


class StartCommandTest(StartTestCase):
    def test_cli_reports_errors_without_a_traceback(self):
        err, out = io.StringIO(), io.StringIO()
        with mock.patch("sys.stderr", err), redirect_stdout(out), mock.patch.object(
            Path, "cwd", return_value=self.tmp
        ):
            code = cli.main(["start", "01"])
        self.assertEqual(code, 1)
        self.assertIn("placido: ", err.getvalue())
        self.assertIn("not inside a git repository", err.getvalue())

    def test_inside_herdr_runs_go_on_in_their_workspace_unless_here(self):
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w1:p1"}):
            self.assertTrue(cli._hands_off(cli.build_parser().parse_args(["start", "01"])))
            self.assertFalse(cli._hands_off(cli.build_parser().parse_args(["pr", "602", "--here"])))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(cli._hands_off(cli.build_parser().parse_args(["pr", "602"])))


if __name__ == "__main__":
    unittest.main()


class FreshenTest(unittest.TestCase):
    """The base is brought up to what origin has before a run branches from it."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = make_repo(self.tmp)
        self.origin = self.tmp / "origin.git"
        sh(self.tmp, "git", "clone", "-q", "--bare", str(self.repo), str(self.origin))
        sh(self.repo, "git", "remote", "add", "origin", str(self.origin))
        sh(self.repo, "git", "fetch", "-q", "origin")

    def merge_elsewhere(self) -> str:
        """A commit lands on origin's main that this checkout has not got; its hash."""

        other = self.tmp / "other"
        sh(self.tmp, "git", "clone", "-q", str(self.origin), str(other))
        (other / "merged.txt").write_text("merged on GitHub\n")
        sh(other, "git", "add", "-A")
        sh(other, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "merged elsewhere")
        sh(other, "git", "push", "-q", "origin", "HEAD:main")
        return sh(other, "git", "rev-parse", "HEAD")

    def test_a_base_that_is_current_is_left_alone(self):
        self.assertIsNone(start.freshen(self.repo, "main"))

    def test_without_a_remote_there_is_nothing_to_do(self):
        sh(self.repo, "git", "remote", "remove", "origin")
        self.assertIsNone(start.freshen(self.repo, "main"))

    def test_a_base_behind_origin_is_fast_forwarded(self):
        merged = self.merge_elsewhere()
        event = start.freshen(self.repo, "main")
        self.assertEqual((event["event"], event["after"]), ("base.pulled", merged[:12]))
        self.assertEqual(sh(self.repo, "git", "rev-parse", "main"), merged)
        self.assertTrue((self.repo / "merged.txt").is_file())

    def test_the_base_moves_also_when_the_checkout_is_on_another_branch(self):
        merged = self.merge_elsewhere()
        sh(self.repo, "git", "switch", "-q", "-c", "elsewhere")
        self.assertEqual(start.freshen(self.repo, "main")["event"], "base.pulled")
        self.assertEqual(sh(self.repo, "git", "rev-parse", "main"), merged)
        self.assertEqual(sh(self.repo, "git", "rev-parse", "--abbrev-ref", "HEAD"), "elsewhere")

    def test_uncommitted_changes_keep_the_base_where_it_is_and_it_is_said(self):
        self.merge_elsewhere()
        before = sh(self.repo, "git", "rev-parse", "main")
        (self.repo / "issues" / "01-shout-flag.md").write_text("# Shout, edited\n")
        event = start.freshen(self.repo, "main")
        self.assertEqual((event["event"], event["behind"]), ("base.pull_skipped", "1"))
        self.assertIn("uncommitted changes", event["reason"])
        self.assertEqual(sh(self.repo, "git", "rev-parse", "main"), before)
