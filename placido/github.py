"""Delivering a finished run on GitHub: push the branch once, open the pull request
ready for review, post the agreement's release notes and the follow-ups as comments on
it and the notes on other issues the change affects, then wait for CI and fix a red run.

Decided with the user (step 13): nothing is pushed before the review is done, so a
stopped or abandoned run leaves nothing on GitHub; a deferred one only says on its
issue when to start, and why (decided 2026-11-21); the body closes the run's issue,
and every issue folded in during the interview, with `Closes #N`, so the user's merge
closes them and placido never does. Each action is an event, so a resumed run picks
up where it stopped.

Decided 2026-10-02: the body is written for the person reviewing the change (what it
does, the decisions, what the review found), not the run's log, which stays in
summary.md. Every follow-up goes, drafted in full with the command that files it,
into one comment on the pull request (placido/followups.py). Once CI has concluded
and the review comments are answered, the run settles each one: it fixes it on the
branch or files it, and marks what became of it (placido/settle.py, decided
2026-11-30).
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from placido import checks, config, followups, implement, issues, prbody, runlog, spec, start, status, summary
from placido.proc import Runner, run_answer, run_command

ATTACH_SECONDS = 180  # how long CI may take to show its first check after a push
POLL_SECONDS = 30
PROGRESS_SECONDS = 60  # how often the live view says what CI is still running
LOG_LINES = 400  # the tail of each failed job's log handed to the fixer
BASE_MERGES = 2  # how often one wait for CI takes the base in, when the pull request conflicts with it
JOB = re.compile(r"/actions/runs/(\d+)/job/(\d+)")
# What gh and git print when the trouble is GitHub's own and passes by itself: a query
# its servers failed, a 5xx answer, a connection that broke. One such answer to `gh pr
# checks` stopped the run of #911 two seconds into its wait for CI (2026-12-02).
PASSING = re.compile(
    r"Something went wrong while executing your query|HTTP 50[0234]\b|\b50[234] (?:Bad Gateway|Service Unavailable"
    r"|Gateway Time-?out)|Internal Server Error|connection reset|connection refused|unexpected EOF"
    r"|TLS handshake timeout|i/o timeout|Could not resolve host|temporary failure in name resolution",
    re.IGNORECASE,
)
PAUSES = (5, 20, 60)  # the seconds waited before each further try of a call GitHub failed
COMMENT_ID = re.compile(r"#issuecomment-(\d+)$")
# The review threads of a pull request, each with its comments in order: the first
# started the thread, on a line of the change, and the rest reply to it.
THREADS = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100) {
        nodes {
          isResolved isOutdated path line originalLine
          comments(first: 100) { nodes { databaseId author { login } body url } }
        }
      }
    }
  }
}"""


class GitHubError(RuntimeError):
    pass


def patient(run: Runner, sleep: Callable[[float], None] = time.sleep) -> Runner:
    """`run`, trying a call again when it failed with trouble that is GitHub's own and
    passes by itself (PASSING), after each of PAUSES. A call that still fails then, or
    fails for any other reason, answers as it did."""

    def call(argv: list[str], timeout: float | None = 30) -> Any:
        result = run(argv, timeout=timeout)
        for pause in PAUSES:
            if result.code == 0 or not PASSING.search(result.out):
                break
            sleep(pause)
            result = run(argv, timeout=timeout)
        return result

    return call


UNKNOWN_TRIES, UNKNOWN_PAUSE = 6, 5.0  # GitHub's UNKNOWN on whether a pull request merges, asked about for 25s


