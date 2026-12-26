---
name: deployment-tracker
description: Track deployments in DEPLOYMENTS.md. Use for rollout updates, handoffs, what's live on each target, how closely targets match, and which step comes next.
---

# Track a deployment

Read the project's `DEPLOYMENTS.md`, release notes and latest receipts. For a
status question, report the last known state, any differences and the next
step without editing. When asked to track progress, create or update
`DEPLOYMENTS.md` at the project root. Keep the deployment runbook separate.

Use one section per rollout, newest first. Adapt the example to the project's
actual steps and targets.

```markdown
## Checkout · build 42

**Next** Sam will verify the two remaining production files.

| Target | Step | State | Last evidence (UTC) |
| --- | --- | --- | --- |
| Test | Smoke test | Passed | 2026-03-09 09:10 · run 86, build 42 |
| Production | Upload | Partial | 2026-03-09 10:00 · receipt 87, 18/20 files match build 42 |
| Production | Smoke test | Pending | No result yet |
```

- Record what changed, the intended revision or artifact, and what was
  actually observed on each target. Link the dated receipt, check or
  operator report. Keep credentials and private data out of the file.
- Distinguish an upload from a successful check. For sync, name the baseline
  and scope, measured matches, approved exceptions and unexplained drift.
  Use `release-consistency` for saved comparisons when available. Step counts
  do not measure sync. Missing or conflicting evidence means unknown.
- Update only the affected steps. Keep previous rollouts and the last
  verified version visible. Record a rollback with its time and restored
  version. A newer local commit alone changes no target's status.
- Highlight the next action or blocker and the owner if known. Tracking
  does not run deployments, migrations or live checks.
