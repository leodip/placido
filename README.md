# Placido

AI coding workflow on [Herdr](https://herdr.dev): from GitHub issue to reviewed
pull request.

You point placido at an issue. It interviews you until every decision is made, then
coding agents build the change unattended, slice by slice and tests first, in their
own Herdr tabs. Another agent reviews the whole change, a third fixes what it finds,
and placido opens a pull request, sees CI through, and answers what review bots say
about it. You are only asked when a decision is genuinely yours.

```
placido start 439      worktree, branch, Herdr workspace, the project's setup
placido spec           an interview, one question at a time, sealed as an agreement
placido run            slices built and committed, final checks, review, pull request
placido close 439      after you merge: teardown, worktree removed, main pulled, branch deleted
```

It also reviews pull requests other people send: `placido pr 602` has a Claude and an
Antigravity reviewer each review the pull request on its own, cross-check each other, and a
judge settle both into one review, with a drafted comment for the contributor. What
the judge leaves to you, you decide in a conversation, question by question. Nothing
is posted, pushed, or merged until you pick it (see
[Review a contributor's pull request](#review-a-contributors-pull-request)).

## How a run goes

1. **Start.** `placido start <issue>` creates the branch `placido/<issue>` in a git
   worktree and opens it as a Herdr workspace of its own, named after the project and
   the issue's number, as in `goiabada #908`. Herdr switches to that workspace, where
   placido types `placido start <issue> && placido spec` into its first tab, `placido`,
   in the worktree: your project's setup command runs there (for example, a Docker
   stack of its own for this issue), then the interview. Each step's agent then gets a
   tab of its own, after that one. The terminal you typed it in is free at once.
   `--here` keeps it all in your terminal, as does starting outside Herdr.
2. **Interview.** `placido spec` opens an agent that reads the issue and the code,
   then asks you one question at a time until no decision is left open. It also looks
   for adjacent work (problems next to the change, open issues on the same area) and
   asks whether to fold it in. The result is an *agreement* with the work cut into
   *slices*. Before it is sealed, an agent from another vendor reads it against the
   code: claims about today's code that are not so, precedents copied wrongly, and
   decisions that contradict each other come back to the interview while you are
   still there, rather than stopping the run at night. When you decide with it that
   nothing can be built yet, as for an issue that waits on an upstream release, the
   run ends *deferred*. When the issue is on GitHub, placido posts when to start, and
   a short why the interview shows you first, on it, where the next run's interview
   reads it; the evidence stays with the run. `placido status`, `runs` and `retro`
   show the run as deferred, not failed or abandoned. When the issue's goal is a number (faster, smaller, fewer), the
   agreement makes it a *benchmark*: a command, today's baseline, and a target. Each
   slice reports the number before and after, the review holds the change to the
   target, and the pull request shows how it moved.
3. **Build.** `placido run` builds the slices in order, each by a fresh agent: tests
   at the agreed seams first, then the code, then a few deliberate mutations to prove
   the tests notice breakage. Placido runs your project's checks after each slice and
   commits it only when they pass. Agents never commit.
4. **Questions.** When an agent cannot follow the agreement, it asks in its own tab
   and placido notifies you. You answer there; the decision is recorded beside the
   agreement, and every later agent follows it.
5. **Review.** A different agent reviews the whole change against the agreement and
   the project's standards, with severities. A fixer answers each finding, and the
   reviewer, resumed with its context, verifies the fixes, for up to three rounds.
   Work that belongs to the issue is folded in; out-of-scope work becomes a follow-up,
   without stopping to ask.
6. **Pull request.** Placido pushes the branch, opens the pull request ready for
   review (`Closes #N`, then a summary of everything the run did and decided), and
   waits for CI. A red run's failed logs go to a fixer agent, up to twice; a flaky
   test whose cause it can show is fixed too. When no fix can be pushed, the failed
   jobs run once more, as a flake or an outage may pass then. A pull request that
   conflicts with its base, because another was merged first, takes the base in: a
   clean merge is committed as it is, and one with conflicts goes to the fixer. The body
   says what the change does, its decisions, and what the review found. Release
   notes, when upgrading asks something of the people who run the project, go in a
   comment of their own, as the agreement wrote them. The
   follow-ups, those the interview drafted and those the review left out (drafted by an
   agent with evidence and a duplicate search), go into one comment
   on the pull request, each with the `gh issue create` command that files it.
   Other open issues the change affects get a short note.
7. **Review comments.** When the project names reviewers for placido to answer, such
   as a review bot, placido reads what they left once CI concludes, green or red: each thread one of
   them started that nobody has answered, and the text of their reviews, which may hold
   comments GitHub could not attach to a line. The `comments` role judges each one by
   whether it is true, applies here, and is worth the code it asks for: it becomes a
   finding, or is not valid, or is not worth it; the fixer fixes, disputes, or defers each finding,
   fixing in this pull request whatever is not big and needs no decision of yours; and
   the reviewer verifies, as in the review. Placido commits, pushes, and replies on
   every comment, each in its own words when one finding answers several: fixed in a commit, not changed and why, left out and drafted as a
   follow-up in the follow-ups comment, or left for you to decide, which you are told
   about. CI runs again on the push, and the reviewers may comment on it, in a loop:
   the first `passes` fix whatever holds, and later ones, up to `max_passes`, only
   while blocking or significant findings come up. A reviewer that reports no check
   may still be at work when CI concludes; with `wait` set, placido reads once more
   before it ends, once the pull request is that old (see
   [Review comments](#review-comments)).
8. **Follow-ups.** Once the comments are answered, every follow-up is known, and the
   run settles each one instead of leaving it for you. The reviewer judges it: fixed
   here, when it is small, near what the change touched, and needs no decision,
   migration or new public contract; filed as an issue otherwise; or skipped, when it
   is done already or an issue covers it. A review comment left out after the passes
   that fix them is filed or skipped, never fixed here. When somebody answers in your place (see
   `[questions]`), they confirm the verdicts. The fixer builds the ones to fix here,
   the reviewer verifies them, and placido pushes, files the rest, and marks what
   became of each on the follow-ups comment and in the description. CI and the
   reviewers then run on the new commits, as before (see [Follow-ups](#follow-ups)).
9. **Last gates.** Your project's last gates, if it has any, run now, last of all, on
   the code the pull request ends with: after CI, the review comments and the
   follow-ups, so nothing is committed that they did not see. A failing gate goes to
   the fixer and runs once more before placido gives up on it; a fix is pushed, CI
   and the reviewers run on it, and the gates run again only on code they have not
   seen.
10. **Merge.** The merge is yours, on GitHub. `placido merge` does it for you when you
   hand it over: it squash-merges a pull request the run has finished (ended and
   passed, CI green, no conflict, every comment answered, every follow-up settled,
   nothing left for you), and otherwise says what is in the way. A pull request
   whose base has gained commits since still merges, as long as there is no conflict,
   so several merge in a row: read the base's own CI once after the last. Two pull
   requests that are each green can break the base together, and that CI run is what
   says so. A conflict goes back to `placido run`, which takes the base in, and so
   does a review comment left after the run ended, which it answers. What the run left
   for you, a review comment or a follow-up, you settle with `placido decide <issue>
   <item> "<decision>"`, as the merge's refusal names the item (`T3`, `F2`): it records
   the decision where every later agent reads it, and the next `placido run` answers
   the comment, or settles the follow-up, again under it, with CI and the last gates
   after it as that needs. A run resumed with nothing left to do says so, and what is
   left for you.
11. **Close.** After the merge, `placido close` runs your project's teardown,
   removes the worktree and its workspace, brings your base branch up to date, and
   deletes the issue's branch once its pull request is merged. An unmerged branch
   stays.

Each run keeps a `summary.md` in its folder. Under "Worth a look" it lists what the
run decided or let pass without you, none of which holds the merge up: a question
answered in your place after the agreement was sealed, a review comment or finding
that was not changed, a fix no round verified, a follow-up neither fixed nor filed, a
merge of the base whose conflicts the fixer resolved, a failing check whose cause is
outside the change, and tests that passed only on a rerun.

Every step is recorded: prompts, results, agents' transcripts, check output, and an
event log, under `~/placido/runs/`. A run that stops, or that you stop with Ctrl+C,
resumes where it left off when you run the same command again.

> **Read this first.** Placido runs its agents with every approval bypassed (claude
> with `--dangerously-skip-permissions`, codex with
> `--dangerously-bypass-approvals-and-sandbox`, agy with `--dangerously-skip-permissions`,
> its sandbox off and its folder trusted), so an unattended run never stalls on a
> permission prompt. The agents can run any command your user can. Use placido only
> on code and machines where you accept that, such as a dedicated user, VM, or
> container. Nothing is pushed until the review is done. The agents keep no memory
> between sessions: placido turns off Claude's auto-memory and Codex's memories for
> every agent it starts (agy's CLI ships with its memory off), so what one agent read, such as a stranger's pull request,
> never reaches the next, nor your own sessions in the project.

## Requirements

- **Linux or macOS** (on Windows, WSL works), with `git` and Python 3.11 or newer.
  Placido itself has no Python dependencies.
- **[Herdr](https://herdr.dev) 0.9.3 or newer**, with placido run from inside a Herdr
  pane.
- **The agent CLIs**, logged in:
  - [Claude Code](https://claude.com/claude-code) (`claude`), on a Claude subscription;
  - [Antigravity CLI](https://antigravity.google/docs/cli/reference/) (`agy`), signed in with
    Google, for the default reviewer;
  - [Codex CLI](https://github.com/openai/codex) (`codex`), on a ChatGPT subscription, if
    a project names it;
  - [pi](https://github.com/badlogic/pi-mono), with an OpenRouter key, used only as a
    last fallback.

  `placido doctor` fails while `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `OPENAI_API_KEY`, or `CODEX_API_KEY` is set, since any of them can switch an agent
  to paid API billing.
- **The [GitHub CLI](https://cli.github.com)** (`gh`), logged in, to read issues and
  open pull requests. Without a GitHub remote, placido works locally and the branch
  stays local.

## Install

```sh
git clone https://github.com/leodip/placido.git ~/code/placido
ln -s ~/code/placido/bin/placido ~/.local/bin/placido   # any folder on your PATH

herdr integration install claude
herdr integration install antigravity-cli
herdr integration install codex
herdr integration install pi

placido doctor
```

`placido doctor` checks everything placido needs and says how to fix what is
missing. Two one-time steps it may ask for:

- Accept Claude Code's bypass-mode warning once: run `claude
  --dangerously-skip-permissions` in any folder and choose "Yes, I accept".
- Keep Claude Code's auto-compact on (it is on unless you turned it off), since long
  steps rely on it.

## Set up a project

A project needs one file, `.placido/config.toml`, committed with it. Every key is
optional; without the file, placido uses its defaults and runs no checks. A typical
one:

```toml
[project]
base     = "main"                    # the branch issues start from
setup    = "scripts/dev-stack up"    # runs in each new worktree; optional
teardown = "scripts/dev-stack down"  # runs on `placido close`; optional

# The commands agents may run, and that placido's checks pick from. `about` tells
# agents what a command covers, how long it takes, and how to narrow it.
[commands.unit]
run   = "go test ./..."
about = "Unit tests, about 20 seconds. Narrow with -run '<regex>' and a package path."

[commands.integration]
run   = "go test -tags integration ./tests/..."
about = "End-to-end tests against the dev database, about 2 minutes."

[commands.lint]
run   = "golangci-lint run ./..."
about = "The linters CI runs."

[gates]
slice = ["unit"]                     # after each slice, before its commit
final = ["lint", "integration"]      # once every slice is in, before the review
last  = []                           # last of all, on the code the pull request ends with
fix   = ["unit"]                     # before a fix is committed; the slice gates when left out
```

A project whose CI runs every test can gate nothing per slice and check the whole
change once, at the end: `slice = []`, `final = ["build", "lint", "unit"]`, and the
slower tiers left to CI. A slice's implementer still runs the tests it writes,
narrowed, and a test another slice broke shows in the final gates, where a fixer gets
it. Name the same checks in `fix` then, so that a fix made after the review (for a
finding, a review comment, a follow-up) is still checked before placido commits it.

The spec may give a slice gates of its own, beside `slice`. `slice_extra` says which:
`slice_extra = ["data"]` lets a slice add `data`, with any arguments, and nothing else,
and `slice_extra = []` lets a slice add none, so that every slice runs `slice` alone.
Placido sends the spec back when a slice names another gate. Left out, a slice may add
any command.

A gate can also give a command the arguments its `about` asks for, after its name:
`"data mysql"` runs data's `run` with `mysql` appended, each argument quoted as one
word, and keeps its output in `data-mysql.log`. The spec agent can gate a slice the
same way, so one command covers every engine or target without a copy for each.

A gate that passed runs again only once the files change. Agents run their gates with
`placido gate <gate>`, which records a pass against a fingerprint of the worktree (the
tree git would commit, untracked files included), as placido records its own; before a
gate, placido looks for a pass on the same files and reuses it. So a slice's gates run
once when the implementer ran them on its finished work, and a final gate that the last
slice's gates already passed on the same files does not run again.

The last gates are for a check too slow or costly to run more than once, such as a
browser suite against a deployment. They run at the very end, once CI is green, the
review comments are answered and the follow-ups are settled, so they see every
commit of the pull request; their outcome is kept with the code it was for, and they
run again only when that code changed. A failing
gate goes to a fixer, as with the final gates, and placido runs the gates again on
its fix before committing it, and not after; when the fix cannot pass, the run ends
with the failure at the top of the pull request's description. A fixer that
finds the cause outside the change, such as a test the base branch fails the same way,
changes nothing and says why, and the description gives that reason with the failure.
When it can see the fix all the same, such as the same fragile assertion in other
tests, it names it, and placido drafts it as a follow-up on the pull request, as it
does for a CI failure the fixer finds outside the change.

A gate that runs its failed tests again, and passes on that, can say so, since a
passing gate's log is read by nobody: a line of its output that starts with `FLAKY`,
then the tests' names, on the rest of that line (`FLAKY: test_login_retries`), or,
when that line ends with a colon or names nothing, one per indented or bulleted line
right after it. When a final or last gate passes,
placido carries those names from its log into the pull request's description, under
"Flaky tests", with where the log is, up to 20 a gate, and into the run's summary. A
gate that prints no `FLAKY` line adds nothing.

Setup, teardown, the gates, and every agent's tab get these variables, so your own
scripts can find the run's resources:

| Variable | Example |
|---|---|
| `PLACIDO_ISSUE` | `439-rate-limiter-counts-half-moves` |
| `PLACIDO_ISSUE_NUMBER` | `439` (empty for a local issue file) |
| `PLACIDO_NAME` | `goiabada-439`, unique per issue: a good Docker Compose project name |
| `PLACIDO_WORKTREE` | the issue's worktree |
| `PLACIDO_RUN_DIR` | the run's record folder |
| `PLACIDO_REPO` | your main checkout |

Point setup, teardown, and the gates at your main checkout's scripts with
`$PLACIDO_REPO`, such as `setup = "$PLACIDO_REPO/.placido/stack.sh up"`, and have the
scripts act on `$PLACIDO_WORKTREE`. A branch then runs them as they are today, not as
they were when it was made, so a pull request branched before a fix to them still
gets the fix.

`placido config` prints the resolved configuration and the exact command each agent
runs with.

### What agents read

Placido's skills are generic; project knowledge comes from the files agents
conventionally read, so a project set up for other agent tools works too:

- `AGENTS.md` or `CLAUDE.md`, `CONTRIBUTING.md`, `CODING_STANDARDS.md`,
  `GLOSSARY.md`, and ADRs in `docs/adr/`: read by every role.
- `.placido/notes/<role>.md`, optional: what only placido's agents need, per role
  (`spec`, `vet`, `implement`, `review`, `fix`, `retro`), such as how to run the database
  tests in this project; and `review-comments.md`, read by both agents that answer the
  review comments.

### Agents and fallbacks

Each role has an agent, model, and effort, and a fallback chain:

| Role | Default |
|---|---|
| `spec` (the interview) | claude, Fable, high effort |
| `vet` (checks the agreement against the code before it is sealed) | agy, Gemini 4 Neon, high |
| `implement` | claude, Opus, high |
| `review` | agy, Gemini 4 Neon, high |
| `fix` | as `implement` |
| `comments` (judges the review comments on the pull request) | as `review` |
| `retro` | claude, Opus, high (it reads whole runs, so not Fable like `spec`) |
| `scan` (`placido pr`, confined) | claude, Opus, high |
| `judge` (`placido pr`) | claude, Opus, high |
| `decide` (`placido pr`, takes you through the review's open questions) | as `judge` |
| fallback chain | claude Opus at max, then pi with DeepSeek through OpenRouter; an entry with the role's own model is skipped after a refusal |

Change any of them per project:

```toml
[roles.implement]
agent  = "codex"
model  = "gpt-6.2-sol"
effort = "high"            # low, medium, high, xhigh, or max

[[fallback]]               # tried in order when an agent refuses or runs out of quota
agent = "pi"
model = "deepseek/deepseek-v4.1-flash"
```

`--agent`, `--model`, and `--effort` change a role's agent for one command: on
`spec`, `implement` and `run` (the implementer), `review` (the reviewer), `retro`,
and `step`.

### Your own models

`placido models` lists the roles, numbered, with the agent, model and effort each runs
on, and where that comes from: `default`, `project` (the config names the role),
`yours`, or the role it follows.

```
placido models                           # the list
placido models set 3 --effort medium     # by number or by name: implement
placido models set review --agent claude # a new agent alone takes its default model
placido models set 4 --model fable
placido models reset 4                   # back to the project's; `reset all` for every role
```

A choice is yours, not the project's: it is kept in `roles.toml` beside your own
settings (`~/.config/placido/roles.toml`), holds for every project, and lasts until you
reset it. It goes over the project's `[roles]`, and a command's own `--agent`,
`--model` or `--effort` still goes over both for that one command. `fix` follows
`implement`, `comments` follows `review`, and `decide` follows `judge`, unless the
project or you name them. A
change applies from the next placido command: a run that is already building keeps
what it started with until it is resumed.

### Other settings

```toml
[implement]
test_first = true      # tests first, seen failing; false allows tests after the code
mutations  = 2         # deliberate breakages each slice's tests must catch; 0 turns it off

[review]
final_rounds = 3       # review rounds; each one after the first must be earned
growth_limit = 50      # percent of the slices' lines the later fixes may change; 0 turns it off
growth_floor = 300     # lines the later fixes may always change

[limits]
stage_attempts = 3     # failed attempts at a slice before the run stops
quota_wait     = "2h"  # wait this long for a quota reset before falling back
ci_wait        = "1h"  # wait this long for CI on the pull request

[pr]                   # placido pr: reviewing other people's pull requests
reviewers = [          # each reviews on its own, in this order; each may name a fallback list
  { agent = "claude", model = "opus", effort = "xhigh" },
  { agent = "agy", model = "gemini-4-neon", effort = "high" },
]
gates = []             # commands run once before the reviews; none named: the slice and final gates
host_paths = [".placido", ".claude", ".codex", ".agents", ".gemini", ".mcp.json"]  # run here: changes run on the scan's word
parallel   = true      # reviewers at once, each in a worktree and stack of its own
fix_rounds = 3         # fixes, each reviewed in full in a round of its own, before the menu asks again
```

### Follow-ups

```toml
[followups]
settle = true          # fix or file each follow-up before the run ends; false leaves them drafted for you
passes = 2             # passes that may fix on the branch; a later one only files or skips
repos  = []            # other repositories (owner/name) placido may file an issue in
label  = ""            # a label every follow-up filed as an issue gets, such as "follow-up"; create it in the repository first
```

What is small enough to fix on the pull request is the same for every project, and is
in the review skill. What only your project knows, such as an area that always gets an
issue of its own, goes in `.placido/notes/followups.md`. A follow-up that belongs to
another repository is filed there only when `repos` names it, and is left for you
otherwise. An issue placido files ends by saying where it came from: "Follow-up of #965,
filed by Placido from pull request #993", then why it was left out. With `label` it
also shows as a follow-up in the issue list, and `gh issue list --label follow-up`
lists them. An item left for you is not marked settled, and holds `placido merge` until
you decide it: `placido decide <issue> F<n> "<decision>"`, which the next `placido run`
settles it under.

### Review comments

```toml
[review_comments]
accounts   = ["review-bot[bot]"] # whose comments on the run's pull request placido answers; none by default
passes     = 2                   # passes that fix whatever holds, each on what the last pass pushed
max_passes = 5                   # passes in all that fix, the later ones only on a blocking or significant finding
wait       = "30m"               # how long after the pull request opens a reviewer may still comment; 0s by default
```

Placido knows GitHub's review threads and reviews, not any one reviewer, so the
setting names accounts and nothing else. What your reviewers' comments look like, such
as how a bot marks severity or which of its replies are only conversation, goes in
`.placido/notes/review-comments.md`. Placido reads once every check on the pull request
has concluded: a review bot that reports a check, as most do, is done by then. One
that reports none, such as Codex's security review, may still be at work. Placido
answers what is there, and reads again after each pass, at once when the pass pushed
nothing and after CI when it pushed. With nothing left to answer, it waits until the
pull request is `wait` old and reads once more: what came in by then gets a pass of its
own.

Each pass answers the comments that came in since the last one, mostly on what that
pass pushed. Its reviewer rates each finding on the evidence, whatever the comment
claims, and those ratings decide how far the loop goes:

- the first `passes` fix whatever holds, of any severity;
- a later pass, up to `max_passes` in all, fixes only when its comments bring a
  blocking or significant finding, and then fixes its minor ones too. One that brings
  only minor ones replies, drafts them as follow-ups, and pushes nothing, so no
  reviewer has anything new to comment on and the loop ends;
- after `max_passes`, comments are still judged and replied to, and whatever holds is
  drafted as a follow-up.

A follow-up drafted by either of the last two rules is filed or skipped when the run
settles its follow-ups, never fixed there: a fix would be pushed and reviewed, and
bring the next pass of comments, so the loop would not end.

Caps on rounds and passes do not cap what each one builds, so the change's growth is
capped too. Placido counts the lines the fixes made after the slices changed (the
review's, the review comments', the follow-ups built; not CI's fixes or merges of the
base) against what the slices changed. Past `[review] growth_limit` percent of it, and
past `growth_floor` lines, it builds only blocking findings and serious security ones:
the rest are left out as follow-ups to file or skip, follow-ups are filed rather than
built, and you are told once.

Every comment gets a reply, including one left for you, which says so. A comment is
left for you only when the fixer can settle it no other way, such as a blocking or
serious security finding it can neither fix here nor dispute. With an answerer
(`[questions]`), the fixer asks it first, and acts on the answer: a security finding
older than the change that you choose to track in an issue of its own is deferred and
filed, which no rule of the run's own would allow. Without one, or when the answer is
to leave it, it holds `placido merge` until you `placido decide` it.
Comments on the pull request's conversation, such as a bot's summary, are not answered;
nor are replies inside a thread. The review runs `final_rounds` more rounds after the
one that judges the comments, and the last gates do not run again on its fixes, which
CI checks.

### Your own settings

Some settings are yours rather than a project's: they live in
`~/.config/placido/config.toml` (or `$PLACIDO_USER_CONFIG`), never in a repository.

```toml
[spec]
then_run = true   # once the agreement is sealed, go straight on with `placido run`
```

With `then_run`, `placido spec` continues into the run in the same terminal; every
slice still gets a fresh agent session.

### Email alerts (your own settings)

Placido can email you when an error stops a run:
- an agent quits mid-step or is logged out;
- every agent of a role refuses or runs out of quota;
- a slice fails too often;
- setup, the final gates, the review, delivery to GitHub, or answering review comments
  fails;
- CI is red;
- a host path changes;
- a merge you asked for does not happen.

Everything else gets Herdr's notification alone. That includes an agent's question, a
dialog waiting for you, a fallback to the next agent, a quota wait, a pull request
opened (even with its last gates failing), a review ready, and a merge. Each email
says what happened and what to do, links the issue and the pull request, and shows how
much of your Claude and Codex quota is used. When the fixer changed nothing because the
cause is outside the change (main fails the same checks, a service is down), the email
for the final gates or red CI gives its reason, and so does the notification for last
gates that fail. Email settings are yours, not the project's, so they live in
`~/.config/placido/config.toml` (or `$PLACIDO_USER_CONFIG`), never in a repository:

```toml
[email]
enabled      = true
to           = "you@example.com"
from         = "placido <placido@your-domain>"   # a sender your Resend account may use
api_key_file = "~/secrets/resend"                # a file holding only the Resend API key
```

Placido reads the key when it sends and never copies or logs it. A failed email is
logged in the run and never stops it. `placido email-test` sends a test email, and
`placido doctor` checks the settings.

The quota comes from Codex's own session files and, for Claude, from a file your
Claude Code status line writes, since Claude Code keeps its quota nowhere else. Add
this to the end of your status line script:

```sh
printf '%s' "$input" | python3 -c '
import json, os, sys, time
d = json.load(sys.stdin); r = d.get("rate_limits")
if r:
    p = os.path.expanduser("~/placido/claude-quota.json"); os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({"saved_at": int(time.time()), "rate_limits": r}, open(p + ".tmp", "w")); os.replace(p + ".tmp", p)
' 2>/dev/null
```

where `$input` holds the JSON Claude Code passed the script on stdin.

## Use it

Work from a Herdr pane in your project's checkout.

```sh
placido doctor
placido start 439          # or a URL, owner/repo#439, or a local issues/*.md file
# placido spec starts by itself in the issue's workspace: answer there
placido run                # unattended from here; Ctrl+C stops it cleanly
```

While a run works:

- **`placido status`** lists every issue in progress, across projects, those that
  need you first.
- **A question** comes as a Herdr notification: go to the agent's tab and answer
  there.
- **`placido run` again** resumes after a stop: an interruption, a failed check, red
  CI, or a logout you have since fixed.
- **`placido start` again** after a failed setup retries it in the same worktree,
  brought up to the base, once you have fixed the setup.
- **`placido respec <issue> "<what changes>"`** changes the scope you agreed, at any
  point before the merge: say what changes in your words. It stops the placido working
  on the issue, if one is, ends its run as respecified, and starts a new run on the
  same worktree, branch and pull request, with the interview again. The interview
  starts from the earlier agreement, the branch and your words, and asks you to
  confirm each earlier decision the change drops or changes, with what it covered;
  the new agreement says of every earlier decision whether it is kept, changed or
  dropped, and placido checks that none is left out. The agreement check reads it
  against the earlier one, and the pull request shows the list to whoever merges.
  Then `placido run` builds from the branch as it is, through the final gates, the
  review and the same pull request. Rework a branch any other way, such as a brief to
  an agent outside placido, and none of that happens: what an earlier decision covered
  can be dropped without anyone seeing it.
- **`placido stop <issue>`** stops the placido working on the issue, as Ctrl+C in its
  pane does; `placido run` resumes it.

Afterwards:

- **`placido report`** shows what the run spent and how it went: each step's agent,
  time, outcome, and tokens; `--runs` shows trends across runs.
- **`placido retro`** has an agent read the run and suggest changes to the project,
  such as a lint rule or a note for agents, so the same trouble does not come back.
  It changes nothing. It works after `placido close` too: with no run open it takes
  the project's newest, and `placido retro 867` takes an issue's by name or prefix.
  `placido retro --last 5` reads the last five finished runs together, ranking the
  trouble that came back across them first; that retro is kept in the project's
  `retros/` folder under the runs.
- **`placido close`**, once you have merged or given up: teardown, worktree, and
  workspace go. Your main checkout is then pulled (a fast-forward, only when it is on
  the base branch with no changes), and the issue's branch is deleted if its pull
  request was merged, or it is merged into the base; otherwise it stays. Run it from
  outside the issue's own workspace.

Several issues can be in flight at once, in one project or several: each has its own
branch, worktree, workspace, and run. Inside an issue's worktree, placido acts on
that issue; in the main checkout it acts on the only one in progress, or asks.

### When an agent's turn fails

Placido reads why from the agent's own session file and responds by itself:

| Failure | What placido does |
|---|---|
| Refusal by a provider's safety system | Moves the role to the next agent in its fallback chain; the slice or fix starts again clean |
| A model this login cannot use (such as one an account lost) | Moves to the next agent, as for a refusal |
| Quota | Waits for the reset in the same session if it comes within `quota_wait`, otherwise falls back to an agent on another subscription |
| Overloaded, 5xx, dropped connection | Tries again in the same session after 2, 5, and 10 minutes |
| Context window full, despite auto-compact | Starts once more in a fresh session, then stops |
| The agent goes quiet without writing its result, or quits | Waits while a command it started still runs (Claude Code, Antigravity), reminds it once, then starts once more in a fresh session, then stops |
| GitHub fails a call (a query its servers failed, a 5xx, a broken connection) | Tries the call again after 5, 20, and 60 seconds, then stops; `placido run` goes on from there |
| Logged out | Stops and tells you |

Codex runs one shared daemon for all its sessions, from the folder of whichever
session started it; once that folder is deleted, every new Codex session fails. So
placido starts the daemon from your home folder before it launches Codex, and
`placido close` restarts it from there when it runs from the worktree being removed.
Restarting would cut off any Codex session running, so then placido only says how to
do it later; `placido doctor` reports a daemon whose folder is gone.

## Review a contributor's pull request

`placido pr 602` (or `#602`, or its URL), from a Herdr pane in your project's checkout,
reviews a pull request someone else sent, in a worktree and workspace of its own
(`placido/pr-602`, with `PLACIDO_NAME` such as `goiabada-pr-602` for your setup's
stack), unattended until it has something to show you. As with `placido start`, the
review goes on in that workspace, where Herdr switches you: placido types
`placido pr 602` into its pane, and your terminal is free for the next one (`--here`
keeps it in yours).


1. **A safety scan, before anything of it runs.** An agent reads the change and the
   pull request's text, confined: it can read the change and write its own notes, and
   nothing else (claude in `dontAsk` mode with no shell, or codex in its sandbox with no
   network). It looks for code that would reach beyond the project when the setup or
   the tests run, hidden content, new dependencies, and text aimed at agents. Any
   concern stops the review until you say to go on. A change to a file agents load by
   themselves, such as `AGENTS.md`, that reads as ordinary project documentation is a
   note instead: shown, and handed to the reviewers, without stopping.
2. **Host paths.** The paths in `[pr] host_paths` run on your machine: your scripts and
   the agents' project settings, whose hooks and MCP servers start with an agent in
   the worktree. A pull request that changes them runs on the scan's word alone, which
   says what each such change would do and stops the review on one that reaches beyond
   the project; placido never asks you to read them. They
   are checked again before every command placido runs from the worktree, since the
   pull request's own tests can write to it. After every command and every agent the
   worktree must be clean: what changed is kept as evidence and put back, and a change
   under a host path stops the review.
3. **Setup and gates.** Your setup brings up a stack for each reviewer, while the scan
   reads when the pull request changes no host path, and after it when it does. Then the `[pr] gates`, once, for every reviewer.
4. **Reviews.** Every reviewer at once, each in a lane of its own: the pull request's
   worktree for the first, a detached worktree in the run's folder for each other, each
   with its own stack (`PLACIDO_NAME` such as `goiabada-pr-602-b`), so their test runs
   and mutations never meet. Each reviews on its own: does it solve its issue, gaps,
   bugs, security, the standards it touches (read from the source), test coverage, and
   whether the tests are real: they fail without the fix, and mutations of the fix
   (`placido mutate`) make them fail. `parallel = false` runs them one after the other
   in one worktree, with one stack.
5. **Cross-check.** Each reviewer, resumed, confirms or refutes the others' findings.
   Then the other lanes' stacks go down, since only the pull request's own worktree
   works after this; a later round brings them up again.
6. **Judge.** One review, told which findings the cross-checks settled so it verifies
   only the rest: the findings kept and who found them, what was dropped and why, a
   verdict, problems that were already there (for you only), and drafts of the comment
   and the squash message. The verdict is merge (nothing kept), fix-here (anything
   kept, which you fix here, however much it is), or close: nothing goes back to the
   contributor, and the comment says the change is good, or what you are changing or
   changed on their branch. The agents write JSON, and placido renders it
   (`review.md`, `final.md`).

7. **Your decisions.** What the judge left to you, such as a design choice the
   contributor made or scope the issue did not settle, you decide before anything
   else, every question: the `decide` role takes you through them in its own tab, one
   at a time, with the context, the options and what each leads to, and the judge's
   recommendation. Answer as you see fit. Placido applies your answers to the final
   review (a finding fixed another way, dropped, or added, or a different verdict),
   records them in `decisions.md`, which every later agent reads, and takes the
   comment and squash message the role brought in line. Stop halfway, and the next
   `placido pr` asks again.

Then placido prints the review, the commits made here that the contributor's branch
lacks, and a menu. Nothing happens that you do not pick, and pushing and merging ask
again: fix the findings here on the contributor's branch, run
the project's last gates on the branch as it is here (the checks an issue run keeps
for after the review, such as a browser suite against a real deployment; a failure
stops the push or merge picked with them), push them (never forced, and only when
the contributor allows maintainers to), post the comment (shown in full first, as it
will go out), approve CI runs GitHub holds
for first-time contributors, or squash-merge pinned to the commit the review covered. A
push waits for GitHub to show it before the menu comes back. A fix is the `fix` role's, committed locally once the gates pass. The fixer may skip
any of the `[pr] gates` but the slice gates when its change cannot reach what the gate
checks, such as a database tier for a docs fix, with the reason; never after a merge of
the base, whose changes it did not make. Then a new
round reviews the branch with it in full, as the contributor's head was: every
reviewer, the cross-checks, and the judge (on the gates the fix ran on that same
commit, not run again, and each skipped one with its reason), checking each finding's fix with a test
that fails without it, each dispute against its evidence, and the fixes like any new
code, with a test behind every behaviour they add. What that round keeps is fixed and
reviewed again, up to `fix_rounds` times before the menu asks you. Push and merge are
offered only at the head the latest round reviewed, with your own commits on it, and
nothing left from its review but minor findings, which the offer names. Each action
reads the pull request and the worktree afresh when you pick it, so a push or a commit
made while the menu waited is seen; a push over the head while a merge waits for CI
ends the wait at once, and nothing is merged.
When the base branch has moved on, the fix first merges it into the branch, as a commit
of its own, so the fixes are made and gated on what will land; the `fix` role resolves
any conflict, and only the conflicts. A merge, not a rebase, since the push is never
forced. A merge that changes host paths, such as the Dockerfile the stack is built
from, runs the setup again before the fix, so the fix and its gates run on what main
has. A pull request that changes host paths, or whose fix did, is fixed on its own
base instead, and the fixer, which never merges, is told which files conflict with the
base: where the base already makes the branch's change, the branch leaves the file as
its own base had it, so the base's copy lands whole. A fix may change a host path, such
as a browser test under a folder the last gates run, when a finding needs it: the
change is kept in the round's folder, and the round after the fix reviews it in full.
To ask about the work, the menu opens the round's fixer, or its judge when nothing was
fixed, in a new tab of the workspace: a copy of its session, so placido's own stays as
it was, started read-only, since a change made there skips the gates a fix gets; what
it commits once you let it is yours, trusted as your own commits are.
With neither session at hand, it opens a new agent of the `fix` role's instead, pointed
at the review's files.

`placido pr 602` again shows the menu again, or, once the contributor has pushed, starts
a new round whose reviewers check each earlier finding. Commits made in the worktree
itself, by you or an agent you ran there, are yours, pushed or not, and trusted: they
go out with the head the latest round reviewed, and no round reviews them for their
own sake (a later fix's round reads them with it). A commit that only claims to be
yours, pushed to the pull request from anywhere else, is the contributor's, and starts
a round. Changes left uncommitted stop a new round, rather than be put back by its agents. Typed outside its workspace, it
goes on there, or only switches you there while the review is still going. `placido close pr-602` removes
every lane's worktree and stack, putting the host paths back first (only your own
uncommitted changes stop it, not what that puts back), and deletes the
branch once the pull request is merged or closed and nothing made here is left
unpushed. Project
notes for these agents go in `.placido/notes/pr.md` (all of them), `scan.md`,
`review.md`, and `fix.md`, read from your main checkout, never from the pull request.

## Commands

| Command | What it does |
|---|---|
| `placido doctor` | Checks Herdr, the agents, their logins, billing, and email |
| `placido email-test` | Sends a test email with the current quota |
| `placido start <issue>` | Starts an issue: branch, worktree, workspace, setup |
| `placido spec` | The interview that seals the agreement |
| `placido run` | Builds the slices, runs the final checks, reviews, opens the pull request; resumes |
| `placido implement [slice]` | Builds one slice by hand |
| `placido review` | Reviews the change and delivers it, as `run` does at its end |
| `placido pr <number>` | Reviews a contributor's pull request with two reviewers and a judge, then acts as you pick; resumes |
| `placido merge [issue]` | Squash-merges a finished run's pull request, or says what is in the way |
| `placido respec <issue> <what changes>` | Changes an agreed scope: the interview again, from the earlier agreement and the branch, then a new run on the same branch and pull request |
| `placido stop <issue>` | Stops the placido working on the issue's run, as Ctrl+C in its pane does |
| `placido decide <issue> <item> <decision>` | Records your decision on a review comment (`T3`) or follow-up (`F2`) a run left for you; the next `placido run` acts on it |
| `placido close [issue]` | Teardown, worktree, and workspace removed, base pulled, merged branch deleted; `--force` discards changes |
| `placido status` | Every issue in progress, those needing you first |
| `placido report [run]` | A run's steps, time, and tokens; `--runs` for trends, `--json` for data |
| `placido retro [issue]` | Suggestions for the project from a run, closed ones too; `--last N` reads the last N together |
| `placido runs` / `placido log [run]` | The runs, and one run's events. On a terminal the log is coloured: red failed, yellow needs work or waits, green went well or is clean (`findings=0`), cyan a start; `NO_COLOR=1` turns it off |
| `placido config` | The resolved configuration and agent commands |
| `placido mutate` | Used by agents: break one piece of code, run the tests, restore it |
| `placido gate <gate>` | Used by agents: run a gate, recording a pass so placido does not repeat it |
| `placido step <role> <task>` | Runs one role's agent on any task, for experiments |

Runs are kept under `~/placido/runs/<project>/<issue>/<run>/`; set
`PLACIDO_RUNS_DIR` to move them.

## Try it on the sandbox

`sandbox/reset.sh` builds a tiny practice project at `~/code/placido-sandbox` (or
`$PLACIDO_SANDBOX`): a Python greeting script with four small issues in `issues/`.
It has no GitHub remote, so runs there stop before the pull request.

```sh
~/code/placido/sandbox/reset.sh
cd ~/code/placido-sandbox
placido start 01   # placido spec starts in the issue's workspace
placido run
```

Running `reset.sh` again closes the sandbox's issues and rebuilds it.

## Development

```sh
python3 -m unittest discover -s tests -t .
```

[placido-plan.md](placido-plan.md) holds the design, every decision with its reason,
and the log of how placido was built.

## License

MIT
