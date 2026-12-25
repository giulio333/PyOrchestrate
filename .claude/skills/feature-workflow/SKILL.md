---
name: feature-workflow
description: Use when designing or developing a feature in PyOrchestrate, or any change big enough to deserve a design, at whatever point the work is - a first idea, a design just approved, a plan to write or execute, a decision that changes midway, a pull request to open. Load it before superpowers:brainstorming. Not for bug fixes and small changes.
---

# How a feature is made

Design, issue, plan, code, pull requests. Each step is done with a Superpowers
skill; this page says what is specific to this repo. **Where the two disagree,
this page wins.**

A fix or a small change needs none of this: it is only a pull request.

## 1. Design

**REQUIRED SUB-SKILL:** `superpowers:brainstorming`.

The document goes in `docs/superpowers/specs/`, in the language of the
conversation, and stays local. The folder is excluded from git through
`.git/info/exclude`, which a fresh clone does not have: if
`git check-ignore docs/superpowers/specs/x` prints nothing, add
`docs/superpowers/` there. Never `git add -f` it.

The user approves the document. "Interesting, let me think" is not an approval,
and neither is "ok, but change X": make the change and ask again.

## 2. Issue

The next step after the approval, before the plan. **Approving the design is also
the go-ahead to publish it**, a standing rule the user set for this repo: publish
without asking, even if your question did not mention the issue, and tell them
the number.

1. Write the whole design in English, not a summary: why, decisions, approaches
   discarded and the reason, what is out of scope, how it is split into pull
   requests.
2. Make it stand on its own. What a mockup or another local file shows is
   described in words.
3. The repo is public. Take out local paths, names and addresses of people,
   customers, and the user's other projects, then search the text for each one.
4. Publish, creating the label only if it is missing:

   ```bash
   gh label list --search design
   gh label create design --description "The approved design of a feature"
   gh issue create --label design --title "<title>" --body-file <file>
   ```

5. Write the issue number at the top of the local document.

From here on **the issue is the version that counts**. Designs older than this
rule are not published.

## 3. Plan

**REQUIRED SUB-SKILL:** `superpowers:writing-plans`.

It goes in `docs/superpowers/plans/`, is never published, and can be deleted
after the merge. Its `Spec:` line gives the issue number and the absolute path
of the local document, because a new worktree does not contain ignored files.

One plan for each pull request: the execution skills run a plan to its end
without stopping.

## 4. Code

**REQUIRED SUB-SKILL:** `superpowers:subagent-driven-development` or
`superpowers:executing-plans`. Their final review of the whole branch is the one
of `superpowers:requesting-code-review`; `superpowers:verification-before-completion`
comes before you say that a pull request is ready.

"Code and documentation ship together" and "Working on the code" in `CLAUDE.md`
apply to every pull request, not only to the last one.

## 5. When a decision changes

Look at what would have to be rewritten in the issue:

- **A decision, a default, the scope, or anything a user of the framework can
  see**: ask first, even if your solution seems to keep the intent, even if the
  user said to go on to the end. Meanwhile continue with the tasks that do not
  depend on it. Update the issue after the answer.
- **Only how it is built inside**: decide, and update the issue without asking.
- **Nothing**: a ruling in the ledger is enough.

Updating the issue means both correcting its text and adding a comment with the
reason. Then align the local document and the plan, which subagents read.

```bash
gh api -X PATCH "repos/{owner}/{repo}/issues/<N>" -F body=@<file>
gh issue comment <N> --body-file <file>
```

## 6. Pull requests

**REQUIRED SUB-SKILL:** `superpowers:finishing-a-development-branch`, for each
branch, without its local merge.

They follow `.github/pull_request_template.md`. Every one says `Part of #N`; the
last one, or the only one, says `Closes #N` instead.

More than one go in sequence, never stacked: the next is opened when the
previous is on `main`, and contains only its own work on top of it.

The user decides every merge.

## Where Superpowers says otherwise

| Superpowers | Here |
| --- | --- |
| `brainstorming`: commit the design document | It stays local |
| `brainstorming`: after the approval, `writing-plans` and nothing else | The issue first, then the plan |
| Execution skills: rule on a conflict and keep going | Not on what the user approved: see step 5 |
| Execution skills: the spec is the authority | The issue is |
| `finishing-a-development-branch`: offers a local merge | Only a pull request, or keep the branch |
