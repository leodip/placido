"""The placido command line."""

from __future__ import annotations

import argparse
from typing import Callable
import json
import os
import shlex
import sys
from datetime import datetime
from pathlib import Path

from placido import __version__, ask, checks, comments, config, doctor, driver, followups, gate, github, implement, issues, mutate, pr, pragents, prgh, prmenu, report, review, runlog, spec, start, status, step, summary, vet
from placido import close as closing
from placido import retro as retrospect
from placido import decide as deciding
from placido import merge as merging
from placido import respec
from placido import settle
from placido.herdr import Herdr, HerdrError


def cmd_email_test(args: argparse.Namespace) -> int:
    from placido import alerts

    try:
        outcome = alerts.test()
    except config.ConfigError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    print(outcome)
    return 0 if outcome.startswith("sent") else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    checks = doctor.run_checks()
    print(doctor.format_checks(checks, color=runlog.wants_colour(sys.stdout)))
    return 1 if doctor.failed(checks) else 0


def cmd_config(args: argparse.Namespace) -> int:
    start = Path(args.project or ".").resolve()
    try:
        resolved = config.load(config.find_config(start))
    except config.ConfigError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    print(config.describe(resolved, start))
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    """Show which agent, model and effort each role runs on, or keep the user's own
    choice for one."""

    try:
        path = config.find_config(Path(args.project or ".").resolve())
        changed = None
        if args.action == "set":
            if not args.which:
                raise config.ConfigError("say which role: its number, or its name")
            changed = config.set_model(path, args.which, args.agent, args.model, args.effort)
        elif args.action == "reset":
            if not args.which:
                raise config.ConfigError("say which role: its number, its name, or all")
            gone = config.reset_model(path, args.which)
            changed = gone or None
        rows = config.models(path)
    except config.ConfigError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"roles": rows, "changed": changed, "file": str(config.user_roles_path())}))
        return 0
    if args.action == "set":
        print(f"{changed['role']} now runs on {changed['agent']} · {changed['model']} · {changed['effort']}."
              f" Kept in {config.user_roles_path()}.\n")
    elif args.action == "reset":
        print((f"Back to the project's: {', '.join(changed)}." if changed else "Nothing of yours was set there.") + "\n")
    width = max(len(row["model"]) for row in rows)
    for row in rows:
        print(f"{row['number']:>2}. {row['role']:<10} {row['agent']:<7} {row['model']:<{width}}  {row['effort']:<7}"
              f" {row['source']:<17} {row['does']}")
    print("\nA change holds for every project, and applies from the next placido command: a run that is"
          " already building keeps what it started with until it is resumed.")
    return 0


def _hands_off(args: argparse.Namespace) -> bool:
    """Whether a run goes on in its own Herdr workspace rather than in the terminal the
    command was typed in: inside Herdr, unless --here."""

    return bool(os.environ.get("HERDR_PANE_ID")) and not args.here


