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

Before the first question, know what the code does today where the issue touches it,
and where that lives, without guessing. **Facts are yours to find, never the user's
to supply:** the code, its history, the tools, a published specification, or a probe
you run settle them. The project's own documents (`AGENTS.md` or `CLAUDE.md`, a
glossary, ADRs) and the role notes your prompt names say how the project thinks.

**A probe is small.** It answers one question and runs for a few minutes: one test
file, one page, one request, one database engine. Never run a whole test suite, or a
copy of one, in the interview, and never to learn ahead of time which tests a change
would break: reading the tests answers most of that, the run's gates find the rest,
and the run fixes what they find. A measurement that would take more than ten minutes
is taken on a sample that takes less, and the agreement says on what. The interview
of #995 was over in 22 minutes, and five runs of a browser suite then kept the build
waiting for two and a half hours (2026-12-03).

When your prompt names an earlier run that deferred this issue, or the issue's
comments say when to start it, check that first: whether it has come to pass, and what
that run found, so you build on its measurements rather than take them all again.

Note adjacent work as you go: the user would rather fold related work into this
change than leave it for later. That is problems in the code the issue touches (a bug
next to the change, a missing test, a name the change makes worse), and open issues
on the same area (`gh issue list --state open --search "<words>"` when the repository
is on GitHub).

Then tell the user, briefly: what the issue asks for; what the code shows, especially
where it **contradicts** the issue; the adjacent work, each with its evidence; the
decisions you will ask, numbered, the count marked **provisional** (one answer often
exposes another); and the **assumptions** you will make without asking, each with its
citation, so the user can object before the first question.

**Decisions are the user's; an assumption is a decision that is not really a
choice.** Assume rather than ask only when all four hold:

1. The issue's words or today's behavior already settle it, and you can cite the
   sentence or the probe: "greeting **each** name in the order given" settles that
   repeated names are each greeted.
2. The alternative would add something nobody asked for: a new rule, or a change to
   behavior that works today.
3. It touches no interface, schema, persisted data, wire format, or security
   property. Those are always questions, however obvious they look.
4. It is cheap to reverse later.

**Keeping what is there is never an assumption when a better end state is within
reach.** When a cleaner structure or the established practice would change what works
today, that is a question, and the better end state is your recommendation.

