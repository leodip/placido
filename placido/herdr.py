"""The few Herdr commands placido uses, called through the herdr CLI's JSON output."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from placido.proc import TIMED_OUT, Result, run_command


# Runs one herdr command with a timeout in seconds; None waits as long as Herdr does.
HerdrRunner = Callable[[list[str], "float | None"], Result]


# The code of a HerdrError for a herdr command that did not answer in time, unlike
# Herdr's own "timeout" for an agent that did not reach a state in time.
UNANSWERED = "unanswered"


class HerdrError(RuntimeError):
    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


FIRST_TAB = "placido"  # the label of a workspace's first tab: the shell placido runs in


# Where the issues' checkouts go, a folder a repository: Herdr's own place for worktrees,
# where placido's were before it made them itself. In a list, so the test suite can
# point it at a temporary folder.
WORKTREES: list[Path] = [Path.home() / ".herdr" / "worktrees"]


@dataclass(frozen=True)
class Worktree:
    path: Path
    branch: str
    workspace_id: str
    pane_id: str


@dataclass(frozen=True)
class AgentInfo:
    status: str
    session: dict[str, Any] | None  # Herdr's agent_session: source, agent, kind, value


REAL_RUNNER: list[HerdrRunner] = [run_command]  # what Herdr() runs commands with


class Herdr:
    def __init__(self, run: HerdrRunner | None = None) -> None:
        # Looked up when made, not when defined, so the test suite can refuse every
        # real herdr call: tests once reopened their temporary repositories as
        # workspaces in the user's own Herdr (2026-10-02).
        self.run = run if run is not None else REAL_RUNNER[0]

    def call(self, *args: str, timeout: float | None = 60) -> dict[str, Any]:
        """Run `herdr <args>` and return its result; Herdr reports errors as JSON too."""

        result = self.run(["herdr", *args], timeout)
        if result.code == 0 and not result.out.strip():
            return {}  # some commands, such as report-metadata, print nothing on success
        data = _last_json(result.out)
        if data is None:
            code = UNANSWERED if result.code == TIMED_OUT else ""
            raise HerdrError(f"herdr {args[0]} {args[1]}: {result.out.strip() or f'exit {result.code}'}", code)
        if "error" in data or result.code != 0:
            error = data.get("error") or {}
            message = error.get("message") or result.out.strip()
            raise HerdrError(f"herdr {args[0]} {args[1]}: {message}", error.get("code", ""))
        return data.get("result", {})

    def create_worktree(self, repo: Path, branch: str, base: str, label: str) -> Worktree:
        """A checkout of a new branch, in a workspace of its own.

        Decided with the user 2026-11-30: the workspace is one of Herdr's own, at the top
        of the sidebar under a short label that names the issue, and not one made with
        `herdr worktree create`, which Herdr lists under the repository's workspace.
        Its first tab is the shell placido runs in; each step's agent gets a tab after
        it. So placido makes the Git worktree itself."""

        path = WORKTREES[0] / repo.name / branch.replace("/", "-")
        # Creating a worktree checks out the whole tree, which takes a while on big repositories.
        done = self.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", branch, str(path), base], 300)
        if done.code != 0:
            raise HerdrError(f"git worktree add: {done.out.strip() or f'exit {done.code}'}")
        try:
            return self._workspace(path, label, branch)
        except HerdrError:
            # No workspace, so no run: take the checkout and its new branch away again.
            self.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(path)], 120)
            self.run(["git", "-C", str(repo), "branch", "-D", branch], 60)
            raise

    def open_worktree(self, repo: Path, path: Path, label: str) -> Worktree:
        """Open an existing checkout in a workspace again, as create_worktree made it."""

        return self._workspace(path, label, "")

    def _workspace(self, path: Path, label: str, branch: str) -> Worktree:
        result = self.call("workspace", "create", "--cwd", str(path), "--label", label, "--no-focus", timeout=120)
        tab = str((result.get("tab") or {}).get("tab_id", ""))
        if tab:
            try:
                self.call("tab", "rename", tab, FIRST_TAB)
            except HerdrError:
                pass  # a label only
        return Worktree(
            path=path, branch=branch, workspace_id=str(result["workspace"]["workspace_id"]),
            pane_id=str(result["root_pane"]["pane_id"]),
        )

    def workspace_exists(self, workspace_id: str) -> bool:
        try:
            self.call("workspace", "get", workspace_id)
        except HerdrError as error:
            if error.code == "workspace_not_found":
                return False
            raise
        return True

    def remove_worktree(self, workspace_id: str, repo: Path, path: Path, force: bool = False) -> None:
        """Remove the checkout and close its workspace; the branch stays. Without force,
        Git refuses a checkout with changes (dirty_worktree_requires_force). A workspace
        that is gone already is fine; one that will not close is an error with the code
        workspace_not_closed, raised once the checkout is removed."""

        done = self.run(["git", "-C", str(repo), "worktree", "remove", *(["--force"] if force else []), str(path)], 120)
        if done.code != 0:
            dirty = "use --force" in done.out or "contains modified or untracked files" in done.out
            raise HerdrError(f"git worktree remove: {done.out.strip() or f'exit {done.code}'}",
                             "dirty_worktree_requires_force" if dirty else "worktree_not_removed")
        if not workspace_id:
            return
        try:
            self.call("workspace", "close", workspace_id)
        except HerdrError as error:
            if error.code != "workspace_not_found":
                raise HerdrError(str(error), "workspace_not_closed") from None

    def create_tab(
        self, workspace_id: str, cwd: Path, label: str, env: dict[str, str] | None = None
    ) -> str:
        """A new tab in the workspace, its shell given env; returns the tab's pane."""

        pairs = [arg for key, value in (env or {}).items() for arg in ("--env", f"{key}={value}")]
        result = self.call(
            "tab", "create", "--workspace", workspace_id, "--cwd", str(cwd), "--label", label,
            *pairs, "--no-focus",
        )
        return result["root_pane"]["pane_id"]

    def start_agent(self, name: str, kind: str, pane_id: str, args: list[str]) -> None:
        self.call(
            "agent", "start", name, "--kind", kind, "--pane", pane_id, "--timeout", "120000",
            "--", *args, timeout=150,
        )

    def prompt(self, name: str, text: str) -> None:
        self.call("agent", "prompt", name, text)

    def wait(self, name: str, until: tuple[str, ...], timeout: float | None = None) -> str:
        """Wait for one of the given states and return it; None waits indefinitely."""

        args = ["agent", "wait", name]
        for state in until:
            args += ["--until", state]
        if timeout is not None:
            args += ["--timeout", str(int(timeout * 1000))]
        result = self.call(*args, timeout=None if timeout is None else timeout + 30)
        return result.get("agent", {}).get("agent_status", "")

    def agent(self, name: str) -> AgentInfo:
        result = self.call("agent", "get", name)
        agent = result.get("agent", {})
        return AgentInfo(agent.get("agent_status", ""), agent.get("agent_session"))

    def read(self, pane_id: str, source: str = "recent-unwrapped", lines: int = 200) -> str:
        """The pane's screen as plain text, whether or not an agent still runs in it."""

        result = self.run(
            ["herdr", "pane", "read", pane_id, "--source", source, "--lines", str(lines)], 60
        )
        if result.code != 0:
            raise HerdrError(f"herdr pane read: {result.out.strip()}")
        return result.out

    def focus_workspace(self, workspace_id: str) -> None:
        self.call("workspace", "focus", workspace_id)

    def tab_of(self, pane_id: str) -> str:
        return self.call("pane", "get", pane_id)["pane"]["tab_id"]

    def close_tab(self, tab_id: str) -> None:
        self.call("tab", "close", tab_id)

    def focus_tab(self, tab_id: str) -> None:
        self.call("tab", "focus", tab_id)

    def run_in_pane(self, pane_id: str, command: str) -> None:
        """Type a command into the pane's shell and press Enter."""

        self.call("pane", "run", pane_id, command)

    def send_keys(self, pane_id: str, *keys: str) -> None:
        self.call("pane", "send-keys", pane_id, *keys)

    def notify(self, title: str, body: str, sound: str = "none") -> None:
        self.call("notification", "show", title, "--body", body, "--sound", sound)


def _last_json(text: str) -> dict[str, Any] | None:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return None
