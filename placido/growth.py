"""How much a run's change has grown since its slices, and the limit on that growth.

Decided with the user 2026-12-10, after a video on GPT-6.2 Sol reviewing for an
agreeable fixer: the reviewer raises plausible problems, the fixer builds every one,
and a 581-line pull request ended at 61,000. Placido's rounds and passes are capped in
code, so no run of Goiabada's grew like that: of the 88 since 2026-11-15, the median
grew 9% after its slices. But ten grew by more than half, #261 by 4,982 lines over its
2,377 in four passes of CodeRabbit's comments, and the fixers had built 715 of the
review's 721 findings and 141 of the 142 comments judged valid. A cap on rounds does not
cap what each round builds.

So the lines the fixes made after the slices changed (the review's, the review
comments', the follow-ups built) are counted against what the slices changed. Past
`[review] growth_limit` percent of it, and past `growth_floor` lines, placido builds
only blocking findings and serious security ones: the rest are left out as follow-ups
to file or skip, and the follow-ups are filed rather than built. The fixes that make
CI or a gate pass, and merges of the base branch, are not counted: they make the change
work, not grow. The limit is checked before each round's fix, so the round that crosses
it finishes; it stops the next one.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from placido import config, runlog

COUNTED = ("review.committed", "comments.committed", "settle.committed")


def _lines(worktree: Path, *args: str) -> int:
    """Lines inserted and deleted, from git's --shortstat."""

    out = subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True).stdout
    return sum(int(n) for n in re.findall(r"(\d+) (?:insertion|deletion)", out))


def planned(run_dir: Path, worktree: Path) -> int:
    """The lines the slices changed, from the base commit to the last slice's; 0 when
    the run has no slice committed or no base commit on record."""

    base = runlog.read_record(run_dir).get("base_commit")
    last = runlog.last_event(run_dir, "slice.committed") or {}
    if not base or not last.get("commit"):
        return 0
    return _lines(worktree, "diff", "--shortstat", str(base), str(last["commit"]))


def added(run_dir: Path, worktree: Path) -> int:
    """The lines the fix commits made since the slices changed, each commit on its own."""

    return sum(
        _lines(worktree, "show", "--shortstat", "--format=", str(event["commit"]))
        for event in runlog.read_events(run_dir)
        if event.get("event") in COUNTED and event.get("commit")
    )


def limit(settings: config.Config, slices: int) -> int:
    return max(settings.growth_floor, slices * settings.growth_limit // 100)


def over(run_dir: Path, worktree: Path, settings: config.Config) -> dict[str, int]:
    """The counts, when the change has grown past its limit; empty while it has not, the
    limit is off, or there are no slices to measure against."""

    if not settings.growth_limit:
        return {}
    slices = planned(run_dir, worktree)
    if not slices:
        return {}
    grown = added(run_dir, worktree)
    most = limit(settings, slices)
    return {"slices": slices, "added": grown, "limit": most} if grown > most else {}


def must_build(finding: dict[str, Any]) -> bool:
    """A finding built however much the change has grown: a blocking one, or a security
    one above minor, which the run never leaves on its own judgment."""

    return finding.get("severity") == "blocking" or (bool(finding.get("security")) and finding.get("severity") != "minor")


def reason(counts: dict[str, int], settings: config.Config) -> str:
    """Why a finding is left out, as its reply and its follow-up say it."""

    return (f"The fixes made since the slices have changed {counts['added']:,} lines, past the"
            f" {counts['limit']:,} placido allows this change ({settings.growth_limit}% of the"
            f" {counts['slices']:,} its slices changed, and at least {settings.growth_floor:,}): past that,"
            " placido builds only blocking findings and serious security ones")


def tell(run: runlog.Run, counts: dict[str, int], stage: str, notify: Any) -> None:
    """Log the first time the change outgrows its limit, and tell the user, once a run."""

    if runlog.last_event(run.path, "growth.over"):
        return
    run.event("growth.over", stage=stage, **counts)
    notify("the change outgrew its limit",
           f"fixes since the slices changed {counts['added']:,} lines, past {counts['limit']:,}"
           f" (slices: {counts['slices']:,}); from the {stage} on, only blocking and security findings are built")
