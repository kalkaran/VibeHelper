"""Compare declared local release inputs and imported evidence offline."""

import argparse
import datetime as dt
import hashlib
import json
import os
import posixpath
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

CONFIG = ".vibehelper/release.json"
CACHE = ".cache/vibehelper-release"
SHA = r"[0-9a-f]{64}"
REV = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
PRIVATE = re.compile(
    r"(?i)(?:^|/)(?:\.git|\.ssh|\.aws|\.gnupg|\.env(?:\..*)?|id_rsa|id_ed25519|"
    r"credentials?|secrets?)(?:/|\.|$)|\.(?:pem|key|p12|pfx)$|"
    r"(?i:bearer |password[=: ]|token[=: ]|secret[=: ]|sk-[a-z0-9]{12}|ghp_|AKIA[A-Z0-9]{16})"
)


class Invalid(ValueError):
    """Only fixed diagnostics may reach the console."""


def require(ok, message="Check the schema and field types in the release records."):
    if not ok:
        raise Invalid(message)


def label(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9][\w.-]*", value)
        and not PRIVATE.search(value),
        "Use non-sensitive identifiers.",
    )
    return value


def name(value):
    require(
        isinstance(value, str)
        and value
        and value.isprintable()
        and not PRIVATE.search(value)
        and not re.search(r"[\\:?#]", value)
        and all(part not in ("", ".", "..") for part in value.split("/")),
        "Review unsafe, private or ambiguous paths.",
    )
    return value


def unique(paths):
    require(isinstance(paths, list))
    require(
        len({unicodedata.normalize("NFC", name(p)).casefold() for p in paths})
        == len(paths),
        "Remove duplicate or ambiguous paths.",
    )
    return sorted(paths)


def local(value):
    path = Path(name(value))
    for part in [*reversed(path.parents), path]:
        require(
            not part.is_symlink(),
            "Replace linked release paths with explicit local files.",
        )
    require(
        not path.exists() or path.is_file() or path.is_dir(), "Use regular local files."
    )
    return path


def pairs(items):
    result = dict(items)
    require(len(items) == len(result), "Remove duplicate JSON keys.")
    return result


def read(value):
    data = json.loads(local(value).read_text(encoding="utf-8"), object_pairs_hook=pairs)
    require(
        isinstance(data, dict)
        and type(data.get("schemaVersion")) is int
        and data["schemaVersion"] == 1,
        "Use a schemaVersion 1 JSON object.",
    )
    return data


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def git(*args, unborn=False):
    result = subprocess.run(
        [
            "git",
            "--no-optional-locks",
            "--literal-pathspecs",
            "-c",
            "core.fsmonitor=false",
            *args,
        ],
        env={**os.environ, "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1"},
        capture_output=True,
        timeout=30,
        check=False,
    )
    require(
        result.returncode == 0 or (unborn and result.returncode == 1),
        "Check local Git access and the declared paths.",
    )
    return result.stdout


def revision():
    require(
        Path(git("rev-parse", "--show-toplevel").decode().strip()) == Path.cwd(),
        "Run from the project root.",
    )
    result = git("rev-parse", "--verify", "--quiet", "HEAD", unborn=True)
    return result.decode().strip() or None


def metadata(path):
    before = path.stat()
    require(stat.S_ISREG(before.st_mode), "Use regular files in the release inventory.")
    with path.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    require(
        (before.st_ino, before.st_ctime_ns, before.st_size)
        == (after.st_ino, after.st_ctime_ns, after.st_size),
        "A file changed during inspection. Retry with a stable artifact.",
    )
    return {
        "type": "file",
        "size": before.st_size,
        "executable": bool(before.st_mode & 0o111),
        "sha256": sha,
    }


class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = set()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        for key in ("src", "poster", "href"):
            if key == "href" and tag != "link":
                continue
            url = urlsplit(attributes.get(key) or "")
            if url.path and not url.scheme and not url.netloc:
                self.assets.add(unquote(url.path))


