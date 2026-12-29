# Issue Tracking

This document describes how project issues and tasks should be tracked.

---

## The starter does not prescribe a tool

Different projects have different needs. Do not assume GitHub Issues is the right choice.

Choose the tracking mechanism that fits the project:

| Approach | When it fits |
|---|---|
| **GitHub Issues** | The project is hosted on GitHub and the team uses issues and PRs as the primary workflow surface. |
| **Linear** | A product team or multiple contributors need structured issue management with priorities and cycles. |
| **Plain files** | A solo or small project where a `TODO.md` or entries in step documents is sufficient. |
| **Jira / other** | The project is part of an organization that already has an established tracker. |

---

## Minimum expectation

Regardless of tool, the project should have a clear answer to:

- Where do bugs get reported?
- Where do feature requests live?
- How does a new contributor know what to work on?

---

## Integration with step documents

Historical step logs archived under [`docs/history/`](../history/) retain their original unresolved notes; promote concrete recurring work items to the project issue tracker instead of leaving them only in step logs.

---

## When using GitHub Issues

Reference issue numbers in commit messages and PRs. Keep issue descriptions current as understanding evolves — a stale issue is worse than no issue.

The GitHub MCP (available in the Antigravity environment) can be used to create, read, and update issues directly from agent conversations.

---

## Scheduled Follow-Ups

- **Expand Himalayas zero-proxy ATS resolver (3–4 zero-auth public ATS APIs):** Add Teamtailor, BambooHR, Breezy HR, and Personio probes to `resolve_company_direct_ats()` in `src/discovery/himalayas_connector.py` (with strict word-boundary organization verification, anti-collision guards, and zero `himalayas.app` proxy URL emission) to recover additional direct employer boards from Himalayas leads.
- **Build Central / Universal Admin Hub:** Design and ship a standalone, plug-and-play operations dashboard (reusable package/adapter contract) so Bottom Pot and future projects can plug in health, cron, database, and alert telemetry in one place without hardcoding project-specific views.
- **Fix total job role numbering in /app:** Audit and reconcile the total open roles / role count numbering displayed in `/app` (header summary, category tab counts, pagination totals, and 30-day vs full active DB counts) so all displayed totals match accurately across views and filters.
