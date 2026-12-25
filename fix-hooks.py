"""Preview or apply the slow-hook cleanup to repositories under supplied folders."""

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent / "templates/vibe_scripts"
SKIP = {
    ".git",
    ".cache",
    ".venv",
    "node_modules",
    "vendor",
    "dist",
    "build",
    ".codex",
    ".claude",
    ".agents",
}
KNOWN_QUALITY = {
    "snapshot": {
        "1d19df3c98704aec5b2fdec52406eb56b4daf41dadb1a7c7f069692ae86edaa7",
        "71148accfead454f235cd0b855020089403848c3d4db75f9e898ff346abe3d47",
    },
    "handle": {
        "58c140e347afd8ea8d2a1cd94097d424ddeb9aa530f947bb6bec7e2b55e2121a",
        "3fe1c4025121252c6e19fb9782023f0c5783ea5d0af8bb04237b49dc949a18a4",
        "0fd2b9c27d8da5b5908356cff6157733ac12b593d784c146d41f6e7c5bda1983",
    },
}
OLD_GLOBAL = "ae69bd8d05f51fa8340db3a816cf5694e7bd7dfb9067a5a80c050ee2488a820c"


def load_installer():
    spec = importlib.util.spec_from_file_location(
        "memory_install", TEMPLATES / "install-project-memory.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def repair_quality(text):
    """Refresh only reviewed function versions; preserve custom implementations."""
    current = {
        node.name: node
        for node in ast.parse(text).body
        if isinstance(node, ast.FunctionDef)
    }
    template = (TEMPLATES / "quality-hook.py").read_text()
    updated = {
        node.name: node
        for node in ast.parse(template).body
        if isinstance(node, ast.FunctionDef)
    }
    lines = text.splitlines(keepends=True)
    for name in sorted(
        KNOWN_QUALITY, key=lambda name: current[name].lineno, reverse=True
    ):
        node = current[name]
        if ast.dump(node) == ast.dump(updated[name]):
            continue
        digest = hashlib.sha256(ast.dump(node).encode()).hexdigest()
        if digest not in KNOWN_QUALITY[name]:
            raise ValueError(f"unrecognized quality {name}; custom file preserved")
        lines[node.lineno - 1 : node.end_lineno] = [
            ast.get_source_segment(template, updated[name]) + "\n"
        ]
    repaired = "".join(lines)
    if "file_stamp" not in current:
        repaired = repaired.replace(
            "QUALITY = None\n",
            "QUALITY = None\n\n\n"
            + ast.get_source_segment(template, updated["file_stamp"])
            + "\n",
            1,
        )
    ast.parse(repaired)
    return repaired


def global_policy():
    spec = importlib.util.spec_from_file_location(
        "git_policy", TEMPLATES / "git-policy.py"
    )
    policy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(policy)
    source = (TEMPLATES.parents[1] / "CodexHelper/MacOS/part1.sh").read_text()
    source = source.split("cat <<'EOF_PRE_HOOK'\n", 1)[1].split("\nEOF_PRE_HOOK", 1)[0]
    return policy.build_policy(source)


def repair_global(path):
    text = path.read_text()
    proposed = global_policy()
    if text == proposed:
        return text
    if hashlib.sha256(text.encode()).hexdigest() != OLD_GLOBAL:
        raise ValueError("unrecognized global Git blocker; custom file preserved")
    return proposed


def configurations(root):
    for provider, names in (
        ("codex", ("config.toml", "config-snippet.toml", "hooks.json")),
        ("claude", ("settings.json", "settings.local.json")),
    ):
        for name in names:
            path = root / f".{provider}" / name
            if path.exists():
                yield provider, path


def repair_config(path, root, provider, cleanup=False):
    installer = load_installer()
    original = path.read_text()
    if not cleanup and not any(
        command in original or json.dumps(command)[1:-1] in original
        for command in installer.legacy_commands(root)
        | {installer.command(provider), installer.cleanup_command(provider)}
    ):
        return original
    update_events = installer.update_hooks

    def preserve_metadata(hooks, *args, **kwargs):
        events = {key: value for key, value in hooks.items() if isinstance(value, list)}
        return {**hooks, **update_events(events, *args, **kwargs)}

    installer.update_hooks = preserve_metadata
    # Reuse the existing exact-command migration and TOML preservation checks.
    proposed = []
    installer.save = lambda _path, text: proposed.append(text)
    installer.configure(path, root, provider, install=False, cleanup=cleanup)
    text = proposed[0]
    marker = "# <<< CodexHelper imported hooks"
    if marker in original and marker not in text:
        text = text.rstrip() + "\n" + marker + "\n"
    return text


def discover(roots):
    found = set()
    for supplied in roots:
        supplied = supplied.expanduser().resolve()
        if not supplied.is_dir():
            raise ValueError(f"not a directory: {supplied}")
        for directory, children, _files in os.walk(supplied, followlinks=False):
            children[:] = sorted(
                name
                for name in children
                if name not in SKIP and not (Path(directory) / name).is_symlink()
            )
            path = Path(directory)
            if (path / ".git").exists() and any(
                (path / folder).is_dir()
                for folder in (".codex", ".claude", "vibe_scripts")
            ):
                found.add(path)
    return sorted(found)


def plan_repo(root):
    changes = {}
    for provider in ("codex", "claude"):
        runtime = root / "vibe_scripts" / provider / "quality-hook.py"
        if runtime.exists():
            changes[runtime] = repair_quality(runtime.read_text())
    for provider, path in configurations(root):
        active = path.name in {
            "config.toml",
            "config-snippet.toml",
            "settings.local.json",
        }
        if provider == "claude" and path.name == "settings.json":
            active = not (path.parent / "settings.local.json").exists()
        changes[path] = repair_config(path, root, provider, cleanup=active)
        if active:
            helper = root / "vibe_scripts" / provider / "cleanup-cache.py"
            if (
                helper.exists()
                and helper.read_text() != (TEMPLATES / "cleanup-cache.py").read_text()
            ):
                raise ValueError(
                    f"Existing cleanup script requires manual review: {helper}"
                )
            changes[helper] = (TEMPLATES / "cleanup-cache.py").read_text()
    for path in changes:
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError(f"symlink/outside path preserved: {path}")
    return {
        path: text
        for path, text in changes.items()
        if not path.exists() or path.read_text() != text
    }


def write_changes(changes, run_id):
    backups = []
    for path, text in changes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = path.with_name(path.name + ".bak.hook-cleanup." + run_id)
        if path.exists():
            shutil.copy2(path, backup)
            backups.append(str(backup))
        fd, temporary = tempfile.mkstemp(prefix=".hook-cleanup-", dir=path.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                stream.write(text)
            if path.exists():
                shutil.copymode(path, temporary)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
    return backups


def cache_candidates(root, extra, cutoff, clean_logs=True):
    """Select old diagnostic logs and explicitly requested cache paths only."""
    cache = root / ".cache"
    if cache.is_symlink():
        raise ValueError(f"symlinked cache preserved: {cache}")
    logs = cache / "ai-quality"
    if logs.is_symlink():
        raise ValueError(f"symlinked logs preserved: {logs}")
    spec = importlib.util.spec_from_file_location(
        "cache_cleanup", TEMPLATES / "cleanup-cache.py"
    )
    cleaner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cleaner)
    paths = cleaner.candidates(root, cutoff + cleaner.AGE) if clean_logs else []
    for name in extra:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError(f"expected a relative cache path: {name}")
        path = cache / relative
        if path.is_symlink() or not path.resolve().is_relative_to(cache.resolve()):
            raise ValueError(f"cache path leaves repository: {path}")
        if path.exists():
            paths.append(path)
    return sorted(
        path
        for path in set(paths)
        if not any(parent in paths for parent in path.parents)
    )


def cache_bytes(path):
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(
        child.stat().st_size
        for directory, _, files in os.walk(path, followlinks=False)
        for name in files
        if not (child := Path(directory) / name).is_symlink()
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "roots", nargs="+", type=Path, help="Repositories or parent folders to scan"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Apply the previewed cleanup, with backups"
    )
    parser.add_argument(
        "--include-global",
        action="store_true",
        help="Also remove exact legacy memory/graph hooks from user configs",
    )
    parser.add_argument(
        "--clean-caches",
        action="store_true",
        help="Apply Stop retention: diagnostic logs older than three days except newest; retain newest completed backup of each type",
    )
    parser.add_argument(
        "--remove-cache",
        action="append",
        default=[],
        metavar="RELATIVE_PATH",
        help="Also remove this explicitly selected path inside each repository's .cache",
    )
    args = parser.parse_args(argv)
    started = time.monotonic()
    run_id = str(time.time_ns())
    report = {"apply": args.apply, "repositories": [], "errors": []}
    cutoff = time.time() - 3 * 24 * 60 * 60
    try:
        roots = discover(args.roots)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    targets = [(root, False) for root in roots]
    if args.include_global:
        targets.append((Path.home(), True))
    for root, is_global in targets:
        entry = {"root": str(root), "global": is_global}
        try:
            if is_global:
                changes = {}
                blocker = root / ".codex/hooks/ai_git_blocker.py"
                if blocker.exists():
                    if blocker.is_symlink():
                        raise ValueError(f"symlink preserved: {blocker}")
                    repaired = repair_global(blocker)
                    if repaired != blocker.read_text():
                        changes[blocker] = repaired
                for provider, path in configurations(root):
                    if path.is_symlink():
                        raise ValueError(f"symlink preserved: {path}")
                    repaired = repair_config(path, root, provider)
                    if repaired != path.read_text():
                        changes[path] = repaired
            else:
                changes = plan_repo(root)
            candidates = (
                cache_candidates(root, args.remove_cache, cutoff, args.clean_caches)
                if not is_global and (args.clean_caches or args.remove_cache)
                else []
            )
            entry["cache"] = [
                {"path": str(path), "bytes": cache_bytes(path)} for path in candidates
            ]
            entry["files"] = [str(path) for path in changes]
            entry["status"] = (
                "changed"
                if args.apply and changes
                else "would_change"
                if changes
                else "unchanged"
            )
            if args.apply:
                entry["backups"] = write_changes(changes, run_id)
                for path in candidates:
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink()
            print(f"{entry['status']}: {root} ({len(changes)} files)")
            if candidates:
                print(
                    f"  cache {'removed' if args.apply else 'would remove'}: {len(candidates)} paths, {sum(item['bytes'] for item in entry['cache']) / 1024**3:.3f} GiB"
                )
        except (OSError, ValueError, TypeError, KeyError, SyntaxError) as error:
            entry["status"] = "incomplete"
            entry["error"] = str(error)
            report["errors"].append(str(root))
            print(f"incomplete: {root}: {error}", file=sys.stderr)
        report["repositories"].append(entry)
    report["duration_seconds"] = round(time.monotonic() - started, 3)
    directory = Path(__file__).resolve().parent / ".cache/hook-cleanup"
    directory.mkdir(parents=True, exist_ok=True)
    log = directory / (run_id + ".json")
    log.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"{len(targets)} targets; {len(report['errors'])} incomplete; {report['duration_seconds']}s; log: {log}"
    )
    if args.apply:
        print(
            "Start a fresh agent session in repaired repos. Manual quality commands remain available; graph refresh is explicit."
        )
    return int(bool(report["errors"]))


if __name__ == "__main__":
    sys.exit(main())