def dependencies(path, page, entries):
    parser = References()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    for asset in sorted(parser.assets):
        ref = posixpath.normpath(posixpath.join(posixpath.dirname(page), asset))
        if ref.startswith("/"):
            ref = ref.lstrip("/")
        if name(ref) not in entries:
            yield f"{page} requires omitted {ref}"


def inventory(component):
    path = local(component["inventory"])
    entries = (
        json.loads(path.read_text())
        if path.suffix == ".json"
        else path.read_text().splitlines()
    )
    return unique(entries)


def inputs(component):
    require(component["artifactKind"] in ("files", "package"))
    root = component["root"]
    if root != ".":
        local(root)
    entries = inventory(component)
    sources = {str(Path(root) / item): item for item in entries}
    paths = (
        set(sources)
        | {CONFIG, component["inventory"]}
        | set(unique(component.get("sharedInputs", [])))
    )
    for target, spec in component.get("targets", {}).items():
        label(target)
        if "rules" in spec:
            paths.add(name(spec["rules"]))
    head = revision()
    tracked = {}
    if head:
        for record in git("ls-tree", "-z", head, "--", *sorted(paths)).split(b"\0"):
            if record:
                info, key = record.decode().split("\t", 1)
                mode, kind, oid = info.split()
                if kind == "blob" and mode in {"100644", "100755"}:
                    tracked[key] = (oid, mode == "100755")
    files, changes, gaps = {}, {}, []
    if not head:
        gaps.append("Unversioned baseline. Review the initial commit.")
    if not entries:
        gaps.append("Empty inventory. Declare the required files.")
    for key in unique(list(paths)):
        path = local(key)
        if not path.is_file():
            gaps.append(f"Missing input {key}")
            continue
        files[key] = metadata(path)
        if key not in tracked:
            changes[key] = "untracked or ignored"
        if key in sources and key.lower().endswith((".html", ".htm")):
            gaps.extend(dependencies(path, sources[key], entries))
    versioned = sorted(tracked.keys() & files.keys())
    if versioned:
        hashes = (
            git("hash-object", "--no-filters", "--", *versioned).decode().splitlines()
        )
        for key, oid in zip(versioned, hashes, strict=True):
            if (oid, files[key]["executable"]) != tracked[key]:
                changes[key] = "modified"
    return {"commit": head, "inputs": files, "pending": changes, "gaps": gaps}, sources


def inspect_artifact(value, kind, entries):
    path = local(value)
    if kind == "package":
        require(
            not path.name.lower().endswith(
                (".tar", ".tgz", ".tar.gz", ".tar.bz2", ".tar.xz", ".rar", ".7z")
            ),
            "Use the project builder to verify non-ZIP archives. Only ZIP entry checks are supported.",
        )
        require(
            path.is_file() and path.stat().st_size,
            "Supply the final, nonempty package.",
        )
        if path.suffix.lower() in {".zip", ".whl", ".jar"} or zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                members = archive.infolist()
                unique([item.orig_filename.rstrip("/") for item in members])
                require(
                    any(not item.is_dir() for item in members), "Empty ZIP package."
                )
                require(
                    all(
                        stat.S_IFMT(item.external_attr >> 16)
                        in (0, stat.S_IFREG, stat.S_IFDIR)
                        for item in members
                    ),
                    "Review unsafe ZIP members.",
                )
        return metadata(path)["sha256"], {}, []
    require(
        kind == "files" and path.is_dir(),
        "Supply a directory for files or a regular package.",
    )
    files, gaps = {}, []
    # Enumerate only declared directories. Unknown entries need review, never a read.
    children = {}
    for entry in entries:
        for parent in Path(entry).parents:
            children.setdefault(parent, set()).add(
                Path(entry).relative_to(parent).parts[0]
            )
    for parent, expected in children.items():
        folder = local(str(path / parent))
        if folder.is_dir():
            for child in folder.iterdir():
                if child.name not in expected:
                    gaps.append(
                        f"Unexpected artifact entry {name(str(parent / child.name))}"
                    )
    for entry in sorted(entries):
        item = local(str(path / entry))
        if item.is_file():
            files[entry] = metadata(item)
            if entry.lower().endswith((".html", ".htm")):
                gaps.extend(dependencies(item, entry, entries))
        else:
            gaps.append(f"Missing artifact file {entry}")
    return digest(files), files, gaps


