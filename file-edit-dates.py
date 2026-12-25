"""Report filesystem modification dates without changing files."""

import argparse
import json
import os
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "List filesystem modification times, newest first, in local time. "
            "With no paths, list tracked and non-ignored untracked files in the "
            "current Git directory. Symlink dates describe the link itself."
        )
    )
    parser.add_argument("files", nargs="*", type=Path, help="files to inspect")
    paths = parser.parse_args().files
    if not paths:
        try:
            listed = subprocess.run(
                ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                capture_output=True,
                check=True,
            )
        except (OSError, subprocess.CalledProcessError) as error:
            print(
                f"Cannot list project files: {error}. Run inside a Git worktree "
                "or supply file paths explicitly.",
                file=sys.stderr,
            )
            return 2
        paths = [Path(os.fsdecode(name)) for name in listed.stdout.split(b"\0") if name]

    rows = []
    failed = False
    for path in set(paths):
        try:
            info = path.lstat()
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise ValueError("expected a file or symlink, not a directory/device")
            modified = datetime.fromtimestamp(info.st_mtime).astimezone()
            rows.append(
                (info.st_mtime_ns, str(path), modified.isoformat(timespec="seconds"))
            )
        except (OSError, ValueError, OverflowError) as error:
            print(f"Cannot inspect {str(path)!r}: {error}", file=sys.stderr)
            failed = True

    print("MODIFIED (local time)\tFILE")
    for _, name, modified in sorted(rows, key=lambda row: (-row[0], row[1])):
        print(f"{modified}\t{json.dumps(name)}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
