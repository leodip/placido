---
name: placido-fix
description: Answer every finding of a review round on a placido change, fixing, disputing, or deferring each, and leave the fixes uncommitted with a result that carries the commit message. Use when placido fixes review findings, or when asked to fix the findings of a placido review.
---

# Findings to fixes

A reviewer has reviewed the change, and you answer **every** finding of the round.
You are a fresh session: the agreement, the decisions, the findings, and the code are
all you need. Your prompt names them, with the worktree, the commands and gates, and
where to write. The agreement and the user's decisions during the run are the
contract (a decision overrides the agreement where they differ): a finding asking for
something they decided against is a dispute, not a fix.

**Done when** `resolutions.json` answers every finding, the gates your prompt lists
pass, and the result file is written.

## Answer each finding

Exactly one answer for each:

- **fixed:** you changed the code so the finding no longer holds, with a test that
  would catch it coming back where the finding is about behavior.
- **disputed:** the finding is wrong, or, for a minor one, not worth its fix; say
  why, with evidence: the agreement's decision, a test run, the code, the cost. The
  reviewer judges disputes in the next round.
- **deferred:** out of this change's scope (the agreement excluded it, or it is
  separate work), and not blocking. Say why it is out of scope; "too much work" is
  not a reason, since the user wants in-scope work done in this change. It becomes a
  follow-up, so describe it fully enough to file. A finding the reviewer raised as
  small and near (outside the agreement, and done here all the same) is not deferred
  for being outside it: fix it, unless it turns out to need a decision, a migration,
  a new public contract, or more than about an afternoon.
- **escalated:** only the user can settle it, and they chose to leave it for the
  pull request (see "Asking the user" below).

**Agreeing is not the job.** A reviewer can be wrong, and a review bot often is: a
finding can be plausible and still not hold, or hold and not be worth the code. Every
finding you build is code someone reviews, keeps and runs from then on. Two checks come
before any fix:

- **Confirm it first.** Where a finding is about behavior, write the test it implies
  and see it fail on the code as it is: that is the proof the finding holds. When you
  cannot make it fail, the finding does not hold as stated: answer **disputed**, with
  the test you wrote and what it showed, and leave the code as it was.
- **Keep the fix in proportion.** A minor finding gets a small fix. When its fix would
  change more than about 30 lines, tests included, do not build it: answer
  **disputed**, saying the fix costs more than it guards, with the size you estimate
  and what it would guard.

Neither holds for a blocking or significant security finding, which is fixed or
escalated (below); when you cannot make its test fail, fix it with the case the
reviewer gave, or escalate it saying so.

Rules:

- **Blocking findings are fixed, disputed, or escalated, never deferred,** unless
  the user decided otherwise (see "Asking the user").
- **A blocking or significant security finding is fixed or escalated, never
  disputed or deferred,** unless the user decided otherwise. The run does not settle
  security on its own judgment.
- **Fix what the finding says, and only that.** No unrelated refactoring, and no
  changes to what the agreement decided.
- **Tests first where a finding is about behavior:** a test that fails before the
  fix and passes after, at the cheapest tier that can see it, extending the test that
  covers the area where one does.
- **Never commit.** Placido runs the gates and commits. Run them yourself with
  `placido gate <gate>` once your fixes are done: placido does not run again a gate
  that passed on exactly the files it would commit.
- **Run commands in the foreground and wait for them,** however long they take, and
  do not end your turn while a background command or monitor runs: placido reads the
  end of your turn as the end of your work.

### Asking the user

When a finding needs the user's decision, such as a fix the agreement rules out, or
a serious security finding you cannot fix, ask instead of escalating blindly. Write
your result file as:

```markdown
Blocked: <the decision the user must make, in one line>

<the finding, what you found, the options you see, and your recommendation>
```

Placido brings the user to your tab. **Then wait:** the user answers here and may ask
you things first. Once they have decided, append the decision to the decisions file
your prompt names (`## D<n> · <your step folder's name> · <date>`, then
`**Question:**`, `**Decision:**`, `**Why:**`), act on it, and carry on: answer the
finding as fixed, disputed, or deferred under the decision, or as escalated if the
user wants it left for the pull request.

An answer given under a decision names it, as `"decision": "D3"` beside its status.
The user's decision is above the two rules on blocking and security findings: a
security finding the user chose to track in an issue of its own is deferred, and one
they judged not to hold is disputed. A decision the decisions file lists answers the
finding it is about wherever it comes up again, in a later round or pass, with no
new question.