def manifest(args, component):
    state, sources = inputs(component)
    kind = component["artifactKind"]
    sha, files, gaps = inspect_artifact(args.artifact, kind, sources.values())
    gaps.extend(state["gaps"])
    if state["pending"]:
        gaps.append("Review uncommitted inputs and rebuild from the reviewed commit.")
    if kind == "files":
        for key, entry in sources.items():
            if files.get(entry) != state["inputs"].get(key):
                gaps.append(f"Artifact differs from source {entry}")
    candidate = {
        "schemaVersion": 1,
        "component": args.component,
        "commit": state["commit"],
        "artifactKind": kind,
        "algorithm": "sha256",
        "digest": sha,
        "files": files,
        "inputs": state["inputs"],
        "targetDigests": {
            key: digest(spec) for key, spec in component.get("targets", {}).items()
        },
    }
    if args.build:
        build = read(args.build)
        if build.get("commit") != state["commit"] or build.get("digest") != sha:
            gaps.append("Build record does not identify this commit and artifact.")
        require(re.fullmatch(REV, build["builderRevision"]))
        candidate.update(
            buildId=label(build["buildId"]), builderRevision=build["builderRevision"]
        )
    elif kind == "package":
        gaps.append(
            "Supply --build with the build ID, builder revision, commit and final digest."
        )
    if not gaps and (
        read(CONFIG)["components"][args.component] != component
        or inputs(component)[0] != state
        or inspect_artifact(args.artifact, kind, sources.values()) != (sha, files, [])
    ):
        gaps.append("Inputs changed during inspection. Repeat from a stable checkout.")
    if not gaps:
        candidate["manifestDigest"] = digest(candidate)
    return {
        "status": "INCOMPLETE" if gaps else "RECORDED",
        "candidate": candidate,
        "pending": state["pending"],
        "gaps": gaps,
        "count": len(files) or int(kind == "package"),
    }


def check_files(files):
    require(isinstance(files, dict))
    for key in unique(list(files)):
        item = files[key]
        require(
            set(item) == {"type", "sha256", "size", "executable"}
            and item["type"] == "file"
            and re.fullmatch(SHA, item["sha256"])
            and type(item["size"]) is int
            and item["size"] >= 0
            and type(item["executable"]) is bool
        )


def candidate_record(record, component, spec):
    fingerprint = record.pop("manifestDigest")
    require(
        digest(record) == fingerprint,
        "Manifest changed. Retrieve the original candidate.",
    )
    require(
        record["component"] == component
        and record["artifactKind"] == spec["artifactKind"]
        and record["algorithm"] == "sha256"
        and re.fullmatch(SHA, record["digest"])
        and re.fullmatch(REV, record["commit"])
    )
    check_files(record["files"])
    check_files(record["inputs"])
    require(CONFIG in record["inputs"] and spec["inventory"] in record["inputs"])
    if spec["artifactKind"] == "files":
        require(record["files"] and digest(record["files"]) == record["digest"])
    else:
        require(
            spec["artifactKind"] == "package"
            and not record["files"]
            and label(record["buildId"])
            and re.fullmatch(REV, record["builderRevision"])
        )
    record["manifestDigest"] = fingerprint
    return record


def fresh(timestamp, limit):
    date = dt.datetime.fromisoformat(timestamp)
    require(date.tzinfo is not None, "Include a time zone in timestamps.")
    age = (dt.datetime.now(dt.UTC) - date).total_seconds()
    return age >= 0 and (limit is None or (type(limit) is int and age <= limit))