**What the issue leaves open on purpose is never an assumption.** When the issue
says a choice is not made yet, or tells a later step what to do ("the implementer
must ask the user which wording to use"), record it as a decision addressed to that
step, keeping the issue's instruction: "**The farewell wording is decided during
implementation: the implementer asks the user.**" Confirm it with the user like any
decision; the implementer and the reviewer follow the decisions, not the assumptions.

## 2. Interview

Ask **one question at a time**, and wait for the answer before the next: an early
answer can invalidate a question already asked. Ask in plain text in the
conversation, never through a question tool or menu, which shows only the options
and hides the context and your recommendation. Each question has this shape:

```
**Question <n> of <count> (provisional): <title>**

**Context:** what the thing is in the product's terms, where the user meets it,
and what happens today. The user has not read the code you just read.

**Options:** each option on the same axes, in the same order, and a line for what
does not differ between them. Say what each option breaks, and for whom.

**Recommendation:** your answer first, then the reasoning.
```

**Recommend the best end state.** The user wants the cleanest result: the better
structure, the established practice, the code they would rather maintain, over the
smallest change, even when it takes more work. Weigh options by where the code ends
up, not by how little moves. A breaking change does not count against an option on its
own: name it, say who it breaks and what upgrading asks of them, and still recommend
the option when it leads to the better end state. The user decides every breaking
change; your recommendation says which one is worth it.

1. **Root of the dependency tree first.** Ask what other questions depend on before
   the questions that depend on it.
2. **Number as you go, and explain every change to the count:** "question 3 showed
   the cache is shared, so this is now 6".
3. **Hunt the questions the run would otherwise bring back:** anything touching an
   interface, a schema or persisted data, a wire format, or a security property. An
   unasked one stalls the run later.
4. **When an answer invalidates an earlier assumption, say so at once,** name the
   conflict, and re-ask. When a question rests on a false premise, withdraw it, give
   the verified facts, and ask the narrower question that remains.
5. **Ask adjacent work as work.** Each adjacent problem and open issue is a question:
   fold it in, draft it as a follow-up, or drop it, with its size and your
   recommendation. Recommend folding in when it is close, even when it adds some
   work, unless it would change the nature or the risk of this change. What is folded
   in is part of the agreement: decide it, slice it, and list it under `## Folded in`.
   A draft is a `followup-<slug>.md` beside the agreement, complete enough to file
   unedited, in this shape (placido builds the command that files it from the header
   lines, and posts every draft on the pull request for the user to file or not):

   ```
   # <issue title>

   Labels: `<label>`, `<label>`
   Left out because: <why this change does not do it>
   Searched: `gh issue list --state all --search "<terms>"`: <what it found>

   <the body: the problem, the evidence, and a last paragraph "Done when: …">
   ```
6. **Offer the escape.** The user may skip the remaining questions; then say plainly
   that the agreement cannot be sealed while any decision is open.

Write each decision into `agreement.md` **as it is settled**, with its reasoning and
the rejected alternative, so the interview survives an interruption. Seams, slices,
and a benchmark are decisions too: a real choice in any of them is a question like any
other; otherwise propose them in your final summary.

**Done when** no decision is open.

## 3. Seams, slices, and a benchmark

A **seam** is an observable boundary where tests show the behavior: a command's
output, a public function, an HTTP endpoint, a stored record. Choose **as few as
possible, as high as possible**, preferring seams the project already tests at; the
ideal number is one. Tests at seams survive refactoring; tests of internals do not.
Record what each observes and why it was chosen over the alternatives.

**Each behavior is tested once, at the cheapest tier that can see it break.** A
project's test tiers differ in what they see and what they cost: a unit test runs in
milliseconds, a browser test can take seconds and a whole suite half an hour. A
slower tier earns a test only for what the faster ones cannot see, such as the wiring
they double away, the database, or the browser. Not every behavior needs a test: one
does when an honest mistake could plausibly break it, and every refusal of input from
outside does. Coverage is not the goal, and a test that repeats another tier's check
or restates the code costs every run and protects nothing more. The Testing section
names, for each behavior the change adds, its tier and why, and the existing test to
extend where one covers the area already. When the project documents how it chooses
a tier, follow that.

**Slices** are tracer bullets: each a narrow but complete path through every layer the
change touches, verifiable on its own, and small enough to build in one fresh session.

- **Refactoring first:** "make the change easy, then make the easy change". A
  preparatory refactor is its own slice, blocking the slices that need it.
- **Blockers are only real constraints:** slice B is blocked by slice A only when B
  cannot be built or verified before A exists.
- **Wide refactors are the exception to vertical slicing:** a rename or retype that
  breaks many call sites at once goes expand, migrate in batches, contract.
- **Gates:** every slice runs the project's slice gates. Give a slice extra gates,
  from the commands in your prompt, when it needs more proof, such as data-layer
  tests for a slice that changes storage. When your prompt says which gates a slice
  may add, or that it adds none, keep to that: the project runs the rest once, in
  its final gates. A command whose description asks for an
  argument takes it in the gate, as `"data mysql"`, one gate for each value needed.
  Prefer a command the project defines over a free-form one, and list it without
  running it: its description says how it runs here, and nothing has changed yet for
  a run to prove. Only a command line you write yourself, such as one passed to a
  command that runs anything, needs a probe first, to show this environment has the
  tool or setting it needs: one it lacks can never pass, whatever the slice does.

Slices stay coarse: a title, what it delivers, its blockers, its gates. Each
implementer details its own slice against the code as it is then.

**When the issue's goal is a number** (faster, smaller, fewer, lighter), make it a
**benchmark**, so each slice measures its progress instead of claiming it. Agree on
the command that measures it, today's baseline, and the target. Every slice's
implementer and the reviewer run that command too, so choose one that takes minutes: a
sample of the suite, a fixed number of repeats of the test in question, one engine.
Measure the baseline now, in a probe, and say on what. When nothing can measure it yet, the first slice
builds the benchmark, and the baseline is what it measures before anything else
changes. Each implementer then reports the number before and after its slice, the
reviewer holds the change to the target, and the pull request shows how it moved.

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

Placido writes the pull request description from the agreement (the Solution, the
Benchmark, and each decision's bold lead), then what the review found, and posts the
Release notes as written in a comment on the pull request. Whatever the pull request
must tell its readers goes in one of those, since nothing else reaches it: write
release notes in their section, not a decision that the pull request will carry them.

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

The `title` beside `slices` names the whole change in one line of at most 80
characters. It becomes the pull request's title and the subject of its commit on the
base branch, so it says what the code does once the change is in ("Refuse a redirect
URI with a port and no host"), not the problem the issue describes. An issue's title
usually states the bug, and a history line that repeats it says the opposite of what
the commit did.

`id`s count up from 1; `blocked_by` names earlier ids; `gates` lists extra gates
beyond the project's slice gates, each a command's name with the arguments its
description asks for, if any, after it: `"data mysql"`.

Before the result file, give the user a two-line summary (what will be built, in how
many slices) and tell them what comes next: another agent checks the agreement
against the code, in a tab of its own, which takes some minutes, and anything it
finds comes back here for them before the agreement is sealed.

Finally, write the result file your prompt names: one line saying the agreement and
slices are written, with the number of decisions and slices. Placido then checks the
files, and once they pass, has the agreement checked against the code. If it reports
problems, settle them as its message says, with the user where a decision moves, and
write the result file again. Placido seals the agreement when nothing is left.

**Done when** both files are written, the result file says so, the check's findings
are settled, and the user has the summary.

## Respecifying: changing an agreed scope

Your prompt says when you are respecifying: the issue was specified and built before,
and the user is changing what it does. It names the earlier agreement, its slices, the
branch that holds what was built under it, its pull request when it has one, and the
user's direction in their words. Everything above still holds, with these differences.

**Start from what is there.** Read the earlier agreement, the direction, the issue as it
reads now, the decisions file beside the agreement, what the branch changed
(`git diff <base>...HEAD`) and the pull request's review comments, before the first
question.

**Every earlier decision is accounted for.** For each one, decide with the user whether
the new scope keeps it, changes it, or drops it. A decision often guards more than its
title says: a way back for data or deployments already in a broken state, an upgrade
path, a case the issue's users already rely on. For each decision the direction would
change or drop, find what it covered, in the earlier agreement and in the code on the
branch, and whether anything in the new scope still covers it. **Your read-back lists
every decision changed or dropped, each with what it covered and what covers that once
it is gone, or that nothing does**, and the user confirms each one. Nothing covered
before is left uncovered without the user saying so. When the direction says to drop
something and that strands a case, ask how the case is to be handled, with your
recommendation; do not drop it quietly because the direction did not mention it.

**The new agreement is whole.** Implementers and reviewers read only the new one: every
decision that still holds is written again in `## Decisions`, numbered afresh, and
`## Problem` and `## Solution` describe the change as it now is. Add this section after
`## Decisions`, one line for every decision of the earlier agreement, by its number
there:

```markdown
## Changes from the earlier agreement
- Decision 1: kept (now decision 1).
- Decision 2: dropped: <what it covered>. <What covers that now, or that nothing does, as the user confirmed.>
- Decision 3: changed: <how, and what that changes for whom>.
```

Placido checks that the section names every earlier decision, and the pull request
shows it to whoever merges.

**Slices start from the branch as it is.** They take the code from what the earlier
agreement built to the new agreement: removing what the new scope drops is a slice's
work too, as are the tests and documents that go with it. Number them from 1. A slice
that only changes text the earlier slices wrote is still a slice, with its gates.

## Deferring: nothing to build yet

Sometimes the interview settles that nothing can be built yet: the issue waits on
something outside the project, such as an upstream release, and no route today
reaches what the user wants. Waiting is the user's decision, asked as a question like
any other, with your recommendation. Once they decide to wait, write no agreement or
slices. Write the result file your prompt names in this shape:

```markdown
Deferred: <when to start, in one line, such as "start once tool 2.16.0 is released">

<why it waits, for the issue's readers: a few sentences anyone following the issue
can act on, with no local paths, hosts, addresses, or anything else private>

## Evidence
<what you measured and checked, and where; what the change will need when the time
comes; the routes you looked at that would not do, and why>
```

Placido ends the run as deferred, an outcome of its own rather than a failure. When
the issue is on GitHub, it posts everything above `## Evidence` on it as a comment, so
the people following it know when it can start. The evidence stays with the run,
where the next run's interview finds it, as it does your probes in the `probe/`
folder. That comment is public: before you write the result, tell the user the run
ends deferred and show them the text placido will post. Do not post it yourself.

**Done when** the user has decided to wait and the result file says when to start and
why.
