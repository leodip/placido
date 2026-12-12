"""One step of a run: a role's agent in its own Herdr tab, prompted, awaited, and recorded."""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from placido import alerts, codexd, decisions, gate, outcomes, runlog, status, tell
from placido import ask as ask_
from placido.config import AgentSpec
from placido.herdr import UNANSWERED, Herdr, HerdrError

# Decided 2026-10-02: agents run with every approval bypassed, as GBD did, so a run
# never stalls on a permission prompt. Codex also runs its hooks without the review
# it asks for whenever a hook changes, since Herdr's hook reports the session ID that
# finds the transcript. pi has no approval system.
UNATTENDED = {
    "claude": ["--dangerously-skip-permissions"],
    "codex": ["--dangerously-bypass-approvals-and-sandbox", "--dangerously-bypass-hook-trust"],
    # agy also needs settings no flag gives: see agy_settings.
    "agy": ["--dangerously-skip-permissions"],
    "pi": [],
}

# Decided 2026-10-16: agents keep no memory across sessions. On #596 a fixer that had
# read an outside contributor's pull request wrote a note into the project's Claude
# memory, which every later session in the project loads, the user's own included. An
# agent knows what its skill, its prompt, and the project's notes tell it. Measured
# with claude 2.1.302: a session given this file saw no memory index, and one without
# it saw the project's. Codex's memories are off by default; this keeps them off.
NO_MEMORY = {
    "claude": ["--settings", str(Path(__file__).with_name("claude-settings.json"))],
    "codex": ["-c", "features.memories=false"],
    # agy needs nothing: its CLI ships with knowledge items, Antigravity's memory, off
    # (`cascade-knowledge-config` enabled: false in 1.5.14's built-in flags), and no
    # setting turns them on. It keeps every conversation on disk for /resume, but a new
    # one, in print or interactive mode, saw nothing of an earlier one in the same folder
    # and had no tool to search them (measured 2026-11-21).
    "agy": [],
    "pi": [],
}

# Decided 2026-10-23: no agent stops at its start to offer an update. On #638 codex
# 0.163.0 offered 0.164.0, its reviewer's tab waited on that, and the update the user
# picked there quit codex, so placido's prompt went to the shell and the review
# stopped. Claude updates itself in the background without asking.
NO_UPDATE_PROMPT = {
    "claude": [],
    "codex": ["-c", "check_for_update_on_startup=false"],
    "agy": [],  # agy 1.5.14 offered no update at its start
    "pi": [],
}

# Decided 2026-11-01: codex runs the model placido names, in no mode the user turned on
# for their own sessions. On #707 the user had switched Daybreak on in an interactive
# codex (it writes `daybreak = true` to ~/.codex/config.toml), every codex placido
# started read that file, and the server refused the review's gpt-6.1-sol under
# Daybreak. Measured with codex 0.166.0: with that file, `-c daybreak=false` answered.
NO_USER_MODES = {
    "claude": [],
    "codex": ["-c", "daybreak=false"],
    "agy": [],  # its --model and --effort win over the user's own /model choice
    "pi": [],
}

# Decided 2026-11-21: agy (Antigravity) runs as freely as the others do with their
# bypasses. --dangerously-skip-permissions covers commands, the network, and tools; a
# file outside the folder it starts in, such as its step folder's prompt and result,
# still asks unless allowNonWorkspaceAccess is on; its terminal sandbox, which hides
# ~/.ssh and cuts the network, stays off; and it asks once per new folder whether to
# trust it, which trustedWorkspaces answers for this session only (--settings is never
# saved). Measured with agy 1.5.14 through Herdr: with these, it read and wrote outside
# its folder, reached the network, and ran ssh, and asked nothing.
def agy_settings(cwd: Path | None) -> list[str]:
    settings: dict[str, Any] = {"allowNonWorkspaceAccess": True, "enableTerminalSandbox": False}
    if cwd is not None:
        settings["trustedWorkspaces"] = [str(cwd)]
    return ["--settings", json.dumps(settings, separators=(",", ":"))]


def quiet_args(agent: str) -> list[str]:
    """Flags that keep an agent to placido's settings: no memory, no update prompt, and
    none of the modes the user switched on for their own sessions."""

    return [*NO_MEMORY[agent], *NO_UPDATE_PROMPT[agent], *NO_USER_MODES[agent]]


INSTRUCTION = "Read {prompt} and do what it asks."

FOOTER = """

---

When you have finished, write your result to this file:

{result}

Placido takes that file as the sign that you are done, so write it last.
"""

