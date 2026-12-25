---
name: concise-logs
description: Use when creating or changing scripts, running verbose checks or rehearsals, diagnosing logs, or planning those tasks. Preserve complete evidence and return minimal actionable output.
---

# Concise logs

Reuse maintained commands and their reporting helpers. Make output quality an
acceptance criterion when changing scripts or reporting; skip unrelated tasks.

## Write scripts

- Preserve complete stdout/stderr on disk with existing secret protection,
  a unique run identity, duration and exit status. Never log credentials.
- Success: PASS, check name, supported counts, duration and evidence path.
  Retain meaningful warnings/skips; zero tests is not verified coverage.
- Failure: failed step, exit status, parsed cause/location and evidence path.
  Parse all output before grouping repeated diagnostics. Account for additional
  groups explicitly; never summarize by blindly clipping the first/last lines.
- Unknown formats: REVIEW NEEDED with log locations. Parsing must not change
  execution status. Preserve signals, timeouts, transport errors and pipeline
  failures. Stage PASS markers cannot override a later failed exit.
- Long runs: report running state and log path, meaningful stage changes, then
  completion. Preserve machine-readable stdout and hook protocols.

## Read evidence progressively

1. Use the inline result. Stop reading when it supports the next action.
2. If insufficient, select relevant fields or groups from the saved summary.
3. Search the original log with `rg -n` for a specific test, error or stage;
   use `grep -n` if rg is unavailable. A match is evidence, not proof of success.
4. Read about ten lines around the relevant match. Expand only the section
   needed to explain the cause; flag oversized records or unknown formats.
5. Never rerun expensive or remote work just to recover verbose output.

Use RTK for supported commands when useful, after retaining the original log.
Do not force RTK onto every command or bypass controlled quality routes.
Do not concatenate complete logs into model context.

## Existing helper routes

Use the installed provider's `vibe_scripts/codex/agent-verify.sh` or
`vibe_scripts/claude/agent-verify.sh`:

- Normal quality work: existing `test`, `lint`, `edited`, and other controlled modes.
- Custom shell/SSH probes: `capture --label NAME --timeout 600 -- COMMAND ARG...`.
  This captures and summarizes output; it grants no authorization to run commands
  and does not replace normal quality modes or their test receipts.
- Saved log diagnostics: `report LOG`.
- Targeted evidence: `report LOG --context-line NUMBER` (ten lines each side).

Keep complete parsed summaries and raw logs available. Report unresolved output
formats for joint review instead of hiding them or returning a raw dump.
