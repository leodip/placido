"""Read a project's .placido/config.toml over built-in defaults and resolve each role,
and the user's own ~/.config/placido/config.toml (email alerts), which no project
commits."""

from __future__ import annotations

import json
import os
import re
import shlex
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGENTS = ("claude", "codex", "agy", "pi")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TIERS = ("fast", "default")
ROLES = ("spec", "vet", "implement", "review", "fix", "comments", "retro", "scan", "judge", "decide")

DEFAULT_MODELS = {"claude": "opus", "codex": "gpt-6.2-sol", "agy": "gemini-4-neon", "pi": "deepseek/deepseek-v4.1-flash"}

DEFAULTS: dict[str, Any] = {
    "project": {"base": "main", "setup": "", "teardown": ""},
    "commands": {},
    # `fix` is what a fix is checked with before placido commits it (the review's, the
    # review comments', a follow-up's); without it, the slice gates. A project whose
    # slices run only its quick checks names its tests here (decided 2026-11-30).
    "gates": {"slice": [], "final": [], "last": [], "fix": []},
    "roles": {
        # The interview on Fable, the most capable Claude: every later step trusts the
        # agreement, and the vet found 1-3 problems in each of the six Opus agreements it
        # read. One session per issue, so the dearer model costs little. At high, where
        # Fable's gains level off, rather than xhigh (decided 2026-11-09).
        "spec": {"agent": "claude", "model": "fable", "effort": "high"},
        # Reads the agreement against the code before it is sealed, from another vendor
        # than the interview's (decided 2026-11-05, after #783). The vet and the review run
        # on Antigravity's Gemini 4 Neon at high, in place of Codex's gpt-6.2-sol at xhigh
        # (decided 2026-11-21).
        "vet": {"agent": "agy", "model": "gemini-4-neon", "effort": "high"},
        "implement": {"agent": "claude", "model": "opus", "effort": "high"},
        "review": {"agent": "agy", "model": "gemini-4-neon", "effort": "high"},
        # `fix` follows `implement`. `comments`, which judges the comments other reviewers
        # leave on the pull request and verifies their fixes, follows `review` unless set,
        # so a user can have a model other than their reviewer weigh a review bot's claims:
        # a reviewer that finds plausible problems agrees with a bot that does (decided
        # 2026-12-10).
        # A retro reads whole runs, several with --last, so it spends far more than an
        # interview: on Opus rather than following `spec` onto Fable (2026-11-20).
        "retro": {"agent": "claude", "model": "opus", "effort": "high"},
        # `placido pr`: the scan reads an outside contributor's pull request before any of
        # its code runs, confined; the judge settles the reviews into the final one, at high
        # rather than xhigh since #588's judge spent nine minutes re-checking what both
        # reviewers had confirmed (2026-10-16). `decide`, which takes the user through the
        # judge's open questions, follows `judge`.
        "scan": {"agent": "claude", "model": "opus", "effort": "high"},
        "judge": {"agent": "claude", "model": "opus", "effort": "high"},
    },
    # Tried in order when a role's agent refuses, runs out of quota, or cannot run. Codex's
    # gpt-daybreak-blue-latest led this chain until ChatGPT logins lost it (2026-10-05).
    "fallback": [
        {"agent": "claude", "model": "opus", "effort": "max"},
        {"agent": "pi", "model": "deepseek/deepseek-v4.1-flash", "effort": "xhigh"},
    ],
    "implement": {"test_first": True, "mutations": 2},
    # Once the fixes made after the slices (the review's, the review comments', the
    # follow-ups built) have changed more lines than `growth_limit` percent of what the
    # slices changed, and more than `growth_floor`, placido builds only blocking findings
    # and serious security ones; 0 turns the limit off (placido/growth.py, decided with
    # the user 2026-12-10).
    "review": {"plan_rounds": 0, "final_rounds": 3, "growth_limit": 50, "growth_floor": 300},
    "limits": {"stage_attempts": 3, "quota_wait": "2h", "ci_wait": "1h"},
    # The comments other reviewers, such as a review bot, leave on the run's pull request:
    # the accounts whose comments placido answers once CI concludes (none: it answers
    # none; decided 2026-11-14). Each pass answers what came in, each on what the last
    # pass pushed: the first `passes` fix whatever holds; later ones, up to `max_passes`
    # in all, fix only while a blocking or significant finding comes up; and after them
    # placido still judges and replies, leaving what holds as follow-ups (decided with the
    # user 2026-11-19). `wait` is how long after the pull request opens a reviewer with no
    # check to wait on may still comment, which placido waits out before it ends (none by
    # default; decided 2026-11-19, as Codex's security review came after CI on Goiabada's
    # #868).
    "review_comments": {"accounts": [], "passes": 2, "max_passes": 5, "wait": "0s"},
    # What a run does with the work it left out, once CI has concluded on the pull request
    # and the review comments are answered: settle each piece (fix the small and near ones
    # on the branch, in up to `passes` passes; file the rest as issues), or, with `settle`
    # off, leave them all drafted on the pull request for the user. `repos` names other
    # repositories placido may file an issue in, when a follow-up belongs to one (decided
    # 2026-11-30, after #958 ended with a one-comment follow-up left drafted).
    "followups": {"settle": True, "passes": 2, "repos": [], "label": ""},
    # `placido pr`: two reviewers from different vendors, one after the other; the gates
    # placido runs once for both (none named: the slice and the final gates); and the
    # paths setup and the gates run on this machine, which a pull request changes only as
    # the scan read them (decided 2026-10-16; the user's approval too until 2026-10-22).
    "pr": {
        "reviewers": [
            {"agent": "claude", "model": "opus", "effort": "xhigh"},
            {"agent": "agy", "model": "gemini-4-neon", "effort": "high"},
        ],
        "gates": [],
        # Placido's own project scripts, and the agents' project settings, whose hooks and
        # MCP servers run on this machine when an agent starts in the worktree.
        "host_paths": [".placido", ".claude", ".codex", ".agents", ".gemini", ".mcp.json"],
        # Reviewers at once, each in a worktree and stack of its own (decided 2026-10-16);
        # and how many times a fix and the full review of it follow each other, on their
        # own, before the menu asks again (decided 2026-10-17).
        "parallel": True,
        "fix_rounds": 3,
    },
}

