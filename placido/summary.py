"""The closing account of a run, `summary.md` in the run folder, written by placido
from the event log and the run's files, with no agent.

It says what the run did and what is left: each slice and its commit, the decisions
the user made, the review, follow-ups, and anything that went wrong on the way
(failed attempts, fallbacks, waits). The pull request's body is shorter, for reviewers
(placido/prbody.py).
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from placido import checks, decisions, prbody, runlog, spec

CI_WORDS = {
    "green": "green",
    "red": "red after placido's fixes",
    "none": "no checks ran",
    "pending": "still running when placido stopped waiting",
    "conflict": "did not run: the pull request conflicts with its base",
}
FOLLOW_UPS = re.compile(r"^## Follow-ups\s*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


def write(run_dir: Path, stopped: str | None = None) -> str:
    """Write the run's summary.md and return it. stopped: why a run that has not
    ended stopped, such as gave-up, for its state line."""

    events = list(runlog.read_events(run_dir))
    record = _record(run_dir)
    title = record.get("issue_title") or run_dir.parent.name
    lines = [f"# {title}", ""]
    lines += _facts(run_dir, record, events, stopped)
    lines += _worth(run_dir, events)
    lines += _slices(run_dir, events)
    lines += _decisions(run_dir, events)
    lines += _review(run_dir)
    lines += prbody.review_comments(events)
    lines += _posted_follow_ups(events)
    lines += _follow_ups(run_dir, events)
    lines += _trouble(events)
    text = "\n".join(lines).rstrip() + "\n"
    (run_dir / "summary.md").write_text(text, encoding="utf-8")
    return text


# A finding in review.md, and the line under it that says what became of it.
FINDING = re.compile(r"^- \*\*(R\d+-\d+)\*\* .*? · ([^·\n]+)\n  (.+)$", re.MULTILINE)


def worth(run_dir: Path, events: list[dict[str, Any]]) -> list[str]:
    """What the run decided or let pass without the user, which holds nothing up, and
    which they may want to read before they merge. The user asked for it on 2026-11-29,
    after a run declined a review comment on a decision made in their place: they had
    seen neither the question nor the comment. One line each:

    - a question answered in their place after the agreement was sealed (the answers
      before it are shown to them when it is sealed);
    - a reviewer's comment, or a finding of the run's own review, that was not changed;
    - a fix no review round verified;
    - a follow-up that was neither fixed nor filed;
    - a merge of the base whose conflicts the fixer resolved, which no review read;
    - a failing check the fixer left alone, its cause being outside the change;
    - tests that passed only when run again."""

    found: list[str] = []
    sealed = max((n for n, e in enumerate(events) if e.get("event") == "spec.sealed"), default=None)
    if sealed is not None:
        for event in events[sealed:]:
            if event.get("event") == "agent.answered" and event.get("by") == "command":
                step = re.sub(r"^\d+-", "", str(event.get("step")))  # the step's name without its number
                found.append(f"Decided in your place, in {step}:"
                             f" {event.get('question')}. The answer: {event.get('file')}")
    for event in events:
        kind = event.get("event")
        if kind == "comments.settled":
            for answer in event.get("answers", []):
                if answer.get("outcome") == "not-changed":
                    found.append(f"A review comment was not changed: {answer.get('title')}"
                                 f" ({answer.get('url')}). {_short(str(answer.get('text') or ''))}")
            if event.get("unverified"):
                found.append(f"{_count(int(event['unverified']), 'fix')} for the review comments of pass"
                             f" {event.get('pass')} had no verifying round")
        elif kind == "settle.settled" and event.get("unverified"):
            found.append(f"{_count(int(event['unverified']), 'fix')} for the follow-ups of pass"
                         f" {event.get('pass')} had no verifying round")
        elif kind == "settle.outcome" and event.get("outcome") == "skipped":
            found.append(f"Follow-up {event.get('number')} was neither fixed nor filed: {event.get('title')}."
                         f" {_short(str(event.get('text') or ''))}")
        elif kind == "base.merged" and event.get("conflicts"):
            files = ", ".join(f"`{name}`" for name in event["conflicts"])
            found.append(f"`{event.get('base')}` was merged in with conflicts in {files}. The fixer resolved them"
                         f" in {str(event.get('commit') or '')[:7]}, and no review round read that merge")
        elif kind == "checks.unchanged":
            found.append(f"The fixer changed nothing for {event.get('what')}, finding its cause outside the"
                         f" change: {_short(str(event.get('why') or ''))}")
    review = run_dir / "review.md"
    if review.is_file():
        for finding, title, story in FINDING.findall(review.read_text(encoding="utf-8")):
            if "dispute accepted" in story:
                found.append(f"The review's finding {finding} was not changed, on a dispute its reviewer accepted:"
                             f" {title.strip()}")
            elif story.rstrip().endswith(("not verified", "not judged")):
                found.append(f"The review's finding {finding} ended {story.rsplit('→', 1)[-1].strip()}: {title.strip()}")
    for note in prbody.flaky(events):
        tests = [str(test) for test in note.get("tests") or []]
        named = "; ".join(prbody.code(test) for test in tests) if tests else "tests its log does not name"
        found.append(f"Flaky: {prbody.flaky_gate(note)} passed only on a rerun of {named}")
    return found


def _worth(run_dir: Path, events: list[dict[str, Any]]) -> list[str]:
    """The summary's "Worth a look" section: always there once a pull request is open,
    so that "nothing" is said too."""

    found = worth(run_dir, events)
    if not found and not any(e.get("event") == "pr.opened" for e in events):
        return []
    return ["## Worth a look", "",
            "What the run decided or let pass without you. None of it holds the merge up.", "",
            *([f"- {line.rstrip('.')}." for line in found] or ["- Nothing."]), ""]


def _short(text: str, most: int = 240) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + "…"


def _count(n: int, noun: str) -> str:
    plural = "es" if noun.endswith(("x", "s")) else "s"
    return f"{n} {noun}" if n == 1 else f"{n} {noun}{plural}"


def _record(run_dir: Path) -> dict[str, Any]:
    try:
        return runlog.read_record(run_dir)
    except (OSError, ValueError):
        return {}


def _facts(
    run_dir: Path, record: dict[str, Any], events: list[dict[str, Any]], stopped: str | None,
) -> list[str]:
    state = runlog.outcome(run_dir)
    deferred = next((e for e in reversed(events) if e.get("event") == "spec.deferred"), None) \
        if state == "deferred" else None
    if state == "unfinished":
        state = f"stopped ({stopped}); run placido again to resume" if stopped else "in progress"
    elif deferred:
        state = f"deferred, nothing built: {deferred.get('trigger')}"
    facts = [f"- **State:** {state}"]
    if deferred:
        posted = next((e for e in reversed(events) if e.get("event") == "deferral.posted"), None)
        failed = next((e for e in reversed(events) if e.get("event") == "deferral.post_failed"), None)
        where = (f"; posted on {posted.get('url')}" if posted else
                 f"; posting it on the issue failed: {failed.get('error')}" if failed else "")
        facts.append(f"- **Deferral:** why, in {deferred.get('result')}{where}")
    if record.get("issue_source"):
        facts.append(f"- **Issue:** {record['issue_source']}")
    if record.get("branch"):
        base = str(record.get("base_commit", ""))[:7]
        facts.append(f"- **Branch:** `{record['branch']}`, from `{record.get('base', '?')}` at {base}")
    opened = next((e for e in reversed(events) if e.get("event") == "pr.opened"), None)
    if opened:
        facts.append(f"- **Pull request:** {opened.get('url')}")
    ci = next((e for e in reversed(events) if e.get("event") == "ci.result"), None)
    if ci:
        failed = f" ({', '.join(ci.get('failed') or [])})" if ci.get("failed") else ""
        facts.append(f"- **CI:** {CI_WORDS.get(ci.get('outcome'), ci.get('outcome'))}{failed}")
    last = next((e for e in reversed(events) if e.get("event") in ("last_gates.gave_up", "last_gates.passed")), None)
    if last and last["event"] == "last_gates.gave_up":  # their latest outcome: a later pass clears an earlier failure
        failed = f" ({', '.join(last.get('gates') or [])})" if last.get("gates") else ""
        why = checks.outside(run_dir, "the last gates")
        cause = f". Nothing in this change causes it: {why}" if why else ""
        facts.append(f"- **Last gates:** fail after placido's fixes{failed}; logs in {run_dir / 'last-gates'}{cause}")
    for note in prbody.flaky(events):
        tests = [str(test) for test in note.get("tests") or []]
        more = int(note.get("count") or 0) - len(tests)
        named = ("; ".join(prbody.code(test) for test in tests) + (f"; and {more} more" if more > 0 else "")) \
            if tests else "tests its log does not name"
        facts.append(f"- **Flaky tests:** {prbody.flaky_gate(note)} passed only on a rerun of {named};"
                     f" log {note.get('log')}")
    if events:
        took = _seconds(events[0].get("ts"), events[-1].get("ts"))
        facts.append(f"- **Time:** {str(events[0].get('ts', ''))[:16].replace('T', ' ')}"
                     + (f", {_duration(took)} of activity" if took is not None else ""))
    return facts + [""]


def _slices(run_dir: Path, events: list[dict[str, Any]]) -> list[str]:
    try:
        entries = spec.load_slices(spec.issue_dir(run_dir))
    except (OSError, ValueError, KeyError):
        entries = []
    if not entries:
        return []
    committed = {e.get("slice"): e for e in events if e.get("event") == "slice.committed"}
    failed: dict[Any, list[str]] = {}
    for event in events:
        if event.get("event") == "slice.failed":
            failed.setdefault(event.get("slice"), []).append(str(event.get("outcome")))
    lines = ["## Slices", ""]
    for entry in entries:
        done = committed.get(entry["id"])
        state = f"`{str(done.get('commit', ''))[:7]}`" if done else "not built"
        tries = failed.get(entry["id"], [])
        extra = f" (after {len(tries)} failed attempt{'s' if len(tries) != 1 else ''}: {', '.join(tries)})" \
            if tries else ""
        lines.append(f"- {entry['id']}. {entry['title']}: {state}{extra}")
    return lines + [""]


def _decisions(run_dir: Path, events: list[dict[str, Any]]) -> list[str]:
    """This run's decisions: those recorded by its own steps."""

    file = decisions.path(run_dir)
    steps = {e.get("step") for e in events if e.get("event") == "step.start"}
    if not file.is_file():
        return []
    blocks = re.split(r"(?=^## D\d+ · )", file.read_text(encoding="utf-8"), flags=re.MULTILINE)
    mine = [b.strip() for b in blocks if (m := decisions.HEADING.match(b)) and m.group(2) in steps]
    if not mine:
        return []
    lines = ["## Decisions you made", ""]
    for block in mine:
        heading, *rest = block.splitlines()
        lines.append(f"- **{heading[3:].strip()}**")
        lines += [f"  {line.strip()}" for line in rest if line.strip()]
    return lines + [""]


