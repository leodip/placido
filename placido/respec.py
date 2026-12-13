"""Changing an issue's agreed scope: a new run of the issue, on the same branch and pull
request, that starts with the interview again.

Decided with the user 2026-12-12, after Goiabada #1162. #1033's run had been specified,
built, reviewed and given a green pull request, #1093. The user then narrowed its scope
in a chat with the manager, who wrote a brief that "supersedes the previous agreement",
and an agent outside placido rewrote the branch overnight. The brief dropped the
`recover` commands and blocked setting the console's secret through the API: the two
ways back the agreement had given an installation whose console client was already
public (its decisions 2 and 11). Nobody saw that they were dropped: no interview, no
check against the code, no review against an agreement, and the pull request was
merged by hand. The installations it stranded were found by the pre-release check.

So a change of scope goes through placido. `placido respec <issue> <direction>` ends
the issue's run as respecified and starts a new one that takes over its worktree,
branch and pull request. The earlier agreement is set aside, with the direction, in
the issue folder's `superseded/<run>/`, and the new run's interview starts from it, the
code on the branch, and the direction. The new agreement is whole, and says of every
earlier decision whether it is kept, changed, or dropped (CHANGES), which placido
checks; the interview asks the user to confirm each one changed or dropped, with what
it covered; the vet reads the new agreement against the earlier one too. Its slices
take the branch from where it is to the new agreement. Then the run goes on as any
does: slices, final gates, review rounds, the same pull request, CI, the comments.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import time
from pathlib import Path
from typing import Callable

from placido import runlog, spec

FOLDER = "superseded"  # in the issue folder: superseded/<run id>/, one per agreement set aside
DIRECTION = "direction.md"  # in that folder: the user's words that changed the scope
CHANGES = "Changes from the earlier agreement"  # the new agreement's section on the earlier decisions
OUTCOME = "respecified"  # the earlier run's outcome
VERDICT = re.compile(r"^\s*[-*]\s*\**\s*Decision\s+(\d+)\s*\**\s*[:.]?\s*\**\s*(kept|changed|dropped)\b", re.I | re.M)
DECISION = re.compile(r"^(\d+)\.\s", re.M)
# Events of the earlier run that hold for the new one: where it works, what it has
# already put on GitHub, which the new run edits rather than posts again, and the
# decisions the user made on its review comments.
CARRIED = ("worktree.created", "pr.opened", "release_notes.posted", "issue.noted", "comments.decided")
# And the review comment passes it finished, so the new run reads as answered what they
# answered, review texts too, and keeps what they left for the user. A pass it did not
# finish is answered again, from the start, by the new run.
PASSES = ("comments.pass", "comments.settled", "comments.passed", "comments.read")
STOP_WAIT = 90.0  # seconds a running placido has to stop before the respec gives up


class RespecError(RuntimeError):
    pass


def of(run_dir: Path) -> str:
    """The earlier run this one respecifies, as `<issue>/<run id>`; "" for a run that
    respecifies nothing."""

    try:
        return str(runlog.read_record(run_dir).get("respec_of") or "")
    except (OSError, ValueError):
        return ""


def earlier(run_dir: Path) -> Path | None:
    """Where the agreement this run respecifies was set aside, or None."""

    earlier_run = of(run_dir)
    if not earlier_run:
        return None
    return spec.issue_dir(run_dir) / FOLDER / earlier_run.rsplit("/", 1)[-1]


def direction(run_dir: Path) -> str:
    found = earlier(run_dir)
    try:
        return (found / DIRECTION).read_text(encoding="utf-8").strip() if found else ""
    except OSError:
        return ""


def decisions(agreement: str) -> list[int]:
    """The numbers of an agreement's decisions, as its Decisions section numbers them."""

    return [int(n) for n in DECISION.findall(spec.section(agreement, "Decisions"))]


def check(folder: Path, set_aside: Path | None) -> list[str]:
    """What the new agreement must say about the earlier one: a CHANGES section that
    names every earlier decision as kept, changed, or dropped."""

    if set_aside is None:
        return []
    before = set_aside / "agreement.md"
    old = decisions(before.read_text(encoding="utf-8")) if before.is_file() else []
    now = folder / "agreement.md"
    text = now.read_text(encoding="utf-8") if now.is_file() else ""
    if not text.strip():
        return []  # spec.check says the agreement is missing
    if f"## {CHANGES}" not in text:
        return [f"agreement.md has no '## {CHANGES}' section: it replaces {before}, and says of each of its"
                " decisions, one line each, '- Decision <n>: kept.', '- Decision <n>: changed: <how>.', or"
                " '- Decision <n>: dropped: <what it covered, and what covers that now>.'"]
    said = {int(n) for n, _ in VERDICT.findall(spec.section(text, CHANGES))}
    missing = [n for n in old if n not in said]
    if missing:
        names = ", ".join(str(n) for n in missing)
        return [f"agreement.md's '{CHANGES}' section does not say what happens to decision{'s' if len(missing) > 1 else ''}"
                f" {names} of {before}: a line each, '- Decision <n>: kept.', '- Decision <n>: changed: <how>.', or"
                " '- Decision <n>: dropped: <what it covered, and what covers that now>.'"]
    return []