CONFIG_FILE = Path(".placido") / "config.toml"

COMMAND_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class AgentSpec:
    """One way to run an agent: which one, on which model, how hard it thinks."""

    agent: str
    model: str
    effort: str
    tier: str = "default"

    def args(self) -> list[str]:
        """The agent's own command-line flags for this model and effort."""

        if self.agent == "claude":
            return ["--model", self.model, "--effort", self.effort]
        if self.agent == "codex":
            return [
                "-m", self.model,
                "-c", f"model_reasoning_effort={self.effort}",
                "-c", f"service_tier={self.tier}",
            ]
        if self.agent == "agy":
            # The model without its effort suffix: agy 1.5.14 ignored gemini-4-neon-high
            # in an interactive start, and honoured gemini-4-neon with --effort high.
            return ["--model", self.model, "--effort", self.effort]
        return ["--provider", "openrouter", "--model", self.model, "--thinking", self.effort]

    def command(self) -> str:
        return " ".join([self.agent, *self.args()])


@dataclass(frozen=True)
class Command:
    """A project command, offered to agents in their prompts and usable as a gate."""

    name: str
    run: str
    about: str = ""


# A gate is a command's name, alone or with the arguments its `about` asks for after it,
# such as `data mysql`; placido runs the command with them appended (decided 2026-10-23).
def gate_words(gate: str) -> list[str]:
    """A gate's command name and then its arguments, split as a shell would; none when
    it is empty or leaves a quote open."""

    try:
        return shlex.split(gate)
    except ValueError:
        return []


def unknown_command(gate: str, commands: dict[str, Command]) -> str | None:
    """What in a gate is not a command, its first word or else all of it; None when it
    names one."""

    words = gate_words(gate)
    if words and words[0] in commands:
        return None
    return words[0] if words else gate


def gate_command(gate: str, commands: dict[str, Command]) -> str:
    """The line a gate runs: its command's, then each of its arguments quoted as one word."""

    name, *args = gate_words(gate)
    return " ".join([commands[name].run, *(shlex.quote(a) for a in args)])


def gate_log(gate: str) -> str:
    """A gate's log file name, less the .log: `data mysql` logs to data-mysql.log."""

    return re.sub(r"[^A-Za-z0-9._-]", "-", gate)


@dataclass(frozen=True)
class Role:
    name: str
    agent: AgentSpec
    fallback: tuple[AgentSpec, ...]


@dataclass(frozen=True)
class PRSettings:
    """How `placido pr` reviews an outside contributor's pull request."""

    reviewers: tuple[Role, ...]  # in the order they review; each has its own fallback chain
    gates: tuple[str, ...]  # gates placido runs once, before the reviews
    host_paths: tuple[str, ...]  # run on this machine: a change to them runs on the scan's word alone
    parallel: bool = True  # reviewers at once, each in a worktree and stack of its own
    fix_rounds: int = 3  # fixes, each reviewed in full in a round of its own, before the menu asks again