class GitHub:
    """The few gh and git calls delivery needs, against one repository."""

    def __init__(self, repo: str, worktree: Path, run: Runner = run_answer,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.repo, self.worktree, self._run, self._sleep = repo, worktree, patient(run, sleep), sleep

    def _call(self, *argv: str, timeout: float = 120) -> str:
        result = self._run(list(argv), timeout=timeout)
        if result.code != 0:
            raise GitHubError(f"{' '.join(argv[:3])}: {result.out.strip()[-500:]}")
        return result.out

    def push(self, branch: str) -> None:
        self._call("git", "-C", str(self.worktree), "push", "--set-upstream", "origin", branch, timeout=600)

    def open_pr(self, base: str, branch: str, title: str, body: Path) -> str:
        out = self._call(
            "gh", "pr", "create", "-R", self.repo, "--base", base, "--head", branch,
            "--title", title, "--body-file", str(body),
        )
        return _url(out, "pull")

    def edit_pr(self, number: int, body: Path) -> None:
        self._call("gh", "pr", "edit", str(number), "-R", self.repo, "--body-file", str(body))

    def comment(self, kind: str, number: int, body: Path) -> str:
        """Comment on an issue or a pull request (kind "issue" or "pr"); the comment's URL."""

        out = self._call("gh", kind, "comment", str(number), "-R", self.repo, "--body-file", str(body))
        found = re.search(r"https://github\.com/\S+/(?:issues|pull)/\d+#issuecomment-\d+", out)
        return found.group(0) if found else _url(out, "issues" if kind == "issue" else "pull")

    def pr_head(self, number: int) -> str:
        """The commit GitHub has as the pull request's head."""

        return self._call(
            "gh", "pr", "view", str(number), "-R", self.repo, "--json", "headRefOid", "--jq", ".headRefOid",
        ).strip()

    def lacks(self, base: str, head: str = "HEAD") -> int:
        """How many commits of the base, as origin has it now, `head` does not hold. A
        delivery takes them in before it pushes, so CI and the last gates check the
        change on the base as it is. After that the base may move again, and nothing
        checks the pull request a second time for it (placido/merge.py says why)."""

        git = ("git", "-C", str(self.worktree))
        self._call(*git, "fetch", "-q", "origin", base, timeout=300)
        return int(self._call(*git, "rev-list", "--count", f"{head}..origin/{base}").strip() or 0)

    def conflicting(self, number: int) -> bool:
        """Whether GitHub says the pull request conflicts with its base. It runs no
        workflow on such a pull request, so its checks say nothing about the change.
        After the base moves, GitHub works the answer out only once asked, and says
        UNKNOWN until then: asked again, up to UNKNOWN_TRIES times, since an UNKNOWN taken
        for "no conflict" ends a resumed run with nothing to do on a pull request that
        cannot be merged."""

        for attempt in range(UNKNOWN_TRIES):
            result = self._run(
                ["gh", "pr", "view", str(number), "-R", self.repo, "--json", "mergeable", "--jq", ".mergeable"],
                timeout=120,
            )
            state = result.out.strip() if result.code == 0 else ""
            if state != "UNKNOWN":
                return state == "CONFLICTING"
            if attempt + 1 < UNKNOWN_TRIES:
                self._sleep(UNKNOWN_PAUSE)
        return False

    def is_open(self, number: int) -> bool:
        """Whether the pull request is open: neither merged nor closed."""

        result = self._run(
            ["gh", "pr", "view", str(number), "-R", self.repo, "--json", "state", "--jq", ".state"], timeout=120,
        )
        return result.code == 0 and result.out.strip() == "OPEN"

    def checks(self, number: int) -> list[dict[str, Any]]:
        """The pull request's checks; empty before CI has attached any."""

        result = self._run(
            ["gh", "pr", "checks", str(number), "-R", self.repo, "--json", "name,bucket,link,workflow"], timeout=120,
        )
        try:
            data = json.loads(result.out or "[]")
        except ValueError:
            if "no checks reported" in result.out.lower():
                return []
            raise GitHubError(f"gh pr checks: {result.out.strip()[-300:]}") from None
        return data if isinstance(data, list) else []

    def viewer(self) -> str:
        """The login gh acts as: the account placido comments and replies as."""

        return self._call("gh", "api", "user", "--jq", ".login").strip()

    def review_threads(self, number: int) -> list[dict[str, Any]]:
        """The pull request's review threads: whether each is resolved or outdated, where
        it is, and its comments, each with its id, author, body, and URL."""

        owner, name = self.repo.split("/", 1)
        out = self._call(
            "gh", "api", "graphql", "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}",
            "-f", f"query={THREADS}",
        )
        try:
            data = json.loads(out)
            nodes = data["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
        except (ValueError, KeyError, TypeError):
            raise GitHubError(f"gh api graphql: no review threads in {out.strip()[-300:]}") from None
        threads = []
        for node in nodes or []:
            comments = [
                {"id": c.get("databaseId"), "author": (c.get("author") or {}).get("login") or "",
                 "body": c.get("body") or "", "url": c.get("url") or ""}
                for c in ((node.get("comments") or {}).get("nodes") or [])
            ]
            threads.append({
                "resolved": bool(node.get("isResolved")), "outdated": bool(node.get("isOutdated")),
                "path": node.get("path") or "", "line": node.get("line") or node.get("originalLine"),
                "comments": comments,
            })
        return threads

    def reviews(self, number: int) -> list[dict[str, Any]]:
        """The pull request's reviews, each with its id, author, text, URL, and commit."""

        out = self._call(
            "gh", "api", f"repos/{self.repo}/pulls/{number}/reviews", "--paginate", "--jq",
            ".[] | {id, author: .user.login, body, url: .html_url, commit: .commit_id}",
        )
        try:
            return [json.loads(line) for line in out.splitlines() if line.strip()]
        except ValueError:
            raise GitHubError(f"gh api reviews: {out.strip()[-300:]}") from None

    def reply(self, number: int, comment_id: int, body: Path) -> str:
        """Reply on the review thread a comment is in; the reply's URL."""

        out = self._call(
            "gh", "api", "-X", "POST", f"repos/{self.repo}/pulls/{number}/comments/{comment_id}/replies",
            "-F", f"body=@{body}", "--jq", ".html_url",
        )
        return out.strip()

    def comment_body(self, url: str) -> str | None:
        """The text of the pull request comment at url, as it is now; None once it is gone."""

        found = COMMENT_ID.search(url)
        if not found:
            return None
        result = self._run(
            ["gh", "api", f"repos/{self.repo}/issues/comments/{found.group(1)}", "--jq", ".body"], timeout=120,
        )
        return result.out if result.code == 0 else None

    def edit_comment(self, url: str, body: Path) -> None:
        found = COMMENT_ID.search(url)
        if not found:
            raise GitHubError(f"not a comment's URL: {url}")
        self._call(
            "gh", "api", "-X", "PATCH", f"repos/{self.repo}/issues/comments/{found.group(1)}",
            "-F", f"body=@{body}", "--jq", ".html_url",
        )

    def merge(self, number: int) -> None:
        """Squash-merge the pull request, as the repository's settings word the commit."""

        self._call("gh", "pr", "merge", str(number), "-R", self.repo, "--squash", timeout=300)

    def labels(self, repo: str) -> set[str]:
        """The names of a repository's labels."""

        out = self._call("gh", "label", "list", "-R", repo, "--limit", "500", "--json", "name", "--jq", ".[].name")
        return {line.strip() for line in out.splitlines() if line.strip()}

    def file_issue(self, repo: str, title: str, labels: list[str], body: Path) -> str:
        """File an issue; its URL."""

        argv = ["gh", "issue", "create", "-R", repo, "--title", title, "--body-file", str(body)]
        for label in labels:
            argv += ["--label", label]
        return _url(self._call(*argv), "issues")

    def rerun_failed(self, failed: list[dict[str, Any]]) -> list[str]:
        """Run the failed jobs again, in the GitHub Actions runs behind the failed checks;
        those runs' ids. A check from elsewhere, such as a review bot's, has no run."""

        runs = sorted({found.group(1) for c in failed if (found := JOB.search(str(c.get("link") or "")))})
        for run_id in runs:
            self._call("gh", "run", "rerun", run_id, "--failed", "-R", self.repo)
        return runs

    def failed_log(self, link: str) -> str:
        found = JOB.search(link or "")
        if not found:
            return f"(no log: {link})"
        run_id, job_id = found.groups()
        result = self._run(["gh", "run", "view", run_id, "-R", self.repo, "--job", job_id, "--log-failed"], timeout=300)
        return result.out


def _url(out: str, kind: str) -> str:
    found = re.search(rf"https://github\.com/\S+/{kind}/\d+", out)
    if not found:
        raise GitHubError(f"no {kind} URL in gh's output: {out.strip()[-300:]}")
    return found.group(0)


def number_of(url: str) -> int:
    return int(url.rstrip("/").rsplit("/", 1)[1])


# ---- the delivery -------------------------------------------------------------------


def deliver(
    ctx: "driver.Context", fixer: Any, github: GitHub | None = None,  # noqa: F821
    sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
) -> str:
    """Take the base in when it has commits the branch lacks, push, open or update the
    pull request, file follow-ups, wait for CI and fix it,
    then answer the review comments the project's reviewers left (placido/comments.py),
    once CI has concluded, red or not: a reviewer's comments do not wait on CI, and a
    failure placido could not fix is no reason to leave them (#869, 2026-11-20).
    Returns "local" without a GitHub remote, else the CI outcome: "green", "red",
    "none" (no checks), "pending" (still running when ci_wait ran out), or "conflict"
    (the pull request conflicts with its base, so GitHub ran no workflow on it); or
    "comments-failed" when answering the review comments failed."""

    run = ctx.run
    record = runlog.read_record(run.path)
    root = Path(record.get("repo") or ctx.worktree)
    repo = start.origin_repo(root)
    if repo is None:
        if not runlog.last_event(run.path, "github.skipped"):
            run.event("github.skipped", reason="no GitHub remote; the branch stays local")
        return "local"
    github = github or GitHub(repo, ctx.worktree)
    branch = record.get("branch") or implement.git(ctx.worktree, "rev-parse", "--abbrev-ref", "HEAD")

    if _lacks(github, str(record.get("base") or ctx.settings.base)):
        # CI and the last gates are to check the change on the base as it is now. A merge
        # that cannot be finished leaves the branch as it was, and CI says what it finds.
        status.show(run.path, status.text(status.WORKING, "taking the base in"))
        take_in_base(ctx, fixer)
    status.show(run.path, status.text(status.WORKING, "pushing"))
    github.push(branch)
    run.event("github.pushed", branch=branch, commit=implement.git(ctx.worktree, "rev-parse", "HEAD"))
    opened = runlog.last_event(run.path, "pr.opened")
    if opened is None:
        url = github.open_pr(record.get("base", "main"), branch, _title(record, run.path), _body(run.path))
        run.event("pr.opened", url=url, number=number_of(url))
    number = int((runlog.last_event(run.path, "pr.opened") or {})["number"])
    _post_release_notes(github, run, number)
    _post_follow_ups(github, run, record, number)
    github.edit_pr(number, _body(run.path))

    def ci() -> str:
        return await_ci(ctx, github, fixer, number, branch, sleep, clock)

    outcome = ci()
    if outcome != "pending":
        from placido import comments, settle

        outcome = comments.answer(ctx, github, number, branch, ci, outcome, sleep)
        outcome = settle.settle(ctx, github, number, branch, ci, outcome, sleep)
    github.edit_pr(number, _body(run.path))
    return outcome


def unfinished(ctx: "driver.Context", github: GitHub | None = None) -> str:  # noqa: F821
    """Why a run that has ended must deliver once more, or "" when it need not: its pull
    request is open and conflicts with its base, a review comment on it is to answer, or
    a follow-up of it is not settled. The base moves after a run ends, when another pull
    request is merged first. With a conflict GitHub runs no CI on this one, and it cannot
    be merged, so the run's "green" no longer says anything (#958, 2026-11-30). Without
    one it can be merged as it is: a base that only gained commits reopens nothing
    (placido/merge.py says why). A comment is to answer when a reviewer left it after the
    run ended, or the user decided about one the run had left for them (`placido
    decide`): `placido merge` refuses both and sends them here, so they reopen the run."""

    run = ctx.run
    opened = runlog.last_event(run.path, "pr.opened")
    if not opened:
        return ""
    record = runlog.read_record(run.path)
    if github is None:
        repo = start.origin_repo(Path(record.get("repo") or ctx.worktree))
        if repo is None:
            return ""
        github = GitHub(repo, ctx.worktree)
    number = int(opened["number"])
    if not github.is_open(number):
        return ""
    base = str(record.get("base") or ctx.settings.base)
    if github.conflicting(number):
        return f"pull request #{number} conflicts with {base}"
    from placido import comments, settle

    accounts = ctx.settings.review_comments.accounts
    waiting = comments.read(github, number, accounts, run.path) if accounts or comments.decided(run.path) else []
    if waiting:
        return (f"{len(waiting)} review comment{'s' if len(waiting) != 1 else ''} on pull request #{number}"
                f" {'are' if len(waiting) != 1 else 'is'} to answer ({', '.join(c.url for c in waiting)[:300]})")

    left = settle.unsettled(ctx)
    if left:
        return f"{left} follow-up{'s' if left != 1 else ''} of pull request #{number} {'are' if left != 1 else 'is'} not settled"
    return ""


def _lacks(github: GitHub, base: str) -> int:
    """GitHub.lacks for the worktree's head, or 0 when origin cannot be asked: delivery
    goes on with the branch as it is."""

    try:
        return github.lacks(base)
    except (GitHubError, ValueError):
        return 0



def refresh_body(ctx: "driver.Context", github: GitHub | None = None) -> None:  # noqa: F821
    """Write the pull request's description again, when there is one: the last gates ran
    after it was written, and it says how they went. A failure to write it is logged,
    and the run goes on."""

    run = ctx.run
    opened = runlog.last_event(run.path, "pr.opened")
    if not opened:
        return
    try:
        if github is None:
            repo = start.origin_repo(Path(runlog.read_record(run.path).get("repo") or ctx.worktree))
            if repo is None:
                return
            github = GitHub(repo, ctx.worktree)
        github.edit_pr(int(opened["number"]), _body(run.path))
    except GitHubError as error:
        run.event("github.warning", error=str(error)[-300:])


def await_ci(
    ctx: "driver.Context", github: GitHub, fixer: Any, number: int, branch: str,  # noqa: F821
    sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
) -> str:
    """Wait for CI on the head pushed last, and fix a red run up to MAX_FIXES times,
    pushing each fix; the outcome, as deliver's. Each wait is numbered in the run, so
    the logs of a later one, after review comments were answered, keep a folder of
    their own.

    When no fix could be pushed (the fixer found nothing in the change that causes the
    failure, or its fix failed the checks), the failed jobs run once more, as a flaky
    test or an outage may pass then: #869 stopped red, with nothing done, on a test
    whose random address happened to spell "href" (2026-11-20)."""

    run = ctx.run
    outcome = "none"
    fixes, waits, reran, merges = 0, 0, False, 0
    stale: dict[tuple[str, str], str] = {}
    while True:
        waits += 1
        status.show(run.path, status.text(status.WAITING, f"CI on #{number}"))
        head = implement.git(ctx.worktree, "rev-parse", "HEAD")
        run.event("ci.wait", pr=number, commit=head[:12], limit=config.format_duration(ctx.settings.ci_wait))
        outcome, failed = _await_ci(
            github, number, head, ctx.settings.ci_wait, sleep, clock, _progress(run, f"CI on #{number}"),
            stale=stale,
        )
        if outcome in ("green", "none") and github.conflicting(number):
            # Decided 2026-11-29: #958 ended "green" with no CI run at all. Its branch came
            # from a base two merges behind origin, so it conflicted, GitHub ran no workflow,
            # and the review bot's check alone had concluded.
            outcome = "conflict"
        run.event("ci.result", outcome=outcome, attempt=waits, failed=[c.get("name") for c in failed])
        if outcome == "conflict" and merges < BASE_MERGES:
            merges += 1
            if take_in_base(ctx, fixer):
                github.push(branch)
                run.event("github.pushed", branch=branch, commit=implement.git(ctx.worktree, "rev-parse", "HEAD"))
                continue
        if outcome != "red" or fixes == checks.MAX_FIXES:
            break
        fixes += 1
        seen = sum(1 for e in runlog.read_events(run.path) if e.get("event") == "ci.result" and e.get("outcome") == "red")
        logs = _save_logs(github, run.path / "ci" / str(seen), failed)
        gates = list(ctx.settings.final_gates or ctx.settings.slice_gates)
        if checks.fix(ctx, fixer, "the CI checks", logs, gates, f"ci-{seen}"):
            github.push(branch)
            run.event("github.pushed", branch=branch, commit=implement.git(ctx.worktree, "rev-parse", "HEAD"))
            continue
        if followups.draft_checks(ctx, fixer, f"ci-{seen}"):
            update_follow_ups(github, run, number)
        if reran:
            break
        runs = _rerun(run, github, failed)
        if not runs:
            break
        reran = True
        stale = {
            _check_key(c): str(c.get("link"))
            for c in failed if (found := JOB.search(str(c.get("link") or ""))) and found.group(1) in runs
        }
    return outcome


def take_in_base(ctx: "driver.Context", fixer: Any) -> bool:  # noqa: F821
    """Merge the base, as origin has it, into the run's branch, so its pull request no
    longer conflicts; True once the merge is committed. Decided with the user on
    2026-11-29: a merge, never a rebase, since the branch is pushed and nothing is ever
    force-pushed, and the pull request is squashed in the end. A merge with no conflict is
    committed as it is, and CI checks it. One with conflicts is left open in the worktree
    for the fixer, which resolves it keeping both sides; its gates must pass before it
    is committed. A merge that cannot be finished is aborted, and the worktree is as it
    was."""

    run, worktree = ctx.run, ctx.worktree
    base = str(runlog.read_record(run.path).get("base") or ctx.settings.base)
    target = f"origin/{base}"

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True)

    def give_up(why: str) -> bool:
        if git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
            git("merge", "--abort")
        run.event("base.merge_failed", base=base, error=why[-300:])
        return False

    fetched = git("fetch", "-q", "origin", base)
    if fetched.returncode != 0:
        return give_up((fetched.stderr or fetched.stdout).strip())
    gained = git("log", "--oneline", f"HEAD..{target}").stdout.strip()
    if not gained:
        return give_up(f"{target} has nothing this branch lacks, yet GitHub reports a conflict")
    merged = git("merge", "--no-commit", "--no-ff", target)
    conflicts = git("diff", "--name-only", "--diff-filter=U").stdout.split()
    seen = sum(1 for e in runlog.read_events(run.path) if e.get("event") == "base.merge") + 1
    run.event("base.merge", base=base, commits=len(gained.splitlines()), conflicts=conflicts)
    if not conflicts:
        if git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode != 0:
            return give_up((merged.stderr or merged.stdout).strip() or "git merge made no merge")
        text = f"Merge {target} into {git('rev-parse', '--abbrev-ref', 'HEAD').stdout.strip()}\n\n" \
               f"Placido-Run: {run.path.parent.name}/{run.path.name}\n"
        done = subprocess.run(["git", "-C", str(worktree), "commit", "-q", "-F", "-"], input=text,
                              capture_output=True, text=True)
        if done.returncode != 0:
            return give_up((done.stderr or done.stdout).strip())
        run.event("base.merged", base=base, commit=implement.git(worktree, "rev-parse", "HEAD"), conflicts=[])
        return True
    folder = run.path / "base-merge" / str(seen)
    folder.mkdir(parents=True, exist_ok=True)
    notes = folder / "conflicts.md"
    notes.write_text("\n".join([
        f"# Merging {base} into this branch left conflicts",
        "",
        f"`{target}` has moved since this branch began: other pull requests were merged into it. The pull",
        "request of this branch conflicts with it, so GitHub runs no CI on it. Placido has started the merge",
        f"(`git merge --no-commit --no-ff {target}`), and it is open in the worktree: each file below holds both",
        "sides between conflict markers.",
        "",
        "## Files with conflicts",
        "",
        *[f"- `{name}`" for name in conflicts],
        "",
        f"## What {base} gained",
        "",
        "Each line is a commit this branch lacks; it names its pull request, whose description says what it",
        f"decided (`gh pr view <number>`), and `git show <commit>` shows what it changed.",
        "",
        *[f"- {line}" for line in gained.splitlines()],
        "",
        "## How to resolve",
        "",
        "- **Understand both sides before you touch a conflict.** This side is the change: its agreement and",
        f"  decisions say what it decided. The other side is what {base} gained.",
        "- **Keep both.** A resolution carries what this change decided and what the other side brought. Never",
        "  drop the other side's code or tests to make a conflict go away, and never undo a decision of this",
        "  change. Look past the marked lines: code that merged with no conflict may still disagree with the",
        "  other side, such as a function one side renamed and the other calls.",
        "- **Leave no conflict marker,** and finish the merge in the files only. Do not commit, and never run",
        "  `git merge --abort`, `git rebase`, `git reset`, or `git checkout` of a branch: placido commits the",
        "  merge once your result is written and the checks pass.",
        f"- **Your result's first line** is `Merge {base}: <the gist>`. Its body says, for each conflict, what each",
        "  side wanted and how the resolution keeps both.",
        "- A result of `No code changes` is not possible here: the conflicts must be resolved.",
        "",
    ]), encoding="utf-8")
    gates = list(dict.fromkeys((*ctx.settings.slice_gates, *ctx.settings.final_gates)))
    try:
        fixed = checks.fix(ctx, fixer, f"the merge of {base} into this branch, which has conflicts", [notes], gates,
                           f"base-merge-{seen}")
    except implement.ImplementError as error:
        return give_up(str(error))
    left = git("grep", "-lE", "^(<<<<<<<|>>>>>>>) ", "--", *conflicts).stdout.split() if fixed else []
    if not fixed or git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
        return give_up("the fixer did not finish the merge")
    if left:
        run.event("base.merge_failed", base=base, error=f"conflict markers were committed in {', '.join(left)}")
        return False
    run.event("base.merged", base=base, commit=implement.git(worktree, "rev-parse", "HEAD"), conflicts=conflicts)
    return True


def _rerun(run: runlog.Run, github: GitHub, failed: list[dict[str, Any]]) -> list[str]:
    """Run the failed jobs again; the ids of the Actions runs that did."""

    try:
        runs = github.rerun_failed(failed)
    except GitHubError as error:
        run.event("ci.rerun_failed", error=str(error)[-300:])
        return []
    if runs:
        run.event("ci.rerun", runs=runs, checks=[c.get("name") for c in failed])
    return runs


def _check_key(check: dict[str, Any]) -> tuple[str, str]:
    """A check across its runs: its workflow and its name, as its link changes when
    its job runs again."""

    return str(check.get("workflow") or ""), str(check.get("name") or "")


def _title(record: dict[str, Any], run_dir: Path) -> str:
    """The pull request's title: the change's own, from the agreement (spec.change_title),
    or the issue's when the agreement names none."""

    return spec.change_title(spec.issue_dir(run_dir)) or str(record.get("issue_title") or run_dir.parent.name)


def _await_ci(
    github: GitHub, number: int, head: str, limit: float,
    sleep: Callable[[float], None], clock: Callable[[], float],
    progress: Callable[[str, float], None] = lambda text, seconds: None, arrived: bool = False,
    stale: dict[tuple[str, str], str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Wait for the checks on head, the commit just pushed, to conclude: the outcome
    and the failed checks. Until GitHub has moved the pull request to head, its checks
    are the previous commit's: #519 read a fixed failure as red again, one second
    after pushing the fix (2026-10-07). Every PROGRESS_SECONDS it says what it is
    still waiting for, so a long CI run is not mistaken for a hung placido. With
    arrived, the pull request is at head already, so another head means it moved on:
    "moved", at once, where #619's merge waited an hour for a head pushed over
    (2026-10-21). stale holds the failed checks whose jobs were just run again, by
    workflow and name, with their old links: none counts until each is seen again,
    running or with a new link. Until then gh answers the old failure, or no such check
    at all: #869 read the other checks' green 1.6 seconds after its rerun, while the
    rerun job was not listed yet (2026-11-20). A check from elsewhere, such as a review
    bot's, is never in it, as nothing ran it again."""

    stale = {} if stale is None else stale
    began = clock()
    moved = clock()
    told = clock()
    while True:
        on_head = github.pr_head(number) == head
        if arrived and not on_head:
            return "moved", []
        if on_head:
            found = github.checks(number)
        else:
            found = []
            moved = clock()
        waited = clock() - began
        if not found and clock() - moved >= ATTACH_SECONDS:
            return "none", []
        for c in found:
            key = _check_key(c)
            if key in stale and (c.get("bucket") == "pending" or str(c.get("link")) != stale[key]):
                del stale[key]
        if found and not stale and not any(c.get("bucket") == "pending" for c in found):
            failed = [c for c in found if c.get("bucket") in ("fail", "cancel")]
            return ("red" if failed else "green"), failed
        if waited >= limit:
            return "pending", []
        if clock() - told >= PROGRESS_SECONDS:
            progress(_waiting_on(found, on_head, head), waited)
            told = clock()
        sleep(POLL_SECONDS)


def _waiting_on(found: list[dict[str, Any]], on_head: bool, head: str) -> str:
    """What the CI wait is still waiting for, in a few words."""

    if not on_head:
        return f"waiting for GitHub to move the pull request to {head[:12]}"
    if not found:
        return "waiting for the checks to start"
    running = [str(c.get("name") or "?") for c in found if c.get("bucket") == "pending"]
    failed = [str(c.get("name") or "?") for c in found if c.get("bucket") in ("fail", "cancel")]
    text = f"{len(found) - len(running)} of {len(found)} checks done; running {_names(running)}"
    return text + (f"; failed so far: {_names(failed)}" if failed else "")


def _names(names: list[str], shown: int = 3) -> str:
    rest = len(names) - shown
    return ", ".join(names[:shown]) + (f", +{rest} more" if rest > 0 else "")


def _progress(run: runlog.Run, label: str) -> Callable[[str, float], None]:
    """A live-view line only, not an event, as the agents' "working" lines (step.py)."""

    def say(text: str, seconds: float) -> None:
        run.progress(f"{label} · {text}", seconds)

    return say


def _save_logs(github: GitHub, folder: Path, failed: list[dict[str, Any]]) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    logs = []
    for n, check in enumerate(failed, 1):
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{check.get('workflow') or 'ci'}-{check.get('name') or n}").strip("-")
        lines = github.failed_log(str(check.get("link", ""))).splitlines()[-LOG_LINES:]
        path = folder / f"{n:02d}-{name}.log"
        path.write_text(f"# {check.get('name')}: {check.get('link')}\n" + "\n".join(lines) + "\n", encoding="utf-8")
        logs.append(path)
    return logs


def _post_release_notes(github: GitHub, run: runlog.Run, pr_number: int) -> None:
    """The agreement's release notes as a comment on the pull request; once. A run that
    respecified the issue (placido/respec.py) edits the earlier run's comment instead:
    what that said was for the earlier agreement."""

    text = prbody.release_notes(run.path)
    posted = runlog.last_event(run.path, "release_notes.posted")
    if posted and posted.get("carried_from"):
        body = run.path / "release-notes-comment.md"
        body.write_text(text or "The change was respecified, and asks nothing any more of the people who run the"
                        " project: the release notes posted here before no longer apply.\n", encoding="utf-8")
        github.edit_comment(str(posted["url"]), body)
        run.event("release_notes.posted", url=posted["url"], on=f"pr {pr_number}", edited=True)
        return
    if text and not posted:
        body = run.path / "release-notes-comment.md"
        body.write_text(text, encoding="utf-8")
        run.event("release_notes.posted", url=github.comment("pr", pr_number, body), on=f"pr {pr_number}")


def _post_follow_ups(github: GitHub, run: runlog.Run, record: dict[str, Any], pr_number: int) -> None:
    """The follow-ups comment on the pull request, then each note on its issue; once each."""

    pr = (runlog.last_event(run.path, "pr.opened") or {}).get("url", "the pull request")
    if not runlog.last_event(run.path, "followups.posted"):
        text, drafts = followups.comment(run.path, pr)
        if text:
            body = run.path / "followups-comment.md"
            body.write_text(text, encoding="utf-8")
            url = github.comment("pr", pr_number, body)
            run.event("followups.posted", url=url, on=f"pr {pr_number}", count=len(drafts))
    noted = {e.get("issue") for e in runlog.read_events(run.path) if e.get("event") == "issue.noted"}
    for number, note in followups.notes(run.path).items():
        if number in noted or number == record.get("issue_number"):
            continue
        body = followups.folder(run.path) / "notes" / f"{number}.posted.md"
        body.write_text(f"{note}\n\nFrom {pr}.\n", encoding="utf-8")
        url = github.comment("issue", number, body)
        run.event("issue.noted", issue=number, url=url)


DEFERRAL_COMMENT = "deferral-comment.md"  # in the run folder: the comment a deferral posts


def post_deferral(run: runlog.Run, worktree: Path, deferral: spec.Deferral, gh: Runner = run_command) -> str | None:
    """The run's deferral as a comment on its issue, so the issue says when to start
    and the next run's interview reads it in issue.md; the comment's URL, or None when
    the issue is not on GitHub. The one comment placido posts before a pull request:
    the run ends there. It goes to the repository the issue's own URL names, which the
    run started from, whatever the checkout's origin is now."""

    record = runlog.read_record(run.path)
    number = record.get("issue_number")
    repo = issues.repo_of(str(record.get("issue_source") or "")) if number else None
    if repo is None:
        return None
    # Exactly what the interview showed the user: the trigger and the why, nothing more.
    body = run.path / DEFERRAL_COMMENT
    body.write_text(f"**{spec.DEFERRED}** {deferral.trigger}\n\n{deferral.why}\n", encoding="utf-8")
    url = GitHub(repo, worktree, gh).comment("issue", int(number), body)
    run.event("deferral.posted", issue=number, url=url)
    return url


FOLLOW_UPS = ("followups.posted", "followups.updated", "followups.continued")


def follow_ups_shown(run_dir: Path) -> list[dict[str, Any]]:
    """Each follow-ups comment on the pull request, in order, with how many drafts it
    holds from which number on: the first, as placido last wrote it, then any more."""

    shown: list[dict[str, Any]] = []
    for event in runlog.read_events(run_dir):
        kind = event.get("event")
        if kind == "followups.posted" and not shown:
            shown.append({"url": event.get("url"), "start": 0, "count": int(event.get("count") or 0)})
        elif kind == "followups.updated" and shown:
            shown[0]["count"] = int(event.get("count") or 0)
        elif kind == "followups.continued":
            shown.append({"url": event.get("url"), "start": int(event.get("start") or 0),
                          "count": int(event.get("count") or 0)})
    return shown


def update_follow_ups(github: GitHub, run: runlog.Run, pr_number: int) -> dict[str, tuple[int, str]]:
    """Show every follow-up the run has drafted, after answering the review comments
    drafted more: placido rewrites its follow-ups comment while it reads as placido last
    wrote it, and otherwise posts the new drafts in another comment, numbered on, so an
    edit someone made (an outcome marked on an item) is never lost. Returns, by each
    follow-up's key, its number and the URL of the comment that shows it."""

    pr = (runlog.last_event(run.path, "pr.opened") or {}).get("url", "the pull request")
    drafts = followups.all_drafts(run.path)
    shown = follow_ups_shown(run.path)
    total = sum(entry["count"] for entry in shown)
    if not shown:
        text, drafts = followups.comment(run.path, pr)
        if text:
            body = run.path / "followups-comment.md"
            body.write_text(text, encoding="utf-8")
            run.event("followups.posted", url=github.comment("pr", pr_number, body), on=f"pr {pr_number}",
                      count=len(drafts))
    elif len(drafts) > total:
        first = shown[0]
        written = run.path / "followups-comment.md"
        now = github.comment_body(str(first["url"]))
        same = (len(shown) == 1 and now is not None and written.is_file()
                and _plain(now) == _plain(written.read_text(encoding="utf-8")))
        if same:
            text, drafts = followups.comment(run.path, pr)
            written.write_text(text, encoding="utf-8")
            github.edit_comment(str(first["url"]), written)
            run.event("followups.updated", url=first["url"], count=len(drafts))
        else:
            text, drafts = followups.comment(run.path, pr, start=total, first=str(first["url"]))
            body = run.path / f"followups-comment-{total + 1}.md"
            body.write_text(text, encoding="utf-8")
            url = github.comment("pr", pr_number, body)
            run.event("followups.continued", url=url, start=total, count=len(drafts) - total)
    numbers: dict[str, tuple[int, str]] = {}
    shown = follow_ups_shown(run.path)
    for n, found in enumerate(drafts, 1):
        holder = next((e for e in shown if e["start"] < n <= e["start"] + e["count"]), None)
        if found.key and holder is not None:
            numbers[found.key] = (n, str(holder["url"]))
    return numbers


def mark_follow_ups(github: GitHub, run: runlog.Run, pr_number: int) -> None:
    """Say on each follow-ups comment what became of the follow-ups the run settled
    (placido/settle.py): the outcome goes under each item's heading, in the comment as
    it reads now, so an edit someone made stays. A comment that read as placido last
    wrote it is still placido's afterwards."""

    drafts = followups.all_drafts(run.path)
    done = followups.outcomes(run.path)
    settled = {n: done[followups.ident(found)] for n, found in enumerate(drafts, 1) if followups.ident(found) in done}
    if not settled:
        return
    for entry in follow_ups_shown(run.path):
        url = str(entry["url"])
        now = github.comment_body(url)
        if now is None:
            continue
        marked = followups.mark(now.replace("\r\n", "\n"), settled)
        if _plain(marked) == _plain(now):
            continue
        written = run.path / ("followups-comment.md" if not entry["start"] else f"followups-comment-{entry['start'] + 1}.md")
        ours = written.is_file() and _plain(now) == _plain(written.read_text(encoding="utf-8"))
        body = written if ours else run.path / "followups-comment.marked.md"
        body.write_text(marked if marked.endswith("\n") else marked + "\n", encoding="utf-8")
        github.edit_comment(url, body)
        run.event("followups.marked", url=url, settled=len(settled))


def _plain(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


def _body(run_dir: Path) -> Path:
    """The pull request's body, written to the run folder; the run's summary is
    rewritten beside it as the full record."""

    summary.write(run_dir)
    path = run_dir / "pr-body.md"
    path.write_text(prbody.build(run_dir, folded_issues(spec.issue_dir(run_dir))), encoding="utf-8")
    return path


def folded_issues(issue_dir: Path) -> list[int]:
    """GitHub issues the interview folded into the agreement, from its `## Folded in`
    section (skills/spec/SKILL.md), in order: the numbers that lead a bullet, as in
    `- **#5 Its title:**`. A number further on is not one: #641's said "Closes #630",
    a merged pull request, from "- None. #630 built the OTP half…" (2026-10-23)."""

    try:
        text = (issue_dir / "agreement.md").read_text(encoding="utf-8")
    except OSError:
        return []
    found = re.search(r"^#+ Folded in\b.*?$(.*?)(?=^#+ |\Z)", text, re.M | re.S)
    if not found:
        return []
    numbers: list[int] = []
    for line in found.group(1).splitlines():
        item = re.match(r"\s*[-*]\s+(\*\*)?(#\d+.*)", line)
        if not item:
            continue
        lead = item.group(2).split("**", 1)[0] if item.group(1) else item.group(2).split(":", 1)[0]
        for n in re.findall(r"#(\d+)\b", lead):
            if int(n) not in numbers:
                numbers.append(int(n))
    return numbers
