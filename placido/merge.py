"""Merging a finished run's pull request.

Decided with the user 2026-11-29: the merge is theirs by default, on GitHub, and
`placido merge` is for the times they hand it over: to whoever manages their runs
while they are away from the computer. It squash-merges only a pull request the run
has finished, and otherwise says what is in the way, every reason at once. It never
merges past one: what a reason names is the user's to look at, and to merge by hand.

Finished does not include current. A pull request that merges without a conflict is
merged although its base has gained commits since it was checked, so several merge in
a row, and the base's own CI, read once after the last of them, says whether they
hold together (decided with the user 2026-12-01, in the evening). That morning the
rule was the opposite, after two green pull requests had each taken migration 000098
and goiabada's `main` no longer started: each merge then cost the next pull request
40 minutes of CI and last gates, four of them most of three hours, and the user took
it back. Only a conflict sends a pull request back to `placido run`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from placido import comments, config, followups, runlog, settle


def problems(run_dir: Path, settings: config.Config, hub: Any) -> list[str]:
    """Why the run's pull request may not be merged yet; empty when it may."""

    end = runlog.last_event(run_dir, "run.end")
    opened = runlog.last_event(run_dir, "pr.opened")
    if not opened:
        return ["the run has opened no pull request"]
    number = int(opened["number"])
    found = []
    if not end or runlog.last_event(run_dir, "run.reopened") and _after(run_dir, "run.reopened", "run.end"):
        found.append("the run has not ended: it is still working, or it stopped and `placido run` resumes it")
    elif end.get("outcome") != "passed":
        found.append(f"the run ended {end.get('outcome')}, not passed: its review left something for you")
    elif end.get("last_gates") == "failed":
        found.append("the run's last gates fail")
    if not hub.is_open(number):
        return found + [f"pull request #{number} is not open"]
    head = hub.pr_head(number)
    if hub.conflicting(number):
        found.append(f"pull request #{number} conflicts with its base; `placido run` takes the base in")
    pushed = (runlog.last_event(run_dir, "github.pushed") or {}).get("commit")
    if pushed and head != pushed:
        found.append(f"pull request #{number} holds commits the run did not push")
    checks = hub.checks(number)
    failed = [str(c.get("name")) for c in checks if c.get("bucket") in ("fail", "cancel")]
    running = [str(c.get("name")) for c in checks if c.get("bucket") == "pending"]
    if failed:
        found.append("CI failed: " + ", ".join(failed[:5]))
    if running:
        found.append("CI still runs: " + ", ".join(running[:5]))
    accounts = settings.review_comments.accounts
    if accounts:
        waiting = comments.read(hub, number, accounts, run_dir)
        if waiting:
            found.append(f"{len(waiting)} review comment{'s' if len(waiting) != 1 else ''} not answered yet;"
                         " `placido run` answers them")
    left = comments.left_for_user(run_dir)
    if left:
        found.append(f"{len(left)} review comment{'s' if len(left) != 1 else ''} left for you to decide: "
                     + "; ".join(f"{a.get('source')} {a.get('title')}" for a in left)[:200]
                     + f". {DECIDE}")
    if settings.followups.settle:
        open_ = settle.open_items(run_dir)
        if open_:
            found.append(f"{len(open_)} follow-up{'s' if len(open_) != 1 else ''} not settled; `placido run` settles them")
        yours = [e for e in followups.final(runlog.read_events(run_dir)) if e.get("outcome") == "left"]
        if yours:
            found.append(f"{len(yours)} follow-up{'s' if len(yours) != 1 else ''} left for you: "
                         + "; ".join(f"F{e.get('number')} {e.get('title')}" for e in yours)[:200] + f". {DECIDE}")
    return found


DECIDE = "`placido decide` records your decision on each, and `placido run` then acts on it"


def _after(run_dir: Path, later: str, earlier: str) -> bool:
    """Whether the run's last `later` event came after its last `earlier` one."""

    kinds = [e.get("event") for e in runlog.read_events(run_dir)]
    last = {kind: n for n, kind in enumerate(kinds)}
    return last.get(later, -1) > last.get(earlier, -1)


def merge(run: runlog.Run, hub: Any) -> str:
    """Squash-merge the run's pull request; its URL. problems() must be empty."""

    opened = runlog.last_event(run.path, "pr.opened") or {}
    hub.merge(int(opened["number"]))
    run.event("pr.merged", url=opened.get("url"), by="placido merge")
    return str(opened.get("url"))
