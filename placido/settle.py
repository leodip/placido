"""Settling the follow-ups: what a run left out of its change is fixed on the branch
or filed as an issue, and each one says on the pull request what became of it.

Decided with the user 2026-11-30, after #958 ended with a one-comment follow-up left
drafted for them: a run does not end with follow-ups nobody answered. Once CI has
concluded and the review comments are answered (placido/comments.py), every follow-up
is known: the interview's, the review's, those the review comments left out, and what
a checks fixer found outside the change. The review loop (placido/review.py) then
runs on them as a stage of its own:

- the reviewer judges each one: **fix here**, when it is small, near what the change
  touched, and needs no decision, migration or new public contract; **file**, for the
  rest; **skip**, when it is done already, no longer applies, or an open issue covers
  it. The user leans to fixing here. When somebody answers in the user's place
  (placido/tell.py), the reviewer has them confirm the verdicts, in one question;
- the fixer builds the ones to fix here, tests first, as one commit;
- the reviewer, resumed, verifies each against its draft, in rounds. Every fix is
  verified once, minor ones too: it is code the run's own review never saw.

Placido then files the ones to file, marks every outcome on the follow-ups comment
and in the pull request's description, answers the review comment a follow-up came
from, pushes, and waits for CI and the reviewers again. What they raise on the new
commits is answered as before, and what that leaves out is settled in the next pass.
The first `[followups] passes` passes may fix; a later one only files or skips, so
the passes end. A review comment that answering them left out by placido's own rule,
minor after the passes that fix or past the most, is filed or skipped, never built
here: a build would be pushed and reviewed, and bring the next round of comments, so
the rule would end nothing (#995, decided with the user 2026-12-04). And once the
change has outgrown its limit (placido/growth.py), a pass only files or skips too.

An issue is filed in the run's own repository. A follow-up that belongs to another
one (a defect in a tool, say) is filed there only when the project names it in
`[followups] repos`, and is left for the user otherwise.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from placido import alerts, comments, config, followups, github, growth, implement, issues, review, runlog, status

NOTES = Path(".placido") / "notes" / "followups.md"
FAILED = "followups-failed"  # deliver's outcome when settling the follow-ups failed
VERDICTS = ("fix here", "file", "skip")
THREAD = re.compile(r"#discussion_r(\d+)$")
FILE_ONLY = ("placido left this review comment out of the pull request by its own rule, and building it here"
             " would bring another round of review comments.")
REPO = re.compile(r"[\w.-]+/[\w.-]+")


@dataclass
class Item:
    """A follow-up to settle, under the number the pull request shows it with."""

    number: int
    ident: str
    draft: followups.Draft


def all_items(run_dir: Path) -> list[Item]:
    """Every follow-up of the run, each with its number."""

    return [Item(n, followups.ident(found), found) for n, found in enumerate(followups.all_drafts(run_dir), 1)]


def open_items(run_dir: Path) -> list[Item]:
    """The follow-ups nothing has settled yet."""

    done = followups.outcomes(run_dir)
    return [item for item in all_items(run_dir) if item.ident not in done]


def write(folder: Path, items: list[Item], pr: str, pass_: int) -> Path:
    """The follow-ups as the agents read them."""

    folder.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Follow-ups of {pr}, pass {pass_}",
        "",
        "The work this change left out, each piece drafted as an issue and numbered as the pull request's"
        " follow-ups comment numbers it. A draft is a claim about the code, written at an earlier commit:"
        " check it against the code as it is now.",
    ]
    for item in items:
        found = item.draft
        lines += ["", f"## {item.number}. {found.title}", ""]
        if found.source:
            lines.append(f"- **Draft:** {found.source}")
        if found.labels:
            lines.append("- **Labels:** " + ", ".join(f"`{label}`" for label in found.labels))
        if found.why:
            lines.append(f"- **Left out because:** {found.why}")
        if found.file_only:
            lines.append(f"- **Verdicts:** file or skip only: {FILE_ONLY}")
        if found.searched:
            lines.append(f"- **Searched:** {found.searched}")
        if found.raised:
            lines.append(f"- **Raised in:** {found.raised}")
        fence = "`" * max(4, 1 + max((len(run) for run in re.findall(r"`+", found.body)), default=0))
        lines += ["", f"{fence}text", found.body.rstrip(), fence]
    path = folder / "items.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---- the loop on them -------------------------------------------------------------------


def check_items(path: Path, items: list[Item], fix: bool, closed: str = "") -> list[str]:
    """Problems with round 1's `items` list: every follow-up judged once, each one to
    fix here naming its finding, and every finding coming from one."""

    data, error = review._load(path)
    if error:
        return [error]
    entries = data.get("items") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return ['findings.json needs an "items" list, one entry per follow-up, as the skill says.']
    numbers = {item.number for item in items}
    held = {item.number for item in items if item.draft.file_only}
    findings = {f.get("id") for f in data.get("findings", []) if isinstance(f, dict)}
    seen: dict[int, int] = {}
    used: set[str] = set()
    problems = []
    if data.get("followups"):
        problems.append('leave "followups" empty: this round judges the follow-ups there are, and raises none.')
    for n, entry in enumerate(entries, 1):
        where = f"items entry {n}"
        if not isinstance(entry, dict):
            problems.append(f"{where} is not an object.")
            continue
        number = entry.get("item")
        if number not in numbers or isinstance(number, bool):
            problems.append(f"{where} has item {number!r}; use one of {', '.join(map(str, sorted(numbers)))}.")
            continue
        where = f"{where} (item {number})"
        seen[number] = seen.get(number, 0) + 1
        verdict, finding = entry.get("verdict"), entry.get("finding")
        if verdict not in VERDICTS:
            problems.append(f"{where} has verdict {verdict!r}; use {', '.join(VERDICTS)}.")
            continue
        if not isinstance(entry.get("why"), str) or not entry["why"].strip():
            problems.append(f"{where} needs a non-empty 'why'.")
        if verdict == "fix here":
            if not fix:
                problems.append(f"{where} cannot be fixed here: {closed or 'the passes that fix are spent'}."
                                " File it or skip it.")
            elif number in held:
                problems.append(f"{where} cannot be fixed here: {FILE_ONLY} File it or skip it.")
            elif finding not in findings:
                problems.append(f"{where} is to fix here, so it names its 'finding'; {finding!r} is not in findings.json.")
            else:
                used.add(finding)
        elif finding is not None:
            problems.append(f"{where} has a finding, which only an item to fix here has.")
        repo = entry.get("repo")
        if repo is not None and (verdict != "file" or not isinstance(repo, str) or not REPO.fullmatch(repo)):
            problems.append(f"{where}: 'repo' goes with the verdict file only, as owner/name.")
    for number in sorted(numbers):
        if seen.get(number, 0) != 1:
            problems.append(f"item {number} needs exactly one entry, not {seen.get(number, 0)}.")
    for finding in sorted(f for f in findings if f not in used):
        problems.append(f"finding {finding} comes from no item; this round judges the follow-ups only.")
    return problems


def first_prompt(
    run_dir: Path, worktree: Path, folder: Path, items_md: Path, items: list[Item], pr: str, budget: int,
    fix: bool, settings: config.Config, closed: str = "",
) -> str:
    """Round 1's prompt: judge each follow-up, rather than review the change afresh.
    closed says why no follow-up may be fixed here, when that is not the passes."""

    notes = worktree / NOTES
    rules = settings.followups
    allowed = ("fix here, file, or skip" if fix else f"file or skip only. {closed}" if closed else
               f"file or skip only. Placido fixes follow-ups on a pull request in {rules.passes} "
               f"pass{'es' if rules.passes != 1 else ''} at most, and they are spent")
    lines = [
        "# Follow-ups of the pull request: judge each one",
        "",
        review.FRAMING,
        "",
        f"Follow the placido review skill in {review.SKILLS / 'review' / 'SKILL.md'}, its section on"
        " settling follow-ups: you judge the follow-ups below, rather than review the change afresh.",
        "",
        *review._paths(run_dir, worktree, "review", measure=False),
        f"- **Project notes for follow-ups:** {notes if notes.is_file() else 'none'}",
        f"- **The pull request:** {pr}",
        f"- **The follow-ups:** {items_md}: {len(items)}, numbered as the pull request shows them.",
        f"- **Verdicts:** {allowed}.",
        "- **Other repositories placido may file in:** " + (", ".join(rules.repos) or "none"),
        f"- **Round budget:** {budget}. This round judges the follow-ups; the later ones verify what was built.",
        f"- **Write:** {folder / 'review.md'} and {folder / 'findings.json'} (ids R1-1, R1-2, …), with the"
        " `items` list the skill describes.",
    ]
    menu = config.command_menu(settings)
    return "\n".join(lines) + "\n\n" + (menu or "The project defines no commands.\n")


class Loop(review.Loop):
    """The review loop on a pass's follow-ups: the reviewer judges them in round 1, the
    fixer builds the ones to fix here, and the reviewer verifies them in up to
    `final_rounds` more rounds. The fixer never stops to ask: the run is past asking."""

    PREFIX = "settle"
    ASK = False

    def __init__(
        self, ctx: Any, pass_: int, folder: Path, items: list[Item], pr: str, fix: bool, closed: str = "",
    ) -> None:
        settings = ctx.settings
        super().__init__(
            ctx.run, ctx.runner, ctx.herdr, settings, settings.roles["review"].agent,
            settings.roles["fix"].agent, ctx.worktree, ctx.env,
        )
        self.STEPS = f"settle-{pass_}-"
        self.pass_, self.folder, self.items, self.pr, self.fix = pass_, folder, items, pr, fix
        self.closed = closed  # why no follow-up may be fixed here, when that is not the passes

    def _budget(self) -> int:
        return self.settings.final_rounds + 1

    def _judged(self) -> tuple[str, ...]:
        return ("disputed", "deferred")

    def _judged_words(self) -> str:
        return "a dispute or a deferral"

    def _serious(self, round_: int, open_findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Round 1's findings are the follow-ups to build, and each one built is verified
        once, a minor one too: nothing has reviewed that code. Later rounds are a review's."""

        return list(open_findings) if round_ == 1 else super()._serious(round_, open_findings)

    def _next_round(self, round_: int, serious: list[dict[str, Any]]) -> str:
        return self._verified_once(round_, serious, "each follow-up built is verified once, a minor one too")

    def _check_findings(self, result: Path, round_: int, earlier: list[str]) -> list[str]:
        problems = super()._check_findings(result, round_, earlier)
        if round_ == 1 and not problems:
            problems = check_items(result.parent / "findings.json", self.items, self.fix, self.closed)
        return problems

    def _about(self) -> str:
        notes = self.worktree / NOTES
        return (
            "\n## These findings are follow-ups\n\n"
            "Each is a piece of work the change left out, judged in round 1 small and near enough to do on"
            " this branch. Follow the skill's section on follow-ups where it differs.\n\n"
            f"- **The follow-ups, each with its draft:** {self.folder / 'items.md'}\n"
            f"- **Project notes for follow-ups:** {notes if notes.is_file() else 'none'}\n"
            f"- **The pull request:** {self.pr}\n"
        )

    def _reviewer_task(
        self, folder: Path, round_: int, budget: int, fix_commits: str, resolutions: Path | None,
        earlier: list[str], handover: list[Path] | None,
    ) -> str:
        if round_ == 1:
            return first_prompt(
                self.run.path, self.worktree, folder, self.folder / "items.md", self.items, self.pr, budget,
                self.fix, self.settings, self.closed,
            )
        return (super()._reviewer_task(folder, round_, budget, fix_commits, resolutions, earlier, handover)
                + self._about() + review.measure_built(self.run.path, fix_commits, handover))

    def _fixer_task(self, folder: Path, open_path: Path, review_md: Path) -> str:
        return super()._fixer_task(folder, open_path, review_md) + self._about()

    def _commit(self, result: Path, round_: int) -> str:
        return review._commit(
            self.worktree, result, self.run, round_,
            trailer=f"Placido-Follow-Ups: pass {self.pass_}, round {round_}", prefix="settle",
        )


