"""Offline release evidence for disposable projects with different environments."""

import concurrent.futures
import hashlib
import importlib.util
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fixtures.release import (
    CONFIG,
    commit,
    git,
    local_package,
    observe,
    put,
    setup_web,
    timestamp,
    web_config,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "templates/vibe_scripts/release.py"


def release(*args, code=0):
    result = subprocess.run(
        [sys.executable, SCRIPT, *args, "--json"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == code, result.stdout + result.stderr
    report = json.loads(result.stdout)
    if "report" in report:
        path = Path(report["report"])
        assert report == json.loads(path.read_text())
        assert path.parent.stat().st_mode & 0o077 == 0
    return report


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    put(".gitignore", ".cache/\ndist/\nrecords/\n")


def manifest(*args, code=0):
    return release(
        "manifest", "--component", "web", "--artifact", "dist/web", *args, code=code
    )


def compare(record, observed):
    put("records/installed.json", observed)
    return release(
        "compare",
        "--candidate",
        record["manifest"],
        "--observed",
        "records/installed.json",
    )


def evidence(record, target="production"):
    candidate = record["candidate"]
    return {
        "schemaVersion": 1,
        "target": target,
        "testedOn": "local",
        "outcome": "passed",
        "complete": True,
        "runId": "run-42",
        "testedAt": timestamp(),
        "component": candidate["component"],
        "digest": candidate["digest"],
        "manifestDigest": candidate["manifestDigest"],
        "tests": {"signup": "passed", "install": "passed"},
    }


def verify(record, run, code=0):
    put("records/run.json", run)
    return release(
        "verify",
        "--candidate",
        record["manifest"],
        "--target",
        run["target"],
        "--evidence",
        "records/run.json",
        code=code,
    )


def test_no_configuration_or_commit():
    assert CONFIG in release("status")["gaps"][0]
    assert not Path(".cache").exists()
    put(CONFIG, local_package())
    put("release/files.txt", "")
    report = release("status")
    assert report["status"] == "INCOMPLETE"
    assert report["components"]["cli"]["commit"] is None
    assert "Empty inventory" in str(report["gaps"])


def test_local_files_without_targets_or_rehearsal():
    setup_web(web_config(production=False))
    result = release("status")
    assert result["status"] == "LOCAL"
    assert result["components"]["web"]["targets"] == {}
    record = manifest()
    assert record["status"] == "RECORDED"
    assert record["candidate"]["targetDigests"] == {}
    assert compare(record, observe())["status"] == "INCOMPLETE"


def test_production_only_local_ahead_and_omitted_dependency():
    setup_web()
    record = manifest()
    put("records/production.json", record["candidate"])
    put("records/installed.json", observe())
    put("web/index.html", '<script src="/assets/new.js?v=3"></script>')
    put("web/signup.css", "v2")
    state = release("status")["components"]["web"]
    assert list(state["targets"]) == ["production"]
    live = state["targets"]["production"]
    assert live["status"] == "MATCH"
    assert set(live["pendingSinceRelease"]) == {"web/signup.css", "web/index.html"}
    assert "index.html requires omitted assets/new.js" in state["gaps"]
    assert "manifest" not in manifest(code=1)
    assert verify(record, evidence(record))["testedOn"] == "local"
    observed = observe()
    observed["files"]["signup.css"] = dict(
        observed["files"]["signup.css"], sha256="d" * 64
    )
    put("records/installed.json", observed)
    state = release("status")["components"]["web"]
    live = state["targets"]["production"]
    assert (
        len(
            {
                live["expectedFiles"]["signup.css"]["sha256"],
                live["observedFiles"]["signup.css"]["sha256"],
                state["inputs"]["web/signup.css"]["sha256"],
            }
        )
        == 3
    )
    assert live["differences"] == {"signup.css": "changed"}


def test_two_targets_keep_distinct_baselines_and_rules():
    config = web_config()
    config["components"]["web"]["targets"]["test"] = {
        "identity": "sandbox",
        "candidate": "records/next.json",
        "observed": "records/test.json",
        "rules": "release/test.json",
    }
    put(
        "release/test.json",
        {
            "schemaVersion": 1,
            "files": {
                "signup.css": {
                    "sha256": "a" * 64,
                    "size": 10,
                    "reason": "Capture mail in rehearsal",
                }
            },
        },
    )
    setup_web(config)
    stable = manifest()
    put("records/production.json", stable["candidate"])
    put("records/installed.json", observe())
    for base in ("web", "dist/web"):
        put(f"{base}/signup.css", "v2")
    commit()
    next_release = manifest()
    put("records/next.json", next_release["candidate"])
    observed = observe("test")
    observed["identity"] = "sandbox"
    observed["files"]["signup.css"] = dict(
        observed["files"]["signup.css"], sha256="a" * 64, size=10
    )
    put("records/test.json", observed)
    targets = release("status")["components"]["web"]["targets"]
    assert targets["production"]["status"] == "MATCH"
    assert targets["test"]["status"] == "EXPECTED"
    assert targets["production"]["commit"] != targets["test"]["commit"]
    observed["files"]["index.html"] = dict(
        observed["files"]["index.html"], sha256="c" * 64
    )
    result = compare(next_release, observed)
    assert result["status"] == "DIFFERENT"
    assert result["allowed"]["signup.css"] == "Capture mail in rehearsal"
    assert result["differences"] == {"index.html": "changed"}


def test_observation_examples_and_rollback():
    setup_web()
    record = manifest()
    put("records/production.json", record["candidate"])
    installed = observe()
    assert compare(record, installed)["status"] == "MATCH"
    assert compare(record, installed | {"digest": "b" * 64})["status"] == "DIFFERENT"
    assert compare(record, installed | {"complete": False})["status"] == "INCOMPLETE"
    for changes in (
        {"identity": "elsewhere"},
        {"redirected": True},
        {"offline": True},
        {"files": {}},
        {"observedAt": "2020-01-01T00:00:00Z"},
        {"target": "other"},
    ):
        assert compare(record, observe() | changes)["status"] == "INCOMPLETE"
    observed = observe()
    observed["files"]["live.css"] = observed["files"].pop("signup.css")
    assert compare(record, observed)["differences"] == {
        "live.css": "target only",
        "signup.css": "missing",
    }
    assert compare(record, observe())["status"] == "MATCH"
    assert (
        json.loads(Path("records/production.json").read_text()) == record["candidate"]
    )
    for change in (
        {"complete": False},
        {"outcome": "failed"},
        {"testedOn": "missing"},
        {"tests": {"signup": "skipped"}},
        {"tests": {"signup": "failed"}},
        {"testedAt": "2020-01-01T00:00:00Z"},
        {"manifestDigest": "0" * 64},
    ):
        assert (
            verify(record, evidence(record) | change, code=1)["status"] == "INCOMPLETE"
        )
    put(record["manifest"], record["candidate"] | {"commit": "a" * 40})
    assert verify(record, evidence(record), code=2)["status"] == "ERROR"


def test_target_settings_and_private_values():
    setup_web()
    record = manifest()
    put("records/production.json", record["candidate"])
    config = web_config()
    spec = config["components"]["web"]["targets"]["production"]
    spec["identity"] = "elsewhere"
    put(CONFIG, config)
    observed = observe() | {"identity": "elsewhere"}
    assert compare(record, observed)["status"] == "INCOMPLETE"
    spec["tests"] = ["sk-abcdefghijklmnop"]
    put(CONFIG, config)
    report = verify(record, evidence(record) | {"complete": False}, code=2)
    assert "sk-abcdefghijklmnop" not in str(report)


def test_interrupted_publication_has_no_success_report(monkeypatch):
    loader = importlib.util.spec_from_file_location("release", SCRIPT)
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    original = Path.replace

    def interrupt(self, path):
        if Path(path).name == "candidate.json":
            raise KeyboardInterrupt
        return original(self, path)

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt):
        module.publish({"status": "RECORDED", "candidate": {}})
    assert not list(Path(".cache").rglob("report.json"))


def test_local_package_rebuild_needs_new_evidence():
    put(CONFIG, local_package())
    put("release/files.txt", "source.txt")
    put("cli/source.txt", "input")
    commit()
    state = release("status")
    assert state["status"] == "LOCAL" and state["components"]["cli"]["targets"] == {}
    Path("dist").mkdir()
    artifact = Path("dist/app.zip")
    command = ("manifest", "--component", "cli", "--artifact", str(artifact))
    for content in ("one", "two"):
        with zipfile.ZipFile(artifact, "w") as archive:
            archive.writestr("app.txt", content)
        missing = release(*command, code=1)
        assert "manifest" not in missing
        put(
            "records/build.json",
            {
                "schemaVersion": 1,
                "commit": git("rev-parse", "HEAD"),
                "buildId": content,
                "builderRevision": "a" * 40,
                "digest": hashlib.sha256(artifact.read_bytes()).hexdigest(),
            },
        )
        record = release(*command, "--build", "records/build.json")
        if content == "one":
            previous, old_tests = record, evidence(record, "local")
            assert verify(record, old_tests)["status"] == "MATCH"
        else:
            assert verify(previous, old_tests, 1)["status"] == "INCOMPLETE"
            assert verify(record, old_tests, 1)["status"] == "INCOMPLETE"
            assert verify(record, evidence(record, "local"))["target"] == "local"
    with zipfile.ZipFile(artifact, "w") as archive:
        archive.writestr("../outside", "private")
    assert release(*command, code=2)["status"] == "ERROR"


def test_ignored_shared_input_and_parallel_runs():
    config = web_config(production=False)
    spec = config["components"]["web"]
    spec["sharedInputs"].append("dist/builder")
    config["components"]["other"] = dict(spec, inventory="not-present")
    setup_web(config)
    put("dist/builder", "uncommitted")
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        first, second = pool.map(
            lambda _: release("status", "--component", "web"), range(2)
        )
    assert first["report"] != second["report"]
    assert first["components"]["web"]["pending"] == {
        "dist/builder": "untracked or ignored"
    }
    assert "manifest" not in manifest(code=1)


@pytest.mark.parametrize(
    "entry",
    [
        "../private",
        "/absolute",
        ".env",
        "private.key",
        "A\na",
        "link",
        "sk-abcdefghijklmnop",
    ],
)
def test_unsafe_inventory_and_redaction(entry):
    setup_web()
    put("release/files.txt", entry)
    Path("web/link").symlink_to("../release/build.txt")
    result = release("status", code=2)
    assert result["status"] == "ERROR" and "sk-abcdefghijklmnop" not in str(result)