@dataclass(frozen=True)
class ReviewComments:
    """Which reviewers' comments on the run's pull request placido answers, and how often."""

    accounts: tuple[str, ...] = ()  # GitHub logins, a bot's with or without its [bot]
    passes: int = 2  # passes that fix whatever holds, each once CI concludes on the latest push
    max_passes: int = 5  # passes in all that fix, the later ones only on a blocking or significant finding
    wait: int = 0  # seconds after the pull request opens that placido reads again before it ends


@dataclass(frozen=True)
class Followups:
    """What a run does with the work it left out of its change."""

    settle: bool = True  # fix or file each follow-up, rather than leave them drafted on the pull request
    passes: int = 2  # passes that may fix; a later one only files or skips
    repos: tuple[str, ...] = ()  # other repositories (owner/name) placido may file an issue in
    label: str = ""  # the label every follow-up filed as an issue gets, where the repository has it


@dataclass(frozen=True)
class Config:
    source: Path | None
    base: str
    setup: str
    teardown: str
    commands: dict[str, Command]
    slice_gates: tuple[str, ...]  # gates (command names, maybe with arguments) run after each slice, before its commit
    final_gates: tuple[str, ...]  # gates run before the final review
    last_gates: tuple[str, ...]  # gates run last of all, on the code the pull request ends with
    roles: dict[str, Role]
    test_first: bool
    mutations: int  # killed mutations each slice needs; 0 turns mutation checks off
    plan_rounds: int
    final_rounds: int
    stage_attempts: int
    quota_wait: int  # seconds
    pr: PRSettings
    ci_wait: int = 3600  # seconds to wait for the pull request's CI to conclude
    review_comments: ReviewComments = ReviewComments()
    followups: Followups = Followups()
    fix_gates: tuple[str, ...] | None = None  # gates a fix is checked with; None: the slice gates
    slice_extra: tuple[str, ...] | None = None  # gates a slice may add to the slice gates; None: any command
    growth_limit: int = 50  # percent of the slices' lines the later fixes may change before only blocking ones are built
    growth_floor: int = 300  # lines the later fixes may always change


def _duration_setting(limits: dict[str, Any], key: str) -> int:
    value = _typed(limits, key, DEFAULTS["limits"][key], "limits")
    try:
        return parse_duration(value)
    except ValueError:
        raise ConfigError(f"limits.{key}: {value!r} is not a duration like 2h or 90m") from None


def override(spec: AgentSpec, agent: str | None, model: str | None, effort: str | None) -> AgentSpec:
    """A role's agent with one-off changes from the command line; changing the agent
    alone also changes the model to that agent's default, as in the config."""

    try:
        if agent is not None:
            _choice(agent, AGENTS, "--agent")
        if effort is not None:
            _choice(effort, EFFORTS, "--effort")
    except ConfigError as error:
        raise ConfigError(str(error).replace(": '", " '", 1)) from None
    new_agent = agent or spec.agent
    if model is None:
        model = spec.model if new_agent == spec.agent else DEFAULT_MODELS[new_agent]
    return AgentSpec(new_agent, model, effort or spec.effort, spec.tier)


def find_config(start: Path) -> Path | None:
    """The nearest .placido/config.toml in start or above it."""

    for folder in (start, *start.parents):
        if (folder / CONFIG_FILE).is_file():
            return folder / CONFIG_FILE
    return None


def parse_duration(text: str) -> int:
    """Seconds in a duration such as 2h, 90m, 45s, or 1h30m."""

    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", text.strip())
    if not text.strip() or not match:
        raise ValueError(text)
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def load(path: Path | None, mine: dict[str, dict[str, str]] | None = None) -> Config:
    """Resolve the configuration; with no path, the built-in defaults alone. mine is
    the user's own choice of agent, model and effort for some roles, which goes over
    the project's (user_roles); left out, it is read from their file."""

    data: dict[str, Any] = {}
    if path is not None:
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as error:
            raise ConfigError(f"{path}: {error}") from None
    try:
        return _resolve(data, path, user_roles() if mine is None else mine)
    except ConfigError as error:
        raise ConfigError(f"{path or 'defaults'}: {error}") from None


# ---- the user's own models ---------------------------------------------------------------
#
# Decided with the user 2026-11-30: which agent, model and effort a role runs on is
# something they tune often, from wherever they are, and a change must last. The project's
# config is committed, so it is the wrong place for that. Their choices live in a file
# of their own beside their config, which `placido models set` writes and every placido
# command reads, over the project's roles. A command's own --agent, --model and --effort
# still go over both, for that one command.

ROLE_NOTES = {
    "spec": "the interview that settles the agreement",
    "vet": "checks the agreement before it is sealed",
    "implement": "builds each slice",
    "review": "reviews the change, and judges the follow-ups",
    "fix": "fixes findings, failing gates and CI, and merge conflicts",
    "comments": "judges the review comments on the pull request, and verifies their fixes",
    "retro": "looks back on a run",
    "scan": "placido pr: reads a contributor's pull request for danger",
    "judge": "placido pr: weighs the reviewers' findings",
    "decide": "placido pr: takes you through the open questions",
}


