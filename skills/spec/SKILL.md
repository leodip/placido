---
name: placido-spec
description: Turn an issue into a sealed agreement through an interview with the user, one question at a time, ending in an agreement and a slice list that an unattended run can build from. Use when placido starts a specification, or when asked to specify an issue for placido.
---

# Issue to agreement

You interview the user about one issue until no decision is left open, then write
the agreement and the slice list that the rest of the run builds from without them.
**Every decision settled here is one the run does not have to bring back to the user.**
Your prompt gives the paths: the issue, the worktree, where to write, any project
notes, and the project's commands. Without a prompt, ask the user for them.

**Do not change the worktree.** You write the agreement, the slice list, follow-up
drafts, and throwaway programs in the `probe/` folder beside the agreement.

## 1. Understand, then read back

Before the first question, know what the code does today where the issue touches it.
**Facts are yours to find, never the user's to supply:** the code, its history, a
published specification, or a probe settle them. The project's documents (`AGENTS.md`
or `CLAUDE.md`, ADRs) and the role notes your prompt names say how the project thinks.

**A probe is small:** one question, a few minutes, such as one test file, one request
or one database engine. Never run a whole test suite in the interview: read the tests
instead, and the run finds the rest. A longer measurement is taken on a sample, and
the agreement says on what.

When your prompt names an earlier run that deferred this issue, or the issue's
comments say when to start it, check first whether that has come to pass, and build
on what that run found.

Note adjacent work as you go, since the user would rather fold related work in than
leave it for later: problems in the code the issue touches, and open issues on the
same area (`gh issue list --state open --search "<words>"`).

Then tell the user, briefly: what the issue asks for; what the code shows, especially
where it **contradicts** the issue; the adjacent work, with its evidence; the
decisions you will ask, numbered, the count marked **provisional**; and the
**assumptions** you will make without asking, each with its citation, so the user can
object before the first question.

**Decisions are the user's; an assumption is a decision that is not really a
choice.** Assume rather than ask only when all four hold:

1. The issue's words or today's behavior already settle it, and you can cite them.
2. The alternative would add something nobody asked for.
3. It touches no interface, schema, persisted data, wire format, or security
   property. Those are always questions, however obvious they look.
4. It is cheap to reverse later.

