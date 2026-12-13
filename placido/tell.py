"""Hooks to programs outside placido: one that answers an agent's question in the
user's place, and one that is told what happens in a run.

Decided with the user on 2026-11-29. He follows runs from his phone through another
tool, and found himself taking the recommended option on almost every question, so he
has an agent of his own answer for him and pass on only what needs him. Placido knows
none of that: it runs two commands the user names in their own config
(~/.config/placido/config.toml), as it sends email from there, since both are personal
and across projects.

    [questions]
    command = "~/bin/answer"   # the question on standard input; the answer on standard output

    [notify]
    command = "~/bin/tell"     # one event as JSON on standard input

The answer command ends 0 with the answer, 3 when the answer is not in yet (a person is
being asked) and asking again with the same PLACIDO_ASK_ID goes on waiting for it, or
anything else when it failed. The notify command is started and not waited for: a run
never waits on it, and its failure never stops one.

An event that ends something carries `took`, the seconds it lasted (asked for on
2026-11-30: "slice 1 done, it took 15 min"). BEGAN says what each such event ends.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from placido import config

# What an outside reader is told: the steps of a run a person would want on their
# phone, and every notification placido raises ("notify", from alerts.notify).
MILESTONES = frozenset({
    "run.ready", "spec.sealed", "spec.deferred", "slice.committed", "slice.gave_up", "run.slices_done",
    "review.done", "pr.opened", "ci.result", "comments.settled", "settle.passed", "last_gates.start", "last_gates.passed", "last_gates.gave_up", "run.end", "run.reopened", "run.closed", "notify",
})

# What a milestone ends: the events that began it. Its time is counted from the first of
# them since the same thing last ended, so a slice committed on its third attempt says
# how long the slice took, not the attempt. The review's time includes the final gates
# that ran before it.
BEGAN: dict[str, tuple[str, ...]] = {
    "run.ready": ("run.start",),
    "spec.sealed": ("run.ready",),
    "slice.committed": ("slice.start",),
    "slice.gave_up": ("slice.start",),
    "run.slices_done": ("spec.sealed",),
    "review.done": ("final_gates.start", "review.start"),
    "ci.result": ("ci.wait",),
    "last_gates.passed": ("last_gates.start",),
    "last_gates.gave_up": ("last_gates.start",),
    "run.end": ("run.start",),
}
# Counted from the first beginning there was: a run that ended and was reopened still
# says how long it took from its start.
WHOLE = frozenset({"run.end"})


def _user() -> config.UserConfig | None:
    try:
        return config.load_user()
    except config.ConfigError:
        return None


def ask_command() -> str:
    """The user's command that answers questions; empty when they answer themselves."""

    user = _user()
    return user.ask_command if user else ""


def environment(run_dir: Path) -> dict[str, str]:
    """The run's names for a hook: its folder, and the issue's and the project's names."""

    return {**os.environ, "PLACIDO_RUN_DIR": str(run_dir), "PLACIDO_ISSUE_DIR": str(run_dir.parent),
            "PLACIDO_ISSUE": run_dir.parent.name, "PLACIDO_PROJECT": run_dir.parent.parent.name}


def _events(run_dir: Path) -> list[dict[str, Any]]:
    found = []
    try:
        lines = (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return found
    for line in lines:
        try:
            found.append(json.loads(line))
        except ValueError:
            pass  # a torn line
    return found


def took(run_dir: Path, record: dict[str, Any]) -> float | None:
    """The seconds what this event ends lasted, or None when it ends nothing placido
    saw begin."""

    begins = BEGAN.get(str(record.get("event")))
    if not begins or not record.get("ts"):
        return None
    ends = {kind for kind, began in BEGAN.items() if began == begins}
    start = None
    for event in _events(run_dir):
        if (event.get("ts"), event.get("event")) == (record["ts"], record["event"]):
            break  # the event itself, already in the log
        if "slice" in record and "slice" in event and event["slice"] != record["slice"]:
            continue  # another slice's start and end
        kind = event.get("event")
        if kind in begins and start is None:
            start = event.get("ts")
        elif kind in ends and record["event"] not in WHOLE:
            start = None
    try:
        seconds = (datetime.fromisoformat(str(record["ts"])) - datetime.fromisoformat(str(start))).total_seconds()
    except (TypeError, ValueError):
        return None
    return round(seconds, 1) if seconds >= 0 else None


def told(run_dir: Path, record: dict[str, Any]) -> None:
    """Start the user's notify command for an event worth telling; never raises."""

    if record.get("event") not in MILESTONES or record.get("carried_from"):
        return  # a respecified run's copy of what its earlier run did, told then (placido/respec.py)
    user = _user()
    if not user or not user.notify_command:
        return
    payload = {"project": run_dir.parent.parent.name, "issue": run_dir.parent.name, "run": str(run_dir), **record}
    lasted = took(run_dir, record)
    if lasted is not None:
        payload["took"] = lasted
    try:
        child = subprocess.Popen(
            os.path.expanduser(user.notify_command), shell=True, stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment(run_dir),
            start_new_session=True,
        )
        assert child.stdin is not None
        child.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        child.stdin.close()
        threading.Thread(target=child.wait, daemon=True).start()  # reaps it; nothing waits on it
    except (OSError, ValueError):
        return