def user_roles_path() -> Path:
    """roles.toml beside the user's config."""

    return user_config_path().with_name("roles.toml")


def _user_roles_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{path}: {error}") from None


def user_roles(path: Path | None = None) -> dict[str, dict[str, str]]:
    """The user's own agent, model and effort, by role: only what they chose.

    A role this placido does not know is passed over, not refused: the file is shared by
    every placido on the machine, and a newer one may have added a role. Goiabada #1116's
    interview, started before `comments` was added, sealed its agreement and then could
    not start its run, as the file it read again held `[comments]` (2026-12-10)."""

    path = path or user_roles_path()
    data = {name: entry for name, entry in _user_roles_file(path).items() if name in ROLES}
    try:
        for name, entry in data.items():
            if not isinstance(entry, dict):
                raise ConfigError(f"{name}: must be a table")
            _only(entry, ("agent", "model", "effort"), name)
            if "agent" in entry:
                _choice(entry["agent"], AGENTS, f"{name}.agent")
            if "effort" in entry:
                _choice(entry["effort"], EFFORTS, f"{name}.effort")
            if "model" in entry and (not isinstance(entry["model"], str) or not entry["model"]):
                raise ConfigError(f"{name}.model: must be a model name")
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from None
    return {name: dict(entry) for name, entry in data.items() if entry}


def save_user_roles(mine: dict[str, dict[str, str]], path: Path | None = None) -> Path:
    """Write the user's own choices, in the roles' order; the file."""

    path = path or user_roles_path()
    newer = {name: entry for name, entry in _user_roles_file(path).items()
             if name not in ROLES and isinstance(entry, dict)}  # a newer placido's roles stay
    lines = ["# Your own agent, model and effort for a role, over each project's config.",
             "# Written by `placido models set`; `placido models reset <role>` takes one out.", ""]
    for name, entry in [*((name, mine.get(name)) for name in ROLES), *newer.items()]:
        if not entry:
            continue
        lines.append(f"[{name}]")
        lines += [f"{key} = {json.dumps(entry[key])}" for key in ("agent", "model", "effort") if key in entry]
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def models(path: Path | None) -> list[dict[str, Any]]:
    """Each role with what it runs on now, numbered, and where that comes from: `yours`
    (the user's own choice), `project` (its config names the role), the role it
    follows, or `default`."""

    mine = user_roles()
    resolved = load(path, mine)
    named: dict[str, Any] = {}
    if path is not None:
        named = tomllib.loads(path.read_text(encoding="utf-8")).get("roles", {})
    follows = {"fix": "implement", "comments": "review", "decide": "judge"}
    found = []
    for number, name in enumerate(ROLES, 1):
        spec = resolved.roles[name].agent
        source = ("yours" if name in mine else "project" if name in named
                  else f"follows {follows[name]}" if name in follows else "default")
        found.append({"number": number, "role": name, "agent": spec.agent, "model": spec.model,
                      "effort": spec.effort, "source": source, "does": ROLE_NOTES[name]})
    return found


def role_named(which: str) -> str:
    """A role from its name or its number in models()."""

    if which in ROLES:
        return which
    if which.lstrip("#").isdigit() and 1 <= int(which.lstrip("#")) <= len(ROLES):
        return ROLES[int(which.lstrip("#")) - 1]
    raise ConfigError(f"{which!r} is not a role: use a number from 1 to {len(ROLES)}, or one of {', '.join(ROLES)}")


def set_model(path: Path | None, which: str, agent: str | None, model: str | None, effort: str | None) -> dict[str, Any]:
    """Keep the user's choice for one role, and return the role as it now runs. A new
    agent alone takes that agent's default model, dropping a model kept for the old
    one."""

    name = role_named(which)
    if not (agent or model or effort):
        raise ConfigError("say what to change: --agent, --model or --effort")
    mine = user_roles()
    now = load(path, mine).roles[name].agent
    override(now, agent, model, effort)  # refuses an agent or an effort placido does not know
    entry = dict(mine.get(name, {}))
    if agent:
        entry["agent"] = agent
        if not model and agent != now.agent:
            entry.pop("model", None)
    if model:
        entry["model"] = model
    if effort:
        entry["effort"] = effort
    mine[name] = entry
    load(path, mine)  # the whole configuration still resolves with it
    save_user_roles(mine)
    return next(row for row in models(path) if row["role"] == name)