# ---- what became of each ------------------------------------------------------------------


def answers(items: list[Item], account: review.Review, repos: set[str]) -> list[dict[str, Any]]:
    """Each follow-up's end, from round 1's verdict on it and, for one to fix here, how
    its finding ended: `fixed` with its commit, `file`, `skipped`, or `left` for the user.
    One that belongs to a repository outside repos, where placido may file, is left."""

    first = Path(account.rounds[0]["folder"]) / "findings.json"
    entries = {e["item"]: e for e in json.loads(first.read_text(encoding="utf-8")).get("items", [])}
    found = []
    for item in items:
        entry = entries[item.number]
        answer = {"ident": item.ident, "number": item.number, "title": item.draft.title, "commit": "",
                  "repo": str(entry.get("repo") or ""), "text": str(entry["why"]).strip()}
        if entry["verdict"] == "file" and answer["repo"] and answer["repo"] not in repos:
            answer.update(outcome="left", text=f"It belongs to {answer['repo']}, where placido does not file"
                                               f" (`[followups] repos`). {answer['text']}")
        elif entry["verdict"] == "file":
            answer["outcome"] = "file"
        elif entry["verdict"] == "skip":
            answer["outcome"] = "skipped"
        else:
            ended, note, commit = comments._ends(entry["finding"], account)
            answer.update(outcome={"fixed": "fixed", "not-changed": "skipped", "follow-up": "file"}.get(ended, "left"),
                          text=note.strip() or answer["text"], commit=commit)
        found.append(answer)
    return found


