"""Run folders: run.json, the append-only events.jsonl, and one folder per step."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, TextIO

from placido import tell

Clock = Callable[[], datetime]

# One writer at a time across threads, such as `placido pr`'s reviewers running at once:
# an event line, or the number a new step folder takes.
WRITING = threading.RLock()


def local_now() -> datetime:
    return datetime.now().astimezone()


def runs_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("PLACIDO_RUNS_DIR") or Path.home() / "placido" / "runs")


def new_run_id(now: datetime) -> str:
    """Sortable and safe in paths, like 2026-10-02T153012."""

    return now.strftime("%Y-%m-%dT%H%M%S")


class Run:
    """One run of placido on one issue; the only writer of its events.jsonl."""

    def __init__(self, path: Path, clock: Clock = local_now, echo: TextIO | None = None) -> None:
        self.path = path
        self.clock = clock
        self.echo = echo

    @classmethod
    def create(
        cls,
        root: Path,
        project: str,
        issue: str,
        info: Mapping[str, Any],
        clock: Clock = local_now,
        echo: TextIO | None = None,
    ) -> "Run":
        started = clock()
        issue_dir = root / project / issue
        issue_dir.mkdir(parents=True, exist_ok=True)
        run_id = new_run_id(started)
        path, n = issue_dir / run_id, 1
        while path.exists():
            n += 1
            path = issue_dir / f"{run_id}-{n}"
        path.mkdir()
        record = {
            "run_id": path.name,
            "project": project,
            "issue": issue,
            "started": started.isoformat(timespec="seconds"),
            **info,
        }
        (path / "run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        return cls(path, clock, echo)

    @property
    def events_path(self) -> Path:
        return self.path / "events.jsonl"

    def event(self, kind: str, /, **fields: Any) -> dict[str, Any]:
        """Append one event; the file is closed after every line so a crash loses nothing."""

        with WRITING:
            record = {"ts": self.clock().isoformat(timespec="milliseconds"), "event": kind, **fields}
            with self.events_path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(record, ensure_ascii=False) + "\n")
            if self.echo is not None:
                print(format_event(record, colour=wants_colour(self.echo)), file=self.echo, flush=True)
        tell.told(self.path, record)
        return record

    def progress(self, label: str, seconds: float, said: str = "") -> None:
        """A live-view line only, not an event: the log records what happened, not waiting.
        said is the last thing the work printed, so a gate waiting on another run says so."""

        if self.echo is None:
            return
        minutes, secs = divmod(int(seconds), 60)
        line = f"{time.strftime('%H:%M:%S')}  …             {label} ({minutes}:{secs:02d})" + (f": {said}" if said else "")
        with WRITING:
            print(_paint(DIM, line) if wants_colour(self.echo) else line, file=self.echo, flush=True)

    def step_dir(self, number: int, name: str) -> Path:
        path = self.path / "steps" / f"{number:02d}-{name}"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def new_step_dir(self, name: str) -> Path:
        """The next step's folder, made at once under the lock, so steps starting at the
        same time never take the same number."""

        with WRITING:
            steps = self.path / "steps"
            number = 1 + (len([p for p in steps.iterdir() if p.is_dir()]) if steps.is_dir() else 0)
            return self.step_dir(number, name)


def read_events(path: Path) -> Iterator[dict[str, Any]]:
    """Yield the events of a run folder; a torn last line is skipped, not fatal."""

    try:
        lines = (path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def format_event(event: Mapping[str, Any], colour: bool = False) -> str:
    """One readable line: time, event name, then its fields as key=value.
    With colour, the time and the keys are dim, and the name and the values that say
    how things went stand out: red failed, yellow needs work or waits, green went well
    or is clean, cyan something starts."""

    ts = str(event.get("ts", ""))
    clock = ts[11:19] if len(ts) >= 19 else ts
    name = str(event.get("event", "?"))
    pad = " " * (12 - len(name))
    hue = _hue(event) if colour else None
    if colour and clock:
        clock = _paint(DIM, clock)
    if hue:
        name = _paint(hue, name)
    fields = " ".join(
        _field(key, value, colour) for key, value in event.items() if key not in ("ts", "event")
    )
    return f"{clock}  {name}{pad}  {fields}".rstrip()


def _field(key: str, value: Any, colour: bool) -> str:
    if not colour:
        return f"{key}={_value(value)}"
    hue = _value_hue(key, value)
    return _paint(DIM, f"{key}=") + (_paint(hue, _value(value)) if hue else _value(value))


# ANSI colours for the log on a terminal.
DIM, RED, GREEN, YELLOW, CYAN = "2", "31", "32", "33", "36"
# The last part of an event's name, as in agent.quota_wait.
FAILED = frozenset({"gave_up", "missing", "stalled", "chain_exhausted", "rejected", "unsalvaged"})
WARY = frozenset({
    "warning", "waiting", "wait", "quota_wait", "merge_waiting", "background_limit", "blocked", "asked",
    "question", "retry", "nudge", "interrupted", "deferred", "stopped", "unverified", "over",
})
WENT_WELL = frozenset({"passed", "merged", "sealed", "committed", "fixed", "done"})
# The words an outcome, verdict or decision is given in.
WORDS = {
    **dict.fromkeys(("success", "green", "passed", "merged", "done", "reviewed", "fixed", "clear", "merge", "pass"), GREEN),
    **dict.fromkeys(("deferred", "respecified", "abandoned", "escalated", "skipped", "none", "fix-here",
                     "request-changes", "concerns", "next round"), YELLOW),
    **dict.fromkeys(("failed", "red", "conflict", "error", "agent-exited", "no-result", "invalid", "refusal",
                     "auth", "interrupted", "timeout", "close"), RED),
}
WORDED = frozenset({"outcome", "verdict", "decision"})
# Counts that are clean at nothing: green then, and yellow or red as soon as there is one.
CLEAN_AT_NONE = {"findings": YELLOW, "kept": YELLOW, "blocking": RED}
# Counts and lists that matter only when there is something: plain at nothing.
TROUBLE = {
    **dict.fromkeys(("disputed", "deferred", "escalated", "unverified", "left", "reopened", "conflicts", "new",
                     "not-changed", "skipped"), YELLOW),
    **dict.fromkeys(("failed", "problems"), RED),
}


def wants_colour(stream: TextIO | None) -> bool:
    """Colour only on a terminal, and never when NO_COLOR is set (no-color.org)."""

    if stream is None or os.environ.get("NO_COLOR"):
        return False
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def _paint(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m"


def _hue(event: Mapping[str, Any]) -> str | None:
    tail = str(event.get("event", "")).rsplit(".", 1)[-1]
    if str(event.get("outcome")) in WORDS:
        return WORDS[str(event["outcome"])]
    if tail == "end" and "exit" in event:
        return GREEN if event["exit"] == 0 else RED
    if tail.endswith("failed") or tail in FAILED:
        return RED
    if tail in WARY:
        return YELLOW
    if tail in WENT_WELL:
        return GREEN
    return CYAN if tail == "start" else None


def _value_hue(key: str, value: Any) -> str | None:
    """The colour of a value that says how something went, such as findings=0 or exit=1."""

    if key in WORDED and isinstance(value, str):
        return WORDS.get(value)
    if key == "exit" and isinstance(value, int):
        return GREEN if value == 0 else RED
    if key == "passed" and isinstance(value, bool):
        return GREEN if value else RED
    if key == "fixed" and isinstance(value, int) and not isinstance(value, bool):
        return GREEN if value else None
    size = len(value) if isinstance(value, list) else value if isinstance(value, int) and not isinstance(value, bool) else None
    if size is None:
        return None
    if key in CLEAN_AT_NONE:
        return CLEAN_AT_NONE[key] if size else GREEN
    return TROUBLE.get(key) if size else None


def _value(value: Any) -> str:
    if not isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(value, ensure_ascii=False) if not value or any(c.isspace() for c in value) else value


def all_runs(root: Path) -> list[Path]:
    """Every run under the runs folder, across projects and issues, newest first."""

    runs = [run_json.parent for run_json in root.glob("*/*/*/run.json")]
    return sorted(runs, key=lambda run: (run / "run.json").stat().st_mtime, reverse=True)


def latest_run(root: Path) -> Path | None:
    runs = all_runs(root)
    return runs[0] if runs else None


def read_record(path: Path) -> dict[str, Any]:
    """A run's run.json."""

    return json.loads((path / "run.json").read_text(encoding="utf-8"))