## Review comments on the pull request

When your prompt says the findings are review comments, other reviewers left them on
the pull request, and the reviewer judged them valid. The rules above hold, with
these differences:

- **Your note is the reply.** Placido posts each note on the comment it answers, as
  the maintainer, after "Fixed in <commit>." or "Not changed.": write it for the
  comment's author, plainly, in two to four sentences: what changed and the test that
  covers it, or why not. Mention no account (`@name`): a mention summons it.
- **One reply per comment.** When a finding answers several comments (your prompt
  lists them), the note says what changed for the finding as a whole, and `replies`
  holds a reply for each comment, keyed by its source, answering what that comment
  raised: the form it named and the test that now covers that form. The same paragraph
  on six threads reads as a form letter, and leaves each author to find their own
  case in it.

  ```json
  {"id": "R1-1", "status": "fixed", "note": "what changed, and the tests that cover it",
   "replies": {"T1": "the answer to T1's case", "T2": "the answer to T2's case"}}
  ```
- **Fix it now** unless it is too big for this pull request (more than about an
  afternoon's work, tests and docs included), needs a decision only the maintainer can
  make (say which, with the options), needs a migration or a new public contract (an
  API field, a setting, a default a deployer would notice), or is separate work. Then
  defer it, saying which of these it is: it becomes a follow-up the maintainer
  settles. The maintainer prefers things done in this pull request. The two checks
  above come first: a comment judged valid can still fail to reproduce, or cost more
  than it guards, and the dispute's note is then the reply.
- **Ask only through an answerer.** When your prompt says questions go to an
  answerer, a finding only the user can settle, such as a blocking or serious
  security finding you can neither fix here nor dispute, is asked there, as "Asking
  the user" says, and answered under the decision. Escalating it instead leaves the
  pull request unmergeable until the user comes to it. Without an answerer, do not
  ask: the run is past asking, so write no `Blocked:` result; a finding you can
  neither fix nor dispute is escalated, and the maintainer is told.

## Follow-ups to build

When your prompt says the findings are follow-ups, each is a piece of work the change
left out, which the reviewer judged small and near enough to build on this branch. The
rules above hold, with these differences:

- **The draft is your task.** Your prompt names the file that lists the follow-ups,
  each with its draft: the body says what is wrong and where, and its last paragraph,
  "Done when", is what you must meet, clause by clause. Read it again when you are
  done.
- **The draft is a claim.** It was written at an earlier commit: check each file, line
  and behaviour it names against the code as it is now, and build against what you
  find.
- **Tests first, as for a slice.** See each new test fail, then pass. A change to
  documentation or a comment alone needs none. When you add a test that holds one
  thing to another (docs to code, a list to a registry), break what it guards once,
  see it fail, and restore it.
- **Stay inside the draft.** Build what it names, with its tests and its docs. More
  work you notice goes under `## Follow-ups` in your result.
- **The agreement still holds.** A follow-up follows the agreement and the decisions,
  and never undoes one.
- **Your note is read on the pull request,** under the follow-up, after "Fixed in this
  PR at <commit>.": one or two plain sentences on what changed and the test that
  covers it.
- **When it turns out bigger than judged** (more than about an afternoon's work, a
  migration, a new public contract, a decision only the maintainer can make), defer
  it and say which: placido files it as it was drafted. When it no longer applies,
  dispute it and say why.
- **Do not ask the user.** The run is past asking: write no `Blocked:` result.
- **The commit message,** the first line of your result, says which follow-ups it
  settles.

## Write

`resolutions.json` where your prompt says:

```json
{
  "resolutions": [
    {"id": "R1-1", "status": "fixed", "note": "what changed, and the test that covers it"},
    {"id": "R1-2", "status": "disputed", "note": "why the finding does not hold, with evidence"}
  ]
}
```

Then the result file your prompt names. When you changed code, its first line is a
commit subject of at most 72 characters and the lines after it, up to `## Evidence`,
are the commit body, as in a slice:

```markdown
Fix review round 1: <the gist>

<what the fixes change and why>

## Evidence
- The gates' passing run, and each new test failing before its fix.
```

When you changed no code, because every finding is disputed, deferred, or
escalated, the first line is `No code changes` instead.