def prompt_lines(run_dir: Path) -> list[str]:
    """What the interview is told when it respecifies: the spec prompt's added lines."""

    set_aside = earlier(run_dir)
    if set_aside is None:
        return []
    record = runlog.read_record(run_dir)
    opened = runlog.last_event(run_dir, "pr.opened") or {}
    pr = f" and on its pull request, {opened.get('url')}, whose review comments are part of its story" \
        if opened.get("url") else ""
    return [
        f"- **Respecifying:** this issue was specified and built before, and the user is changing its scope."
        f" Follow the skill's section on respecifying. The earlier agreement is {set_aside / 'agreement.md'}"
        f" (its slices in {set_aside / 'slices.json'}); what was built under it is on the branch"
        f" (`git log {record.get('base') or 'main'}..HEAD`){pr}. The user's direction is in"
        f" {set_aside / DIRECTION}.",
        f"- **The earlier decisions:** the new agreement's `## {CHANGES}` section says of each earlier"
        " decision whether it is kept, changed, or dropped, and placido checks that none is left out.",
    ]


def vet_lines(run_dir: Path) -> list[str]:
    set_aside = earlier(run_dir)
    if set_aside is None:
        return []
    return [
        f"- **It replaces an earlier agreement:** {set_aside / 'agreement.md'}, built on the branch you read."
        f" Follow the skill's step on an agreement that replaces another, with the user's direction in"
        f" {set_aside / DIRECTION}.",
    ]


def refusal(old: Path, words: str, is_open: Callable[[int], bool] | None = None) -> None:
    """Raise when the run cannot be respecified, saying why: before anything is stopped."""

    if not words.strip():
        raise RespecError("say what changes: placido respec <issue> <the new direction, in your words>")
    kinds = {e.get("event") for e in runlog.read_events(old)}
    if "run.closed" in kinds:
        raise RespecError(f"{old} is closed; start the issue again with placido start")
    if runlog.outcome(old) == "deferred":
        raise RespecError(f"{old} ended deferred, with nothing built; start the issue again once it can start")
    if not spec.sealed(spec.issue_dir(old)):
        raise RespecError(f"{old} has no sealed agreement yet: `placido spec` interviews you, and takes the new"
                          " direction there")
    created = runlog.last_event(old, "worktree.created") or {}
    if not created.get("path") or not Path(created["path"]).is_dir():
        raise RespecError(f"the worktree of {old} is gone")
    opened = runlog.last_event(old, "pr.opened")
    if opened and is_open is not None and not is_open(int(opened["number"])):
        raise RespecError(f"pull request #{opened['number']} is no longer open; a change to what is merged is a"
                          " new issue")


def begin(
    old: Path, words: str, runs_root: Path, issue_text: str | None = None,
    is_open: Callable[[int], bool] | None = None,
) -> runlog.Run:
    """End the run as respecified, set its agreement aside with the user's direction, and
    start the run that takes over its worktree, branch and pull request. The caller
    holds the earlier run's lock."""

    words = words.strip()
    refusal(old, words, is_open)
    events = list(runlog.read_events(old))
    record = runlog.read_record(old)
    info = {k: v for k, v in record.items() if k not in ("run_id", "project", "issue", "started")}
    info["respec_of"] = f"{old.parent.name}/{old.name}"
    new = runlog.Run.create(runs_root, str(record.get("project") or old.parent.parent.name), old.parent.name, info)
    folder = spec.issue_dir(old)
    created = runlog.last_event(old, "worktree.created") or {}

    set_aside = folder / FOLDER / old.name
    set_aside.mkdir(parents=True, exist_ok=True)
    for name in (*spec.SEALED_FILES, "seal.json", spec.SEALED_COPY):
        if (folder / name).exists():
            shutil.move(str(folder / name), str(set_aside / name))
    (set_aside / DIRECTION).write_text(words + "\n", encoding="utf-8")
    text = issue_text if issue_text is not None else _read(old / "issue.md")
    (new.path / "issue.md").write_text(text, encoding="utf-8")

    new.event("run.start", project=new.path.parent.parent.name, issue=new.path.parent.name,
              source=record.get("issue_source"), base=record.get("base"), respec_of=info["respec_of"],
              direction=words[:500])
    finished = {e.get("pass") for e in events if e.get("event") == "comments.passed"}
    for event in events:
        if event.get("event") in CARRIED or event.get("event") in PASSES and event.get("pass") in finished:
            fields = {k: v for k, v in event.items() if k not in ("ts", "event")}
            new.event(str(event["event"]), **fields, carried_from=old.name)
    new.event("run.ready", worktree=created["path"])
    earlier_run = runlog.Run(old)
    earlier_run.event("run.end", outcome=OUTCOME, reason=f"its scope changed; run {new.path.name} goes on with it",
                      direction=words[:500])
    earlier_run.event("run.closed", superseded_by=new.path.name)
    return new


def stop(run_dir: Path, wait: float = STOP_WAIT, sleep: Callable[[float], None] = time.sleep) -> int | None:
    """Stop the placido working on the run, as Ctrl+C in its pane does, and wait until it
    has: the pid it stopped, or None when none was working. Raises when it does not stop."""

    from placido import driver

    pid = driver.holder(run_dir)
    if pid is None:
        return None
    try:
        os.killpg(os.getpgid(pid), signal.SIGINT)  # its whole job, as Ctrl+C reaches it
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(pid, signal.SIGINT)
        except ProcessLookupError:
            return pid
    waited = 0.0
    while driver.holder(run_dir) == pid:
        if waited >= wait:
            raise RespecError(f"placido (pid {pid}) is still working on {run_dir} {int(wait)} s after it was asked to"
                              " stop; stop it in its pane, then try again")
        sleep(1.0)
        waited += 1.0
    return pid


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""