def reset_model(path: Path | None, which: str) -> list[str]:
    """Take the user's choice for one role out, or for all with `all`; the roles reset."""

    mine = user_roles()
    names = list(mine) if which == "all" else [role_named(which)]
    gone = [name for name in names if mine.pop(name, None) is not None]
    save_user_roles(mine)
    return gone


def _table(data: dict[str, Any], key: str, allowed: tuple[str, ...]) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{key}: must be a table")
    _only(value, allowed, key)
    return value


def _only(table: dict[str, Any], allowed: tuple[str, ...], where: str) -> None:
    for key in table:
        if key not in allowed:
            raise ConfigError(f"{where}.{key}: unknown key; expected one of {', '.join(allowed)}")


def _typed(table: dict[str, Any], key: str, default: Any, where: str) -> Any:
    value = table.get(key, default)
    kind = type(default)
    # bool is a subclass of int, so check exactly: `true` is not a round count.
    if type(value) is not kind:
        raise ConfigError(f"{where}.{key}: must be {kind.__name__}, not {value!r}")
    if kind is int and value < 0:
        raise ConfigError(f"{where}.{key}: must not be negative")
    return value


def _choice(value: Any, choices: tuple[str, ...], where: str) -> str:
    if value not in choices:
        raise ConfigError(f"{where}: {value!r} is not one of {', '.join(choices)}")
    return value


def _agent(entry: Any, base: dict[str, Any], where: str, extra: tuple[str, ...] = ()) -> AgentSpec:
    """An agent entry over its defaults; changing the agent alone also changes the model."""

    if not isinstance(entry, dict):
        raise ConfigError(f"{where}: must be a table")
    _only(entry, ("agent", "model", "effort", "tier", *extra), where)
    agent = _choice(entry.get("agent", base.get("agent")), AGENTS, f"{where}.agent")
    model = entry.get("model")
    if model is None:
        model = base["model"] if agent == base.get("agent") else DEFAULT_MODELS[agent]
    if not isinstance(model, str) or not model:
        raise ConfigError(f"{where}.model: must be a model name")
    effort = _choice(entry.get("effort", base.get("effort", "high")), EFFORTS, f"{where}.effort")
    tier = _choice(entry.get("tier", base.get("tier", "default")), TIERS, f"{where}.tier")
    return AgentSpec(agent, model, effort, tier)


def _chain(entries: Any, where: str) -> tuple[AgentSpec, ...]:
    if not isinstance(entries, list):
        raise ConfigError(f"{where}: must be a list of [[{where}]] tables")
    chain = []
    for n, entry in enumerate(entries, 1):
        if isinstance(entry, dict) and "agent" not in entry:
            raise ConfigError(f"{where} #{n}: needs an agent")
        chain.append(_agent(entry, {}, f"{where} #{n}"))
    return tuple(chain)


def _commands(data: dict[str, Any]) -> dict[str, Command]:
    table = data.get("commands", {})
    if not isinstance(table, dict):
        raise ConfigError("commands: must be a table of [commands.<name>] tables")
    commands = {}
    for name, entry in table.items():
        where = f"commands.{name}"
        if not COMMAND_NAME.fullmatch(name):
            raise ConfigError(f"{where}: names use lowercase letters, digits, and dashes")
        if not isinstance(entry, dict):
            raise ConfigError(f"{where}: must be a table with run and about")
        _only(entry, ("run", "about"), where)
        run = _typed(entry, "run", "", where)
        if not run.strip():
            raise ConfigError(f"{where}.run: must be a command")
        commands[name] = Command(name, run, _typed(entry, "about", "", where))
    return commands


def fix_gates(settings: Config) -> tuple[str, ...]:
    """The gates a fix is checked with before placido commits it."""

    return settings.slice_gates if settings.fix_gates is None else settings.fix_gates


def refused_extra(gate: str, settings: Config) -> bool:
    """Whether the project keeps a slice from adding this gate to the slice gates. A
    name in gates.slice_extra allows the command with any arguments, and a gate written
    there with its arguments allows that one alone."""

    allowed = settings.slice_extra
    if allowed is None:
        return False
    words = gate_words(gate)
    return gate not in allowed and not (words and words[0] in allowed)


def extra_rule(settings: Config) -> str:
    """What gates.slice_extra lets a slice add, said to an agent."""

    if settings.slice_extra:
        return f"a slice may add only {', '.join(settings.slice_extra)} (gates.slice_extra)"
    return "a slice adds no gate of its own (gates.slice_extra is empty)"