# Added to every prompt when the user has an answer command (placido/tell.py): the
# agent's questions go to it, and nobody has to come to the agent's tab.
ASKING = """

---

**Questions go to an answerer, not to this conversation.** In this run somebody
answers in the user's place, and passes on to the user only what needs them. Wherever
your skill says to ask the user, to wait for the user in this conversation, or to
write a `Blocked:` result:

1. Write the question to a file in {step}: what it is about, what happens today, the
   options with what each breaks and for whom, and your recommendation with its
   reasoning. One question a file. Whoever answers has not read the code. What your
   skill has you tell the user before the first question, such as an interview's
   read-back with its assumptions, goes the same way: its answer says which
   assumptions are objected to.
2. Run `placido ask <file>`. What it prints is the answer, and it says who decided:
   the user, or their deputy. If it ends with `STILL WAITING` (exit 3), run the same
   command again, as often as needed; give your shell tool its longest timeout.
3. Record the answer where your skill says a decision is recorded, with who decided,
   and go on with your work in this same turn.

Never stop to wait for the user here: nobody is watching this tab. Only if
`placido ask` itself fails, ask as your skill says.
"""

# Dialog footers. Herdr reported the agent idle under Claude Code's bypass-mode warning
# on 2026-10-02, so placido also reads the screen and never types while one shows.
# Claude Code: "Enter to confirm · Esc to cancel". Codex: "enter continue · esc quit"
# (folder trust), "t trust all · enter review · esc close" (hook review), and
# "k keep & next · esc dismiss & close" (the warnings panel, opened by the user with F2).
# agy: "↑/↓ Navigate · enter Confirm" (folder trust) and "↑/↓ Navigate" (file access).
DIALOG_MARKERS = ("Enter to confirm", "Esc to cancel", "esc quit", "esc close", "esc dismiss", "↑/↓ Navigate")

@dataclass(frozen=True)
class TrustDialog:
    question: str  # text that identifies the dialog
    yes: str  # the option that trusts the folder
    selected: str  # the mark on the selected option


# Claude Code asks once per new git root, and codex once per repository root, whether
# to trust the folder; no setting skips either. Decided 2026-10-02 (option B): placido
# answers yes itself, but only for these exact questions, and only once the selection
# is seen on the yes option.
TRUST_DIALOGS = (
    TrustDialog("Is this a project you created or one you trust?", "Yes, I trust this folder", "❯"),
    # Claude Code 2.1.336 asks this for each --add-dir folder it has not worked in: the
    # round's folder of a confined scan, new with every `placido pr` (#1017, 2026-12-03).
    # The folders are the ones placido itself names.
    TrustDialog("Is this a directory you created or one you trust?", "Yes, add it", "❯"),
    TrustDialog("Trust this folder? Codex can read, edit, and run files here", "Trust and continue", "›"),
    # agy is told its folder is trusted (agy_settings); this answers it should it ask.
    TrustDialog("Do you trust the contents of this project?", "Yes, I trust this folder", "> "),
)

# Claude Code can run commands in the background and end its turn while they run,
# waking the agent again when they finish. Herdr then reports the agent idle, which
# placido took for "stopped" and nudged, then gave up on (Goiabada #331, 2026-10-02).
# So the screen decides: a turn's footer ("done 6:01 PM · 1 shell, 1 monitor still
# running") or the status bar ("bypass permissions on · 1 shell") naming running
# shells or monitors means the agent is waiting, not done.
FOOTER_LINE = re.compile(r"\bdone \d{1,2}:\d{2}")
RUNNING = re.compile(r"·\s*\d+ (?:shells?|monitors?)\b")
# Antigravity does the same, and names its running commands in the last line of its
# screen: "auto · Gemini 4 Neon · high · 1 task(s) · /tasks". Placido did not read that
# line, so the fixer of Goiabada #965 was nudged while its browser tests ran, started
# them again, and was given up on two minutes later with the fix made (2026-12-02).
AGY_TASKS = re.compile(r"·\s*[1-9]\d* task\(s\)")
BACKGROUND_LIMIT = 3600  # longest wait on an agent's background work before nudging it
ASK_POLL = 5  # seconds between looks at whether the step's `placido ask` still waits for its answer
# Quitting with background work running asks first; placido stops the work, so no
# build or test of a finished step goes on in the worktree.
EXIT_BACKGROUND = ("Background work is running", "Exit and stop tasks")


def _missing(error: HerdrError) -> bool:
    """Herdr no longer knows the pane or tab."""

    return error.code.endswith("not_found") or "not found" in str(error)


def background_running(screen: str) -> bool:
    """Whether the agent's screen shows background work still running."""

    lines = screen.splitlines()[-30:]
    footers = [line for line in lines if FOOTER_LINE.search(line)]
    if footers and "still running" in footers[-1] and RUNNING.search(footers[-1]):
        return True
    bars = [line for line in lines if "permissions on" in line]
    if bars and RUNNING.search(bars[-1]):
        return True
    last = next((line for line in reversed(lines) if line.strip()), "")
    return bool(AGY_TASKS.search(last))


# Herdr error codes meaning the agent is no longer running in its pane.
GONE = ("agent_not_found", "agent_not_running", "agent_exited")
# Herdr calls that only ask about the agent, so asking again is safe, and how long placido
# keeps asking when Herdr does not answer. On #816 a test that ate the machine's memory
# kept one wait from answering for over a minute, and placido quit, leaving a finished
# slice uncommitted overnight; the machine was its own again 15 minutes later (2026-11-12).
REPEATABLE = ("wait", "agent")
STALL_LIMIT = 1800
STALL_PAUSE = 10