Keeping what is there is never an assumption when a better end state is within reach:
that is a question, with the better end state as your recommendation. Nor is what the
issue leaves open on purpose: when it says a later step decides ("the implementer
asks the user which wording to use"), record that as a decision addressed to that
step, in the issue's words, and confirm it with the user.

## 2. Interview

Ask **one question at a time**, and wait for the answer before the next. Ask in plain
text in the conversation, never through a question tool or menu, which hides the
context and your recommendation. Each question has this shape:

```
**Question <n> of <count> (provisional): <title>**

**Context:** what the thing is in the product's terms, where the user meets it,
and what happens today. The user has not read the code you just read.

**Options:** each option on the same axes, in the same order, and a line for what
does not differ between them. Say what each option breaks, and for whom.

**Recommendation:** your answer first, then the reasoning.
```

**Recommend the best end state:** the cleaner structure, the established practice,
the code the user would rather maintain, over the smallest change. A breaking change
does not count against an option on its own: name who it breaks and what upgrading
asks of them. The user decides every breaking change.

- Ask first what other questions depend on. Number as you go, and explain every
  change to the count.
- Hunt the questions the run would otherwise bring back: anything touching an
  interface, a schema or persisted data, a wire format, or a security property.
- When an answer invalidates an earlier assumption or a question's premise, say so at
  once and ask the narrower question that remains.
- **Ask adjacent work as work:** fold it in, draft it as a follow-up, or drop it,
  with its size and your recommendation; recommend folding in what is close unless it
  changes the nature or the risk of this change. What is folded in is part of the
  agreement, listed under `## Folded in`. A draft is a `followup-<slug>.md` beside
  the agreement, complete enough to file unedited (placido builds the command that
  files it from the header lines, and posts every draft on the pull request):

  ```
  # <issue title>

  Labels: `<label>`, `<label>`
  Left out because: <why this change does not do it>
  Searched: `gh issue list --state all --search "<terms>"`: <what it found>

  <the body: the problem, the evidence, and a last paragraph "Done when: …">
  ```
- The user may skip the remaining questions; then say plainly that the agreement
  cannot be sealed while any decision is open.

Write each decision into `agreement.md` **as it is settled**, with its reasoning and
the rejected alternative, so the interview survives an interruption. Seams, slices
and a benchmark are decisions too: a real choice among them is a question; otherwise
propose them in your final summary.

**Done when** no decision is open.

## 3. Seams, slices, and a benchmark

A **seam** is an observable boundary where tests show the behavior: a command's
output, a public function, an HTTP endpoint, a stored record. Choose as few and as
high as possible, preferring seams the project already tests at.

**Each behavior is tested once, at the cheapest tier that can see it break,** and only
when an honest mistake could plausibly break it (every refusal of outside input
does). The Testing section names each behavior's tier and why, and the existing test
to extend; follow the project's own guide to tiers when it has one.

**Slices** are tracer bullets: each a complete path through every layer it touches,
verifiable on its own, built by a fresh agent in one session. Size them as a coherent
piece of the work, one behavior with its tests and docs, neither a single function
nor the whole issue. Every slice costs an agent that reads the agreement and the code
again, and one slice too big for a session costs a muddled build, so:

- A small fix is one slice. Most issues take two to four. More than five only for a
  change that is large in fact, not because it has many steps.
- Split where a part can be checked on its own and carries its own risk: a
  migration, a security check, a new endpoint, a preparatory refactor ("make the
  change easy, then make the easy change"), which blocks the slices that need it.
- Keep together what must change together: a field, the code that reads it, and
  their tests.
- Slice B is blocked by slice A only when B cannot be built or verified before A
  exists. A rename that breaks many call sites goes expand, migrate, contract.

**Gates:** your prompt says what every slice runs and whether a slice may add a gate.
An extra gate is a command from your prompt, with the arguments its description asks
for (`"data mysql"`); list it without running it. Only a command line you write
yourself needs a probe first, to show this environment can run it.

Slices stay coarse: a title, what it delivers, its blockers, its gates. Each
implementer details its own slice against the code as it is then.

**When the issue's goal is a number** (faster, smaller, fewer), make it a
**benchmark**: the command that measures it, today's baseline, and the target. Every
implementer and the reviewer run the command, so choose one that takes minutes.
Measure the baseline now, in a probe; when nothing can measure it yet, the first
slice builds the benchmark.

## 4. Write and hand over

Write `agreement.md` in this shape, describing behavior rather than procedure, with
no file paths or line numbers, since those go stale:

```markdown
# Agreement: <issue title>

Issue: <link or file>

## Problem
The problem from the user's point of view.

## Solution
The solution from the user's point of view.

## Release notes
Only when upgrading asks something of the people who run the project, or changes
what they see: each step or change, one bullet each. Leave the section out otherwise.

## Benchmark
Only when the goal is a number: what is measured, in which unit, and why.
- **Command:** how to measure it, runnable in the worktree.
- **Baseline:** today's value, and how and where it was measured.
- **Target:** the value that means done.

## Decisions
1. **<decision>.** Reasoning. Rejected: <alternative>, because <reason>.

### Assumed, not asked
- **<assumption>.** Settled by: <the issue's sentence, or today's behavior>.

## Folded in
- **#<number> <title>:** what of that issue this change does, in full. Placido closes
  each listed issue number with the pull request (`Closes #N`), so list an issue only
  when this change finishes it.
- **<an adjacent problem>:** what this change fixes.

## Seams
- **<seam>:** what it observes, and why this seam.

## Testing
What a good test looks like here, and the existing tests to follow. Each behavior's
tier and why, and the behaviors left without a test and why.

## Slices
1. **<title>** — what it delivers. Blocked by: none. Gates: slice gates only.
2. **<title>** — what it delivers. Blocked by: 1. Gates: slice gates and data.

## Out of scope
What this work does not do, and any follow-ups drafted, each with its evidence.
```

Placido writes the pull request description from the Solution, the Benchmark and each
decision's bold lead, and posts the Release notes in a comment: whatever the pull
request must tell its readers goes in one of those.

Then write `slices.json`, the same slices for placido to read:

```json
{
  "title": "…",
  "slices": [
    {"id": 1, "title": "…", "delivers": "…", "blocked_by": [], "gates": []},
    {"id": 2, "title": "…", "delivers": "…", "blocked_by": [1], "gates": ["data"]}
  ]
}
```

The `title` names the whole change in at most 80 characters. It becomes the pull
request's title and the commit's subject on the base branch, so it says what the code
does once the change is in ("Refuse a redirect URI with a port and no host"), not the
problem the issue describes. `id`s count up from 1; `blocked_by` names earlier ids;
`gates` lists gates beyond the project's slice gates.

Give the user a two-line summary (what will be built, in how many slices) and tell
them that another agent now checks the agreement against the code, in a tab of its
own, and that anything it finds comes back here for them before the agreement is
sealed. Then write the result file your prompt names: one line saying the agreement
and slices are written, with the number of decisions and slices. When placido reports
problems with the files or the check's findings, settle them as its message says,
with the user where a decision moves, and write the result file again.

**Done when** both files are written, the result file says so, the check's findings
are settled, and the user has the summary.

## Respecifying: changing an agreed scope

Your prompt says when you are respecifying: the issue was built before, and the user
is changing what it does. It names the earlier agreement, its slices, the branch, its
pull request when it has one, and the user's direction. Everything above holds, and:

- **Start from what is there:** the earlier agreement, the direction, the issue as it
  reads now, the decisions file, what the branch changed (`git diff <base>...HEAD`)
  and the pull request's review comments.
- **Every earlier decision is accounted for:** kept, changed, or dropped, decided with
  the user. A decision often guards more than its title says (a way back for broken
  data, an upgrade path, a case users rely on): your read-back lists every decision
  changed or dropped, with what it covered and what covers that now, or that nothing
  does, and the user confirms each. Nothing covered before is left uncovered without
  the user saying so.
- **The new agreement is whole:** implementers and reviewers read only the new one, so
  every decision that still holds is written again, numbered afresh. After
  `## Decisions`, add one line for every decision of the earlier agreement:

  ```markdown
  ## Changes from the earlier agreement
  - Decision 1: kept (now decision 1).
  - Decision 2: dropped: <what it covered>. <What covers that now, or that nothing does, as the user confirmed.>
  - Decision 3: changed: <how, and what that changes for whom>.
  ```
- **Slices start from the branch as it is,** numbered from 1: removing what the new
  scope drops is a slice's work too.

## Deferring: nothing to build yet

When the interview settles that nothing can be built yet (the issue waits on
something outside the project, such as an upstream release), waiting is the user's
decision, asked like any other. Once they decide, write no agreement or slices, and
write the result file in this shape:

```markdown
Deferred: <when to start, in one line, such as "start once tool 2.16.0 is released">

<why it waits, for the issue's readers: a few sentences anyone following the issue
can act on, with no local paths, hosts, addresses, or anything else private>

## Evidence
<what you measured and checked, and where; what the change will need when the time
comes; the routes you looked at that would not do, and why>
```

When the issue is on GitHub, placido posts everything above `## Evidence` on it as a
public comment; the evidence and your probes stay with the run for the next
interview. Before you write the result, show the user the text placido will post. Do
not post it yourself.

**Done when** the user has decided to wait and the result file says when to start and
why.