def _review(run_dir: Path) -> list[str]:
    """The review's account, as the review wrote it, one heading level down."""

    file = run_dir / "review.md"
    if not file.is_file():
        return ["## Review", "", "Not run yet.", ""]
    text = file.read_text(encoding="utf-8").strip()
    return [re.sub(r"^(#+) ", r"#\1 ", line) for line in text.splitlines()] + [""]


def _follow_ups(run_dir: Path, events: list[dict[str, Any]]) -> list[str]:
    """What the implementers said was worth doing later, from each committed slice."""

    items: list[str] = []
    steps = run_dir / "steps"
    for event in events:
        if event.get("event") != "slice.committed":
            continue
        folders = sorted(steps.glob(f"*-implement-slice-{event.get('slice')}")) if steps.is_dir() else []
        result = next((f / "result.md" for f in reversed(folders) if (f / "result.md").is_file()), None)
        found = FOLLOW_UPS.search(result.read_text(encoding="utf-8")) if result else None
        if not found:
            continue
        for item in _bullets(found.group(1)):
            if item.rstrip(".").lower() != "none":
                items.append(f"- Slice {event.get('slice')}: {item}")
    return (["## Follow-ups from the slices", "", *items, ""]) if items else []


def _bullets(text: str) -> list[str]:
    """A markdown list's items, each joined back into one line: agents wrap long items."""

    items: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped[0] in "-*" or not items:
            items.append(stripped.lstrip("-*").strip())
        else:
            items[-1] = f"{items[-1]} {stripped}"
    return [item for item in items if item]