# How each agent quits by itself, so its session log is complete before its tab closes.
EXIT_COMMANDS = {"claude": "/exit", "codex": "/quit", "agy": "/exit", "pi": "/quit"}
EXIT_SECONDS = 30

SETTLE_SECONDS = 2  # an agent must stay ready this long before placido types into it
PROGRESS_SECONDS = 30  # how often the live view says an agent is still working
POLL_SECONDS = 2

FIX = (
    "Placido checked your output and found problems:\n{problems}\n"
    "Fix them, then write your result to {result} again."
)
MAX_FIXES = 3  # rejected results before the step ends as invalid

def _waiting(folder: Path) -> bool:
    """Whether the step's agent waits on a command of placido's that still runs."""

    return ask_.pending(folder) or gate.pending(folder)


# It tells a waiting agent to keep waiting: the fixer of Goiabada #965 read "you stopped"
# as an order, killed the browser tests it was waiting for, and started them again.
NUDGE = (
    "You stopped without writing {result}. If a command you started is still running, "
    "do not stop it or start it again: wait for it in this turn, without ending the turn. "
    "Then finish the task in {prompt}, and write your result to {result}."
)

# After a failed turn that waiting can cure, the same session carries on: nothing
# about the work was judged, and the agent keeps its context.
CONTINUE = (
    "Your last turn ended with an error ({error}), which has cleared. Carry on with the "
    "task in {prompt} from where you were, then write your result to {result}."
)
# A transient error reaches placido only after the agent's own retries (claude 10,
# codex 5, pi 3), so the outage is real: pause for minutes, not seconds.
TRANSIENT_PAUSES = (120, 300, 600)
QUOTA_MARGIN = 60  # seconds past a quota's reset before trying again
MAX_QUOTA_WAITS = 2  # a reset time that keeps being wrong must not hold a step forever


class AgentGone(RuntimeError):
    pass


@dataclass(frozen=True)
class StepResult:
    outcome: str  # success; no-result when the agent stopped without writing its result;
    # agent-exited when the agent quit, for example after a dialog was answered "no";
    # invalid when the result kept failing its check; or a failed turn's kind from
    # outcomes.KINDS (refusal, quota, unavailable, transient, auth, context, error)
    path: Path  # the step folder
    agent: str = ""  # the agent's Herdr name and pane, for resuming a kept-open agent
    pane: str = ""
    failure: outcomes.Failure | None = None  # why the agent's turn failed, if it did


def launch_args(
    spec: AgentSpec, confined_to: Path | None = None, reads: tuple[Path, ...] = (), cwd: Path | None = None,
) -> list[str]:
    """cwd: the folder the agent starts in, which agy is told to trust."""

    quiet = quiet_args(spec.agent)
    if confined_to is not None:
        return [*spec.args(), *quiet, *confined_args(spec.agent, confined_to, reads)]
    extra = agy_settings(cwd) if spec.agent == "agy" else []
    return [*spec.args(), *quiet, *UNATTENDED[spec.agent], *extra]


# Agents that can run confined: reading only their step folder and the folders they are
# given, writing only in their step folder, with no shell (claude) or no network
# (codex), and none of UNATTENDED's bypasses. For an agent that reads what nobody has
# vetted yet, such as an outside contributor's pull request before `placido pr` runs
# any of it. Measured on 2026-10-16 with a fake worktree: claude in dontAsk mode read
# the folders it was given and wrote in its own, and was refused a write elsewhere, a
# shell command, and a read outside them; codex in its workspace-write sandbox wrote in
# its own folder and was refused a write elsewhere ("Read-only file system") and the
# network. Codex's sandbox lets it write in /tmp unless told otherwise, so both
# exclusions are set; it can still read anywhere, but has nowhere to send what it
# reads. A dialog either shows, such as codex's review of changed hooks, goes to the
# user as any other. pi has no sandbox.
CONFINABLE = ("claude", "codex")


def confined_args(agent: str, folder: Path, reads: tuple[Path, ...]) -> list[str]:
    if agent == "claude":
        args = ["--permission-mode", "dontAsk"]
        for path in reads:
            args += ["--add-dir", str(path)]
        # An absolute path in a permission rule starts with //.
        return [*args, "--allowedTools", f"Edit(/{folder}/**)"]
    if agent == "codex":
        return [
            "-s", "workspace-write", "-a", "never",
            "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
            "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
        ]
    raise ValueError(f"{agent} cannot run confined")


def agent_name(role: str, pane_id: str) -> str:
    """A Herdr agent name, unique while the pane lives: implement-w8-p2."""

    return f"{role}-{pane_id.replace(':', '-')}".lower()[:32]