def compare(candidate, target, spec, observed):
    expected = candidate["files"]
    actual = observed.get("files", {})
    check_files(actual)
    gaps, changes, allowed = [], {}, {}
    if candidate["targetDigests"].get(target) != digest(spec):
        gaps.append(
            "Target settings changed. Recover the reviewed settings for this release."
        )
    stamp = observed.get("observedAt")
    if (
        observed.get("component") != candidate["component"]
        or observed.get("target") != target
        or observed.get("identity") != label(spec.get("identity", target))
        or observed.get("redirected", False) is not False
    ):
        gaps.append(
            "Wrong target or redirect. Confirm the authenticated target identity."
        )
    if (
        observed.get("complete") is not True
        or observed.get("offline", False) is not False
    ):
        gaps.append("Incomplete observation. Collect a full inventory.")
    if not stamp or not fresh(stamp, spec.get("maxAgeSeconds")):
        gaps.append("Refresh missing or stale target evidence.")
    sha = observed.get("digest")
    if sha is None:
        gaps.append("Missing observed artifact digest.")
    elif not re.fullmatch(SHA, sha):
        raise Invalid("Check the observed SHA-256 digest.")
    elif sha != candidate["digest"]:
        changes["artifact"] = "different package digest"
    rules = {}
    if "rules" in spec:
        key = spec["rules"]
        if metadata(local(key)) != candidate["inputs"].get(key):
            gaps.append("Rules changed. Recover the reviewed rules for this release.")
        else:
            rules = read(key)["files"]
            require(isinstance(rules, dict) and set(rules) <= set(expected))
    if expected and not actual:
        gaps.append("Missing observed files.")
    for key in sorted(expected.keys() | actual.keys()):
        if key not in actual:
            changes[key] = "missing"
        elif key not in expected:
            changes[key] = "target only"
        elif key in rules:
            rule = rules[key]
            require(
                isinstance(rule["reason"], str)
                and rule["reason"].strip()
                and rule["reason"].isprintable()
                and not PRIVATE.search(rule["reason"])
                and re.fullmatch(SHA, rule["sha256"])
                and type(rule["size"]) is int
                and rule["size"] >= 0
            )
            if actual[key] == {
                **expected[key],
                "sha256": rule["sha256"],
                "size": rule["size"],
            }:
                allowed[key] = rule["reason"]
            else:
                changes[key] = "unexpected transformation"
        elif actual[key] != expected[key]:
            changes[key] = "changed"
    status = (
        "INCOMPLETE"
        if gaps
        else "DIFFERENT"
        if changes
        else "EXPECTED"
        if allowed
        else "MATCH"
    )
    return {
        "status": status,
        "target": target,
        "observedAt": dt.datetime.fromisoformat(stamp).isoformat() if stamp else None,
        "expected": candidate["digest"],
        "observed": sha,
        "commit": candidate["commit"],
        "count": len(expected) or 1,
        "differences": changes,
        "allowed": allowed,
        "expectedFiles": expected,
        "observedFiles": actual,
        "gaps": gaps,
    }


def status(component, spec):
    state, _ = inputs(spec)
    targets = {}
    for target, config in spec.get("targets", {}).items():
        try:
            candidate = candidate_record(read(config["candidate"]), component, spec)
            result = compare(candidate, target, config, read(config["observed"]))
            result["pendingSinceRelease"] = sorted(
                key
                for key in state["inputs"].keys() | candidate["inputs"].keys()
                if state["inputs"].get(key) != candidate["inputs"].get(key)
            )
            targets[target] = result
        except (KeyError, FileNotFoundError):
            targets[target] = {
                "status": "INCOMPLETE",
                "gaps": ["Supply the target candidate and observation."],
            }
    return {**state, "targets": targets}


