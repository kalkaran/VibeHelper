---
name: release-consistency
description: Compare local release inputs, exact tested artifacts and saved deployment observations. Use for release drift, missing assets, rehearsal coverage or promotion reviews.
---

# Review a release

1. From the project root, read `.vibehelper/release.json` and the installed
   `agent/codex/release.md` or `agent/claude/release.md`. Run
   `./vibe_scripts/codex/agent-verify.sh release status` with the active
   provider's path. For Claude use `./vibe_scripts/claude/agent-verify.sh`.
   Use `--component NAME` to focus on one application.
2. If unconfigured, identify the owners, actual environments, existing build
   inventory, shared inputs, test commands, package storage and recovery plan.
   Propose a reviewed scope. Local work needs no targets. Never invent staging.
3. For an existing build use `release manifest`. Compare each target against
   its own recorded candidate with `release compare`. Use `release verify`
   for an explicit rehearsal or readiness check with saved test evidence.
   Follow the command reference for arguments and evidence requirements.
4. Report the working revision, pending inputs, tested digest and run, and
   each observation with its time. Explain allowed differences and assign
   unresolved paths to an owner. Missing evidence stays unknown. A local
   rehearsal says nothing about a live installation.
5. Keep credentials and private records out of chat. Preserve target-only
   fixes and the last working package. Use the project's approval, deployment
   and rollback procedures. This review grants no permission to change a
   target, replay migrations, publish a package or delete files.
