"""`placido ask`: an agent's question goes to the user's answer command.

Without that command, an agent asks in its own conversation and waits there, and the
user must come to its tab (placido/step.py). With it (placido/tell.py), the agent writes
its question to a file and runs `placido ask <file>`; what the command prints is the
answer, and the agent goes on in the same turn. The question and its answer are kept
beside the step's other files, and both are events, so a run's log still says what was
asked and what was decided.

An answer can take long when a person is asked after all, and an agent's shell gives a
command about ten minutes. So one call waits WAIT seconds, then ends with 3 and says to
run it again: the answer command is given the same PLACIDO_ASK_ID each time, and goes on
waiting for the same question.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

from placido import runlog, status, tell

WAIT = 540.0  # seconds one call waits for the answer
STILL_WAITING = 3


def pending(step: Path) -> bool:
    """Whether a `placido ask` of the step is waiting for its answer right now: one left
    its process id in the step's folder and still runs. The step's agent is then at
    work, whatever Herdr makes of an agent that sits on a shell command: #908's
    follow-ups judge was nudged for "no result file" nine seconds before its answer
    came (2026-11-30)."""

    for mark in step.glob("ask-*.pid"):
        try:
            os.kill(int(mark.read_text(encoding="utf-8").strip()), 0)
        except (OSError, ValueError):
            continue  # that ask is over, or its mark is not one
        return True
    return False


def main(file: str) -> int:
    def say(text: str) -> None:
        print(text, flush=True)

    command = tell.ask_command()
    if not command:
        say("placido ask: no answer command is set, so the user answers themselves: ask as your skill says.")
        return 2
    step_dir, run_dir = os.environ.get("PLACIDO_STEP_DIR"), os.environ.get("PLACIDO_RUN_DIR")
    if not step_dir or not run_dir:
        say("placido ask: run it from a placido step, which sets PLACIDO_STEP_DIR and PLACIDO_RUN_DIR")
        return 2
    try:
        question = Path(file).read_text(encoding="utf-8").strip()
    except OSError as error:
        say(f"placido ask: cannot read the question: {error}")
        return 2
    if not question:
        say("placido ask: the question file is empty")
        return 2
    key = hashlib.sha256(question.encode("utf-8")).hexdigest()[:16]
    step, run = Path(step_dir), runlog.Run(Path(run_dir))
    asked, answered = step / f"ask-{key}.md", step / f"answer-{key}.md"
    if answered.is_file():
        say(answered.read_text(encoding="utf-8").rstrip())
        return 0
    title = next((line.strip(" #*") for line in question.splitlines() if line.strip()), "")[:160]
    if not asked.is_file():
        asked.write_text(question + "\n", encoding="utf-8")
        run.event("agent.asked", step=step.name, question=title, file=str(asked))
    status.show(run.path, status.text(status.WAITING, f"an answer for {step.name}"))
    env = {**tell.environment(run.path), "PLACIDO_STEP_DIR": str(step), "PLACIDO_ASK_ID": key}
    mark = step / f"ask-{key}.pid"  # while it is here and this process runs, the step is not nudged (pending)
    mark.write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        done = subprocess.run(os.path.expanduser(command), shell=True, input=question + "\n", capture_output=True,
                              text=True, env=env, timeout=WAIT)
        code, out, err = done.returncode, done.stdout.strip(), done.stderr.strip()
    except subprocess.TimeoutExpired:
        code, out, err = STILL_WAITING, "", ""
    finally:
        mark.unlink(missing_ok=True)
    if code == STILL_WAITING:
        say("STILL WAITING: the answer is not in yet; a person may be deciding it. Run the same command again,"
            " as often as needed, and do nothing else meanwhile.")
        return STILL_WAITING
    if code != 0 or not out:
        run.event("agent.ask_failed", step=step.name, exit=code, error=(err or out)[-300:])
        status.show(run.path, status.text(status.WORKING, step.name))
        say(f"placido ask: the answer command failed (exit {code}): {(err or out)[-300:]}\n"
            "Ask the user as your skill says instead.")
        return 1
    answered.write_text(out + "\n", encoding="utf-8")
    run.event("agent.answered", step=step.name, question=title, file=str(answered), by="command")
    status.show(run.path, status.text(status.WORKING, step.name))
    say(out)
    return 0