def left_out(account: review.Review, pass_: int) -> list[dict[str, Any]]:
    """The follow-ups a pass itself leaves: a problem a verifying round found in what was
    built, which the fixer deferred or the budget left unjudged. Not the pass's own
    items: one of those the fixer deferred is filed as it was drafted."""

    first = Path(account.rounds[0]["folder"]) / "findings.json"
    own = {e.get("finding") for e in json.loads(first.read_text(encoding="utf-8")).get("items", [])}
    return [
        {"id": f"S{pass_}-{item['id']}", "title": item.get("title"), "description": item.get("description"),
         "why": item.get("why"), "url": ""}
        for item in account.followups if item["id"] not in own
    ]


def _origin(run_dir: Path, home: str, repo: str, pr: str, number: int) -> str:
    """The line a filed follow-up says where it came from with: the issue the run worked
    on, when it is on GitHub, and the run's pull request (number, in the repository
    home, at pr). The user reads it in the issue, and GitHub links the new issue from
    both. Filed in another repository, each is named in full."""

    record = runlog.read_record(run_dir)
    source = issues.repo_of(str(record.get("issue_source") or ""))
    issue = record.get("issue_number") if source else None
    request = f"#{number}" if repo == home else pr
    if not issue:
        return f"Follow-up filed by Placido from pull request {request}."
    return f"Follow-up of {'' if source == repo else source}#{issue}, filed by Placido from pull request {request}."