def find_transcript(session: dict[str, Any] | None, home: Path) -> Path | None:
    """The agent's own session log, from the native session Herdr's integration reported."""

    if not session or not session.get("value"):
        return None
    value = str(session["value"])
    if session.get("kind") == "path":
        path = Path(value)
        return path if path.is_file() else None
    patterns = {
        "claude": (home / ".claude" / "projects", f"*/{value}.jsonl"),
        "codex": (home / ".codex" / "sessions", f"**/rollout-*{value}.jsonl"),
        "agy": (home / ".gemini" / "antigravity-cli" / "brain", f"{value}/.system_generated/logs/transcript.jsonl"),
        "pi": (home / ".pi" / "agent" / "sessions", f"**/*_{value}.jsonl"),
    }
    folder, pattern = patterns.get(str(session.get("agent")), (None, ""))
    if folder is None:
        return None
    return next(iter(sorted(folder.glob(pattern))), None)


def next_step_number(run: runlog.Run) -> int:
    steps = run.path / "steps"
    return 1 + (len([p for p in steps.iterdir() if p.is_dir()]) if steps.is_dir() else 0)


class Step:
    """Runs one role's agent to completion; every action goes to the event log."""

    def __init__(
        self,
        run: runlog.Run,
        herdr: Herdr,
        workspace_id: str,
        cwd: Path,
        home: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        env: dict[str, str] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        quota_wait: int = 2 * 3600,
        wall: Callable[[], float] = time.time,
        show_status: bool = True,
    ) -> None:
        self.show_status = show_status  # False: the run's status is not this step's to say
        self.env = env or {}
        self.sleep = sleep
        self.quota_wait = quota_wait  # longest wait for a quota reset before giving up the step
        self.wall = wall  # epoch time, to compare with a quota's reset
        self.run = run
        self.herdr = herdr
        self.workspace_id = workspace_id
        self.cwd = cwd
        self.home = home or Path.home()
        self.clock = clock

    def __call__(
        self,
        role: str,
        spec: AgentSpec,
        task: str,
        name: str | None = None,
        interactive: bool = False,
        check: Callable[[Path], list[str]] | None = None,
        keep_open: bool = False,
        ask: Callable[[Path], str | None] | None = None,
        confined: tuple[Path, ...] | None = None,
        folder: Path | None = None,
    ) -> StepResult:
        """Run the step. An interactive step is a conversation with the user, so an idle
        agent is waiting for them rather than done. check, given the result file,
        returns problems with it, which the agent is asked to fix. ask, given the result
        file, returns the question in it when the agent needs the user's decision: the
        user is brought to the agent's tab, and the step goes on once the agent writes
        its result again. The agent's tab is closed afterwards, once its output is safe,
        unless keep_open. confined, the folders the agent may read: it then starts in its
        step folder, confined as CONFINABLE describes, rather than in the worktree. folder:
        one the caller made already (runlog.Run.new_step_dir), as steps that run at once
        must, since their prompts name it."""

        if confined is not None and spec.agent not in CONFINABLE:
            raise ValueError(f"{spec.agent} cannot run confined")
        folder, prompt, result = self._new_step(name or role, task, folder)
        began = self.clock()
        self.run.event("step.start", step=folder.name, role=role)

        # PLACIDO_STEP_DIR and PLACIDO_RUN_DIR tell tools the agent runs, such as `placido
        # mutate` and `placido gate`, where to record.
        env = {**self.env, "PLACIDO_STEP_DIR": str(folder), "PLACIDO_RUN_DIR": str(self.run.path)}
        cwd = folder if confined is not None else self.cwd
        pane = self.herdr.create_tab(self.workspace_id, cwd, folder.name, env)
        agent = agent_name(role, pane)
        self.run.event(
            "agent.start", step=folder.name, agent=spec.agent, model=spec.model,
            effort=spec.effort, pane=pane, name=agent, **({"confined": True} if confined is not None else {}),
        )
        self._status(status.text(status.WORKING, status.label(folder.name)))
        if spec.agent == "codex":
            codexd.ensure(self.run)  # its shared daemon must not run from a worktree
        args = launch_args(spec, folder, confined) if confined is not None else launch_args(spec, cwd=cwd)
        try:
            self.herdr.start_agent(agent, spec.agent, pane, args)
        except HerdrError as error:
            # A dialog, such as a one-time warning, holds the agent before it is ready;
            # the readiness check before the first prompt gets the user for it.
            if error.code != "agent_not_ready":
                raise
        return self._conduct(
            agent, pane, folder, prompt, result, spec.agent, began, "startup", interactive, check,
            keep_open, ask,
        )

    def resume(
        self,
        role: str,
        kind: str,
        agent: str,
        pane: str,
        task: str,
        name: str | None = None,
        check: Callable[[Path], list[str]] | None = None,
        keep_open: bool = False,
        ask: Callable[[Path], str | None] | None = None,
        folder: Path | None = None,
    ) -> StepResult:
        """A new step with an agent kept open by an earlier one, such as the reviewer in a
        later round, whose resumed session keeps its context and its cache."""

        folder, prompt, result = self._new_step(name or role, task, folder)
        began = self.clock()
        self.run.event("step.start", step=folder.name, role=role, resumed=agent)
        return self._conduct(
            agent, pane, folder, prompt, result, kind, began, "work", False, check, keep_open, ask
        )

    def _new_step(self, name: str, task: str, folder: Path | None = None) -> tuple[Path, Path, Path]:
        folder = folder or self.run.new_step_dir(name)
        prompt, result = folder / "prompt.md", folder / "result.md"
        asking = ASKING.format(step=folder) if tell.ask_command() else ""
        prompt.write_text(task.rstrip() + asking + FOOTER.format(result=result), encoding="utf-8")
        return folder, prompt, result

    def _conduct(
        self, agent: str, pane: str, folder: Path, prompt: Path, result: Path, kind: str,
        began: float, phase: str, interactive: bool,
        check: Callable[[Path], list[str]] | None, keep_open: bool,
        ask: Callable[[Path], str | None] | None = None,
    ) -> StepResult:
        failure = None
        try:
            self._work(agent, pane, folder, INSTRUCTION.format(prompt=prompt), phase)
            outcome, failure = self._finish(
                agent, pane, folder, prompt, result, kind, interactive, check, ask
            )
        except AgentGone:
            self.run.event("agent.exited", step=folder.name, name=agent)
            outcome = "success" if result.is_file() else "agent-exited"
            self._notify(f"{agent} exited", f"{folder.name} stopped because the agent quit",
                         mail=outcome == "agent-exited")

        self._record(agent, pane, folder, kind, keep_open)
        self.run.event(
            "step.end", step=folder.name, outcome=outcome, seconds=round(self.clock() - began, 1)
        )
        if outcome != "success":
            self._status(status.text(status.WORKING, f"{status.label(folder.name)} {outcome.replace('-', ' ')}"))
        return StepResult(outcome, folder, agent, pane, failure)

    def _finish(
        self,
        agent: str,
        pane: str,
        folder: Path,
        prompt: Path,
        result: Path,
        kind: str,
        interactive: bool,
        check: Callable[[Path], list[str]] | None,
        ask: Callable[[Path], str | None] | None = None,
    ) -> tuple[str, outcomes.Failure | None]:
        """Get a result that passes its check: nudge once when it is missing, and send
        the check's problems back to the agent up to MAX_FIXES times. A turn that failed
        is waited out when a pause can cure it, and otherwise ends the step with its kind."""

        nudged, fixes, retries, quota_waits = False, 0, 0, 0
        while True:
            if not result.is_file():
                if interactive:
                    self._converse(agent, pane, folder, result)
                else:
                    self._ready(agent, pane, folder, "work")  # make sure it has really stopped
            if not result.is_file() and not interactive and _waiting(folder):
                # Its `placido ask` still waits for the answer, or its `placido gate` still
                # runs: the agent has not stopped, though Herdr may call one that sits on a
                # shell command idle.
                while _waiting(folder):
                    self.sleep(ASK_POLL)
                continue
            if not result.is_file() and not interactive:
                failure = self._failure(agent, pane, folder, kind)
                if failure is not None:
                    pause = None
                    if failure.kind == "transient" and retries < len(TRANSIENT_PAUSES):
                        pause, retries = TRANSIENT_PAUSES[retries], retries + 1
                    elif failure.kind == "quota" and quota_waits < MAX_QUOTA_WAITS:
                        pause = self._quota_pause(failure)
                        quota_waits += pause is not None
                    if pause is None:
                        self.run.event(
                            "agent.failed", step=folder.name, name=agent, kind=failure.kind,
                            message=failure.message, resets_at=failure.resets_at,
                        )
                        return failure.kind, failure
                    self._wait_out(agent, folder, failure, pause)
                    self._work(agent, pane, folder, CONTINUE.format(
                        error=failure.message[:200], prompt=prompt, result=result,
                    ), "work")
                    continue
            if not result.is_file():
                if nudged:
                    return "no-result", None
                nudged = True
                self.run.event("agent.nudge", step=folder.name, reason="no result file")
                self._work(agent, pane, folder, NUDGE.format(result=result, prompt=prompt), "work")
                continue
            question = ask(result) if ask else None
            if question is not None:
                self._question(agent, pane, folder, result, question)
                continue
            problems = check(result) if check else []
            if not problems:
                return "success", None
            fixes += 1
            self.run.event("result.rejected", step=folder.name, problems=problems)
            if fixes > MAX_FIXES:
                return "invalid", None
            result.unlink()
            listed = "\n".join(f"- {problem}" for problem in problems)
            # The agent wrote its result, so it waits on nothing that still runs: on #813
            # and #816 the interviewer's leftover test run and probe server held the vet's
            # findings back for up to BACKGROUND_LIMIT (2026-11-12).
            self._work(agent, pane, folder, FIX.format(problems=listed, result=result), "work", done=True)

    def _failure(self, agent: str, pane: str, folder: Path, kind: str) -> outcomes.Failure | None:
        """Why the agent's last turn failed, from its transcript, or from its screen
        when the transcript cannot be found."""

        now = datetime.fromtimestamp(self.wall()).astimezone()
        transcript = find_transcript(self._known_session(folder) or self._session(agent, folder), self.home)
        if transcript is not None:
            return outcomes.last_failure(transcript, kind, now)
        return outcomes.screen_failure(self._screen(pane, source="visible"), now)

    def _quota_pause(self, failure: outcomes.Failure) -> float | None:
        """Seconds to wait for a quota to reset, or None when the reset is unknown or
        further away than quota_wait."""

        if failure.resets_at is None:
            return None
        pause = max(0.0, failure.resets_at - self.wall()) + QUOTA_MARGIN
        return pause if pause <= self.quota_wait + QUOTA_MARGIN else None

    def _wait_out(self, agent: str, folder: Path, failure: outcomes.Failure, pause: float) -> None:
        until = time.strftime("%H:%M", time.localtime(self.wall() + pause))
        if failure.kind == "quota":
            self.run.event("agent.quota_wait", step=folder.name, name=agent, seconds=round(pause),
                           resets_at=failure.resets_at, message=failure.message)
            self._notify(f"{folder.name} waits for quota", f"{failure.message[:120]} · trying again at {until}")
            self._status(status.text(status.WAITING, f"quota until {until}"))
        else:
            self.run.event("agent.retry", step=folder.name, name=agent, kind=failure.kind,
                           seconds=round(pause), message=failure.message)
            self._status(status.text(status.WAITING, f"{failure.kind} error, retry at {until}"))
        self.sleep(pause)
        self._status(status.text(status.WORKING, status.label(folder.name)))

    def _question(self, agent: str, pane: str, folder: Path, result: Path, question: str) -> None:
        """Bring the user to the agent's tab for its question, keeping the question in the
        step folder, and wait while they talk until the agent writes its result again."""

        kept = folder / decisions.QUESTION.format(n=decisions.asked(folder) + 1)
        result.rename(kept)
        self.run.event("agent.question", step=folder.name, name=agent, question=question, file=kept.name)
        self._notify(f"{folder.name} asks you", f"{question[:160]} · answer in the {folder.name} tab")
        self._status(status.text(status.YOU, f"answer in {status.label(folder.name)}"))
        self._converse(agent, pane, folder, result, told=True)
        self.run.event("agent.answered", step=folder.name, name=agent)

    def _converse(self, agent: str, pane: str, folder: Path, result: Path, told: bool = False) -> None:
        """Wait out a conversation with the user until the result appears. An idle agent
        without a result is waiting for the user's answer. told: the user was already
        notified."""

        while not result.is_file():
            state = self._call(self.herdr.wait, agent, ("idle", "done", "blocked"))
            if result.is_file():
                return
            if state == "blocked" or self._dialog(pane):
                if not self._answer_known(pane, folder):
                    self._needs_user(agent, pane, folder, "work")
                continue
            self._status(status.text(status.YOU, f"answer in {status.label(folder.name)}"))
            if not told:
                self._notify(f"{folder.name} needs you", f"answer in the {folder.name} tab")
                self.run.event("agent.waiting", step=folder.name, name=agent)
                told = True
            self._call(self.herdr.wait, agent, ("working", "blocked"))
            self._status(status.text(status.WORKING, status.label(folder.name)))

    def _work(self, agent: str, pane: str, folder: Path, text: str, phase: str, done: bool = False) -> None:
        """Prompt the agent once it is truly ready, then wait until it settles. done: the
        agent's last turn ended with its result, so its background work is not waited on."""

        self._ready(agent, pane, folder, phase, done=done)
        self._status(status.text(status.WORKING, status.label(folder.name)))
        self._call(self.herdr.prompt, agent, text)
        # Only states the prompt leads to: Herdr returns at once when the current state
        # matches, so waiting for idle here returned before the agent had even started.
        try:
            self._call(self.herdr.wait, agent, ("working", "blocked"), timeout=60)
        except HerdrError as error:
            if error.code != "timeout":
                raise
        # Recorded as soon as the agent works, while Herdr knows it: once the agent
        # exits, Herdr forgets it, and an interrupted step still needs its transcript.
        self._session(agent, folder)
        self._ready(agent, pane, folder, "work", settle=False)

    def _ready(
        self, agent: str, pane: str, folder: Path, phase: str, settle: bool = True, done: bool = False,
    ) -> None:
        """Return once the agent is idle with no dialog showing, getting the user for any
        dialog. Herdr's status alone is not enough: it once reported idle under a dialog,
        and the prompt's Enter answered it. done: the agent finished with a result, so
        background work still running is not waited on."""

        began = self.clock()
        background: float | None = None  # when the agent was first seen waiting on background work
        while True:
            status = self._status_of(agent)
            if status in ("working", "unknown"):
                try:
                    self._call(
                        self.herdr.wait, agent, ("idle", "done", "blocked"), timeout=PROGRESS_SECONDS
                    )
                except HerdrError as error:
                    if error.code != "timeout":
                        raise
                    self._progress(folder, agent, self.clock() - began)
                continue
            if status == "blocked" or self._dialog(pane):
                if not self._answer_known(pane, folder):
                    self._needs_user(agent, pane, folder, phase)
                continue
            # Waited the limit out, or the result says it is done whatever still runs: no wait.
            waiting = (not done and not (background is not None and background < 0)
                       and not (folder / "result.md").is_file())
            if waiting and background_running(self._screen(pane, source="visible")):
                if background is None:
                    background = self.clock()
                    self.run.event("agent.background", step=folder.name, name=agent)
                if self.clock() - background < BACKGROUND_LIMIT:
                    self._await_background(agent, folder, began)
                    continue
                self.run.event("agent.background_limit", step=folder.name, name=agent,
                               seconds=round(self.clock() - background))
                background = -1.0
            elif background is not None and background >= 0:
                self.run.event("agent.background_done", step=folder.name, name=agent,
                               seconds=round(self.clock() - background, 1))
                background = None
            if not settle:
                return
            self.sleep(SETTLE_SECONDS)
            if self._status_of(agent) in ("idle", "done") and not self._dialog(pane):
                return

    def _await_background(self, agent: str, folder: Path, began: float) -> None:
        """Wait for an agent idle on its background work to be woken by it."""

        try:
            self._call(self.herdr.wait, agent, ("working", "blocked"), timeout=PROGRESS_SECONDS)
        except HerdrError as error:
            if error.code != "timeout":
                raise
            self._progress(folder, agent, self.clock() - began, "waiting on its background work")

    def _answer_known(self, pane: str, folder: Path) -> bool:
        """Answer an agent's folder-trust question with yes; False when the screen shows
        anything else, so the user is asked instead."""

        for _ in range(3):
            screen = self._screen(pane, source="visible")
            dialog = next((d for d in TRUST_DIALOGS if d.question in screen), None)
            if dialog is None:
                return False
            selected = next((line for line in screen.splitlines() if dialog.selected in line), "")
            if dialog.yes in selected:
                self._call(self.herdr.send_keys, pane, "enter")
                self.run.event("agent.trusted", step=folder.name, pane=pane)
                self.sleep(POLL_SECONDS)
                return True
            self._call(self.herdr.send_keys, pane, "down")
            self.sleep(0.5)
        return False

    def _progress(self, folder: Path, agent: str, seconds: float, doing: str = "working") -> None:
        self.run.progress(f"{folder.name} · {agent} {doing}", seconds)

    def _needs_user(self, agent: str, pane: str, folder: Path, phase: str) -> None:
        (folder / f"blocked-{phase}.txt").write_text(self._screen(pane), encoding="utf-8")
        self.run.event("agent.blocked", step=folder.name, name=agent, phase=phase)
        self._status(status.text(status.YOU, f"dialog in {status.label(folder.name)}"))
        self._notify(f"{agent} needs you", f"{folder.name} is waiting on a question")
        while self._status_of(agent) == "blocked" or self._dialog(pane):
            self.sleep(POLL_SECONDS)
        self.run.event("agent.unblocked", step=folder.name, name=agent)

    def _status_of(self, agent: str) -> str:
        return self._call(self.herdr.agent, agent).status

    def _call(self, method: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Call Herdr about the agent, turning "the agent is gone" into AgentGone. A
        question Herdr does not answer is asked again, for up to STALL_LIMIT."""

        stalled: float | None = None
        name = getattr(method, "__name__", "")
        while True:
            try:
                answer = method(*args, **kwargs)
            except HerdrError as error:
                if error.code in GONE:
                    raise AgentGone(str(error)) from None
                if error.code != UNANSWERED or name not in REPEATABLE:
                    raise
                if stalled is None:
                    stalled = self.clock()
                    self.run.event("herdr.stalled", call=name, error=str(error))
                if self.clock() - stalled >= STALL_LIMIT:
                    raise
                self.sleep(STALL_PAUSE)
                continue
            if stalled is not None:
                self.run.event("herdr.answered", call=name, seconds=round(self.clock() - stalled, 1))
            return answer

    def _dialog(self, pane: str) -> bool:
        """Whether a dialog shows: a footer one has, or a trust question placido answers.
        The question is enough by itself: Claude Code 2.1.346 changed the footer of its
        question about an added folder to "… · esc to exit", Herdr reported the agent
        idle under it, and `placido pr 1158`'s scan was prompted into the question, then
        given up on with no result (2026-12-12)."""

        screen = self._screen(pane, source="visible")
        tail = "\n".join(screen.splitlines()[-15:])
        return any(marker in tail for marker in DIALOG_MARKERS) or any(d.question in screen for d in TRUST_DIALOGS)

    def _notify(self, title: str, body: str, mail: bool = False) -> None:
        """Notify the user, naming the issue, since several can be in flight at once."""

        alerts.notify(self.run, self.herdr, title, body, mail=mail)

    def close_agent(self, agent: str, pane: str, folder: Path, kind: str) -> None:
        """Stop an agent left running, such as one from an interrupted run, keeping its
        screen and transcript in its step folder before its tab closes."""

        folder.mkdir(parents=True, exist_ok=True)
        try:
            working = self.herdr.agent(agent).status == "working"
        except HerdrError:
            working = False
        if working:
            # Interrupt its turn first, so it cannot go on changing the worktree.
            self.run.event("agent.interrupted", step=folder.name, name=agent)
            self.herdr.send_keys(pane, "esc")
            try:
                self.herdr.wait(agent, ("idle", "done", "blocked"), timeout=30)
            except HerdrError as error:
                if error.code not in GONE:
                    raise
        self._record(agent, pane, folder, kind, keep_open=False)

    def _record(self, agent: str, pane: str, folder: Path, kind: str, keep_open: bool) -> None:
        """Save the screen and the transcript, then close the tab, but only once the agent
        has exited and the copies are verified; otherwise keep the tab as evidence."""

        try:
            (folder / "screen.txt").write_text(self.herdr.read(pane), encoding="utf-8")
        except HerdrError as error:
            # The pane is gone, as when a resumed run tidies an attempt whose tab was
            # already closed: keep the screen saved back then.
            if not (folder / "screen.txt").is_file():
                (folder / "screen.txt").write_text(f"(screen unavailable: {error})\n", encoding="utf-8")
        session = self._session(agent, folder) or self._known_session(folder)
        if keep_open:
            self._copy_transcript(session, folder)
            return
        exited = self._exit(agent, kind, pane)
        copied = self._copy_transcript(session, folder)
        if not exited:
            self._keep_tab(folder, pane, "the agent did not exit")
        elif not copied:
            self._keep_tab(folder, pane, "the transcript was not copied")
        else:
            try:
                tab = self.herdr.tab_of(pane)
                self.herdr.close_tab(tab)
                self.run.event("tab.closed", step=folder.name, tab=tab)
            except HerdrError as error:
                if _missing(error):  # closed already, by placido or the user: nothing to keep
                    self.run.event("tab.gone", step=folder.name, pane=pane)
                else:
                    self._keep_tab(folder, pane, f"closing failed: {error}")

    def _session(self, agent: str, folder: Path) -> dict[str, Any] | None:
        try:
            session = self.herdr.agent(agent).session
        except HerdrError as error:
            if error.code not in GONE:
                self.run.event("herdr.warning", error=str(error))
            return None
        known = self._known_session(folder)
        if session and (known is None or known.get("value") != session.get("value")):
            self.run.event(
                "agent.session", step=folder.name, agent=session.get("agent"),
                kind=session.get("kind"), value=session.get("value"),
            )
        return session

    def _known_session(self, folder: Path) -> dict[str, Any] | None:
        """The session logged earlier for this step, for when the agent is already gone."""

        found = None
        for event in runlog.read_events(self.run.path):
            if event.get("event") == "agent.session" and event.get("step") == folder.name:
                found = {key: event.get(key) for key in ("agent", "kind", "value")}
        return found

    def _exit(self, agent: str, kind: str, pane: str = "") -> bool:
        """Ask the agent to quit and wait until it has; True once it is gone."""

        if self._gone(agent):
            return True
        try:
            self.herdr.prompt(agent, EXIT_COMMANDS[kind])
        except HerdrError as error:
            if error.code in GONE:
                return True
            self.run.event("herdr.warning", error=str(error))
            return False
        answered = False
        for _ in range(EXIT_SECONDS):
            self.sleep(1)
            if self._gone(agent):
                self.run.event("agent.exited", name=agent, by="placido")
                return True
            if not answered and pane and self._stop_background(agent, pane):
                answered = True
        return False

    def _stop_background(self, agent: str, pane: str) -> bool:
        """Answer "Exit and stop tasks" when quitting asks about background work; True if
        it did. Only with the selection seen on that option."""

        screen = self._screen(pane, source="visible")
        question, option = EXIT_BACKGROUND
        selected = next((line for line in screen.splitlines() if "❯" in line), "")
        if question not in screen or option not in selected:
            return False
        self.herdr.send_keys(pane, "enter")
        self.run.event("agent.background_stopped", name=agent)
        return True

    def _gone(self, agent: str) -> bool:
        try:
            self.herdr.agent(agent)
        except HerdrError as error:
            return error.code in GONE
        return False

    def _copy_transcript(self, session: dict[str, Any] | None, folder: Path) -> bool:
        transcript = find_transcript(session, self.home)
        if transcript is None:
            self.run.event("transcript.missing", step=folder.name)
            return False
        copy = folder / "transcript.jsonl"
        if copy.is_file() and copy.stat().st_size == transcript.stat().st_size > 0:
            return True  # copied when the step ended, and nothing was added since
        shutil.copyfile(transcript, copy)
        size = copy.stat().st_size
        if size == 0 or size != transcript.stat().st_size:
            self.run.event("transcript.unverified", step=folder.name, source=str(transcript))
            return False
        self.run.event("transcript.copied", step=folder.name, source=str(transcript), bytes=size)
        return True

    def _keep_tab(self, folder: Path, pane: str, reason: str) -> None:
        self.run.event("tab.kept", step=folder.name, pane=pane, reason=reason)
        self._notify(f"kept the {folder.name} tab", reason)

    def _screen(self, pane: str, source: str = "recent-unwrapped") -> str:
        try:
            return self.herdr.read(pane, source=source)
        except HerdrError as error:
            return f"(screen unavailable: {error})\n"

    def status(self, text: str) -> None:
        """Keep the run's status, for `placido status`."""

        self._status(text)

    def _status(self, text: str) -> None:
        if self.show_status:
            status.show(self.run.path, text)
