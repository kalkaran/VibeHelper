"""Merge freshly reviewed literal pathspecs with unchanged, pending work."""

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def paths(root):
    current = root / "git-add.txt"
    history = root / "notes/git-add-history"
    if current.is_symlink() or history.resolve() != history:
        raise ValueError("Manifest and history must remain inside the project")
    return current, history


def atomic_write(path, content):
    descriptor, temporary = tempfile.mkstemp(prefix=".git-add-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_manifest(root, content, *, reviewed=None):
    current, history = paths(root.resolve())
    history.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S-%fZ")
    if current.exists():
        with (history / f"{stamp}-previous.txt").open("xb") as stream:
            stream.write(current.read_bytes())
    destination = history / f"{stamp}.txt"
    with destination.open("xb") as stream:
        stream.write(content)
    if reviewed is not None:
        atomic_write(history / "reviewed.json", json.dumps(reviewed).encode())
    atomic_write(current, content)
    return destination


def literal(name):
    value = ":(top,literal)" + os.fsdecode(name)
    escapes = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
    if any(c in value for c in escapes):
        return '"' + "".join(escapes.get(c, c) for c in value) + '"'
    return value


def pending_files(root, wanted):
    # Generate literal keys from Git's names. Never interpret input as a glob.
    command = ["git", "--no-optional-locks", "-C", str(root)]
    if subprocess.check_output([*command, "rev-parse", "--show-prefix"]) != b"\n":
        raise ValueError("Run from the repository root")
    status = subprocess.check_output(
        [
            *command,
            "status",
            "--porcelain=v2",
            "-z",
            "--no-renames",
            "--untracked-files=all",
        ]
    )
    pending = {}
    for row in status.split(b"\0"):
        deleted = False
        if row.startswith(b"? "):
            name = row[2:]
        elif row.startswith(b"1 "):
            _, change, sub, _, _, _, _, _, name = row.split(b" ", 8)
            if change[1:] == b"." or sub != b"N...":
                continue
            deleted = change[1:] == b"D"
        else:
            continue
        key = literal(name)
        if (
            key not in wanted
            or name
            in {b"git-add.txt", b"notes/queries.md", b"notes/conversation-log.md"}
            or name.startswith(b"notes/git-add-history/")
        ):
            continue
        path = root / os.fsdecode(name)
        if path.parent.resolve() != path.parent or name.endswith(b"/"):
            continue
        # The porcelain record binds the review to the HEAD and index versions.
        signature = hashlib.sha256(row + b"\0")
        if path.is_symlink():
            signature.update(b"link:" + os.fsencode(os.readlink(path)))
        elif path.is_file():
            signature.update(
                b"executable:" if path.stat().st_mode & 0o111 else b"file:"
            )
            with path.open("rb") as stream:
                signature.update(hashlib.file_digest(stream, "sha256").digest())
        elif not deleted or path.exists():
            continue
        pending[key] = signature.hexdigest()
    return pending


def entries(content):
    return [
        os.fsdecode(line.removesuffix(b"\r")) for line in content.split(b"\n") if line
    ]


def update(root, content, check=False):
    root = root.resolve()
    current, history = paths(root)
    state = history / "reviewed.json"
    if state.is_symlink():
        raise ValueError("Review metadata is a symlink")
    if check and (not current.is_file() or not state.is_file()):
        raise ValueError(
            "No saved review. Review the pending diffs and save the list first."
        )
    history.mkdir(parents=True, exist_ok=True)
    # Both providers can finish reviews at the same time.
    lock = os.open(history, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = current.read_bytes() if current.exists() else b""
        old = set(entries(saved))
        prior = json.loads(state.read_bytes()) if state.exists() else {}
        if not isinstance(prior, dict):
            raise TypeError("Invalid review metadata")
        new = set(entries(content))
        pending = pending_files(root, new.union(old, prior))
        if new - pending.keys():
            raise ValueError(
                "Expected changed, literal file paths. Check the reviewed input against git status."
            )
        kept = {key for key in old if key in pending and prior.get(key) == pending[key]}
        selected = kept | new
        stale = pending.keys() - selected
        for key in sorted(old - pending.keys()):
            print(f"No longer a pending literal file: {key}", file=sys.stderr)
        for key in sorted(stale):
            print(f"Review again: {key}", file=sys.stderr)
        data = b"".join(os.fsencode(key) + b"\n" for key in sorted(selected))
        if check:
            if saved != data or {k for k, v in prior.items() if v} != kept:
                raise ValueError(
                    "Selection changed. Reconcile the saved review before staging."
                )
            print(f"Current review matches {len(selected)} pending files.")
            return
        reviewed = {key: pending[key] if key in selected else None for key in pending}
        snapshot = write_manifest(root, data, reviewed=reviewed)
        print(
            f"Updated git-add.txt: {len(selected)} files, {len(kept - new)} carried forward, {len(stale)} need review. History: {snapshot}"
        )
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check the current review without updating files",
    )
    args = parser.parse_args()
    try:
        update(args.root, b"" if args.check else sys.stdin.buffer.read(), args.check)
    except (OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Manifest review failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