def _file(ctx: Any, hub: github.GitHub, pr: str, number: int, item: Item, answer: dict[str, Any]) -> dict[str, Any]:
    """File one follow-up as an issue, once; its outcome. One that cannot be filed is
    left for the user, with the reason."""

    run = ctx.run
    filed = next((e for e in runlog.read_events(run.path)
                  if e.get("event") == "settle.filed" and e.get("ident") == item.ident), None)
    if filed is None:
        repo = answer.get("repo") or hub.repo
        found = item.draft
        try:
            known = hub.labels(repo)
            wanted = list(dict.fromkeys([*found.labels, ctx.settings.followups.label]))
            wanted = [label for label in wanted if label]
            labels = [label for label in wanted if label in known]
            body = followups.folder(run.path) / "filed" / f"{item.number}.md"
            body.parent.mkdir(parents=True, exist_ok=True)
            why = followups._sentence(found.why or str(answer.get("text") or ""))
            body.write_text(
                f"{found.body.rstrip()}\n\n{_origin(run.path, hub.repo, repo, pr, number)}\nLeft out because: {why}"
                + (f" Raised in {found.raised}." if found.raised else "") + "\n", encoding="utf-8",
            )
            url = hub.file_issue(repo, found.title, labels, body)
        except github.GitHubError as error:
            run.event("settle.file_failed", ident=item.ident, error=str(error)[-300:])
            return {**answer, "outcome": "left", "text": f"Filing it failed ({str(error)[-160:]}); its draft is in"
                                                         " this comment"}
        run.event("settle.filed", ident=item.ident, number=item.number, url=url, repo=repo,
                  dropped=[label for label in wanted if label not in known])
        filed = runlog.last_event(run.path, "settle.filed")
    url, repo = str(filed["url"]), str(filed.get("repo") or hub.repo)
    name = f"#{github.number_of(url)}" if repo == hub.repo else f"{repo}#{github.number_of(url)}"
    return {**answer, "outcome": "filed", "issue": f"[{name}]({url})", "url": url}