def _posted_follow_ups(events: list[dict[str, Any]]) -> list[str]:
    """Where the follow-ups were posted for the user to file, and the issues noted."""

    posted = next((e for e in reversed(events) if e.get("event") == "followups.posted"), None)
    noted = [e for e in events if e.get("event") == "issue.noted"]
    if posted is None and not noted:
        return []
    lines = ["## Follow-ups posted", ""]
    if posted:
        lines.append(f"- {posted.get('count', '')} drafted for filing by hand: {posted.get('url')}".replace("-  ", "- "))
        lines += [f"- {e.get('count', '')} more, after the comment was edited: {e.get('url')}"
                  for e in events if e.get("event") == "followups.continued"]
    lines += [f"- Noted on #{e.get('issue')}: {e.get('url')}" for e in noted]
    from placido import followups

    ended = followups.final(events)
    if ended:
        lines += ["", "## Follow-ups settled", ""]
        for e in ended:
            what = {"fixed": f"fixed in {str(e.get('commit') or '')[:7]}", "filed": f"filed as {e.get('url')}",
                    "skipped": "not filed", "left": "LEFT FOR YOU",
                    "decided": f"decided by you (D{e.get('decision')}), to settle again"}.get(
                str(e.get("outcome")), str(e.get("outcome")))
            text = f": {e.get('text')}" if e.get("text") and e.get("outcome") != "filed" else ""
            lines.append(f"- {e.get('number')}. {e.get('title')}: {what}{text}")
    return lines + [""]


