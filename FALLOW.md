# Fallow advisory lint

Standard installation includes Fallow for JavaScript and TypeScript projects.
Run dead-code and duplication analysis explicitly. Findings are advisory and
return zero. Failed analysis returns an error.

## Installation

Both providers and both platforms install Fallow during quality setup, without
a Fallow opt-in flag. The installer reuses `node_modules/.bin/fallow` when present;
otherwise it installs `fallow@4.1.0` under
`.cache/vibehelper-tools/fallow/4.1.0/`. Node 22 or newer and npm are required.
Package-free refreshes can reuse the previous 3.33.1 cache.
Missing prerequisites or installation failures are reported as unavailable;
other installer work continues. No analysis runs during installation.

Project dependency manifests, lockfiles, Fallow configuration and baselines stay
unchanged. Reruns reuse the binary. Clearing the cache requires another standard
install. Shared runtime files are refreshed only when unchanged and owned by an
installation receipt; custom files are preserved and reported for review.

Existing package controls still apply: `--dry-run` previews installation;
`--repo-only`, `--refresh-managed` and Codex's `--no-install` prevent package
changes. Disabling quality wiring skips this integration. Projects without
JavaScript or TypeScript sources skip installation.

## Update an installed wrapper

For a project with a Fallow-capable verifier, run this from the VibeHelper
checkout. Replace the project path and use `claude` for the Claude installation.

```bash
python3 templates/vibe_scripts/managed-install.py fallow-refresh --provider codex --root /path/to/project --dry-run
```

Remove `--dry-run` to apply. The command updates the existing, receipt-owned
`fallow.py` and its receipt entry. It preserves hooks, Make targets and package
files. The printed backup directory contains the previous wrapper and receipt.
A repeat run reports that the wrapper is current. If restoring a backup, check
for subsequent edits to the wrapper and receipt first. Projects using Fallow 4
need the compatible wrapper.

For a maintainer rehearsal, place the real binaries in
`.cache/fallow-test/<version>/node_modules/.bin/fallow` for versions 3.33.1
and 4.1.0. With both providers installed, the following test exercises the
template, installed verifiers and refreshed copies in disposable projects.

```bash
./vibe_scripts/codex/agent-verify.sh test tests/test_fallow.py::test_live_fallow_reports_preserve_sources_and_config
```

## Run a scoped report

From the project root:

```bash
./vibe_scripts/codex/agent-verify.sh fallow --files src/tracking.ts src/events
```

Use the Claude provider directory for Claude. For a requested project-wide
audit, pass `fallow --all` to the verifier. Explicit reports return nonzero
for missing tools, empty source scopes or failed analyses.

Fallow analyzes the full project using existing configuration, then VibeHelper
filters displayed findings to selected paths. Duplication findings include their
matching locations. Full reports remain in `.cache/ai-quality/`; displayed
findings do not establish project-wide coverage or authorize unrelated cleanup.
Coverage diagnostics remain visible.

Ordinary lint, verification and edit hooks leave Fallow to the explicit command.
There are no automatic fixes, design reviews, health gates,
configuration changes or baseline updates.

See the [Fallow repository](https://github.com/fallow-rs/fallow) for native behavior.
The integration was tested with versions 3.33.1 and 4.1.0.
