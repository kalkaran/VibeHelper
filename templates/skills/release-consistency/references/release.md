# Compare a release offline

Run the commands from the project root. With Claude Code substitute
`claude` for `codex`. With a pinned VibeHelper checkout in CI use
`python3 /path/to/VibeHelper/templates/vibe_scripts/release.py` followed
by the subcommand. No agent session is required.

## Choose the actual release boundary

Start with the existing builder, lockfiles, package store, owners, tests
and recovery procedure. Preserve local changes and the last working package.
Review production-only fixes against the common revision before recovering
source. Reproduce the baseline in an isolated checkout, then prepare local
improvements as a separate candidate. Keep unresolved inputs visible.

Track one `.vibehelper/release.json` in the project. This local-only example
uses the builder's text inventory, one path per line. A JSON array of paths
also works. Paths are relative to the repository except for inventory
entries, which are relative to the component root.

```json
{
  "schemaVersion": 1,
  "components": {
    "web": {
      "root": "web",
      "artifactKind": "files",
      "inventory": "release/web.txt",
      "artifact": "dist/web",
      "sharedInputs": ["release/build.lock"]
    }
  }
}
```

For example, list `index.html` and `signup.css` on separate lines in
`release/web.txt`. Only declare shared inputs that exist. Name them in
every affected component. Scope a monorepo check with `status --component web`.
Use regular files inside the project. Keep credentials, commands, backups
and private paths out of all records.

| Project | Add to the component |
| --- | --- |
| Local only | Nothing. For a rehearsal add `"local": {"tests":["install"], "maxAgeSeconds":3600}`. |
| Local and production | Add just the production target below. A run with `testedOn` set to `local` remains a local rehearsal. |
| Local, staging and production | Add a sibling `staging` entry with its own identity, candidate and observation. |

Example value for the optional `targets` field, with an illustrative
one-hour freshness window. Choose the tests and freshness window according
to the project's release procedure.

```json
{
  "production": {
    "identity": "public",
    "candidate": "records/production.json",
    "observed": "records/installed.json",
    "tests": ["signup"],
    "maxAgeSeconds": 3600
  }
}
```

## Run a comparison

```sh
./vibe_scripts/codex/agent-verify.sh release status
./vibe_scripts/codex/agent-verify.sh release manifest --component web --artifact dist/web
./vibe_scripts/codex/agent-verify.sh release compare --candidate records/production.json --observed records/installed.json
./vibe_scripts/codex/agent-verify.sh release verify --candidate records/next.json --target production --evidence records/run.json
```

1. **Status** checks the declared local files against Git HEAD. It reports
   unversioned inputs, missing direct HTML assets and each target against
   its own saved candidate. An absent target has no row. A declared target
   without records is incomplete. Local edits never replace a candidate.
2. **Manifest** inspects an existing build twice. For `files`, the delivered
   files must match the clean versioned inventory. The digest covers the sorted
   file map with type, SHA-256, size and executable bit. JSON hashes use Python
   `json.dumps(value, sort_keys=True, separators=(",", ":"))` encoded as UTF-8.
   The manifest digest covers the record before adding `manifestDigest`.
   Copy the resulting `candidate.json` to trusted release storage beside the
   exact build. In this example the new candidate is `records/next.json`.
3. **Compare** reads a separate observation collected by the project's
   authorized tools. Check the installed files independently and record
   the original package digest before applying any target rewrites. A public
   HTTP sample alone cannot establish complete coverage.
4. **Verify** rehashes the proposed package at `artifact` or `--artifact PATH`,
   checks the run against that candidate and checks current target drift
   against the target's own candidate. Use `--target local` with the optional
   local rehearsal settings to check just the package and test evidence.
   Verify origin, approvals, backups and recovery readiness in the project's
   trusted system. Local JSON cannot authenticate its author or authorize a release.

For a packaged CLI, use `"artifactKind":"package"` with an inventory of
versioned source inputs. Pass the final file and the builder's record.

```sh
./vibe_scripts/codex/agent-verify.sh release manifest --component cli --artifact dist/app.zip --build records/build.json
```

The version 1 build record contains `buildId`, full Git `commit`, pinned
`builderRevision` and `digest` (lowercase SHA-256 of the final bytes).
The helper checks ZIP entry names and types without extraction. Package
identity alone cannot prove installation or runtime health. Use the existing
builder for dependency resolution, dynamic references and generated bundles.

## Import evidence

All records are JSON objects with `"schemaVersion": 1`. Replace the illustrative
hashes and timestamps with the values from the collector. Include every
managed file and every observed extra in the declared scope. Omit the
`files` map for a packaged artifact.

```json
{
  "schemaVersion": 1, "component": "web", "target": "production",
  "identity": "public", "observedAt": "2026-12-20T12:00:00Z",
  "digest": "<original package digest>", "complete": true,
  "files": {
    "index.html": {"type":"file", "size":80, "executable":false, "sha256":"<installed hash>"},
    "signup.css": {"type":"file", "size":42, "executable":false, "sha256":"<installed hash>"}
  }
}
```

Report `redirected: true`, `offline: true` or `complete: false` when applicable.
For intentional differences, set the target's `rules` to a tracked JSON
path. For example, a test site can capture mail with one rewritten file.
Use a non-sensitive reason. Changes elsewhere still count as differences.

```json
{
  "schemaVersion": 1,
  "files": {
    "mail.json": {"sha256":"<expected transformed hash>", "size":72, "reason":"Capture test mail"}
  }
}
```

The test system supplies a separate run record. `target` is the proposed
destination. `testedOn` identifies where the checks actually ran.

```json
{
  "schemaVersion": 1, "component": "web", "target": "production",
  "testedOn": "local", "runId": "run-42", "testedAt": "2026-12-20T12:05:00Z",
  "digest": "<tested package digest>", "manifestDigest": "<tested manifest digest>",
  "complete": true, "tests": {"signup":"passed"}, "outcome": "passed"
}
```

## Read the result

Append `--json` for the full result. Each configured run gets a private
directory under `.cache/vibehelper-release/`. Keep that cache ignored.
These example summaries show how to read a production comparison.

| Result | Finding | Action |
| --- | --- | --- |
| MATCH | All observed files and the digest agree | Review the test run separately. |
| EXPECTED | Only the documented mail rewrite differs | Confirm its reason and transformed hash. |
| DIFFERENT | `signup.css` changed | Preserve the live copy and review the common revision. |
| INCOMPLETE | Partial scan or missing evidence | Collect a fresh, complete observation. |

`LOCAL` describes a local inventory. `PENDING` marks work since Git HEAD or
an intended release. `RECORDED` means the manifest was written. Status and
compare exit zero for completed reports, including differences. Incomplete
manifests and unsuccessful verification return 1. Tool or usage errors return
2. Check schema, paths, permissions and Git access before retrying.

After rollout, verify the installed result and representative responses.
Keep the previous known good release, approval reference, intended and
observed digests, time and result in deployment history. A partial transfer
stays unverified. Use the existing recovery process, then observe again.
Review migrations and restore compatibility separately. Preserve subsequent
business writes and never mirror-delete unknown files.