def _gates(data: dict[str, Any], commands: dict[str, Command]) -> dict[str, tuple[str, ...] | None]:
    gates = _table(data, "gates", (*DEFAULTS["gates"], "slice_extra"))
    resolved: dict[str, tuple[str, ...] | None] = {}
    for key in DEFAULTS["gates"]:
        names = gates.get(key, [])
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ConfigError(f"gates.{key}: must be a list of command names")
        for name in names:
            _known_gate(f"gates.{key}", name, commands)
        resolved[key] = tuple(names)
    if "fix" not in gates:
        resolved["fix"] = resolved["slice"]
    extra = gates.get("slice_extra")
    if extra is not None:
        if not isinstance(extra, list) or not all(isinstance(n, str) for n in extra):
            raise ConfigError("gates.slice_extra: must be a list of command names")
        for name in extra:
            _known_gate("gates.slice_extra", name, commands)
    resolved["slice_extra"] = None if extra is None else tuple(extra)
    return resolved


def _known_gate(where: str, gate: str, commands: dict[str, Command]) -> None:
    bad = unknown_command(gate, commands)
    if bad is not None:
        known = ", ".join(commands) or "none defined"
        what = repr(gate) if bad == gate else f"{gate!r} names {bad!r}, which"
        raise ConfigError(f"{where}: {what} is not a command (commands: {known})")


MAX_REVIEWERS = 26  # each reviewer's findings carry a letter, A to Z


def _pr(
    data: dict[str, Any], commands: dict[str, Command], gates: dict[str, tuple[str, ...]],
    fallback: tuple[AgentSpec, ...],
) -> PRSettings:
    table = _table(data, "pr", tuple(DEFAULTS["pr"]))
    entries = table.get("reviewers", DEFAULTS["pr"]["reviewers"])
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_REVIEWERS:
        raise ConfigError(f"pr.reviewers: must be a list of 1 to {MAX_REVIEWERS} agent tables")
    reviewers = []
    for n, entry in enumerate(entries, 1):
        where = f"pr.reviewers #{n}"
        if isinstance(entry, dict) and "agent" not in entry:
            raise ConfigError(f"{where}: needs an agent")
        spec = _agent(entry, {}, where, extra=("fallback",))
        chain = _chain(entry["fallback"], f"{where}.fallback") if "fallback" in entry else fallback
        reviewers.append(Role(f"pr-review-{n}", spec, chain))
    names = table.get("gates", [])
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ConfigError("pr.gates: must be a list of command names")
    for name in names:
        _known_gate("pr.gates", name, commands)
    if not names:
        names = [*gates["slice"], *(g for g in gates["final"] if g not in gates["slice"])]
    paths = table.get("host_paths", DEFAULTS["pr"]["host_paths"])
    if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
        raise ConfigError("pr.host_paths: must be a list of paths in the repository")
    host_paths = []
    for path in paths:
        clean = path.strip().rstrip("/")
        if not clean or clean.startswith("/") or ".." in Path(clean).parts:
            raise ConfigError(f"pr.host_paths: {path!r} must be a path inside the repository")
        host_paths.append(clean)
    parallel = _typed(table, "parallel", DEFAULTS["pr"]["parallel"], "pr")
    fix_rounds = _typed(table, "fix_rounds", DEFAULTS["pr"]["fix_rounds"], "pr")
    if fix_rounds < 1:
        raise ConfigError(f"pr.fix_rounds: must be at least 1, not {fix_rounds}")
    return PRSettings(tuple(reviewers), tuple(names), tuple(host_paths), parallel, fix_rounds)


def _review_comments(data: dict[str, Any]) -> ReviewComments:
    table = _table(data, "review_comments", tuple(DEFAULTS["review_comments"]))
    accounts = table.get("accounts", [])
    if not isinstance(accounts, list) or not all(isinstance(a, str) and a.strip() for a in accounts):
        raise ConfigError("review_comments.accounts: must be a list of GitHub logins")
    passes = _typed(table, "passes", DEFAULTS["review_comments"]["passes"], "review_comments")
    if passes < 1:
        raise ConfigError(f"review_comments.passes: must be at least 1, not {passes}")
    most = _typed(table, "max_passes", max(passes, DEFAULTS["review_comments"]["max_passes"]), "review_comments")
    if most < passes:
        raise ConfigError(f"review_comments.max_passes: must be at least passes ({passes}), not {most}")
    wait = _typed(table, "wait", DEFAULTS["review_comments"]["wait"], "review_comments")
    try:
        seconds = parse_duration(wait)
    except ValueError:
        raise ConfigError(f"review_comments.wait: {wait!r} is not a duration like 30m or 1h") from None
    return ReviewComments(tuple(a.strip() for a in accounts), passes, most, seconds)