def _trouble(events: list[dict[str, Any]]) -> list[str]:
    """Anything that did not go smoothly: fallbacks, failed turns, waits, kept tabs."""

    lines = []
    for event in events:
        kind = event.get("event")
        if kind == "agent.fallback":
            lines.append(f"- {event.get('role')} moved from {event.get('from')} to {event.get('to')}"
                         f" after a {event.get('reason')}: {_short(event.get('message'))}")
        elif kind == "agent.chain_exhausted":
            lines.append(f"- {event.get('role')}: every agent gave a {event.get('kind')}")
        elif kind == "agent.failed":
            lines.append(f"- {event.get('step')}: {event.get('kind')} ({_short(event.get('message'))})")
        elif kind == "agent.quota_wait":
            lines.append(f"- {event.get('step')}: waited {_duration(event.get('seconds'))} for quota")
        elif kind == "agent.retry":
            lines.append(f"- {event.get('step')}: retried after a {event.get('kind')} error")
        elif kind == "checks.committed":
            lines.append(f"- fixed failing checks ({event.get('label')}) in `{str(event.get('commit', ''))[:7]}`")
        elif kind == "tab.kept":
            lines.append(f"- {event.get('step')}: tab kept open ({event.get('reason')})")
    return (["## Along the way", "", *lines, ""]) if lines else []


def _short(text: Any, limit: int = 120) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _seconds(start: Any, end: Any) -> float | None:
    try:
        return (datetime.fromisoformat(str(end)) - datetime.fromisoformat(str(start))).total_seconds()
    except ValueError:
        return None


def _duration(seconds: Any) -> str:
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return "?"
    hours, rest = divmod(total, 3600)
    minutes = rest // 60
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {total % 60:02d}s"