def active_runs(root: Path, project: str, repo: str | None = None, unready: bool = False) -> list[Path]:
    """The project's runs that are ready for steps and not yet closed, newest first.
    With repo, only runs of that repository, so two projects sharing a folder name
    never mix. With unready, also runs whose worktree exists but never got ready,
    such as one whose setup failed, so `placido close` can clean them up.

    A run whose worktree is gone, or was taken over by a newer run of the same issue,
    is not active either: its worktree was removed outside placido, so nothing more
    can happen in it."""

    found = []
    claimed: set[str] = set()
    for run in all_runs(root):
        if run.parent.parent.name != project:
            continue
        if repo is not None:
            try:
                recorded = read_record(run).get("repo")
            except (OSError, ValueError):
                continue
            if recorded not in (None, repo):
                continue
        events = list(read_events(run))
        kinds = {event.get("event") for event in events}
        if "run.closed" in kinds or ("run.ready" not in kinds and not unready):
            continue  # a run stays selectable after it ends, until `placido close`
        worktree = next(
            (e.get("path") for e in reversed(events) if e.get("event") == "worktree.created"), None
        )
        if not worktree or worktree in claimed or not Path(worktree).is_dir():
            continue
        claimed.add(worktree)
        found.append(run)
    return found


def active_run(root: Path, project: str) -> Path | None:
    """The project's newest active run."""

    runs = active_runs(root, project)
    return runs[0] if runs else None


def last_event(path: Path, kind: str) -> dict[str, Any] | None:
    found = None
    for event in read_events(path):
        if event.get("event") == kind:
            found = event
    return found


def outcome(path: Path) -> str:
    """The outcome of the run's run.end event, or "unfinished" without one."""

    ends = [e for e in read_events(path) if e.get("event") == "run.end"]
    return str(ends[-1].get("outcome", "?")) if ends else "unfinished"


def resolve_run(arg: str, root: Path) -> Path:
    """A run folder given as a path, or relative to the runs folder as `runs` prints it."""

    path = Path(arg)
    return path if path.exists() or path.is_absolute() else root / path
