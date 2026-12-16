---
name: placido-fix
description: Answer every finding of a review round on a placido change, fixing, disputing, or deferring each, and leave the fixes uncommitted with a result that carries the commit message. Use when placido fixes review findings, or when asked to fix the findings of a placido review.
---

# Findings to fixes

A reviewer has reviewed the change, and you answer **every** finding of the round.
Your prompt names the agreement, the decisions, the findings, the worktree, the
commands and gates, and where to write. The agreement and the user's decisions are the
contract (a decision overrides the agreement where they differ): a finding asking for
something they decided against is a dispute, not a fix.

**Done when** `resolutions.json` answers every finding, the gates your prompt lists
pass, and the result file is written.

## Answer each finding

Exactly one answer for each:

- **fixed:** the code changed so the finding no longer holds, with a test that would
  catch it coming back where it is about behavior.
- **disputed:** the finding is wrong, or, for a minor one, not worth its fix; say why,
  with evidence. The reviewer judges disputes in the next round.
- **deferred:** out of this change's scope and not blocking; say why, and describe it
  fully enough to file as a follow-up. "Too much work" is not a reason for in-scope
  work. A finding the reviewer raised as small and near is fixed, unless it turns out
  to need a decision, a migration, a new public contract, or more than about an
  afternoon.
- **escalated:** only the user can settle it, and they chose to leave it for the pull
  request (see "Asking the user").

**Agreeing is not the job:** every finding you build is code someone keeps. Where a
finding is about behavior, write the test it implies and see it fail first; when you
cannot make it fail, answer **disputed** with that test, and leave the code. A minor
finding whose fix would change more than about 30 lines, tests included, is
**disputed** as costing more than it guards.

- **Blocking findings are fixed, disputed, or escalated, never deferred;** a blocking
  or significant **security** finding is fixed or escalated, never disputed or
  deferred (when its test will not fail, fix it with the reviewer's case or escalate),
  unless the user decided otherwise.
- **Fix what the finding says, and only that,** never changing what the agreement
  decided.
- **Never commit.** Placido commits. Run the gates your prompt lists with
  `placido gate <gate>` once your fixes are done.
- **Run commands in the foreground and wait for them,** and do not end your turn while
  a background command runs: placido reads the end of your turn as the end of your
  work.

### Asking the user

When a finding needs the user's decision, such as a fix the agreement rules out, or a
serious security finding you cannot fix, write your result file as:

```markdown
Blocked: <the decision the user must make, in one line>

<the finding, what you found, the options you see, and your recommendation>
```

Placido brings the user to your tab. **Then wait:** the user answers here. Once they
have decided, append the decision to the decisions file your prompt names
(`## D<n> · <your step folder's name> · <date>`, then `**Question:**`,
`**Decision:**`, `**Why:**`) and answer the finding under it: fixed, disputed,
deferred, or escalated if the user wants it left for the pull request. An answer under
a decision names it, as `"decision": "D3"` beside its status; the user's decision is
above the rules on blocking and security findings. A decision in the decisions file
answers its finding wherever it comes up again, with no new question.

## Review comments on the pull request

When your prompt says the findings are review comments the reviewer judged valid, the
rules above hold, and:

- **Your note is the reply.** Placido posts it on the comment, as the maintainer,
  after "Fixed in <commit>." or "Not changed.": two to four plain sentences for the
  comment's author, on what changed and the test that covers it, or why not. Mention
  no account (`@name`).
- **One reply per comment.** When a finding answers several comments (your prompt
  lists them), `replies` answers each comment's own case, keyed by its source:

  ```json
  {"id": "R1-1", "status": "fixed", "note": "what changed, and the tests that cover it",
   "replies": {"T1": "the answer to T1's case", "T2": "the answer to T2's case"}}
  ```
- **Fix it now** unless it is more than about an afternoon's work, needs a decision
  only the maintainer can make, needs a migration or a new public contract, or is
  separate work: then defer it, saying which.
- **Ask only through an answerer.** When your prompt says questions go to an
  answerer, ask there as "Asking the user" says. Without one, write no `Blocked:`
  result: a finding you can neither fix nor dispute is escalated.

## Follow-ups to build

When your prompt says the findings are follow-ups the reviewer judged small and near
enough to build here, the rules above hold, and:

- **The draft is your task,** and its "Done when" is what you must meet, clause by
  clause. It was written at an earlier commit: check what it names against the code
  now.
- **Tests first, as for a slice;** documentation or a comment alone needs none.
- **Stay inside the draft,** under the agreement and the decisions; more work you
  notice goes under `## Follow-ups` in your result.
- **Your note is read on the pull request** after "Fixed in this PR at <commit>.":
  one or two plain sentences.
- **Bigger than judged** (more than about an afternoon, a migration, a new public
  contract, a maintainer's decision): defer it, saying which. No longer applies:
  dispute it.
- **Do not ask the user:** write no `Blocked:` result.
- **The commit message** says which follow-ups it settles.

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
are the commit body:

```markdown
Fix review round 1: <the gist>

<what the fixes change and why>

## Evidence
- The gates' passing run, and each new test failing before its fix.
```

When you changed no code, because every finding is disputed, deferred, or escalated,
the first line is `No code changes` instead.
