"""`placido decide`: the user's decision on what a run left for them.

A run leaves a review comment for the user when the fixer could settle it no other
way, and a follow-up when it could not file it. Either holds `placido merge`, and
until 2026-12-12 nothing but a merge by hand on GitHub got past it: #1135's run left
a lost update older than the change, a security finding, for the user; they decided
from their phone to track it in an issue of its own, and the manager they had handed
their merges to had no way to tell placido so. It resumed the run, which found
nothing to do, and the pull request waited.

`placido decide <issue> <item> "<decision>"` records the decision in the run's
decisions file, which every later agent reads, and reopens the item: the next
`placido run` answers the comment again, or settles the follow-up again, under the
decision, as a pass of its own (fixed, not changed, or a follow-up filed), with CI
and the last gates after it as for any pass. Then `placido merge` sees it settled.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from placido import comments, decisions, followups, runlog

STEP = "decide"  # the step name the decision is recorded under
COMMENT_ID = re.compile(r"(?:discussion_r|issuecomment-|pullrequestreview-)(\d+)")


class DecideError(RuntimeError):
    pass


def left(run_dir: Path) -> list[str]:
    """What the run left for the user and nothing has settled since, one line each, as
    `placido decide` names it."""

    lines = [f"{a.get('source')} (review comment, pass {a.get('pass')}): {a.get('title')} {a.get('url')}"
             for a in comments.left_for_user(run_dir)]
    lines += [f"F{e.get('number')} (follow-up): {e.get('title')}"
              for e in followups.final(runlog.read_events(run_dir)) if e.get("outcome") == "left"]
    return lines


def record(run_dir: Path, item: str, decision: str) -> str:
    """Record the user's decision on an item the run left for them, and reopen it for the
    next `placido run`; what to tell the user."""

    decision = decision.strip()
    if not decision:
        raise DecideError("say what you decided, in a sentence: it is what the agents act on")
    name = item.strip()
    follow_up = re.fullmatch(r"[Ff](\d+)", name)
    if follow_up:
        found = _follow_up(run_dir, int(follow_up.group(1)))
        number = decisions.record(
            run_dir, STEP, f"Follow-up {found.get('number')}, left for the user: {found.get('title')}"
                           + (f". Why it was left: {found['text']}" if found.get("text") else ""),
            decision, "The run left it for the user, who decided after the run, through `placido decide`.",
        )
        runlog.Run(run_dir).event("settle.decided", ident=found.get("ident"), number=found.get("number"),
                                  title=found.get("title"), decision=number, text=decision)
        return (f"Recorded as D{number}. `placido run` settles follow-up {found.get('number')} again under it,"
                " then `placido merge` can merge once the run ends.")
    found = _comment(run_dir, name)
    number = decisions.record(
        run_dir, STEP, f"Review comment {found.get('source')} of pass {found.get('pass')}, left for the user:"
                       f" {found.get('title')} ({found.get('url')})"
                       + (f". Why it was left: {found['text']}" if found.get("text") else ""),
        decision, "The run left it for the user, who decided after the run, through `placido decide`.",
    )
    runlog.Run(run_dir).event("comments.decided", comment=int(found["comment"]), source=found.get("source"),
                              url=found.get("url"), title=found.get("title"), decision=number, text=decision)
    return (f"Recorded as D{number}. `placido run` answers {found.get('source')} again under it (a pass of its own,"
            " then CI and the last gates as the pass needs), then `placido merge` can merge once the run ends.")


def _comment(run_dir: Path, name: str) -> dict[str, Any]:
    """The comment left for the user that name names: its source as the run labelled it
    (T3, B1), its id, or its URL."""

    waiting = comments.left_for_user(run_dir)
    label = name.upper() if re.fullmatch(r"[TtBb]\d+", name) else ""
    by_id = COMMENT_ID.search(name)
    wanted = int(by_id.group(1)) if by_id else int(name) if name.isdigit() else None
    found = [a for a in waiting
             if label and str(a.get("source")) == label or wanted is not None and int(a["comment"]) == wanted
             or name == a.get("url")]
    if len(found) == 1:
        return found[0]
    if found:
        raise DecideError(f"{len(found)} comments left for you are labelled {name}, in different passes;"
                          " name one by its URL: " + ", ".join(str(a.get("url")) for a in found))
    raise DecideError(_nothing(run_dir, f"no review comment {name} is left for you"))


def _follow_up(run_dir: Path, number: int) -> dict[str, Any]:
    found = [e for e in followups.final(runlog.read_events(run_dir))
             if e.get("outcome") == "left" and int(e.get("number") or 0) == number]
    if not found:
        raise DecideError(_nothing(run_dir, f"no follow-up {number} is left for you"))
    return found[-1]


def _nothing(run_dir: Path, why: str) -> str:
    waiting = left(run_dir)
    if not waiting:
        return f"{why}: the run left nothing for you that is still to decide"
    return f"{why}. Left for you:\n" + "\n".join(f"- {line}" for line in waiting)
