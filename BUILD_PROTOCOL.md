# Build Protocol

This document defines the standard development methodology for this repository.

It is a tool for maintaining clarity and a useful history, not a bureaucratic checklist.

---

## Roles

### Planner

The Planner owns understanding and scope.

Responsibilities:
- Understand requirements fully before proposing implementation.
- Identify ambiguity and resolve it before work begins.
- Decide the scope of each step.
- Propose architecture and approach.
- Review implementation against the plan.
- Decide whether a step is complete.

### Builder

The Builder owns implementation and verification.

Responsibilities:
- Implement the scope that was approved — nothing more.
- Do not independently expand requirements.
- Run all relevant verification steps.
- Report actual results, not assumed results.

These roles can be held by the same agent within a single conversation, or split across conversations for larger steps.

---

## The standard loop

```
Understand
    ↓
Plan
    ↓
Branch
    ↓
Approve
    ↓
Implement
    ↓
Verify
    ↓
Review diff
    ↓
Record
    ↓
PR & Review
    ↓
Merge, Cleanup & Checkpoint
```

**Understand** — Read existing code, documentation, and constraints before forming an opinion.

**Plan** — Write a numbered plan. Surface uncertainties. Record major implementation logs in `docs/history/NN-<slug>.md` only when requested.

**Branch** — Create an isolated step branch (`step/NN-<slug>`) from the latest primary branch (`main`, fallback `master`). Never implement directly on the primary branch.

**Approve** — Confirm the plan with the human before modifying files.

**Implement** — Execute the approved plan on the isolated step branch. One scope at a time.

**Verify** — Run the full verification gates (`ruff`, `check_secrets.py`, `pytest -v` against `TEST_DATABASE_URL`, `lint_css_cascade.js`, and frontend `lint`/`test`/`build`) plus visual inspection when UI changes. Do not skip this.

**Review diff** — Run `git diff`. Read every changed line. Confirm no unintended changes exist.

**Record** — Update current documentation (and `docs/LESSONS.md` if a bug class was fixed). Do not write commit SHAs into any committed file.

**PR & Review** — Push the branch and open a Pull Request targeting the primary branch, starting the PR body by restating the assigned scope. Conduct diff review (using the `code-review` skill).

**Merge, Cleanup & Checkpoint** — Land the PR into the primary branch via a standard merge commit (`--no-ff`) to preserve full granular commit history. Immediately delete the merged branch both locally (`git branch -d <branch>`) and remotely (`git push origin --delete <branch>` or `gh pr merge --delete-branch`). Record the PR number and merge commit SHA in the **PR description after merge**, never inside a committed doc.

---

## Important rules

### Branching and Pull Requests

- **Protect the primary branch**: Explicitly prefer `main`. If `main` exists, target `main`; otherwise, fall back to `master`. Direct commits to the primary branch are strictly prohibited.
- **Step branches**: Every step operates on an isolated subbranch named `step/NN-<slug>` (e.g., `step/01-auth-flow`).
- **Standard merge commits (`--no-ff`)**: PRs must merge with a standard merge commit (`git merge --no-ff`) rather than squashing or rebasing. This preserves the complete commit history and narrative on the primary branch.
- **Delete merged branches**: Immediately after merging a PR into the primary branch, delete the merged branch locally (`git branch -d <branch>`) and remotely (`git push origin --delete <branch>` or `gh pr merge --delete-branch`).
- **Provenance tracking**: Git history and the merged PR are the provenance record. Record the PR number and merge commit SHA in the **PR description after merge** — never write commit SHAs into any committed documentation file.

### Planning

- Plan before implementing. An agent that starts modifying files before understanding the problem is operating incorrectly.
- One meaningful scope at a time. Scope creep accumulates silently and is hard to reverse.
- If the right answer is unclear, investigate before guessing.

### Conversations

- Fresh builder conversations are useful for major steps. Long conversations accumulate stale context.
- When restarting, read the relevant step log and `CONTEXT.md` first.

### External systems

- Investigate APIs, schemas, and external dependencies before guessing at their behaviour.
- If documentation exists, read it. Do not assume.

### Debugging

- Diagnose before fixing. Understand why something is broken before changing it.
- A fix that suppresses symptoms without resolving the cause is not a fix.

### Architecture

- Record significant decisions in `docs/adr/`.
- Use the ADR template in `docs/adr/0000-template.md`.
- Decisions that are not recorded will be rediscovered expensively later.

### Frontend / visual work

- Verify browser work visually. Do not claim visual changes are correct without looking at them.
- Use the browser-verification skill for structured visual checks.
- Follow `DESIGN.md`. Do not improvise design decisions.

### History

- Write commit messages that explain what changed and why.
- Keep the history navigable. A reader should be able to follow the evolution of the project.

### File structure

- Adhere to the directory conventions defined in `docs/agents/file-structure.md`.
- Never place loose test scripts, scratchpads, or temporary dumps at the repository root.

### Infrastructure

- Do not create infrastructure before there is a demonstrated need.
- Speculative infrastructure creates maintenance burden without delivering value.

---

## Using fresh conversations

For substantial steps, start a fresh builder conversation and provide:

1. A link to the active plan or historical step log (`docs/history/`), if applicable.
2. A link to `CONTEXT.md`.
3. A link to `AGENTS.md`.
4. Any other documents specifically relevant to this step.

This keeps each conversation focused and prevents context drift.