def _record(ctx: Any, hub: github.GitHub, pr: str, number: int, pass_: int, items: list[Item],
            found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """File what is to be filed, and log each follow-up's outcome once; the outcomes."""

    run = ctx.run
    by_ident = {item.ident: item for item in items}
    done = followups.outcomes(run.path)
    ended = []
    for answer in found:
        if answer["ident"] in done:
            ended.append(done[answer["ident"]])
            continue
        if answer["outcome"] == "file":
            answer = _file(ctx, hub, pr, number, by_ident[answer["ident"]], answer)
        fields = {key: answer[key] for key in ("ident", "number", "title", "outcome", "text", "commit", "issue", "url")
                  if answer.get(key)}
        run.event("settle.outcome", **{"pass": pass_}, **fields)
        ended.append(runlog.last_event(run.path, "settle.outcome"))
    return ended


def reply(outcome: dict[str, Any]) -> str:
    """What the review comment a follow-up came from is told, once it is settled."""

    text = followups._sentence(str(outcome.get("text") or ""))
    kind = outcome.get("outcome")
    if kind == "fixed":
        return f"Fixed in {str(outcome.get('commit') or '')[:7]} after all. {text}".rstrip()
    if kind == "filed":
        return f"Filed as {outcome.get('url')}."
    if kind == "skipped":
        return f"Not filed. {text}".rstrip()
    return ""


def _reply(ctx: Any, hub: github.GitHub, number: int, pass_: int, items: list[Item], ended: list[dict[str, Any]]) -> None:
    """Answer, once, the review thread each settled follow-up was raised in. A comment
    in a review's text has no thread: the follow-ups comment says what became of it."""

    run = ctx.run
    told = {e.get("ident") for e in runlog.read_events(run.path) if e.get("event") == "settle.replied"}
    raised = {item.ident: item.draft.raised for item in items}
    folder = run.path / "settle" / str(pass_) / "replies"
    for outcome in ended:
        ident = str(outcome.get("ident"))
        thread = THREAD.search(raised.get(ident) or "")
        text = reply(outcome)
        if not thread or not text or ident in told:
            continue
        folder.mkdir(parents=True, exist_ok=True)
        body = folder / f"{outcome.get('number')}.md"
        body.write_text(text + "\n", encoding="utf-8")
        try:
            url = hub.reply(number, int(thread.group(1)), body)
        except github.GitHubError as error:  # the outcome is on the follow-ups comment all the same
            run.event("settle.reply_failed", ident=ident, error=str(error)[-300:])
            continue
        run.event("settle.replied", ident=ident, url=url)


# ---- the passes -------------------------------------------------------------------------


def _pass_events(run_dir: Path) -> tuple[int, dict[str, Any] | None, dict[str, Any] | None]:
    """The passes done, and the one under way, if any: its start and its settlement."""

    done, started, settled = 0, None, None
    for event in runlog.read_events(run_dir):
        kind = event.get("event")
        if kind == "settle.pass":
            started, settled = event, None
        elif kind == "settle.settled" and started is not None and event.get("pass") == started.get("pass"):
            settled = event
        elif kind == "settle.passed":
            done, started, settled = int(event.get("pass") or done), None, None
    return done, started, settled


def unsettled(ctx: Any) -> int:
    """How many follow-ups of the run nothing has settled, when the project settles them."""

    return len(open_items(ctx.run.path)) if ctx.settings.followups.settle else 0


def settle(
    ctx: Any, hub: github.GitHub, number: int, branch: str, ci: Callable[[], str], outcome: str,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Settle every follow-up of the run, pass by pass, and return CI's outcome on what
    was pushed last: outcome, as it came, when nothing was pushed; FAILED when a pass
    could not finish. It runs once CI is green on the pull request, or there is none: a
    red run stops for its checks first, and settles when it is run again."""

    rules = ctx.settings.followups
    run = ctx.run
    pr = (runlog.last_event(run.path, "pr.opened") or {}).get("url", "")
    while rules.settle and outcome in ("green", "none"):
        done, started, settled = _pass_events(run.path)
        if started is None:
            github.update_follow_ups(hub, run, number)  # every draft is shown, under its number, before any is marked
            items = open_items(run.path)
            if not items:
                break
            pass_ = done + 1
            head = implement.git(ctx.worktree, "rev-parse", "HEAD")
            run.event("settle.pass", **{"pass": pass_}, head=head, items=[item.ident for item in items])
        else:
            pass_, head = int(started["pass"]), str(started["head"])
            wanted = set(started.get("items", []))
            items = [item for item in all_items(run.path) if item.ident in wanted]
        folder = run.path / "settle" / str(pass_)
        if settled is None:
            write(folder, items, pr, pass_)
            _put_aside(ctx, pass_)
            status.show(run.path, status.text(status.WORKING, f"settling the follow-ups, pass {pass_}"))
            counts = growth.over(run.path, ctx.worktree, ctx.settings)
            closed = growth.reason(counts, ctx.settings) if counts else ""
            if counts:
                growth.tell(run, counts, "follow-ups", lambda title, body: alerts.notify(run, ctx.herdr, title, body))
            account = Loop(ctx, pass_, folder, items, pr, fix=pass_ <= rules.passes and not counts, closed=closed)()
            if account.outcome == "failed" or not account.rounds:
                run.event("settle.pass_failed", **{"pass": pass_})
                return FAILED
            more = left_out(account, pass_)
            if more:
                run.event("settle.followups", **{"pass": pass_}, items=more)
            run.event("settle.settled", **{"pass": pass_},
                      answers=answers(items, account, {hub.repo, *rules.repos}),
                      changed=implement.git(ctx.worktree, "rev-parse", "HEAD") != head,
                      rounds=len(account.rounds), review=account.outcome, unverified=len(account.unverified))
            settled = runlog.last_event(run.path, "settle.settled")
        if settled.get("changed"):
            hub.push(branch)
            run.event("github.pushed", branch=branch, commit=implement.git(ctx.worktree, "rev-parse", "HEAD"))
        ended = _record(ctx, hub, pr, number, pass_, items, list(settled.get("answers", [])))
        github.mark_follow_ups(hub, run, number)
        _reply(ctx, hub, number, pass_, items, ended)
        counts = {kind: sum(1 for e in ended if e.get("outcome") == kind) for kind in followups.OUTCOMES}
        run.event("settle.passed", **{"pass": pass_}, **counts)
        left = [e for e in ended if e.get("outcome") == "left"]
        if left:
            alerts.notify(run, ctx.herdr, "follow-ups need your decision",
                          f"{len(left)} on {pr} left for you: " + "; ".join(str(e.get("title")) for e in left)[:300])
        if not settled.get("changed"):
            continue  # nothing pushed, so nothing new can have come in; the next look finds none open
        outcome = ci()
        if outcome != "pending":
            outcome = comments.answer(ctx, hub, number, branch, ci, outcome, sleep)
    return outcome


def _put_aside(ctx: Any, pass_: int) -> None:
    """Stash what an interrupted step left uncommitted, so the pass's commit holds only
    its own work."""

    if implement.git(ctx.worktree, "status", "--porcelain"):
        message = f"placido: left in the worktree before follow-ups pass {pass_} ({ctx.run.path.name})"
        implement.git(ctx.worktree, "stash", "push", "--include-untracked", "-m", message)
        ctx.run.event("worktree.stashed", message=message)
