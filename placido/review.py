"""The review loop: a resumed reviewer, a fresh fixer, and rounds that must be earned.

Round 1 always runs. Another round runs only when the round left blocking or
significant findings, the fixer changed something or disputed one, and the budget
allows; the same reviewer session then verifies the fixes rather than searching
again. Any change counts, tests included: on Goiabada #463 the change under review
was test code, and a rewrite fixing a significant finding went unverified because
it touched only a `_test.go` file (decided 2026-10-02). What the
budget leaves open goes to the user (blocking findings, unresolved disputes) or to
follow-ups (significant and minor ones). And once the fixes since the slices have
outgrown their limit (placido/growth.py), only blocking and serious security findings
are built; the rest are left out as follow-ups to file or skip.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from placido import alerts, config, decisions, fallback, growth, implement, runlog, spec
from placido.herdr import Herdr, HerdrError
from placido.step import Step

SKILLS = Path(__file__).resolve().parent.parent / "skills"
SEVERITIES = ("blocking", "significant", "minor")
AXES = ("spec", "standards")
STATUSES = ("fixed", "disputed", "deferred", "escalated")
VERDICTS = (
    "resolved", "unresolved", "accepted-dispute", "rejected-dispute",
    "accepted-deferral", "rejected-deferral",
)
STILL_OPEN = ("unresolved", "rejected-dispute", "rejected-deferral")
NO_CHANGES = "No code changes"


@dataclass
class Review:
    """The account of a review, kept for the summary."""

    rounds: list[dict[str, Any]] = field(default_factory=list)
    escalated: list[dict[str, Any]] = field(default_factory=list)
    followups: list[dict[str, Any]] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)  # fixed, but no round left to verify
    outcome: str = "passed"


# ---- checks on what the agents write -------------------------------------------------


def _load(path: Path) -> tuple[Any, str]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except FileNotFoundError:
        return None, f"{path} is missing."
    except ValueError as error:
        return None, f"{path.name} is not valid JSON: {error}."


def check_findings(path: Path, round_: int, earlier: list[str]) -> list[str]:
    """Problems with a round's findings.json, worded for the reviewer to fix."""

    data, error = _load(path)
    if error:
        return [error]
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        return ['findings.json needs a "findings" list (empty when there are none).']
    problems = []
    for n, finding in enumerate(data["findings"], 1):
        where = f"finding {n}"
        if not isinstance(finding, dict):
            problems.append(f"{where} is not an object.")
            continue
        if finding.get("id") != f"R{round_}-{n}":
            problems.append(f"{where} has id {finding.get('id')!r}; it should be R{round_}-{n}.")
        if finding.get("axis") not in AXES:
            problems.append(f"{where} has axis {finding.get('axis')!r}; use spec or standards.")
        if finding.get("severity") not in SEVERITIES:
            problems.append(f"{where} has severity {finding.get('severity')!r}; use blocking, significant, or minor.")
        if not isinstance(finding.get("security", False), bool):
            problems.append(f"{where} needs 'security' as true or false.")
        for key in ("title", "description"):
            if not isinstance(finding.get(key), str) or not finding[key].strip():
                problems.append(f"{where} needs a non-empty {key!r}.")
    verdicts = data.get("verdicts", [])
    if not isinstance(verdicts, list):
        return problems + ['"verdicts" must be a list.']
    judged = set()
    for verdict in verdicts:
        if not isinstance(verdict, dict) or verdict.get("verdict") not in VERDICTS:
            problems.append(f"verdict {verdict!r} needs a 'verdict' of {', '.join(VERDICTS)}.")
            continue
        judged.add(verdict.get("id"))
    for finding_id in earlier:
        if finding_id not in judged:
            problems.append(f"earlier finding {finding_id} has no verdict.")
    followups = data.get("followups", [])
    if not isinstance(followups, list):
        return problems + ['"followups" must be a list.']
    if followups and round_ != 1:
        problems.append("list follow-ups in round 1 only; later rounds verify.")
    for n, item in enumerate(followups, 1):
        if not isinstance(item, dict) or item.get("id") != f"F{n}":
            problems.append(f"follow-up {n} needs id F{n}.")
            continue
        for key in ("title", "description", "why"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                problems.append(f"follow-up F{n} needs a non-empty {key!r}.")
    return problems


def check_resolutions(path: Path, open_findings: list[dict[str, Any]], decided: frozenset[int] = frozenset()) -> list[str]:
    """Problems with resolutions.json: every finding answered, within the rules. decided:
    the numbers of the decisions the user made. An answer that names one of them is the
    user's call, above the rules on blocking and security findings: #1135's comment pass
    could not defer a lost update older than the change, a security finding, to an issue
    of its own, and its only way out, escalating, held the merge with nobody to settle it
    (2026-12-12)."""

    data, error = _load(path)
    if error:
        return [error]
    entries = data.get("resolutions") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return ['resolutions.json needs a "resolutions" list.']
    by_id = {e.get("id"): e for e in entries if isinstance(e, dict)}
    problems = []
    for finding in open_findings:
        answer = by_id.get(finding["id"])
        if answer is None:
            problems.append(f"finding {finding['id']} has no resolution.")
            continue
        status = answer.get("status")
        if status not in STATUSES:
            problems.append(f"finding {finding['id']} has status {status!r}; use {', '.join(STATUSES)}.")
            continue
        if not isinstance(answer.get("note"), str) or not answer["note"].strip():
            problems.append(f"finding {finding['id']} needs a note explaining its {status} answer.")
        named = answer.get("decision")
        if named is not None:
            number = _decision_number(named)
            if number is None or number not in decided:
                problems.append(
                    f"finding {finding['id']} names decision {named!r}, which the decisions file does not hold;"
                    " name one as D<n>, after recording it."
                )
            continue  # the user's decision is above the rules below
        if finding["severity"] == "blocking" and status == "deferred":
            problems.append(f"finding {finding['id']} is blocking, so it cannot be deferred, unless a decision of the"
                            ' user\'s says so: then name it, as "decision": "D<n>".')
        if finding.get("security") and finding["severity"] != "minor" and status in ("disputed", "deferred"):
            problems.append(
                f"finding {finding['id']} is a {finding['severity']} security finding: fix it or escalate it, unless a"
                ' decision of the user\'s settles it otherwise: then name it, as "decision": "D<n>".'
            )
    return problems


def _decision_number(named: Any) -> int | None:
    """A decision's number from how an answer names it: "D3", "3", or 3."""

    text = str(named).strip().upper().removeprefix("D")
    return int(text) if text.isdigit() else None


# ---- prompts -------------------------------------------------------------------------


def _paths(run_dir: Path, worktree: Path, role: str, measure: bool = True) -> list[str]:
    """What every prompt of a review names. measure: whether a reviewer is told to measure
    the agreement's benchmark. A round that only judges follow-ups or comments is not: the
    review measured it, and Goiabada #965's judge spent 3 minutes on its one follow-up and
    over 20 on the benchmark, the browser suite twice (2026-12-02)."""

    record = runlog.read_record(run_dir)
    notes = worktree / ".placido" / "notes" / f"{role}.md"
    lines = [
        f"- **Agreement:** {spec.issue_dir(run_dir) / 'agreement.md'} (sealed; read it in full)",
        f"- **The change:** commits from {record.get('base_commit', '?')[:12]} to HEAD in {worktree}"
        f" (`git log {record.get('base_commit', '?')[:12]}..HEAD`).",
        f"- **Project notes for this role:** {notes if notes.is_file() else 'none'}",
        decisions.prompt_line(run_dir),
    ]
    if role == "review" and measure and spec.benchmark(spec.issue_dir(run_dir)):
        lines.append(BENCHMARK)
    return lines


BENCHMARK = (
    f"- **Benchmark:** the agreement's {spec.BENCHMARK} section. Measure it on the change with"
    " its command: a number that misses its target is a blocking spec finding."
)


def measure_built(run_dir: Path, fix_commits: str, handover: list[Path] | None) -> str:
    """What a later round of a loop whose first round only judged is told beside its task:
    to measure the benchmark, when a fix changed code and the agreement has one. The round
    that judged was not told, and a reviewer taking over is, by its own prompt."""

    if not fix_commits or handover or not spec.benchmark(spec.issue_dir(run_dir)):
        return ""
    return f"\n{BENCHMARK}\n"


# Said first in every review prompt: what this work is. OpenAI's safety system refused
# codex's reviews of Goiabada, an authorization server, as possible cybersecurity
# risk; saying plainly that this is the owner's defensive review, proven with tests,
# may make that rarer (2026-10-05).
FRAMING = (
    "This review is for the project's owner, before they merge the change: defensive work on"
    " their own code, run against this issue's own isolated development environment. Show any"
    " problem with a test, not with an attack."
)


def reviewer_prompt(
    run_dir: Path, worktree: Path, folder: Path, round_: int, budget: int, settings: config.Config,
    fix_commits: str = "", resolutions: Path | None = None, earlier: list[str] | None = None,
    handover: list[Path] | None = None,
) -> str:
    """handover lists the earlier rounds' folders when a later round starts in a fresh
    session, because the reviewer that wrote them was refused or overflowed."""

    lines = [f"# Review, round {round_} of at most {budget}", "", FRAMING, ""]
    if round_ > 1 and handover:
        lines += [
            f"Follow the placido review skill in {SKILLS / 'review' / 'SKILL.md'}, as a later round.",
            "You take over from an earlier reviewer, whose session could not go on. Its rounds"
            " are in these folders, each with review.md and findings.json; read them first,"
            " together with the agreement and the change:",
            "",
            *[f"- {folder}" for folder in handover],
            "",
            *_paths(run_dir, worktree, "review"),
            "",
            "Then verify the fixes, as the skill's later-rounds section says; do not search afresh.",
            "",
            f"- **Fix commits:** {fix_commits or 'none: the fixer changed no code'}",
            f"- **The fixer's answers:** {resolutions}",
            f"- **Earlier findings to give a verdict on:** {', '.join(earlier or [])}",
        ]
    elif round_ == 1:
        results = implement.slice_results(run_dir)
        lines += [
            f"Follow the placido review skill in {SKILLS / 'review' / 'SKILL.md'}.",
            "",
            *_paths(run_dir, worktree, "review"),
            f"- **Round budget:** {budget}. Treat this round as your only look: later rounds"
            " only verify fixes, and run only if this one finds something broken.",
            "- **The slices' follow-ups to triage:** the `## Follow-ups` section of "
            + (", ".join(str(r) for r in results) if results else "no slice results (none to triage)")
            + ".",
        ]
    else:
        lines += [
            "Verify the fixes, as the skill's later-rounds section says; do not search afresh.",
            "",
            f"- **Fix commits:** {fix_commits or 'none: the fixer changed no code'}",
            f"- **The fixer's answers:** {resolutions}",
            f"- **Earlier findings to give a verdict on:** {', '.join(earlier or [])}",
        ]
    lines += [
        f"- **Write:** {folder / 'review.md'} and {folder / 'findings.json'} (ids R{round_}-1, R{round_}-2, …).",
    ]
    menu = config.command_menu(settings)
    return "\n".join(lines) + "\n\n" + (menu or "The project defines no commands.\n")


def fixer_prompt(
    run_dir: Path, worktree: Path, folder: Path, open_path: Path, review_md: Path, settings: config.Config,
) -> str:
    gates = ", ".join(config.fix_gates(settings)) or "none"
    lines = [
        "# Fix the review's findings",
        "",
        f"Follow the placido fix skill in {SKILLS / 'fix' / 'SKILL.md'}.",
        "",
        *_paths(run_dir, worktree, "fix"),
        f"- **The findings to answer:** {open_path} (all of them), explained in {review_md}.",
        f"- **Gates:** {gates}. Run each with `placido gate <gate>` once your fixes are done:"
        " placido commits only when they all pass, and runs again only those whose files changed"
        " since they passed.",
        implement.subject_line(),
        f"- **Write:** {folder / 'resolutions.json'}.",
    ]
    menu = config.command_menu(settings)
    return "\n".join(lines) + "\n\n" + (menu or "The project defines no commands.\n")


# ---- the loop ----------------------------------------------------------------------------


class Loop:
    """Runs the rounds; every decision is logged with its reason.

    The run's review of its change is this class as it is. Another stage that reviews in
    rounds, such as answering the comments other reviewers leave on the pull request
    (placido/comments.py), changes what the hooks below say: its events' prefix and
    step names, round 1's prompt and the checks on it, the fixer's prompt, and which
    answers earn another round."""

    PREFIX = "review"  # of the loop's events, and of its step names when STEPS is empty
    ROLE = "review"  # whose agent and fallbacks review and verify
    STEPS = ""  # put before each step's name, as in `<STEPS>review-2`
    ASK = True  # whether the fixer may stop to ask the user

    def __init__(
        self, run: runlog.Run, runner: Step, herdr: Herdr, settings: config.Config,
        reviewer: config.AgentSpec, fixer: config.AgentSpec, worktree: Path, env: dict[str, str],
    ) -> None:
        self.run, self.runner, self.herdr, self.settings = run, runner, herdr, settings
        self.reviewer, self.fixer, self.worktree, self.env = reviewer, fixer, worktree, env

    def _event(self, kind: str, **fields: Any) -> None:
        self.run.event(f"{self.PREFIX}.{kind}", **fields)

    def _budget(self) -> int:
        return self.settings.final_rounds

    def _start_clean(self) -> None:
        """Set aside what a step that did not finish left uncommitted. The reviewer is given
        the commits, but reads and runs the files as they are: Goiabada #965 was resumed
        with a given-up fixer's seven edited files in the worktree, where a review that
        found nothing would have passed on fixes no commit carried (2026-12-02)."""

        if implement.git(self.worktree, "status", "--porcelain"):
            message = f"placido: left uncommitted before the {self.PREFIX} started ({self.run.path.name})"
            implement.git(self.worktree, "stash", "push", "--include-untracked", "-m", message)
            self.run.event("worktree.stashed", message=message)

    def __call__(self) -> Review:
        account = Review()
        budget = self._budget()
        self._event("start", budget=budget)
        self._start_clean()
        # Each review starts on the configured agents; a move to a fallback holds
        # until the review ends, since the same change would likely be refused again.
        starts = lambda event: event.get("event") == f"{self.PREFIX}.start"  # noqa: E731
        self.reviewers = fallback.Chain(
            self.run, self.ROLE, fallback.entries(self.settings, self.ROLE, self.reviewer), self._notify, starts,
        )
        self.fixers = fallback.Chain(
            self.run, "fix", fallback.entries(self.settings, "fix", self.fixer), self._notify, starts,
        )
        done: list[Path] = []  # the folders of the rounds reviewed so far
        known: dict[str, dict[str, Any]] = {}  # every finding so far, by id
        pending: list[str] = []  # answered findings the next round must judge
        answers: dict[str, dict[str, Any]] = {}
        agent = pane = ""
        last_folder: Path | None = None
        fix_commits, resolutions = "", None
        outside: list[dict[str, Any]] = []  # follow-ups round 1 found out of scope
        for round_ in range(1, budget + 1):
            self._event("round", round=round_, budget=budget)
            step = self._review_round(round_, budget, agent, pane, fix_commits, resolutions, pending, done)
            overflowed = False
            while step.outcome != "success" and self._carry_on("review", self.reviewers, step, overflowed):
                # A fresh reviewer takes over the same round, from the earlier rounds' files.
                if step.agent:
                    self.runner.close_agent(step.agent, step.pane, step.path, self.reviewer.agent)
                overflowed = overflowed or step.outcome in fallback.FRESH
                self.reviewer, agent, pane = self.reviewers.current, "", ""
                step = self._review_round(round_, budget, "", "", fix_commits, resolutions, pending, done)
            if step.outcome != "success":
                account.outcome = "failed"
                self._event("failed", round=round_, outcome=step.outcome)
                pending = []
                break
            agent, pane, last_folder = step.agent or agent, step.pane or pane, step.path
            done.append(step.path)
            data = json.loads((step.path / "findings.json").read_text(encoding="utf-8"))
            new = data["findings"]
            if round_ == 1:
                outside = list(data.get("followups") or [])
            known.update({f["id"]: f for f in new})
            verdicts = data.get("verdicts", [])
            reopened = [v["id"] for v in verdicts if v["verdict"] in STILL_OPEN]
            for verdict in verdicts:  # a rejected deferral or an escalation was sorted already
                if verdict["verdict"] in STILL_OPEN:
                    account.followups = [f for f in account.followups if f["id"] != verdict["id"]]
            counts = {s: sum(1 for f in new if f["severity"] == s) for s in SEVERITIES}
            self._event("findings", round=round_, reopened=reopened, **counts)
            account.rounds.append({"round": round_, "findings": new, "verdicts": verdicts, "folder": str(step.path)})
            open_findings = [known[i] for i in reopened + [f["id"] for f in new] if i in known]
            pending = []
            if not open_findings:
                self._event("decision", round=round_, decision="pass", reason="nothing open")
                break
            why = self._leave_out(round_, open_findings)
            if why:
                self._event("decision", round=round_, decision="leave out", reason=why)
                # held: left out by the loop's own rule, not judged out of scope, so
                # settling it may file or skip it but never build it (placido/settle.py)
                account.followups += [{**f, "why": why, "held": True} for f in open_findings]
                break
            open_findings = self._within_growth(round_, open_findings, account)
            if not open_findings:
                break

            fixed = self._fix_round(round_, open_findings, step.path)
            if fixed is None:
                account.outcome = "failed"
                break
            before, after, resolutions, answers = fixed
            account.rounds[-1]["answers"] = {i: a.get("status") for i, a in answers.items()}
            account.rounds[-1]["notes"] = {i: str(a.get("note") or "") for i, a in answers.items()}
            account.rounds[-1]["replies"] = {i: a["replies"] for i, a in answers.items() if isinstance(a.get("replies"), dict)}
            account.rounds[-1]["commit"] = after if after != before else None
            fix_commits = f"{before[:12]}..{after[:12]}" if after != before else ""
            self._sort_answers(open_findings, answers, account)
            pending = [
                f["id"] for f in open_findings
                if answers.get(f["id"], {}).get("status") in ("fixed", "disputed", "deferred")
            ]
            serious = self._serious(round_, open_findings)
            to_judge = [f for f in serious if answers.get(f["id"], {}).get("status") in self._judged()]
            changed = after != before
            if not serious:
                reason = "only minor findings"
            elif not changed and not to_judge:
                reason = "the fix changed nothing"
            elif round_ == budget:
                reason = "round budget used"
            else:
                self._event("decision", round=round_, decision="next round", reason=self._next_round(round_, serious))
                continue
            self._event("decision", round=round_, decision="stop", reason=reason)
            if reason != "round budget used":
                account.unverified += [i for i in pending if answers[i]["status"] == "fixed"]
                pending = []
            break

        # What the budget left unjudged: an undecided dispute on a blocking finding goes to
        # the user, other disputes to follow-ups, and fixes are reported as unverified.
        for finding_id in pending:
            finding, answer = known[finding_id], answers.get(finding_id, {})
            status = answer.get("status")
            if status == "fixed":
                account.unverified.append(finding_id)
            elif status == "disputed" and finding["severity"] == "blocking":
                account.escalated.append({**finding, "why": f"dispute not judged: {answer.get('note', '')}"})
            elif status == "disputed":
                account.followups.append({**finding, "why": f"dispute not judged: {answer.get('note', '')}"})
        # What is left out of the change: follow-ups found out of scope, and findings the
        # fixer deferred or the budget left unjudged. They are drafted as issues on the
        # pull request; the run never stops to ask about them, since it runs unattended
        # (a fold-in question waited all night on 2026-10-02).
        account.followups = outside + account.followups
        if account.outcome != "failed" and account.escalated:
            account.outcome = "escalated"
        if agent and last_folder is not None:
            self.runner.close_agent(agent, pane, last_folder, self.reviewer.agent)
        return account

    def _carry_on(self, role: str, chain: fallback.Chain, step: Any, overflowed: bool) -> bool:
        """Whether a failed step gets another go: on the next agent after a refusal or a
        quota, or once in a fresh session after a failure of fallback.FRESH."""

        message = step.failure.message if getattr(step, "failure", None) else ""
        if step.outcome in fallback.SWITCH:
            return chain.switch(step.outcome, message, step=step.path.name)
        if step.outcome in fallback.FRESH and not overflowed:
            self._event("fresh_session", role=role, step=step.path.name, reason=step.outcome)
            return True
        if step.outcome == "auth":
            self._notify(f"{chain.current.agent} is logged out",
                         f"{message[:160]} · log in, then run placido review again", True)
        return False

    def _notify(self, title: str, body: str, mail: bool = False) -> None:
        if self.herdr is None:
            if mail:
                alerts.email(self.run, title, body)
            return
        alerts.notify(self.run, self.herdr, title, body, mail=mail)

    # ---- the hooks another stage changes ----------------------------------------------

    def _judged(self) -> tuple[str, ...]:
        """The fixer's answers to serious findings that earn a round to judge them, when
        the fix changed nothing: a dispute. A deferral is not judged: it is out of the
        change's scope, which the agreement settled."""

        return ("disputed",)

    def _judged_words(self) -> str:
        return "a dispute"

    def _serious(self, round_: int, open_findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The findings whose answers earn another round: the blocking and the
        significant ones. A fix of minor findings alone is not verified."""

        return [f for f in open_findings if f["severity"] != "minor"]

    def _next_round(self, round_: int, serious: list[dict[str, Any]]) -> str:
        """Why another round runs, for the log."""

        return f"serious findings with a fix or {self._judged_words()} to judge"

    def _verified_once(self, round_: int, serious: list[dict[str, Any]], what: str) -> str:
        """The reason of a stage whose round 1 answers are all verified (`_serious` takes
        minor ones too): what, when nothing serious is among them. #908's log gave
        "serious findings" for the one minor follow-up it verified (2026-11-30)."""

        if round_ == 1 and all(f["severity"] == "minor" for f in serious):
            return what
        return Loop._next_round(self, round_, serious)

    def _leave_out(self, round_: int, open_findings: list[dict[str, Any]]) -> str:
        """Why the findings open after a round are left out of the change unfixed, as
        follow-ups; empty to fix them. The run's own review fixes them all."""

        return ""

    def _within_growth(
        self, round_: int, open_findings: list[dict[str, Any]], account: Review,
    ) -> list[dict[str, Any]]:
        """The open findings to build: all of them, until the change has outgrown its limit
        (placido/growth.py); then only the blocking and serious security ones, and the rest
        are left out as follow-ups, held: filed or skipped, never built."""

        counts = growth.over(self.run.path, self.worktree, self.settings)
        held = [f for f in open_findings if not growth.must_build(f)] if counts else []
        if not held:
            return open_findings
        growth.tell(self.run, counts, self.PREFIX, self._notify)
        self._event("decision", round=round_, decision="leave out", reason="the change outgrew its limit",
                    findings=[f["id"] for f in held], **counts)
        why = growth.reason(counts, self.settings)
        account.followups += [{**f, "why": why, "held": True} for f in held]
        return [f for f in open_findings if growth.must_build(f)]

    def _check_findings(self, result: Path, round_: int, earlier: list[str]) -> list[str]:
        return check_findings(result.parent / "findings.json", round_, earlier if round_ > 1 else [])

    def _check_resolutions(self, path: Path, open_findings: list[dict[str, Any]]) -> list[str]:
        return check_resolutions(path, open_findings, frozenset(n for n, _ in decisions.entries(self.run.path)))

    def _reviewer_task(
        self, folder: Path, round_: int, budget: int, fix_commits: str, resolutions: Path | None,
        earlier: list[str], handover: list[Path] | None,
    ) -> str:
        return reviewer_prompt(
            self.run.path, self.worktree, folder, round_, budget, self.settings,
            fix_commits, resolutions, earlier, handover=handover,
        )

    def _fixer_task(self, folder: Path, open_path: Path, review_md: Path) -> str:
        return fixer_prompt(self.run.path, self.worktree, folder, open_path, review_md, self.settings)

    def _step(self, kind: str, round_: int) -> str:
        return f"{self.STEPS}{kind}-{round_}"

    # ---- the steps ----------------------------------------------------------------------

    def _review_round(
        self, round_: int, budget: int, agent: str, pane: str, fix_commits: str,
        resolutions: Path | None, earlier: list[str], done: list[Path],
    ):
        name = self._step("review", round_)

        def check(result: Path) -> list[str]:
            return self._check_findings(result, round_, earlier)

        def task(folder: Path) -> str:
            return self._reviewer_task(
                folder, round_, budget, fix_commits, resolutions, earlier, done if not agent else None,
            )

        folder = self._next_folder(name)
        if round_ == 1 or not agent:
            return self.runner(
                self.ROLE, self.reviewer, task(folder), name=name, check=check, keep_open=True
            )
        return self.runner.resume(
            self.ROLE, self.reviewer.agent, agent, pane, task(folder), name=name, check=check,
            keep_open=True,
        )

    def _fix_round(
        self, round_: int, open_findings: list[dict[str, Any]], review_folder: Path,
    ) -> tuple[str, str, Path, dict[str, dict[str, Any]]] | None:
        name = self._step("fix", round_)
        folder = self._next_folder(name)  # created by the step itself, so its number holds
        open_path = review_folder / "open-findings.json"
        open_path.write_text(json.dumps({"findings": open_findings}, indent=2) + "\n", encoding="utf-8")
        before = implement.git(self.worktree, "rev-parse", "HEAD")
        resolutions = folder / "resolutions.json"

        def check(result: Path) -> list[str]:
            problems = decisions.check(result.parent, self.run.path) or self._check_resolutions(resolutions, open_findings)
            if problems:
                return problems
            first = result.read_text(encoding="utf-8").strip().splitlines()[:1]
            if first == [NO_CHANGES]:
                if implement.git(self.worktree, "status", "--porcelain"):
                    return [f"the result says '{NO_CHANGES}', but the worktree has changes."]
                return []
            entry = {"id": self._step("review", round_), "title": "review fixes", "gates": []}
            return implement.check(result, self.worktree, before, entry, _no_mutations(self.settings), self.env, self.run)

        ask = implement.blocked if self.ASK else None
        prompt = self._fixer_task(folder, open_path, review_folder / "review.md")
        step = self.runner("fix", self.fixer, prompt, name=name, check=check, ask=ask)
        overflowed = False
        while step.outcome != "success" and self._carry_on("fix", self.fixers, step, overflowed):
            # The next fixer starts clean: the partial fixes are set aside, as for a slice.
            overflowed = overflowed or step.outcome in fallback.FRESH
            if implement.git(self.worktree, "status", "--porcelain"):
                message = f"placido: {self.PREFIX} round {round_} fix failed ({step.outcome}, {self.run.path.name})"
                implement.git(self.worktree, "stash", "push", "--include-untracked", "-m", message)
                self.run.event("worktree.stashed", message=message)
            self.fixer = self.fixers.current
            folder = self._next_folder(name)
            resolutions = folder / "resolutions.json"
            prompt = self._fixer_task(folder, open_path, review_folder / "review.md")
            step = self.runner("fix", self.fixer, prompt, name=name, check=check, ask=ask)
        if step.outcome != "success":
            self._event("failed", round=round_, step=name, outcome=step.outcome)
            return None
        result = step.path / "result.md"
        if result.read_text(encoding="utf-8").strip().splitlines()[:1] != [NO_CHANGES]:
            self._commit(result, round_)
        after = implement.git(self.worktree, "rev-parse", "HEAD")
        data = json.loads(resolutions.read_text(encoding="utf-8"))
        answers = {a["id"]: a for a in data["resolutions"] if isinstance(a, dict)}
        self._event(
            "fixed", round=round_,
            **{s: sum(1 for a in answers.values() if a.get("status") == s) for s in STATUSES},
        )
        return before, after, resolutions, answers

    def _sort_answers(
        self, open_findings: list[dict[str, Any]], answers: dict[str, dict[str, Any]], account: Review
    ) -> None:
        for finding in open_findings:
            answer = answers.get(finding["id"], {})
            if answer.get("status") == "escalated":
                account.escalated.append({**finding, "why": answer.get("note", "")})
            elif answer.get("status") == "deferred":
                account.followups.append({**finding, "why": answer.get("note", "")})

    def _commit(self, result: Path, round_: int) -> str:
        return _commit(self.worktree, result, self.run, round_)

    def _next_folder(self, name: str) -> Path:
        from placido.step import next_step_number

        return self.run.path / "steps" / f"{next_step_number(self.run):02d}-{name}"


def followup_items(account: Review) -> list[dict[str, Any]]:
    """The review's follow-ups, as its event records them for drafting. One the loop left
    out by its own rule, the growth limit, is `file_only`: built while settling the
    follow-ups, it would grow the change the limit stopped."""

    return [
        {**{key: item.get(key) for key in ("id", "title", "description", "why")},
         **({"file_only": True} if item.get("held") else {})}
        for item in account.followups
    ]


def _no_mutations(settings: config.Config) -> config.Config:
    """Fixes are checked like slices, with the project's gates for a fix, and without the
    mutation count."""

    from dataclasses import replace

    return replace(settings, mutations=0, slice_gates=config.fix_gates(settings))


def _commit(
    worktree: Path, result: Path, run: runlog.Run, round_: int, trailer: str = "", prefix: str = "review",
) -> str:
    """Commit the fixer's work with the run's trailers; trailer replaces the round's."""

    text = (
        f"{implement.message(result)}\n\nPlacido-Run: {run.path.parent.name}/{run.path.name}\n"
        f"{trailer or f'Placido-Review-Round: {round_}'}\n"
    )
    implement.git(worktree, "add", "-A")
    done = subprocess.run(
        ["git", "-C", str(worktree), "commit", "-q", "-F", "-"], input=text, capture_output=True, text=True
    )
    if done.returncode != 0:
        raise implement.ImplementError(f"git commit: {(done.stderr or done.stdout).strip()}")
    sha = implement.git(worktree, "rev-parse", "HEAD")
    run.event(f"{prefix}.committed", round=round_, commit=sha)
    return sha


VERDICTS = {
    "resolved": "resolved",
    "unresolved": "not resolved",
    "accepted-dispute": "dispute accepted",
    "rejected-dispute": "dispute rejected",
    "accepted-deferral": "deferral accepted",
    "rejected-deferral": "deferral rejected",
}

# What an answer left without a later verdict means at the end of the review.
UNJUDGED = {"fixed": "not verified", "disputed": "dispute not judged", "deferred": "deferral not judged"}


def summary(account: Review, run_dir: Path) -> str:
    """The review's account in markdown, written to the run folder and shown at the end:
    each round in a line, then each finding with what became of it."""

    lines = [f"# Review: {account.outcome}", "", "## Rounds", ""]
    for entry in account.rounds:
        lines.append(f"- {_round_line(entry)}")
    if not account.rounds:
        lines.append("- No round finished.")
    findings = [f for entry in account.rounds for f in entry["findings"]]
    if findings:
        lines += ["", "## Findings", ""]
        for finding in findings:
            where = f" · `{finding['location']}`" if finding.get("location") else ""
            security = " · security" if finding.get("security") else ""
            lines.append(
                f"- **{finding['id']}** {finding['severity']} · {finding['axis']}{security}{where}"
                f" · {finding['title']}"
            )
            lines.append(f"  {_story(finding['id'], account.rounds)}")
    if account.escalated:
        lines += ["", "## Needs your decision", ""]
        lines += [f"- **{f['id']}** ({f['severity']}) {f['title']}: {f['why']}" for f in account.escalated]
    if account.followups:
        lines += ["", "## Follow-ups", ""]
        lines += [f"- **{f['id']}** ({f.get('severity', 'out of scope')}) {f['title']}: {f['why']}"
                  for f in account.followups]
    if account.unverified:
        lines += ["", "## Fixed, not verified by a later round", ""]
        lines += [f"- {finding_id}" for finding_id in account.unverified]
    text = "\n".join(lines) + "\n"
    (run_dir / "review.md").write_text(text, encoding="utf-8")
    return text


def _round_line(entry: dict[str, Any]) -> str:
    parts = []
    if entry["verdicts"]:
        parts.append(f"judged {_count(len(entry['verdicts']), 'earlier finding')}")
    new = entry["findings"]
    if new:
        counts = [
            f"{n} {s}" for s in SEVERITIES
            if (n := sum(1 for f in new if f["severity"] == s))
        ]
        parts.append(f"{_count(len(new), 'new finding')} ({', '.join(counts)})")
    else:
        parts.append("no new findings")
    if entry.get("commit"):
        parts.append(f"fixes committed as {entry['commit'][:7]}")
    elif "answers" in entry:
        parts.append("no code changed")
    return f"Round {entry['round']}: " + "; ".join(parts) + "."


def _story(finding_id: str, rounds: list[dict[str, Any]]) -> str:
    """What became of one finding, round by round: each answer and each verdict."""

    steps: list[str] = []
    last_answer = None
    for entry in rounds:
        verdict = next((v for v in entry["verdicts"] if v["id"] == finding_id), None)
        if verdict is not None:
            steps.append(f"{VERDICTS.get(verdict['verdict'], verdict['verdict'])} (round {entry['round']})")
            last_answer = None
        answer = entry.get("answers", {}).get(finding_id)
        if answer is not None:
            commit = entry.get("commit")
            steps.append(f"fixed in {commit[:7]}" if answer == "fixed" and commit else answer)
            last_answer = answer
    if not steps:
        return "not answered"
    if last_answer in UNJUDGED:
        steps.append(UNJUDGED[last_answer])
    return " → ".join(steps)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"