def verify(args, candidate, component, target, local_only=False):
    evidence = read(args.evidence)
    require(isinstance(target.get("tests", []), list))
    tests = [label(test) for test in target.get("tests", [])]
    limit = target.get("maxAgeSeconds")
    if local_only:
        result = {
            "status": "MATCH",
            "target": "local",
            "count": len(candidate["files"]) or 1,
            "gaps": [],
        }
        if evidence.get("testedOn") != "local":
            result["gaps"].append("Supply a local rehearsal result.")
    else:
        baseline = candidate_record(
            read(target["candidate"]), args.component, component
        )
        result = compare(baseline, args.target, target, read(target["observed"]))
    gaps = result["gaps"]
    sha, _, issues = inspect_artifact(
        args.artifact or component["artifact"],
        component["artifactKind"],
        candidate["files"],
    )
    gaps.extend(issues)
    if (
        sha != candidate["digest"]
        or evidence.get("digest") != sha
        or evidence.get("manifestDigest") != candidate["manifestDigest"]
        or evidence.get("component") != args.component
        or evidence.get("target") != args.target
    ):
        gaps.append(
            "Recheck this exact candidate and target. The bytes or test identity differ."
        )
    if not (type(limit) is int and limit > 0 and fresh(evidence["testedAt"], limit)):
        gaps.append("Set the target freshness window and collect current evidence.")
    if not (
        tests
        and evidence.get("complete") is True
        and evidence["testedOn"] in {"local", *component.get("targets", {})}
        and evidence.get("outcome") == "passed"
        and all(evidence["tests"].get(test) == "passed" for test in tests)
    ):
        gaps.append(
            "Repeat all required checks. Coverage is incomplete or a check failed."
        )
    scope = [CONFIG, component["inventory"]]
    if "rules" in target:
        scope.append(target["rules"])
    if any(metadata(local(key)) != candidate["inputs"].get(key) for key in scope):
        gaps.append("Candidate scope or rules changed. Review the inputs again.")
    if gaps:
        result["status"] = "INCOMPLETE"
    result.update(
        runId=label(evidence["runId"]),
        testedDigest=evidence.get("digest")
        if re.fullmatch(SHA, evidence.get("digest", ""))
        else None,
        testedOn=label(evidence["testedOn"]),
        testedAt=dt.datetime.fromisoformat(evidence["testedAt"]).isoformat(),
        requiredTests=tests,
        candidateDigest=candidate["digest"],
        candidateCommit=candidate["commit"],
        artifactDigest=sha,
    )
    return result


def run(args):
    components = read(CONFIG)["components"]
    require(
        isinstance(components, dict) and components, "Declare at least one component."
    )
    if args.mode == "status":
        keys = [args.component] if args.component else sorted(components)
        states = {label(key): status(key, components[key]) for key in keys}
        targets = [
            item for state in states.values() for item in state["targets"].values()
        ]
        counts = Counter(item["status"] for item in targets)
        pending = sum(len(state["pending"]) for state in states.values())
        gaps = [gap for state in states.values() for gap in state["gaps"]]
        verdict = "LOCAL"
        if gaps or counts["INCOMPLETE"]:
            verdict = "INCOMPLETE"
        elif counts["DIFFERENT"]:
            verdict = "DIFFERENT"
        elif pending or any(item.get("pendingSinceRelease") for item in targets):
            verdict = "PENDING"
        elif counts:
            verdict = "EXPECTED" if counts["EXPECTED"] else "MATCH"
        return {
            "status": verdict,
            "components": states,
            "count": sum(len(state["inputs"]) for state in states.values()),
            "pending": pending,
            "targets": counts,
            "gaps": gaps,
        }
    if args.mode == "manifest":
        label(args.component)
        return manifest(args, components[args.component])
    record = read(args.candidate)
    args.component = label(record["component"])
    component = components[args.component]
    candidate = candidate_record(record, args.component, component)
    if args.mode == "compare":
        observed = read(args.observed)
        target = label(observed["target"])
        if target in component.get("targets", {}):
            return compare(candidate, target, component["targets"][target], observed)
    else:
        label(args.target)
        if args.target == "local" and "local" not in component.get("targets", {}):
            return verify(
                args, candidate, component, component.get("local", {}), local_only=True
            )
        if args.target in component.get("targets", {}):
            return verify(args, candidate, component, component["targets"][args.target])
    return {
        "status": "INCOMPLETE",
        "gaps": ["Check the target against the configured environments."],
    }


def publish(report):
    cache = local(CACHE)
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="run-", dir=cache))
    report.update(runIdLocal=directory.name, report=str(directory / "report.json"))
    if report["status"] == "RECORDED":
        report["manifest"] = str(directory / "candidate.json")
    for path, data in [
        (report.get("manifest"), report.get("candidate")),
        (report["report"], report),
    ]:
        if path:
            tmp = directory / "partial"
            tmp.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
            tmp.replace(path)


