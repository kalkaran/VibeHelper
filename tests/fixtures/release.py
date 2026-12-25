"""Synthetic release inputs shared by the CLI and provider installer tests."""

import datetime as dt
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

CONFIG = ".vibehelper/release.json"


def put(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def commit():
    git("add", CONFIG, "release", "web" if Path("web").exists() else "cli")
    git(
        "-c",
        "user.name=Tester",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "snapshot",
    )


def web_config(*, production: bool = True) -> dict:
    config = {
        "schemaVersion": 1,
        "components": {
            "web": {
                "artifactKind": "files",
                "root": "web",
                "inventory": "release/files.txt",
                "sharedInputs": ["release/build.txt"],
                "artifact": "dist/web",
            }
        },
    }
    if production:
        config["components"]["web"]["targets"] = {
            "production": {
                "candidate": "records/production.json",
                "observed": "records/installed.json",
                "identity": "public",
                "tests": ["signup"],
                "maxAgeSeconds": 3600,
            }
        }
    return config


def local_package() -> dict:
    return {
        "schemaVersion": 1,
        "components": {
            "cli": {
                "artifactKind": "package",
                "root": "cli",
                "inventory": "release/files.txt",
                "artifact": "dist/app.zip",
                "local": {"tests": ["install"], "maxAgeSeconds": 3600},
            }
        },
    }


def setup_web(config=None):
    put(CONFIG, config or web_config())
    put("web/index.html", '<link rel="stylesheet" href="signup.css">')
    put("web/signup.css", "v1")
    put("release/files.txt", "index.html\nsignup.css\n")
    put("release/build.txt", "versioned")
    commit()
    shutil.copytree("web", "dist/web")


def timestamp():
    return dt.datetime.now(dt.UTC).isoformat()


def observe(target="production"):
    # Collect independently, so a bug in the manifest cannot also populate the observation.
    files = {}
    for path in Path("dist/web").iterdir():
        data = path.read_bytes()
        files[path.name] = {
            "type": "file",
            "size": len(data),
            "executable": bool(path.stat().st_mode & 0o111),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    payload = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return {
        "schemaVersion": 1,
        "target": target,
        "component": "web",
        "identity": "public",
        "complete": True,
        "observedAt": timestamp(),
        "digest": hashlib.sha256(payload).hexdigest(),
        "files": files,
    }
