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
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from placido import config

# What an outside reader is told: the steps of a run a person would want on their
# phone, and every notification placido raises ("notify", from alerts.notify).
MILESTONES = frozenset({
    "run.ready", "spec.sealed", "spec.deferred", "slice.committed", "slice.gave_up", "run.slices_done",
    "review.done", "pr.opened", "ci.result", "comments.settled", "settle.passed", "last_gates.start", "last_gates.passed", "last_gates.gave_up", "run.end", "run.reopened", "run.closed", "notify",
})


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


def told(run_dir: Path, record: dict[str, Any]) -> None:
    """Start the user's notify command for an event worth telling; never raises."""

    if record.get("event") not in MILESTONES:
        return
    user = _user()
    if not user or not user.notify_command:
        return
    payload = {"project": run_dir.parent.parent.name, "issue": run_dir.parent.name, "run": str(run_dir), **record}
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