def summary(report):
    print(
        f"{report['status']}  {report.get('component', '')} {report.get('target', '')}  "
        f"{report.get('count', 0)} items  {report['duration_seconds']}s"
    )
    for key, state in report.get("components", {}).items():
        print(
            f"{key}  {state['commit'] or 'unversioned'}  {len(state['pending'])} pending"
        )
        if state["pending"]:
            item = next(iter(state["pending"]))
            print(f"  {item}  {state['pending'][item]}")
        for target, result in state["targets"].items():
            print(
                f"  {target}  {result['status']}  {result.get('observedAt') or 'unknown time'}  "
                f"{len(result.get('pendingSinceRelease', []))} local changes since release"
            )
            if result.get("gaps"):
                print("   ", result["gaps"][0])
            elif result.get("differences"):
                item = next(iter(result["differences"]))
                print("   ", item, result["differences"][item])
    for key in (
        "expected",
        "observed",
        "observedAt",
        "testedOn",
        "testedDigest",
        "candidateDigest",
        "manifest",
    ):
        if key in report:
            print(key, report[key])
    if report.get("candidate"):
        print("digest", report["candidate"]["digest"])
    for key in ("differences", "allowed"):
        items = report.get(key, {})
        if items:
            first = next(iter(items))
            print(f"{len(items)} {key}  {first}  {items[first]}")
    if report.get("gaps"):
        print(report["gaps"][0])
    if report["status"] in ("DIFFERENT", "INCOMPLETE"):
        print("Review the inventory and collect fresh evidence before promotion.")
    if "report" in report:
        print("Report", report["report"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("status", "manifest", "compare", "verify"):
        command = modes.add_parser(mode, allow_abbrev=False)
        command.add_argument("--json", action="store_true")
        if mode in ("status", "manifest"):
            command.add_argument("--component", required=mode == "manifest")
        else:
            command.add_argument("--candidate", required=True)
        if mode in ("manifest", "verify"):
            command.add_argument("--artifact", required=mode == "manifest")
        if mode == "manifest":
            command.add_argument("--build")
        if mode == "compare":
            command.add_argument("--observed", required=True)
        if mode == "verify":
            command.add_argument("--target", required=True)
            command.add_argument("--evidence", required=True)
    args = parser.parse_args()
    started = time.monotonic()
    configured = False
    try:
        configured = local(CONFIG).exists()
        if configured:
            result = run(args)
        else:
            result = {
                "status": "INCOMPLETE",
                "gaps": [
                    f"Review and track {CONFIG} with the release-consistency skill. Targets are optional."
                ],
            }
        if getattr(args, "component", None):
            result["component"] = label(args.component)
    except FileNotFoundError:
        result = {
            "status": "INCOMPLETE",
            "gaps": [
                "Missing release input. Check the inventory, artifact and evidence paths."
            ],
        }
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        zipfile.BadZipFile,
        subprocess.SubprocessError,
    ) as error:
        result = {
            "status": "ERROR",
            "gaps": [
                str(error)
                if isinstance(error, Invalid)
                else "Check release paths, permissions, Git and schemaVersion 1 fields."
            ],
        }
    result.update(
        schemaVersion=1,
        mode=args.mode,
        recordedAt=dt.datetime.now(dt.UTC).isoformat(),
        duration_seconds=round(time.monotonic() - started, 3),
    )
    if result["status"] != "ERROR" and configured:
        try:
            publish(result)
        except (OSError, Invalid):
            print(
                "ERROR  Cannot save a private release report. Check .cache permissions and links.",
                file=sys.stderr,
            )
            return 2
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        summary(result)
    if result["status"] == "ERROR":
        return 2
    return int(
        args.mode in ("verify", "manifest")
        and result["status"] not in ("MATCH", "EXPECTED", "RECORDED")
    )


if __name__ == "__main__":
    sys.exit(main())
