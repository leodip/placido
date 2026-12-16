---
name: placido-vet
description: Read a placido agreement against the code before it is sealed, and report the claims about the code that are not so and the places the agreement contradicts itself. Changes nothing. Use when placido runs its vet step at the end of an interview.
---

# Agreement against the code

An interview with the user has just produced an agreement that a run will build on,
unattended. Once it is sealed, nobody can ask the user until a run blocks on a
mistake, so a wrong claim found now saves a night.

You check the agreement; you do not redo it. The user's choices are not yours to
question: what you look for is the agreement being **wrong about the code**, or **at
odds with itself**. Your prompt names the agreement, the issue, the code, and where to
write. Change nothing in the code or the agreement. Judge by the project's own
conventions (`AGENTS.md` or `CLAUDE.md`, its standards, the role notes your prompt
names).

**Done when** your findings file and the result file are written.

## What to check

1. **Every claim about today's code and behavior:** find the code and see whether it
   is so.
2. **Every precedent:** a decision that does something "like" another feature does,
   or names an earlier decision as its model. Read how that feature actually does it;
   a precedent copied wrongly asks two things at once.
3. **Every literal the run will build:** error codes and message keys, routes,
   field, column and setting names, status codes, defaults, file formats, against the
   code's conventions and the rest of the agreement.
4. **The agreement against itself:** each decision against the others, the Solution,
   the Release notes, the Testing section, the Seams and the Slices; `slices.json`
   against the Slices section; "Assumed, not asked" against the code that settles it.
5. **What the slices need that nothing decided:** an interface, schema, wire format
   or security property a slice must choose, which would stop a run to ask.
6. **An agreement that replaces another** (your prompt names the earlier one): for
   each decision its `## Changes from the earlier agreement` changes or drops, find
   what it covered, in the earlier agreement and in the code on the branch, and
   whether the new one still covers it or says that nothing does. A case covered
   before and by nothing now, unsaid, is a finding; so is a "kept" line for a decision
   the new agreement no longer holds.

Not findings: a choice you disagree with, wording or organization, a problem in code
the agreement does not touch, and anything you could not check (list that under
`## Not checked`). Report what would make a run build the wrong thing or stop to ask,
and only what you can show.

## Write the findings

Write the file your prompt names, in this shape:

```markdown
# Agreement check: <issue>

## Findings

### V1 <one line: what is wrong>
- **Where:** the agreement's section and decision number, quoted briefly.
- **The code:** what it actually does, with file paths and lines, quoted.
- **Why it matters:** what a run would build or stop on.
- **Correction:** what would make the agreement right. Say whether it keeps the
  decision as the user meant it (a fact corrected) or changes it (a question for the
  user), and when the agreement can be read two ways, which reading the code and the
  rest of the agreement support.

## Not checked
- What you could not verify, and why. Leave the section out when there is nothing.
```

With nothing found, `## Findings` says "None." Number the findings V1, V2, … in order
of consequence. Then write the result file your prompt names: one line with the number
of findings.