def _followups(data: dict[str, Any]) -> Followups:
    table = _table(data, "followups", tuple(DEFAULTS["followups"]))
    settle = _typed(table, "settle", DEFAULTS["followups"]["settle"], "followups")
    passes = _typed(table, "passes", DEFAULTS["followups"]["passes"], "followups")
    repos = table.get("repos", [])
    if not isinstance(repos, list) or not all(isinstance(r, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", r) for r in repos):
        raise ConfigError("followups.repos: must be a list of repositories, each as owner/name")
    label = _typed(table, "label", DEFAULTS["followups"]["label"], "followups")
    return Followups(settle, passes, tuple(repos), label.strip())


def _resolve(data: dict[str, Any], source: Path | None, mine: dict[str, dict[str, str]] | None = None) -> Config:
    _only(data, tuple(DEFAULTS), "config")
    project = _table(data, "project", tuple(DEFAULTS["project"]))
    lifecycle = {
        key: _typed(project, key, default, "project") for key, default in DEFAULTS["project"].items()
    }
    commands = _commands(data)
    gates = _gates(data, commands)
    fallback = _chain(data.get("fallback", DEFAULTS["fallback"]), "fallback")
    role_tables = _table(data, "roles", ROLES)
    roles = {}
    for name in ROLES:
        entry = role_tables.get(name, {})
        where = f"roles.{name}"
        base, chain = DEFAULTS["roles"].get(name), fallback
        if name == "fix":  # fixing review findings uses the implementer's settings by default
            implementer = roles["implement"]
            base, chain = vars(implementer.agent), implementer.fallback
        if name == "comments":  # judging the review comments: the reviewer's settings by default
            reviewer = roles["review"]
            base, chain = vars(reviewer.agent), reviewer.fallback
        if name == "decide":  # taking the user through the judge's open questions
            judge = roles["judge"]
            base, chain = vars(judge.agent), judge.fallback
        spec = _agent(entry, base, where, extra=("fallback",))
        own = (mine or {}).get(name)
        if own:  # the user's own choice goes over the project's, and the roles that follow this one take it
            spec = override(spec, own.get("agent"), own.get("model"), own.get("effort"))
        if "fallback" in entry:
            chain = _chain(entry["fallback"], f"{where}.fallback")
        roles[name] = Role(name, spec, chain)
    implement = _table(data, "implement", tuple(DEFAULTS["implement"]))
    review = _table(data, "review", tuple(DEFAULTS["review"]))
    limits = _table(data, "limits", tuple(DEFAULTS["limits"]))
    quota_seconds, ci_seconds = (_duration_setting(limits, key) for key in ("quota_wait", "ci_wait"))
    return Config(
        source=source,
        roles=roles,
        test_first=_typed(implement, "test_first", True, "implement"),
        mutations=_typed(implement, "mutations", 2, "implement"),
        plan_rounds=_typed(review, "plan_rounds", 0, "review"),
        final_rounds=_typed(review, "final_rounds", 3, "review"),
        growth_limit=_typed(review, "growth_limit", 50, "review"),
        growth_floor=_typed(review, "growth_floor", 300, "review"),
        stage_attempts=_typed(limits, "stage_attempts", 3, "limits"),
        quota_wait=quota_seconds,
        ci_wait=ci_seconds,
        pr=_pr(data, commands, gates, fallback),
        review_comments=_review_comments(data),
        followups=_followups(data),
        commands=commands,
        slice_gates=gates["slice"],
        final_gates=gates["final"],
        last_gates=gates["last"],
        fix_gates=gates["fix"],
        slice_extra=gates["slice_extra"],
        **lifecycle,
    )


def command_menu(config: Config) -> str:
    """The project's commands as a prompt section, so agents know what they can run."""

    if not config.commands:
        return ""
    lines = ["## Commands for this project", ""]
    for command in config.commands.values():
        about = f": {command.about}" if command.about else ""
        lines.append(f"- **{command.name}**, `{command.run}`{about}")
    return "\n".join(lines) + "\n"


def format_duration(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    text = (f"{hours}h" if hours else "") + (f"{minutes}m" if minutes else "") + (f"{secs}s" if secs else "")
    return text or "0s"


def describe(config: Config, start: Path) -> str:
    """The resolved settings as `placido config` prints them."""

    source = (
        str(config.source)
        if config.source
        else f"built-in defaults (no {CONFIG_FILE} in {start} or above)"
    )
    lines = [f"config  {source}", "", "[project]"]
    for key in ("base", "setup", "teardown"):
        lines.append(f"{key.ljust(8)} {getattr(config, key) or '-'}")
    lines += ["", "[commands]"]
    if config.commands:
        width = max(len(name) for name in config.commands)
        lines.extend(f"{c.name.ljust(width)}  {c.run}" for c in config.commands.values())
    else:
        lines.append("-")
    lines += [
        "",
        "[gates]",
        f"slice  {', '.join(config.slice_gates) or '-'}",
        f"final  {', '.join(config.final_gates) or '-'}",
        f"last   {', '.join(config.last_gates) or '-'}",
        f"fix    {', '.join(fix_gates(config)) or '-'}",
        *([] if config.slice_extra is None else [f"slice_extra  {', '.join(config.slice_extra) or '-'}"]),
        "",
        "[roles]",
    ]
    for role in config.roles.values():
        lines.append(f"{role.name.ljust(10)} {role.agent.command()}")
        lines.extend(f"{'  then'.ljust(10)} {spec.command()}" for spec in role.fallback)
    lines += ["", "[pr]"]
    for n, reviewer in enumerate(config.pr.reviewers):
        lines.append(f"{('reviewer ' + chr(ord('A') + n)).ljust(10)} {reviewer.agent.command()}")
        lines.extend(f"{'  then'.ljust(10)} {spec.command()}" for spec in reviewer.fallback)
    lines += [
        f"{'gates'.ljust(10)} {', '.join(config.pr.gates) or '-'}",
        f"{'host paths'.ljust(10)} {', '.join(config.pr.host_paths) or '-'}",
        f"{'parallel'.ljust(10)} {str(config.pr.parallel).lower()}",
        f"{'fix rounds'.ljust(10)} {config.pr.fix_rounds}",
    ]
    settings = {
        "implement.test_first": str(config.test_first).lower(),
        "implement.mutations": config.mutations,
        "review.plan_rounds": config.plan_rounds,
        "review.final_rounds": config.final_rounds,
        "review.growth_limit": f"{config.growth_limit}%" if config.growth_limit else "off",
        "review.growth_floor": config.growth_floor,
        "limits.stage_attempts": config.stage_attempts,
        "limits.quota_wait": format_duration(config.quota_wait),
        "limits.ci_wait": format_duration(config.ci_wait),
        "review_comments.accounts": ", ".join(config.review_comments.accounts) or "-",
        "review_comments.passes": config.review_comments.passes,
        "review_comments.max_passes": config.review_comments.max_passes,
        "review_comments.wait": format_duration(config.review_comments.wait),
        "followups.settle": config.followups.settle,
        "followups.passes": config.followups.passes,
        "followups.repos": ", ".join(config.followups.repos) or "-",
        "followups.label": config.followups.label or "-",
    }
    width = max(len(key) for key in settings)
    lines += ["", "[settings]"]
    lines.extend(f"{key.ljust(width)}  {value}" for key, value in settings.items())
    return "\n".join(lines)


# ---- the user's own settings ---------------------------------------------------------


@dataclass(frozen=True)
class Email:
    enabled: bool = False
    to: str = ""
    sender: str = ""  # the `from` key
    api_key_file: str = ""  # a file holding only the Resend API key, read at send time


@dataclass(frozen=True)
class UserConfig:
    email: Email
    source: Path | None
    then_run: bool = False  # [spec] then_run: go on with `placido run` once the agreement is sealed
    ask_command: str = ""  # [questions] command: answers an agent's question in the user's place (placido/tell.py)
    notify_command: str = ""  # [notify] command: told what happens in a run, one event at a time


def user_config_path() -> Path:
    """~/.config/placido/config.toml, or PLACIDO_USER_CONFIG."""

    return Path(os.environ.get("PLACIDO_USER_CONFIG") or "~/.config/placido/config.toml").expanduser()


def load_user(path: Path | None = None) -> UserConfig:
    """The user's settings over their defaults: email off. Decided 2026-10-03: email
    alerts are personal, across projects, and need a secret, so they live here and
    never in a project's committed config."""

    path = path or user_config_path()
    if not path.is_file():
        return UserConfig(Email(), None)
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{path}: {error}") from None
    try:
        _only(data, ("email", "spec", "questions", "notify"), "user config")
        ask_command = _typed(_table(data, "questions", ("command",)), "command", "", "questions").strip()
        notify_command = _typed(_table(data, "notify", ("command",)), "command", "", "notify").strip()
        then_run = _typed(_table(data, "spec", ("then_run",)), "then_run", False, "spec")
        table = _table(data, "email", ("enabled", "to", "from", "api_key_file"))
        enabled = _typed(table, "enabled", False, "email")
        fields = {key: _typed(table, key, "", "email").strip() for key in ("to", "from", "api_key_file")}
        if enabled:
            missing = [key for key, value in fields.items() if not value]
            if missing:
                raise ConfigError(f"email: enabled needs {', '.join(missing)}")
    except ConfigError as error:
        raise ConfigError(f"{path}: {error}") from None
    return UserConfig(Email(enabled, fields["to"], fields["from"], fields["api_key_file"]), path, then_run,
                      ask_command, notify_command)