def cmd_start(args: argparse.Namespace) -> int:
    try:
        run = start.start(args.issue, Path.cwd(), echo=sys.stdout, hand_off=_hands_off(args))
    except (start.StartError, config.ConfigError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    print(f"\nrun folder: {run.path}\n{start.next_steps(run)}", end="")
    return 0


def _active(args: argparse.Namespace) -> tuple[Path, config.Config, Path, dict] | None:
    """The project's settings and the run a step belongs to, or None after an error."""

    try:
        root = start.project_root(Path.cwd())
        settings = config.load(config.find_config(root))
    except (start.StartError, config.ConfigError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return None
    runs_root = runlog.runs_dir()
    try:
        path = runlog.resolve_run(args.run, runs_root) if args.run else start.select_run(Path.cwd(), runs_root)
    except start.StartError as error:
        print(f"placido: {error}", file=sys.stderr)
        return None
    created = runlog.last_event(path, "worktree.created")
    if created is None:
        print(f"placido: {path} is not a run with a worktree", file=sys.stderr)
        return None
    return root, settings, path, created


def _runner(path: Path, created: dict, settings: config.Config) -> tuple[runlog.Run, step.Step]:
    """The run and a Step that opens its tabs in the issue's workspace, reopened first
    if it was closed from Herdr's sidebar. Built only once a step will run, after a
    command's own refusals, so they never touch Herdr."""

    herdr = Herdr()
    try:
        created = start.ensure_workspace(path, herdr)
    except HerdrError as error:
        print(f"placido: the issue's workspace is gone and could not be reopened: {error}", file=sys.stderr)
        raise SystemExit(1) from None
    run = runlog.Run(path, echo=sys.stdout)
    runner = step.Step(
        run, herdr, created["workspace"], Path(created["path"]), env=start.env_of(path),
        quota_wait=settings.quota_wait,
    )
    return run, runner


def _agent_for(args: argparse.Namespace, settings: config.Config, role: str) -> config.AgentSpec | None:
    """The role's agent, with any one-off --agent, --model, or --effort applied."""

    try:
        return config.override(settings.roles[role].agent, args.agent, args.model, args.effort)
    except config.ConfigError as error:
        print(f"placido: {error}", file=sys.stderr)
        return None


def _log_override(run: runlog.Run, args: argparse.Namespace, agent: config.AgentSpec) -> None:
    given = {k: v for k, v in (("agent", args.agent), ("model", args.model), ("effort", args.effort)) if v}
    if given:
        run.event("agent.override", **given, resolved=agent.command())


def cmd_step(args: argparse.Namespace) -> int:
    """Run one role's agent on a task in the project's active run."""

    found = _active(args)
    if found is None:
        return 1
    _, settings, path, created = found
    agent = _agent_for(args, settings, args.role)
    if agent is None:
        return 1
    run, runner = _runner(path, created, settings)
    _log_override(run, args, agent)
    try:
        result = runner(args.role, agent, " ".join(args.task))
    except HerdrError as error:
        run.event("step.failed", error=str(error))
        print(f"placido: {error}", file=sys.stderr)
        return 1
    print(f"\nstep folder: {result.path}")
    return 0 if result.outcome == "success" else 1


def cmd_spec(args: argparse.Namespace) -> int:
    """Interview the user about the run's issue, then check and seal the agreement."""

    found = _active(args)
    if found is None:
        return 1
    _, settings, path, created = found
    return _specify(args, settings, path, created)


def _specify(args: argparse.Namespace, settings: config.Config, path: Path, created: dict) -> int:
    """The interview, its checks and the vet, then the seal: of a new issue, or of one
    respecified (placido/respec.py), whose prompt and checks say so."""

    folder = spec.issue_dir(path)
    if _refuse_deferred(path):
        return 1
    if spec.sealed(folder):
        print(f"placido: the agreement in {folder} is already sealed; remove seal.json to redo it", file=sys.stderr)
        return 1
    agent = _agent_for(args, settings, "spec")
    if agent is None:
        return 1
    run, runner = _runner(path, created, settings)
    _log_override(run, args, agent)
    worktree = Path(created["path"])
    task = spec.prompt(path, worktree, settings)
    vetter = settings.roles["vet"].agent
    check = vet.spec_check(folder, settings, lambda: vet.vet(runner, vetter, path, worktree), respec.earlier(path))
    try:
        result = runner("spec", agent, task, interactive=True, check=check)
    except HerdrError as error:
        run.event("step.failed", error=str(error))
        print(f"placido: {error}", file=sys.stderr)
        return 1
    if result.outcome != "success":
        runner.status(status.text(status.STOPPED, f"spec {result.outcome.replace('-', ' ')}"))
        print(f"\nplacido: the specification ended {result.outcome}; see {result.path}", file=sys.stderr)
        return 1
    deferred = spec.deferral(result.path / "result.md")
    if deferred is not None:
        # Checked again: an agent that quits right after writing its result ends the step
        # with no check run (step.Step), and an incomplete one must not end the run.
        problems = spec.deferral_problems(deferred)
        if problems:
            runner.status(status.text(status.STOPPED, "spec deferral incomplete"))
            print(f"\nplacido: the interview's deferral is incomplete, so the run is not deferred: {' '.join(problems)}"
                  f" See {result.path}; run placido spec again.", file=sys.stderr)
            return 1
        return _defer(run, runner, worktree, deferred, result.path / "result.md")
    spec.seal(folder, run)
    runner.status(status.text(status.READY, "run placido run"))
    slices = spec.load_slices(folder)
    count = f"{len(slices)} slice{'s' if len(slices) != 1 else ''}"
    print(f"\nagreement sealed: {folder / 'agreement.md'} ({count})")
    return _after_seal(args)


def _defer(run: runlog.Run, runner: step.Step, worktree: Path, deferred: spec.Deferral, result: Path) -> int:
    """End the run as deferred: the interview settled with the user that nothing can
    be built until its trigger. The trigger and the reasons go on the issue when it is
    on GitHub; a post that fails says how to post it by hand. The run then waits for
    `placido close`, as a finished one does, and never goes on to `placido run`. The
    interview decided the outcome, so it is recorded, summary included, before the
    post. An interrupt during the post counts as a failed one: running `placido spec`
    again would only be refused, so placido says how to post it by hand."""

    run.event("spec.deferred", trigger=deferred.trigger, result=str(result))
    run.event("run.end", outcome="deferred", reason=deferred.trigger)
    runner.status(status.text(status.DONE, f"deferred: {deferred.trigger}"))
    summary.write(run.path)
    posted, failed, interrupted = None, "", False
    try:
        posted = github.post_deferral(run, worktree, deferred)
    except (github.GitHubError, OSError) as error:
        failed = str(error)
    except KeyboardInterrupt:
        failed, interrupted = "interrupted", True
    if failed:
        run.event("deferral.post_failed", error=failed)
    summary.write(run.path)
    print(f"\nrun deferred, nothing built: {deferred.trigger}")
    if posted:
        print(f"posted on the issue: {posted}")
    if failed:
        maybe = " It may have gone out before the interrupt: look at the issue first." if interrupted else ""
        print(f"placido: posting it on the issue failed: {failed}.{maybe}\n{_post_by_hand(run, result)}",
              file=sys.stderr)
    print(f"summary: {run.path / 'summary.md'}\nClose the run with placido close once you are done with it.")
    return 130 if interrupted else 0


def _post_by_hand(run: runlog.Run, result: Path) -> str:
    """How to post a deferral whose post failed: the gh command, quoted for the shell;
    or, when even its text could not be written, where that text is."""

    body = run.path / github.DEFERRAL_COMMENT
    if not body.is_file():
        return f"its text is the trigger and the why, above {spec.EVIDENCE}, in {result}"
    record = runlog.read_record(run.path)
    repo = issues.repo_of(str(record.get("issue_source") or "")) or "?"
    return "post it with: " + shlex.join(
        ["gh", "issue", "comment", str(record.get("issue_number")), "-R", repo, "--body-file", str(body)]
    )


def _refuse_deferred(path: Path) -> bool:
    """Whether the run ended deferred, saying so: nothing more happens in it."""

    if runlog.outcome(path) != "deferred":
        return False
    trigger = (runlog.last_event(path, "run.end") or {}).get("reason")
    print(f"placido: this run ended deferred ({trigger}); close it with placido close, and start the issue"
          " again once that has come to pass", file=sys.stderr)
    return True


def _after_seal(args: argparse.Namespace, run_command: Callable[[argparse.Namespace], int] | None = None) -> int:
    """With [spec] then_run in the user's config, go on with `placido run` at once:
    each slice still gets a fresh agent session; only this process goes on. The spec's
    own --agent, --model, and --effort were for the interview, so the run gets none."""

    try:
        then_run = config.load_user().then_run
    except config.ConfigError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 0
    if not then_run:
        return 0
    print("\n[spec] then_run is on: placido run\n")
    return (run_command or cmd_run)(
        argparse.Namespace(run=getattr(args, "run", None), agent=None, model=None, effort=None)
    )


def _slice_context(
    args: argparse.Namespace, role: str = "implement"
) -> tuple[driver.Context, list[dict]] | None:
    """What building slices needs, or None after reporting why it cannot start."""

    found = _active(args)
    if found is None:
        return None
    _, settings, path, created = found
    folder = spec.issue_dir(path)
    if _refuse_deferred(path):
        return None
    if not spec.sealed(folder):
        print(f"placido: no sealed agreement in {folder}; run `placido spec` first", file=sys.stderr)
        return None
    agent = _agent_for(args, settings, role)
    if agent is None:
        return None
    run, runner = _runner(path, created, settings)
    _log_override(run, args, agent)
    ctx = driver.Context(
        run, runner, runner.herdr, settings, agent, Path(created["path"]), start.env_of(path)
    )
    return ctx, spec.load_slices(folder)


def cmd_implement(args: argparse.Namespace) -> int:
    """Build one slice of the sealed agreement, check it, and commit it."""

    found = _slice_context(args)
    if found is None:
        return 1
    ctx, slices = found
    if not (args.agent or args.model or args.effort):
        ctx.agent = driver.implement_chain(ctx).current  # the agent the run had moved to, if any
    try:
        entry = implement.choose(slices, implement.committed(ctx.run.path), args.slice)
        with driver.Lock(ctx.run.path):
            driver.recover(ctx, slices)
            if entry["id"] in implement.committed(ctx.run.path):
                return _report_slice(ctx, entry, "committed")  # salvaged by the recovery
            try:
                outcome = driver.build_slice(ctx, entry, len(slices))
            except KeyboardInterrupt:
                driver.stopping(ctx, slices)
                raise
            if outcome != "committed":
                driver.after_failure(ctx, entry["id"], outcome)
    except (implement.ImplementError, driver.RunError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    except HerdrError as error:
        ctx.run.event("step.failed", error=str(error))
        print(f"placido: {error}", file=sys.stderr)
        return 1
    return _report_slice(ctx, entry, outcome)


def _report_slice(ctx: driver.Context, entry: dict, outcome: str) -> int:
    if outcome == "committed":
        event = runlog.last_event(ctx.run.path, "slice.committed") or {}
        print(f"\nslice {entry['id']} committed: {str(event.get('commit', ''))[:7]} {entry['title']}")
        return 0
    print(f"\nplacido: slice {entry['id']} ended {outcome}", file=sys.stderr)
    return 1


def cmd_run(args: argparse.Namespace) -> int:
    """Build every remaining slice in blocker order, resuming an interrupted run, then
    review the whole change."""

    found = _slice_context(args)
    if found is None:
        return 1
    ctx, slices = found
    try:
        with driver.Lock(ctx.run.path):
            try:
                outcome = driver.drive(ctx, slices)
            except KeyboardInterrupt:
                driver.stopping(ctx, slices)
                raise
            done = implement.committed(ctx.run.path)
            print(f"\n{len(done)} of {len(slices)} slices committed; the run is {outcome}.")
            if outcome != "done":
                driver.show_stopped(ctx, outcome)
                summary.write(ctx.run.path, stopped=outcome)
                return 1
            if checks.final_gates(ctx, ctx.settings.roles["fix"].agent) == "failed":
                cause = _outside(ctx, "the final gates")
                if cause:
                    driver.show(ctx, status.STOPPED, "final gates fail, from outside the change")
                else:
                    driver.show_stopped(ctx, "final-gates")
                folder = ctx.run.path / "final-gates"
                driver.notify(ctx, "the final gates fail", f"{cause} See {folder}." if cause else f"see {folder}",
                              mail=True)
                summary.write(ctx.run.path, stopped="the final gates fail")
                print("\nplacido: the final gates still fail after the fixes; see the run log."
                      + (f"\n{cause}" if cause else ""), file=sys.stderr)
                return 1
            if not ctx.settings.final_rounds:
                if not runlog.last_event(ctx.run.path, "run.end"):
                    ctx.run.event("run.end", outcome="done", reason="no review configured")
                driver.show(ctx, status.DONE, "slices built")
                _summarize(ctx)
                return 0
            done = runlog.last_event(ctx.run.path, "review.done")
            if done:
                delivered = done.get("outcome") in ("passed", "escalated")
                if runlog.last_event(ctx.run.path, "run.end"):
                    why = github.unfinished(ctx) if delivered else ""
                    if not why:
                        _nothing_to_do(ctx)
                        _summarize(ctx)
                        return 0
                    # The run ended, and its pull request is not done after all: deliver again.
                    ctx.run.event("run.reopened", reason=why)
                    print(f"\nplacido: {why}; delivering again.")
                if delivered:  # stopped while delivering, or reopened
                    return _deliver(ctx, done["outcome"])
            return _review(ctx, ctx.settings.roles["review"].agent)
    except driver.RunError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    except HerdrError as error:
        ctx.run.event("step.failed", error=str(error))
        print(f"placido: {error}", file=sys.stderr)
        return 1


def cmd_review(args: argparse.Namespace) -> int:
    """Review the change, fix what the review finds, and verify the fixes in rounds."""

    found = _slice_context(args, role="review")
    if found is None:
        return 1
    ctx, _ = found
    try:
        with driver.Lock(ctx.run.path):
            return _review(ctx, ctx.agent)
    except driver.RunError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    except HerdrError as error:
        ctx.run.event("step.failed", error=str(error))
        print(f"placido: {error}", file=sys.stderr)
        return 1


def _review(ctx: driver.Context, reviewer: config.AgentSpec) -> int:
    loop = review.Loop(
        ctx.run, ctx.runner, ctx.herdr, ctx.settings, reviewer, ctx.settings.roles["fix"].agent,
        ctx.worktree, ctx.env,
    )
    account = loop()
    ctx.run.event(
        "review.done", outcome=account.outcome, rounds=len(account.rounds),
        escalated=len(account.escalated), followups=len(account.followups),
    )
    ctx.run.event("review.followups", items=review.followup_items(account))
    print("\n" + review.summary(account, ctx.run.path))
    if account.outcome not in ("passed", "escalated"):
        driver.show(ctx, status.STOPPED, "review failed")
        driver.notify(ctx, "the review failed", f"run placido run again to resume; see {ctx.run.path / 'review.md'}",
                      mail=True)
        _summarize(ctx)
        return 1
    if account.escalated:
        driver.notify(ctx, "review needs your decision",
                      f"{len(account.escalated)} finding(s); see {ctx.run.path / 'review.md'}")
    return _deliver(ctx, account.outcome)


LAST_ROUNDS = 3  # how often one delivery runs the last gates, each time on code they had not seen


def _outside(ctx: driver.Context, what: str) -> str:
    """Why what failed, as the fixer found it when it changed nothing on the code as it
    is committed now, worded for the notice of a stop; "" without such a reason. #1116
    stopped on red CI with an email that said only that, while its fixer had found the
    cause: Go advisories published that evening, which failed main too (2026-12-10)."""

    why = checks.outside(ctx.run.path, what, implement.git(ctx.worktree, "rev-parse", "HEAD"))
    if not why:
        return ""
    return f"Nothing in this change causes it: {why}" + ("" if why.endswith((".", "!", "?")) else ".")


def _deliver(ctx: driver.Context, outcome: str) -> int:
    """Hand the reviewed change over: push it and open the pull request, wait for CI,
    answer the review comments the project names reviewers for, settle the follow-ups,
    and then, last of all, run the last gates on the code all that left; what they fix
    is delivered the same way, and they run again only on code they have not seen
    (decided 2026-11-30). Then end the run. Its work is done once CI is green, or there
    is no CI or GitHub; what is left (trying the branch, merging, escalations, comments
    left for the user, last gates that still fail) is the user's."""

    fixer = ctx.settings.roles["fix"].agent
    followups.draft(ctx, fixer)
    rounds = 0
    while True:
        rounds += 1
        try:
            ci = github.deliver(ctx, fixer)
        except github.GitHubError as error:
            ctx.run.event("github.failed", error=str(error))
            driver.show(ctx, status.STOPPED, "GitHub failed")
            driver.notify(ctx, "delivery to GitHub failed", f"{str(error)[:160]}; run placido run again to retry",
                          mail=True)
            _summarize(ctx)
            print(f"placido: {error}\nFix it, then run placido run again to retry.", file=sys.stderr)
            return 1
        pr = (runlog.last_event(ctx.run.path, "pr.opened") or {}).get("url", "")
        if ci == comments.FAILED:
            driver.show(ctx, status.STOPPED, "answering the review comments failed")
            driver.notify(ctx, "answering the review comments failed",
                          f"{pr}; run placido run again to resume; see {ctx.run.path / 'steps'}", mail=True)
            _summarize(ctx)
            print(f"\nplacido: answering the review comments on {pr} failed; run placido run again to resume.",
                  file=sys.stderr)
            return 1
        if ci == settle.FAILED:
            driver.show(ctx, status.STOPPED, "settling the follow-ups failed")
            driver.notify(ctx, "settling the follow-ups failed",
                          f"{pr}; run placido run again to resume; see {ctx.run.path / 'steps'}", mail=True)
            _summarize(ctx)
            print(f"\nplacido: settling the follow-ups of {pr} failed; run placido run again to resume.",
                  file=sys.stderr)
            return 1
        if ci == "conflict":
            base = ctx.settings.base
            driver.show(ctx, status.STOPPED, f"the pull request conflicts with {base}")
            driver.notify(ctx, f"the pull request conflicts with {base}",
                          f"{pr}; CI did not run on it. Merge {base} into the branch and resolve the conflicts,"
                          " then run placido run again", mail=True)
            _summarize(ctx)
            print(f"\nplacido: {pr} conflicts with {base}, so CI did not run; merge {base} into the branch, resolve"
                  " the conflicts, and run placido run again.", file=sys.stderr)
            return 1
        if ci in ("red", "pending"):
            cause = _outside(ctx, "the CI checks") if ci == "red" else ""
            driver.show(ctx, status.STOPPED if ci == "red" else status.WAITING,
                        f"CI {ci} on the pull request" + (", from outside the change" if cause else ""))
            driver.notify(ctx, f"CI is {ci}",
                          f"{pr}. {cause} Run placido run again once that is sorted." if cause
                          else f"{pr}; run placido run again to retry", mail=ci == "red")
            _summarize(ctx)
            print(f"\nplacido: CI is {ci} on {pr}; run placido run again once it is sorted."
                  + (f"\n{cause}" if cause else ""), file=sys.stderr)
            return 1
        head = implement.git(ctx.worktree, "rev-parse", "HEAD")
        if rounds > LAST_ROUNDS:
            # The last gates' fixes keep bringing changes they have not seen: stop, and say so.
            last = checks.last_outcome(ctx) or "failed"
            break
        last = checks.last_gates(ctx, fixer)
        if implement.git(ctx.worktree, "rev-parse", "HEAD") == head:
            break
        # The last gates needed a fix, which is committed: push it, so CI and the reviewers see it too.
    if last != "none":
        github.refresh_body(ctx)
    failing = last == "failed"
    ctx.run.event("run.end", outcome=outcome, ci=ci, pr=pr or None, **({"last_gates": last} if failing else {}))
    _show_end(ctx, outcome, failing, pr)
    if pr:
        title = "the pull request is ready, but the last gates fail" if failing else "the pull request is ready"
        cause = _outside(ctx, "the last gates") if failing else ""
        driver.notify(ctx, title, f"{pr} · CI {ci}" + (f". {cause}" if cause else ""))
        print(f"\npull request: {pr} (CI {ci})")
    if failing:
        print(f"placido: the last gates still fail after the fixes; see {ctx.run.path / 'last-gates'}.",
              file=sys.stderr)
    _summarize(ctx)
    return 0 if outcome == "passed" and not failing else 1


def cmd_retro(args: argparse.Namespace) -> int:
    """Look back on a run, or the project's last few together, and suggest project
    improvements, changing nothing."""

    try:
        root = start.project_root(Path.cwd())
        settings = config.load(config.find_config(root))
        runs_root = runlog.runs_dir()
        if args.last is not None:
            if args.issue or args.run:
                raise start.StartError("--last takes the newest runs; name no issue or run with it")
            if args.last < 1:
                raise start.StartError(f"--last needs at least 1 run, not {args.last}")
            runs = start.last_runs(Path.cwd(), runs_root, args.last)
        elif args.run:
            runs = [runlog.resolve_run(args.run, runs_root)]
        else:
            runs = [start.past_run(Path.cwd(), runs_root, args.issue)]
    except (start.StartError, config.ConfigError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    agent = _agent_for(args, settings, "retro")
    if agent is None:
        return 1
    one = runs[0] if args.last is None else None
    created = (runlog.last_event(one, "worktree.created") or {}) if one else {}
    worktree = Path(created.get("path", ""))
    if created.get("path") and worktree.is_dir():
        workspace, code = created["workspace"], worktree
    else:  # a closed run, or several: the agent works from this pane's workspace and the main checkout
        pane = os.environ.get("HERDR_PANE_ID", "")
        if not pane:
            what = "the run is closed" if one else "a retro on several runs"
            print(f"placido: {what}; run placido retro from a Herdr pane", file=sys.stderr)
            return 1
        workspace, code = pane.split(":")[0], root
    if one:
        print(f"placido: a retro on {one.parent.name}, its run of {one.name}")
        host, env = one, start.env_of(one)
    else:
        print(f"placido: a retro on the last {len(runs)} runs of {root.name}: "
              + ", ".join(run.parent.name for run in runs))
        host = retrospect.folder(runs_root, root.name)
        env = start.run_env(root.name, host.parent.name, None, root, host, root)
    run = runlog.Run(host, echo=sys.stdout)
    # A retro of one run works in the run's own folder: the run's status is not the retro's.
    runner = step.Step(run, Herdr(), workspace, code, env=env, quota_wait=settings.quota_wait,
                       show_status=one is None)
    _log_override(run, args, agent)
    try:
        result = retrospect.retro(runner, agent, runs, code)
    except HerdrError as error:
        run.event("step.failed", error=str(error))
        print(f"placido: {error}", file=sys.stderr)
        return 1
    if result.outcome != "success":
        print(f"\nplacido: the retro ended {result.outcome}; see {result.path}", file=sys.stderr)
        return 1
    print("\n" + (host / "retro.md").read_text(encoding="utf-8"))
    if not one:
        print(f"placido: kept in {host / 'retro.md'}")
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    """Squash-merge a finished run's pull request, or say what is in the way."""

    try:
        root = start.project_root(Path.cwd())
        settings = config.load(config.find_config(root))
        runs_root = runlog.runs_dir()
        if args.run:
            path = runlog.resolve_run(args.run, runs_root)
        elif args.issue:
            path = start.find_run(root, runs_root, args.issue, unready=True)
        else:
            path = start.select_run(Path.cwd(), runs_root, unready=True)
    except (start.StartError, config.ConfigError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    repo = start.origin_repo(root)
    if repo is None:
        print("placido: this project has no GitHub remote, so there is no pull request to merge", file=sys.stderr)
        return 1
    hub = github.GitHub(repo, root)
    try:
        found = merging.problems(path, settings, hub)
        if found:
            print(f"placido: not merged; {path.parent.name} is not ready:", file=sys.stderr)
            for problem in found:
                print(f"- {problem}", file=sys.stderr)
            return 1
        url = merging.merge(runlog.Run(path, echo=sys.stdout), hub)
    except github.GitHubError as error:
        print(f"placido: not merged: {error}", file=sys.stderr)
        return 1
    print(f"\nmerged {url}, squashed. Now run: placido close {path.parent.name}")
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    """Record the user's decision on what a run left for them; the next `placido run`
    acts on it (placido/decide.py)."""

    try:
        root = start.project_root(Path.cwd())
        runs_root = runlog.runs_dir()
        if args.run:
            path = runlog.resolve_run(args.run, runs_root)
        else:
            path = start.find_run(root, runs_root, args.issue, unready=True)
    except (start.StartError, config.ConfigError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    try:
        with driver.Lock(path):
            said = deciding.record(path, args.item, " ".join(args.decision))
    except driver.RunError as error:
        print(f"placido: {error}; decide once it has stopped", file=sys.stderr)
        return 1
    except deciding.DecideError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    print(said)
    return 0


def cmd_respec(args: argparse.Namespace) -> int:
    """Change an issue's agreed scope: end its run as respecified, and start the one that
    takes over its worktree, branch and pull request with the interview again
    (placido/respec.py). A placido at work on the run is stopped first."""

    try:
        root = start.project_root(Path.cwd())
        settings = config.load(config.find_config(root))
        runs_root = runlog.runs_dir()
        old = runlog.resolve_run(args.run, runs_root) if args.run else start.find_run(
            root, runs_root, args.issue, unready=True)
    except (start.StartError, config.ConfigError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    words = " ".join(args.direction).strip()
    record = runlog.read_record(old)
    try:
        repo = start.origin_repo(root)
        hub = github.GitHub(repo, root) if repo else None
        respec.refusal(old, words, hub.is_open if hub else None)  # before stopping anything
        stopped = respec.stop(old)
        if stopped:
            print(f"placido (pid {stopped}) was working on {old.parent.name}; it has stopped.")
        try:
            text = issues.resolve(str(record.get("issue_source") or old.parent.name), root, repo).text
        except issues.IssueError:
            text = None  # the issue as the earlier run read it
        with driver.Lock(old):
            run = respec.begin(old, words, runs_root, text, hub.is_open if hub else None)
    except (respec.RespecError, driver.RunError, github.GitHubError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    print(f"run {old.parent.name}/{old.name} ended respecified; run {run.path.name} takes over its worktree"
          f"{', branch and pull request' if runlog.last_event(run.path, 'pr.opened') else ' and branch'}."
          f"\nThe earlier agreement is in {respec.earlier(run.path)}. The interview starts from it.\n")
    created = runlog.last_event(run.path, "worktree.created") or {}
    again = argparse.Namespace(run=str(run.path), agent=args.agent, model=args.model, effort=args.effort)
    return _specify(again, settings, run.path, created)


def cmd_stop(args: argparse.Namespace) -> int:
    """Stop the placido working on an issue's run, as Ctrl+C in its pane does."""

    try:
        root = start.project_root(Path.cwd())
        runs_root = runlog.runs_dir()
        path = runlog.resolve_run(args.run, runs_root) if args.run else start.find_run(
            root, runs_root, args.issue, unready=True)
        stopped = respec.stop(path)
    except (start.StartError, respec.RespecError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    print(f"placido (pid {stopped}) has stopped; `placido run` resumes {path.parent.name}" if stopped
          else f"no placido is working on {path.parent.name}")
    return 0


def cmd_close(args: argparse.Namespace) -> int:
    """Clean up an issue: teardown, its worktree and workspace, then the base pulled and
    the branch deleted once its work is merged."""

    try:
        root = start.project_root(Path.cwd())
        settings = config.load(config.find_config(root))
        runs_root = runlog.runs_dir()
        if args.run:
            path = runlog.resolve_run(args.run, runs_root)
        elif args.issue:
            path = start.find_run(root, runs_root, args.issue, unready=True)
        else:
            path = start.select_run(Path.cwd(), runs_root, unready=True)
    except (start.StartError, config.ConfigError) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    created = runlog.last_event(path, "worktree.created") or {}
    worktree = Path(created.get("path", "")).resolve()
    inside = Path.cwd().resolve().is_relative_to(worktree) if created.get("path") else False
    run = runlog.Run(path, echo=sys.stdout)
    try:
        closing.close(run, Herdr(), settings, args.force, os.environ.get("HERDR_PANE_ID"))
    except closing.CloseError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    branch = runlog.read_record(path).get("branch", "")
    print(f"\nclosed {path.parent.name}: its worktree and workspace are gone.")
    pulled = runlog.last_event(path, "base.pulled")
    skipped = runlog.last_event(path, "base.pull_skipped")
    if pulled:
        print(f"{pulled.get('base')} is up to date ({pulled.get('before')[:7]} → {pulled.get('after')[:7]}).")
    elif skipped:
        print(f"{runlog.read_record(path).get('base') or 'The base'} was not pulled: {skipped.get('reason')}.")
    deleted = runlog.last_event(path, "branch.deleted")
    kept = runlog.last_event(path, "branch.kept")
    if deleted:
        print(f"The branch {branch} is deleted: {deleted.get('reason')}.")
    elif kept:
        print(f"The branch {branch} stays: {kept.get('reason')}.")
    for line in _codex_daemon_lines(path):
        print(line)
    if inside:
        print(f"This shell's folder is gone with the worktree: cd {root}")
    return 0


def _codex_daemon_lines(path: Path) -> list[str]:
    """What closing did about Codex's daemon running from the worktree."""

    events: list[dict] = []
    for event in runlog.read_events(path):
        if event.get("event") == "close.start":
            events = []
        events.append(event)
    lines = []
    for event in events:
        if event.get("event") == "codex.daemon_restarted":
            lines.append("Codex's daemon ran from the worktree; it is restarted from your home folder.")
        elif event.get("event") in ("codex.daemon_kept", "codex.daemon_warning"):
            why = (f"{event.get('sessions')} Codex session(s) still use it" if event.get("sessions")
                   else f"restarting it failed: {event.get('error')}")
            lines.append(
                f"Codex's daemon runs from the removed worktree, so new Codex sessions will fail; {why}."
                f" Once none runs: {event.get('fix')}"
            )
    return lines


def _show_end(ctx: driver.Context, outcome: str, failing: bool, pr: str) -> None:
    """The status of a run that has ended: what is left for the user, if anything."""

    left = deciding.left(ctx.run.path)
    if outcome == "escalated":
        driver.show(ctx, status.YOU, "review needs your decisions")
    elif failing:
        driver.show(ctx, status.YOU, "the last gates fail" + (f" on pull request {pr.rsplit('/', 1)[-1]}" if pr else ""))
    elif left:
        driver.show(ctx, status.YOU, f"{len(left)} item{'s' if len(left) != 1 else ''} to decide"
                    + (f" on pull request {pr.rsplit('/', 1)[-1]}" if pr else ""))
    else:
        driver.show(ctx, status.DONE, f"pull request {pr.rsplit('/', 1)[-1]}" if pr else "review passed")


def _nothing_to_do(ctx: driver.Context) -> None:
    """Tell the user a run resumed after it ended has nothing left to do, and what is left
    for them, so nobody reads its resumption as work under way (#1135, 2026-12-12)."""

    end = runlog.last_event(ctx.run.path, "run.end") or {}
    pr = str(end.get("pr") or "")
    _show_end(ctx, str(end.get("outcome") or ""), end.get("last_gates") == "failed", pr)
    left = deciding.left(ctx.run.path)
    body = ((f"{pr}; " if pr else "") + "left for you: " + "; ".join(left)
            + f". {merging.DECIDE}") if left else (f"{pr}; " if pr else "") + "only the merge is left"
    driver.notify(ctx, "the run has ended and has nothing left to do", body)
    lines = "".join(f"\n- left for you: {line}" for line in left)
    print("\nplacido: the run has ended, and has nothing left to do"
          + (f":{lines}\n{merging.DECIDE}." if left else "."))


def _summarize(ctx: driver.Context) -> None:
    summary.write(ctx.run.path)
    print(f"summary: {ctx.run.path / 'summary.md'}")


def cmd_mutate(args: argparse.Namespace) -> int:
    return mutate.main(args.file, args.replace, args.with_, args.test_command, args.timeout)


def cmd_gate(args: argparse.Namespace) -> int:
    return gate.main(args.words)


def cmd_ask(args: argparse.Namespace) -> int:
    return ask.main(args.file)


def pr_number(text: str) -> int | None:
    """602, #602, or a pull request's URL."""

    value = text.strip().rstrip("/").lstrip("#")
    if "/pull/" in value:
        value = value.rsplit("/pull/", 1)[1].split("/", 1)[0]
    return int(value) if value.isdigit() else None


def _ask(question: str) -> bool | None:
    """A yes-or-no question at the terminal; None when nobody is there to answer."""

    if not sys.stdin.isatty():
        return None
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return None


def _read(prompt: str) -> str | None:
    if not sys.stdin.isatty():
        return None
    try:
        return input(prompt)
    except EOFError:
        return None


def cmd_pr(args: argparse.Namespace) -> int:
    """Review an outside contributor's pull request, then act on it as the user picks."""

    number = pr_number(args.pr)
    if number is None:
        print(f"placido: {args.pr!r} is not a pull request number or URL", file=sys.stderr)
        return 1
    try:
        root = start.project_root(Path.cwd())
        settings = config.load(config.find_config(root))
        repo = start.origin_repo(root)
        if repo is None:
            raise pr.PRStop(f"{root} has no GitHub remote, so it has no pull requests")
        hub = prgh.Hub(repo)
        pull = hub.pull_request(number)
        runs_root = runlog.runs_dir()
        path = pr.find_run(root, runs_root, number)
        if pull.state != "OPEN" and path is None:
            raise pr.PRStop(f"#{number} is {pull.state.lower()}; there is nothing to review")
        herdr = Herdr()
        if pull.state == "OPEN":
            pr.fetch(root, pull.base, number)
            if path is None:
                path = pr.create_run(root, settings, pull, herdr, runs_root, echo=sys.stdout).path
    except (start.StartError, config.ConfigError, prgh.PRError, pr.PRStop) as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    try:
        created = start.ensure_workspace(path, herdr)
    except HerdrError as error:
        print(f"placido: the pull request's workspace is gone and could not be reopened: {error}", file=sys.stderr)
        return 1
    run = runlog.Run(path, echo=sys.stdout)
    if _hands_off(args) and not start.stays(created, Path.cwd()):
        command = f"placido pr {number}" + (" --no-menu" if args.no_menu else "")
        went = start.hand_over(run, herdr, created, command)
        if went is not None:
            doing = "is already going" if went == "going" else "goes on"
            print(f"\n#{number} {doing} in its own workspace, {path.parent.name}, where Herdr has switched you."
                  " This terminal is free.")
            return 0
    worktree = Path(created["path"])
    env = start.env_of(path)
    workspace = created["workspace"]
    runner = step.Step(run, herdr, workspace, worktree, env=env, quota_wait=settings.quota_wait)

    def lane_runner(cwd: Path, lane_env: dict[str, str]) -> step.Step:
        """A Step for a reviewer's lane: its tabs open in the same workspace, in the lane."""

        return step.Step(run, herdr, workspace, cwd, env=lane_env, quota_wait=settings.quota_wait)

    ctx = pr.Context(run, runner, herdr, settings, root, worktree, env, hub, pull, ask=_ask, make_runner=lane_runner)
    try:
        with driver.Lock(path):
            if pull.state == "OPEN":
                rnd = pragents.review(ctx)
            else:
                found = pr.rounds(path)
                if not found or not pr.done(path, "pr.judged", found[-1].number):
                    raise pr.PRStop(f"#{number} is {pull.state.lower()}; placido close pr-{number} ends its run")
                rnd = found[-1]
            print("\n" + prmenu.summary(ctx, rnd))
            if not args.no_menu:
                prmenu.menu(ctx, rnd, _read, _ask)
    except driver.RunError as error:
        print(f"placido: {error}", file=sys.stderr)
        return 1
    except (pr.PRStop, prgh.PRError, implement.ImplementError) as error:
        run.event("pr.stopped", reason=str(error)[:500])
        status.show(path, status.text(status.STOPPED, f"placido pr {number} to resume"))
        print(f"placido: {error}", file=sys.stderr)
        return 1
    except HerdrError as error:
        run.event("step.failed", error=str(error))
        print(f"placido: {error}", file=sys.stderr)
        return 1
    return 0


def cmd_trial(args: argparse.Namespace) -> int:
    """Scaffolding until `placido start`: make a run folder and log a pretend step."""

    run = runlog.Run.create(
        runlog.runs_dir(),
        "trial",
        "00-trial",
        {"placido": __version__, "versions": doctor.tool_versions()},
        echo=sys.stdout,
    )
    run.event("run.start", project="trial", issue="00-trial")
    step = run.step_dir(1, "trial-note")
    run.event("step.start", step=step.name)
    (step / "prompt.md").write_text("Write a short note.\n", encoding="utf-8")
    run.event("step.end", step=step.name, outcome="success")
    run.event("run.end", outcome="success")
    print(f"\nrun folder: {run.path}")
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    root = runlog.runs_dir()
    runs = runlog.all_runs(root)[: args.limit]
    if not runs:
        print(f"no runs under {root}")
        return 0
    names = [run.relative_to(root).as_posix() for run in runs]
    width = max(len(name) for name in names)
    for run, name in zip(runs, names):
        print(f"{name.ljust(width)}  {runlog.outcome(run)}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Every issue in progress, across projects, with its status."""

    print(status.board(runlog.runs_dir()), end="")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """What a run spent and how it went, or trends across runs."""

    root = runlog.runs_dir()
    try:
        project = start.project_root(Path.cwd())
    except start.StartError:
        project = None  # outside a repository: every project's runs
    if args.runs:
        runs = runlog.all_runs(root)
        if project is not None and not args.all:
            runs = [r for r in runs if _run_of(r, project)]
        reports = sorted((report.build(r) for r in runs), key=lambda r: r.started or datetime.min.astimezone())
        reports = reports[-args.limit:]
        if args.json:
            print(json.dumps([report.as_dict(r) for r in reports], indent=2))
        else:
            print(report.trends(reports), end="")
        return 0
    if args.run:
        path = runlog.resolve_run(args.run, root)
    elif project is not None:
        active = runlog.active_runs(root, project.name, str(project))
        mine = [r for r in runlog.all_runs(root) if _run_of(r, project)]
        if len(active) > 1:
            try:
                path = start.select_run(Path.cwd(), root)
            except start.StartError as error:
                print(f"placido: {error}", file=sys.stderr)
                return 1
        else:
            path = active[0] if active else (mine[0] if mine else None)
    else:
        path = runlog.latest_run(root)
    if path is None or not (path / "run.json").exists():
        print(f"placido: no run found{f' at {path}' if path else ''}", file=sys.stderr)
        return 1
    built = report.build(path)
    print(json.dumps(report.as_dict(built), indent=2) if args.json else report.render(built), end="")
    return 0


def _run_of(run: Path, project: Path) -> bool:
    """Whether a run belongs to this repository, as its run.json records."""

    try:
        return runlog.read_record(run).get("repo") == str(project)
    except (OSError, ValueError):
        return False


def cmd_log(args: argparse.Namespace) -> int:
    root = runlog.runs_dir()
    path = runlog.resolve_run(args.run, root) if args.run else runlog.latest_run(root)
    if path is None or not (path / "run.json").exists():
        print(f"placido: no run found{f' at {path}' if path else ''}", file=sys.stderr)
        return 1
    print(f"run folder: {path}\n")
    colour = runlog.wants_colour(sys.stdout)
    for event in runlog.read_events(path):
        print(runlog.format_event(event, colour=colour))
    return 0


def _override_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("one-off changes to the role's agent, for this command only")
    group.add_argument("--agent", help="claude, codex, agy, or pi")
    group.add_argument("--model", help="the model, as the agent names it")
    group.add_argument("--effort", help="low, medium, high, xhigh, or max")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="placido", description="An AI coding workflow on Herdr.")
    parser.add_argument("--version", action="version", version=f"placido {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    commands.add_parser(
        "doctor", help="check herdr, the agents, their logins and billing"
    ).set_defaults(func=cmd_doctor)
    begin = commands.add_parser(
        "start", help="start work on an issue: a worktree and Herdr workspace, then setup"
    )
    begin.add_argument("issue", help="an issue file in issues/, by name or unique prefix")
    begin.add_argument("--here", action="store_true",
                       help="go on in this terminal, not in the issue's own Herdr workspace")
    begin.set_defaults(func=cmd_start)
    interview = commands.add_parser(
        "spec", help="interview the user about the issue, then seal the agreement and slices"
    )
    interview.add_argument("--run", help="a run as `placido runs` lists it (default: the active run)")
    _override_options(interview)
    interview.set_defaults(func=cmd_spec)
    build = commands.add_parser("implement", help="build one slice of the sealed agreement, check it, commit it")
    build.add_argument("slice", nargs="?", type=int, help="the slice (default: the next ready one)")
    build.add_argument("--run", help="a run as `placido runs` lists it (default: the active run)")
    _override_options(build)
    build.set_defaults(func=cmd_implement)
    check = commands.add_parser("review", help="review the change, fix the findings, verify in rounds")
    check.add_argument("--run", help="a run as `placido runs` lists it (default: the active run)")
    _override_options(check)
    check.set_defaults(func=cmd_review)
    look = commands.add_parser("retro", help="look back on a run, closed ones too, and suggest project improvements")
    look.add_argument("issue", nargs="?",
                      help="the issue, in full or by a unique prefix: its newest run (default: the active"
                           " run, or with none, the project's newest)")
    look.add_argument("--run", help="a run as `placido runs` lists it")
    look.add_argument("--last", type=int, metavar="N",
                      help="the project's last N finished runs, closed ones too, looked back on together")
    _override_options(look)
    look.set_defaults(func=cmd_retro)
    contrib = commands.add_parser(
        "pr", help="review an outside contributor's pull request, then act on it as you pick; resumes"
    )
    contrib.add_argument("pr", help="the pull request: 602, #602, or its URL")
    contrib.add_argument("--no-menu", action="store_true", help="show the review and stop, with no actions")
    contrib.add_argument("--here", action="store_true",
                         help="go on in this terminal, not in the pull request's own Herdr workspace")
    contrib.set_defaults(func=cmd_pr)
    land = commands.add_parser(
        "merge", help="squash-merge a finished run's pull request, or say what is in the way"
    )
    land.add_argument("issue", nargs="?", help="the issue, in full or by a unique prefix (default: this worktree's)")
    land.add_argument("--run", help="a run as `placido runs` lists it")
    land.set_defaults(func=cmd_merge)
    choose = commands.add_parser(
        "decide", help="record your decision on a review comment or follow-up a run left for you; `placido run` acts on it"
    )
    choose.add_argument("issue", help="the issue, in full or by a unique prefix")
    choose.add_argument("item", help="what was left: a review comment as the run labels it (T3, B1), or its URL;"
                        " a follow-up as F<number>")
    choose.add_argument("decision", nargs="+", help="what you decided, in a sentence: the agents act on it")
    choose.add_argument("--run", help="a run as `placido runs` lists it, instead of the issue's latest")
    choose.set_defaults(func=cmd_decide)
    rescope = commands.add_parser(
        "respec", help="change an issue's agreed scope: the interview again, from the earlier agreement and the"
        " branch, then a new run on the same branch and pull request"
    )
    rescope.add_argument("issue", help="the issue, in full or by a unique prefix")
    rescope.add_argument("direction", nargs="+", help="what changes, in your words: the interview starts from it")
    rescope.add_argument("--run", help="a run as `placido runs` lists it, instead of the issue's latest")
    _override_options(rescope)
    rescope.set_defaults(func=cmd_respec)
    halt = commands.add_parser("stop", help="stop the placido working on an issue's run, as Ctrl+C in its pane does")
    halt.add_argument("issue", help="the issue, in full or by a unique prefix")
    halt.add_argument("--run", help="a run as `placido runs` lists it, instead of the issue's latest")
    halt.set_defaults(func=cmd_stop)
    shut = commands.add_parser(
        "close", help="clean up an issue: teardown, worktree, workspace (the branch stays)"
    )
    shut.add_argument("issue", nargs="?", help="the issue, in full or by a unique prefix (default: this worktree's)")
    shut.add_argument("--run", help="a run as `placido runs` lists it")
    shut.add_argument("--force", action="store_true",
                      help="discard uncommitted changes, and go on past a failing teardown")
    shut.set_defaults(func=cmd_close)
    drive = commands.add_parser("run", help="build every remaining slice in blocker order, then review; resumes")
    drive.add_argument("--run", help="a run as `placido runs` lists it (default: the active run)")
    _override_options(drive)
    drive.set_defaults(func=cmd_run)
    one = commands.add_parser("step", help="run one role's agent on a task in the active run")
    one.add_argument("role", choices=config.ROLES)
    one.add_argument("task", nargs="+", help="what the agent should do")
    one.add_argument("--run", help="a run as `placido runs` lists it (default: the active run)")
    _override_options(one)
    one.set_defaults(func=cmd_step)
    breaker = commands.add_parser(
        "mutate", help="break code on purpose and check the tests notice, then restore it"
    )
    breaker.add_argument("file")
    breaker.add_argument("--replace", required=True, help="exact text to replace; must match once")
    breaker.add_argument("--with", dest="with_", required=True, help="the broken text")
    breaker.add_argument("--timeout", type=float, default=900, help="seconds (default 900)")
    breaker.set_defaults(func=cmd_mutate, test_command=[])
    breaker.epilog = "Give the test command after --, for example: -- python3 -m unittest -q"
    runner = commands.add_parser(
        "gate", help="run a gate in a placido step, recording a pass so placido does not repeat it"
    )
    runner.add_argument(
        "words", nargs=argparse.REMAINDER, help="the gate as the prompt lists it, such as: data mysql"
    )
    runner.set_defaults(func=cmd_gate)
    asker = commands.add_parser(
        "ask", help="in a placido step: send a question to the user's answer command, and print the answer"
    )
    asker.add_argument("file", help="a file holding one question, with its options and a recommendation")
    asker.set_defaults(func=cmd_ask)
    tune = commands.add_parser(
        "models", help="show each role's agent, model and effort, or keep your own choice for one",
        description="With no action: the roles, numbered. `set <role or number>` with --agent, --model or"
                    " --effort keeps your choice, for every project, until `reset <role, number or all>`.",
    )
    tune.add_argument("action", nargs="?", choices=("set", "reset"))
    tune.add_argument("which", nargs="?", help="a role's number or name; for reset, also `all`")
    tune.add_argument("--agent", choices=config.AGENTS)
    tune.add_argument("--model")
    tune.add_argument("--effort", choices=config.EFFORTS)
    tune.add_argument("--project", help="a folder in the project (default: the current folder)")
    tune.add_argument("--json", action="store_true", help="print the roles as JSON")
    tune.set_defaults(func=cmd_models)
    show = commands.add_parser("config", help="show the resolved configuration and agent commands")
    show.add_argument("--project", help="a folder in the project (default: the current folder)")
    show.set_defaults(func=cmd_config)
    commands.add_parser(
        "trial", help="make a trial run folder and event log"
    ).set_defaults(func=cmd_trial)
    runs = commands.add_parser("runs", help="list runs, newest first, with their outcomes")
    runs.add_argument("-n", "--limit", type=int, default=20, help="how many to list (default 20)")
    runs.set_defaults(func=cmd_runs)
    tally = commands.add_parser("report", help="what a run spent and how it went, or trends across runs")
    tally.add_argument("run", nargs="?", help="a run as `placido runs` lists it (default: this project's current or latest)")
    tally.add_argument("--runs", action="store_true", help="trends across this project's runs")
    tally.add_argument("--all", action="store_true", help="with --runs, every project's runs")
    tally.add_argument("-n", "--limit", type=int, default=20, help="with --runs, the latest N (default 20)")
    tally.add_argument("--json", action="store_true", help="the same data as JSON")
    tally.set_defaults(func=cmd_report)
    mail = commands.add_parser("email-test", help="send a test email with the current quota")
    mail.set_defaults(func=cmd_email_test)
    glance = commands.add_parser("status", help="every issue in progress, across projects, with its status")
    glance.set_defaults(func=cmd_status)
    log = commands.add_parser("log", help="print a run's events, the latest run by default")
    log.add_argument("run", nargs="?", help="a run folder, or a run as `placido runs` lists it")
    log.set_defaults(func=cmd_log)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = sys.argv[1:] if argv is None else list(argv)
    # Everything after `--` is the test command of `placido mutate`, never placido's options.
    test_command: list[str] = []
    if "--" in argv:
        cut = argv.index("--")
        argv, test_command = argv[:cut], argv[cut + 1:]
    args = parser.parse_args(argv)
    if test_command:
        args.test_command = test_command
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nplacido: interrupted. Run the same command again to resume.", file=sys.stderr)
        return 130
