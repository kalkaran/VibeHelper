"""Default Fallow setup, advisory lint and provider delivery."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "fallow_helper", ROOT / "templates/vibe_scripts/fallow.py"
)
FALLOW = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FALLOW)


@pytest.fixture
def project(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src/tracking.ts").write_text("export const track = 1;\n")
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "fixture", "private": True})
    )
    (tmp_path / ".gitignore").write_text("node_modules/\n.cache/\n")
    return tmp_path


def fake_binary(project, dead=None, dupes=None, code=0):
    path = project / "node_modules/.bin/fallow"
    path.parent.mkdir(parents=True, exist_ok=True)
    outputs = {
        "dead-code": dead or {"kind": "dead-code", "total_issues": 0},
        (
            "duplication"
            if (dead or {}).get("version", "").startswith("4.")
            else "dupes"
        ): dupes or {"kind": "dupes", "total_clones": 0},
    }
    path.write_text(
        f"#!{sys.executable}\nimport sys,json\nfrom pathlib import Path\nPath('calls.log').open('a').write(json.dumps(sys.argv[1:])+'\\n')\nprint(json.dumps({outputs!r}[sys.argv[1]]))\nsys.exit({code})\n"
    )
    path.chmod(0o755)
    return path


def test_v4_reports_keep_scoped_paths_and_partners(project, capsys):
    fake_binary(
        project,
        dead={
            "kind": "dead-code",
            "version": "4.1.0",
            "total_findings": 2,
            "findings": [
                {"location": {"path": "src/tracking.ts"}, "rule": "unused-file"},
                {"location": {"path": "other.ts"}, "rule": "unused-file"},
            ],
        },
        dupes={
            "kind": "duplication",
            "stats": {"clone_groups": 1},
            "findings": [
                {
                    "details": {
                        "instances": [
                            {"file": "src/tracking.ts"},
                            {"file": "partner.ts"},
                        ]
                    }
                }
            ],
        },
    )
    assert FALLOW.report(project, ["src"], False) == 0
    output = capsys.readouterr().out
    assert "unused-file" in output and "other.ts" not in output
    assert "partner.ts" in output and "duplication: reported 1" in output
    assert "1 scoped items; 2 total" in output


def test_package_free_refresh_preserves_legacy_cache(project):
    old = FALLOW.cache(project, "3.33.1") / "node_modules/.bin/fallow"
    old.parent.mkdir(parents=True)
    old.write_text("#!/bin/sh\nexit 0\n")
    old.chmod(0o755)
    assert FALLOW.install(project, False, False) == 0
    assert FALLOW.binary(project) == str(old)
    assert FALLOW.binary(project, allow_previous=False) is None


def test_scoped_reports_are_advisory_and_keep_clone_partners(project, capsys):
    fake_binary(
        project,
        code=1,
        dead={
            "kind": "dead-code",
            "total_issues": 2,
            "unused_exports": [
                {"path": "src/tracking.ts", "name": "track"},
                {"path": "unrelated.ts", "name": "other"},
            ],
        },
        dupes={
            "kind": "dupes",
            "total_clones": 1,
            "clone_groups": [
                {"instances": [{"path": "src/tracking.ts"}, {"path": "partner.ts"}]}
            ],
        },
    )
    assert FALLOW.report(project, ["src"], False) == 0
    output = capsys.readouterr().out
    assert "track" in output and "partner.ts" in output and "unrelated.ts" not in output
    assert "passed" not in output and "reported 1 scoped items" in output
    calls = [
        json.loads(line) for line in (project / "calls.log").read_text().splitlines()
    ]
    assert calls == [
        [mode, "--format", "json", "--quiet"] for mode in ["dead-code", "dupes"]
    ]
    logs = set((project / ".cache/ai-quality").glob("*.log"))
    raw = {log for log in logs if not log.name.endswith(".summary.log")}
    assert len(raw) == 2
    assert logs - raw == {log.with_suffix(".summary.log") for log in raw}
    for log in raw:
        assert str(log) in log.with_suffix(".summary.log").read_text()


@pytest.mark.parametrize(
    "code,document", [(2, {"error": "config invalid"}), (0, {"kind": "wrong"})]
)
def test_analyzer_errors_are_not_success(project, capsys, code, document):
    fake_binary(project, dead=document, code=code)
    assert FALLOW.report(project, [], True) == 2
    assert "tool_failure" in capsys.readouterr().out


def test_empty_missing_and_outside_scope(project, capsys):
    assert FALLOW.report(project, [], True) == 2
    fake_binary(project)
    assert FALLOW.report(project, ["docs"], False) == 2
    assert not (project / "calls.log").exists()
    with pytest.raises(ValueError, match="leaves repository"):
        FALLOW.report(project, ["../other"], False)
    assert "not_checked" in capsys.readouterr().out


@pytest.mark.parametrize(
    "document",
    [
        {"kind": "dupes", "stats": []},
        {"kind": "dupes", "stats": {"clone_groups": 0}, "findings": ["invalid"]},
        {"kind": "dupes", "stats": {"clone_groups": 1}, "clone_groups": ["invalid"]},
        {"kind": "dupes", "total_clones": 0, "workspace_diagnostics": ["invalid"]},
    ],
)
def test_malformed_report_is_a_tool_failure(project, capsys, document):
    fake_binary(project, dupes=document)
    assert FALLOW.report(project, [], True) == 2
    assert "tool_failure" in capsys.readouterr().out


def test_nested_source_locations_and_no_repair_instructions(project):
    item = {
        "locations": [{"path": "src/tracking.ts", "line": 2}],
        "actions": [{"command": "fix"}],
    }
    assert list(FALLOW.finding_paths(item, project)) == ["src/tracking.ts"]
    assert "actions" not in FALLOW.brief(item)


def test_source_fragment_error_words_are_findings_not_tool_errors(project, capsys):
    fake_binary(
        project,
        dupes={
            "kind": "dupes",
            "stats": {"clone_groups": 1},
            "clone_groups": [
                {
                    "instances": [
                        {
                            "file": "src/tracking.ts",
                            "fragment": "throw new Error('permission denied')",
                        }
                    ]
                }
            ],
        },
    )
    result = FALLOW.sibling("ai-quality-wrapper").run_quality(
        [FALLOW.binary(project), "dupes", "--format", "json", "--quiet"],
        label="generic-wrapper-preserved",
        cwd=project,
    )
    assert result["status"] == "tool_failure"
    assert result["execution_error"] is None
    assert FALLOW.report(project, ["src"], False) == 0
    assert "tool_failure" not in capsys.readouterr().out


def test_execution_failure_with_native_report_still_fails(project, monkeypatch, capsys):
    fake_binary(project)
    quality = FALLOW.sibling("ai-quality-wrapper")
    original_run = quality.run_quality
    original_sibling = FALLOW.sibling

    def run(*args, **kwargs):
        result = original_run(*args, **kwargs)
        result["execution_error"] = "Unable to finish logging"
        result["status"] = "tool_failure"
        return result

    monkeypatch.setattr(quality, "run_quality", run)
    monkeypatch.setattr(
        FALLOW,
        "sibling",
        lambda name: (
            quality if name == "ai-quality-wrapper" else original_sibling(name)
        ),
    )
    assert FALLOW.report(project, [], True) == 2
    assert "tool_failure" in capsys.readouterr().out


def test_install_modes_preserve_project_files(project, monkeypatch, capsys):
    (project / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    original = {p.name: p.read_bytes() for p in project.iterdir() if p.is_file()}
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command == ["node", "--version"]:
            return subprocess.CompletedProcess(command, 0, "v22.1.0\n", "")
        target = FALLOW.cache(project) / "node_modules/.bin/fallow"
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\nexit 0\n")
        target.chmod(0o755)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(FALLOW, "sources", lambda root: ["src/tracking.ts"])
    monkeypatch.setattr(FALLOW.shutil, "which", lambda name: name)
    monkeypatch.setattr(FALLOW.subprocess, "run", run)
    assert FALLOW.install(project, False, False) == 0
    assert FALLOW.install(project, True, True) == 0
    assert not calls
    assert FALLOW.install(project, True, False) == 0
    assert calls[1] == [
        "npm",
        "install",
        "--prefix",
        str(FALLOW.cache(project)),
        "--no-audit",
        "--no-fund",
        "--save-exact",
        "fallow@4.1.0",
    ]
    assert FALLOW.install(project, True, False) == 0
    assert len(calls) == 2
    assert {
        p.name: p.read_bytes() for p in project.iterdir() if p.is_file()
    } == original
    assert "analysis has not run" in capsys.readouterr().out


def test_existing_binary_nonjs_and_cache_escape(project, capsys):
    fake_binary(project)
    assert FALLOW.install(project, True, False) == 0
    (project / "src/tracking.ts").unlink()
    assert FALLOW.install(project, True, False) == 0
    assert "skipped" in capsys.readouterr().out
    (project / ".cache").symlink_to(project.parent)
    with pytest.raises(ValueError, match="cache leaves"):
        FALLOW.cache(project)


@pytest.mark.parametrize("node_version", ["v20.1.0", "invalid"])
def test_unsupported_node_does_not_install(project, monkeypatch, node_version):
    monkeypatch.setattr(FALLOW, "sources", lambda root: ["src/tracking.ts"])
    monkeypatch.setattr(FALLOW.shutil, "which", lambda name: name)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, node_version, "")

    monkeypatch.setattr(FALLOW.subprocess, "run", run)
    with pytest.raises(ValueError, match="requires Node"):
        FALLOW.install(project, True, False)
    assert calls == [["node", "--version"]]


@pytest.mark.parametrize("provider", ["CodexHelper", "ClaudeHelper"])
def test_old_verifier_is_preserved_and_reported(project, provider):
    name = provider.removesuffix("Helper").lower()
    runtime = project / f"vibe_scripts/{name}"
    runtime.mkdir(parents=True)
    verifier = runtime / "agent-verify.sh"
    verifier.write_text("#!/bin/sh\n# user-preserved old verifier\nexit 0\n")
    before = verifier.read_bytes()
    command = [
        "bash",
        str(ROOT / provider / "MacOS/part2.sh"),
        "--wire",
    ]
    if provider == "CodexHelper":
        command += ["--no-install", "--yes", "--no-fix"]
    result = subprocess.run(
        command, cwd=project, capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "preserved custom/unowned runtime" in result.stdout
    assert verifier.read_bytes() == before
    assert not (project / ".cache/vibehelper-tools").exists()


@pytest.mark.parametrize("provider", ["CodexHelper", "ClaudeHelper"])
def test_no_wire_skips_optional_install(project, provider):
    command = [
        "bash",
        str(ROOT / provider / "MacOS/part2.sh"),
    ]
    if provider == "CodexHelper":
        command += ["--no-install", "--no-wire", "--yes", "--no-fix"]
    result = subprocess.run(
        command, cwd=project, capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (project / "vibe_scripts").exists()
    assert not (project / ".cache/vibehelper-tools").exists()


@pytest.mark.parametrize("provider", ["CodexHelper", "ClaudeHelper"])
@pytest.mark.parametrize("platform", ["MacOS", "WSL"])
def test_part2_default_delivery_rerun_and_advisory_lint(
    project, tmp_path, provider, platform
):
    fake_binary(project)
    (project / "check.sh").write_text("#!/usr/bin/env bash\ntrue\n")
    home = tmp_path / "home"
    home.mkdir()
    command = [
        "bash",
        str(ROOT / provider / platform / "part2.sh"),
        "--wire",
    ]
    if provider == "CodexHelper":
        command += ["--no-install", "--yes", "--no-fix"]
    env = os.environ | {"HOME": str(home)}
    for extra in ([], ["--refresh-managed"]):
        result = subprocess.run(
            command + extra,
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    name = provider.removesuffix("Helper").lower()
    runtime = project / f"vibe_scripts/{name}"
    assert (runtime / "fallow.py").exists()
    assert (
        f"python3 vibe_scripts/{name}/fallow.py lint"
        not in (runtime / "Makefile").read_text()
    )
    result = subprocess.run(
        [str(runtime / "agent-verify.sh"), "fallow", "--files", "src"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "reported" in result.stdout

    # Normal lint uses only this session, even with other dirty sources/sessions.
    (project / "unrelated.ts").write_text("export const other = 1;\n")
    session = "fallow-default-lint-fixture"
    key = name + "-" + hashlib.sha256(session.encode()).hexdigest()[:24]
    state = project / ".cache/quality-sessions"
    state.mkdir(parents=True, exist_ok=True)
    (state / (key + ".json")).write_text(json.dumps({"paths": ["src/tracking.ts"]}))
    (state / "other-session.json").write_text(json.dumps({"paths": ["unrelated.ts"]}))
    env.update({"CODEX_THREAD_ID": session, "CLAUDE_SESSION_ID": session})
    fake_binary(
        project,
        code=1,
        dead={
            "kind": "dead-code",
            "total_issues": 2,
            "unused_exports": [
                {"path": "src/tracking.ts", "name": "track"},
                {"path": "unrelated.ts", "name": "other"},
            ],
        },
    )
    makefile = (project / f"vibe_scripts/{name}/Makefile").read_text()
    assert "fallow.py lint" not in makefile
    lint_command = [
        sys.executable,
        f"vibe_scripts/{name}/fallow.py",
        "report",
        "--files",
        "src/tracking.ts",
    ]
    result = subprocess.run(
        lint_command,
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "reported 1 scoped items" in result.stdout
    assert '"name": "other"' not in result.stdout
    fake_binary(project, code=2)
    result = subprocess.run(
        lint_command,
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    assert "tool_failure" in result.stdout

    # Unrecognized project checks remain incomplete; ordinary lint cannot run Fallow.
    (project / "package.json").write_text(json.dumps({"scripts": {"lint": "exit 7"}}))
    result = subprocess.run(
        command + ["--refresh-managed"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls_before = (project / "calls.log").read_bytes()
    lint_command = ["make", "-f", f"vibe_scripts/{name}/Makefile", "lint-all-ai"]
    result = subprocess.run(
        lint_command,
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    assert "cannot be safely scoped" in result.stdout
    assert (project / "calls.log").read_bytes() == calls_before


def test_receipt_owned_runtime_refresh_and_custom_preservation(project):
    runtime = project / "vibe_scripts/codex"
    runtime.mkdir(parents=True)
    verifier = runtime / "agent-verify.sh"
    verifier.write_text("#!/bin/sh\n# old managed verifier\n")
    receipt = project / ".cache/vibehelper-install/codex.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(
        json.dumps(
            {
                "vibe_scripts/codex/agent-verify.sh": hashlib.sha256(
                    verifier.read_bytes()
                ).hexdigest()
            }
        )
    )
    FALLOW.prepare_runtime(project, "codex", True)
    assert "old managed" in verifier.read_text()
    FALLOW.prepare_runtime(project, "codex", False)
    assert "fallow.py" in verifier.read_text()
    assert list(runtime.glob("agent-verify.sh.bak.*"))
    verifier.write_text("#!/bin/sh\n# user customization\n")
    with pytest.raises(ValueError, match="custom/unowned"):
        FALLOW.prepare_runtime(project, "codex", False)
    assert "user customization" in verifier.read_text()


def test_nonjs_install_does_not_require_runtime_upgrade(project, capsys):
    (project / "src/tracking.ts").unlink()
    runtime = project / "vibe_scripts/codex"
    runtime.mkdir(parents=True)
    verifier = runtime / "agent-verify.sh"
    verifier.write_text("custom verifier")
    assert FALLOW.install(project, True, False, "codex") == 0
    assert verifier.read_text() == "custom verifier"
    assert FALLOW.lint(project) == 0
    output = capsys.readouterr().out
    assert "not_applicable" in output and "--files" not in output


@pytest.mark.parametrize("provider", ["CodexHelper", "ClaudeHelper"])
def test_standard_rerun_refreshes_runtime_using_installers_receipt(
    project, tmp_path_factory, provider
):
    fake_binary(project)
    previous = tmp_path_factory.mktemp("previous-installer")
    platform = previous / provider / "MacOS"
    platform.mkdir(parents=True)
    shutil.copy2(ROOT / provider / "MacOS/part2.sh", platform / "part2.sh")
    shared = previous / "templates/vibe_scripts"
    shutil.copytree(ROOT / "templates/vibe_scripts", shared)
    old_verifier = shared / "agent-verify.sh"
    old_verifier.write_text(old_verifier.read_text() + "\n# Previous managed release\n")
    name = provider.removesuffix("Helper").lower()
    args = ["--wire"]
    if name == "codex":
        args += ["--no-install", "--yes", "--no-fix"]
    for installer in (previous, ROOT):
        result = subprocess.run(
            ["bash", str(installer / provider / "MacOS/part2.sh"), *args],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "custom/unowned" not in result.stdout
    runtime = project / f"vibe_scripts/{name}"
    verifier = runtime / "agent-verify.sh"
    assert (
        verifier.read_bytes()
        == (ROOT / "templates/vibe_scripts/agent-verify.sh").read_bytes()
    )
    assert list(runtime.glob("agent-verify.sh.bak.*"))
    receipt = json.loads(
        (project / f".cache/vibehelper-install/{name}.json").read_text()
    )
    assert (
        receipt[f"vibe_scripts/{name}/agent-verify.sh"]
        == hashlib.sha256(verifier.read_bytes()).hexdigest()
    )


def test_install_failure_is_advisory(project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    monkeypatch.setattr(sys, "argv", ["fallow.py", "install", "--allow-install", "1"])
    monkeypatch.setattr(FALLOW.shutil, "which", lambda name: None)
    assert FALLOW.main() == 0
    assert "unavailable: Fallow installation requires Node" in capsys.readouterr().out
    assert not (project / ".cache/vibehelper-tools").exists()


@pytest.mark.parametrize(
    "state",
    [
        None,
        "{partial",
        {"paths": [3]},
        {"paths": ["../escape"]},
        {"paths": ["docs/notes.md"]},
        {"paths": ["src/tracking.ts"]},
    ],
)
def test_default_lint_unavailable_scope_and_tool_are_explicit(
    project, monkeypatch, capsys, state
):
    monkeypatch.setattr(
        FALLOW, "__file__", str(project / "vibe_scripts/codex/fallow.py")
    )
    # Preserve imports from the canonical helper while identifying the provider.
    modules = {
        name: import_helper(name)
        for name in ("agent-check-edited", "ai-quality-wrapper")
    }
    monkeypatch.setattr(FALLOW, "sibling", modules.__getitem__)
    session = "scope-fixture"
    monkeypatch.setenv("CODEX_THREAD_ID", session)
    monkeypatch.delenv("CODEX_SESSION_ID", raising=False)
    if state is not None:
        key = "codex-" + hashlib.sha256(session.encode()).hexdigest()[:24]
        path = project / ".cache/quality-sessions" / (key + ".json")
        path.parent.mkdir(parents=True)
        path.write_text(state if isinstance(state, str) else json.dumps(state))
    assert FALLOW.lint(project) == 0
    output = capsys.readouterr().out
    assert "not_checked" in output or "unavailable" in output
    assert not (project / "calls.log").exists()


def import_helper(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "templates/vibe_scripts" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("provider", ["CodexHelper", "ClaudeHelper"])
def test_unified_default_setup_and_repo_only(project, provider):
    command = [
        "bash",
        str(ROOT / provider / "install.sh"),
        "--repo",
        str(project),
        "--repo-only",
        "--dry-run",
        "--no-humanizer",
        "--no-omniroute",
    ]
    if provider == "CodexHelper":
        command += ["--yes", "--no-fix", "--no-rtk-hook", "--no-crg-build"]
    else:
        command += [
            "--no-crg",
            "--no-graphify",
            "--no-rtk",
            "--no-context7",
            "--no-ponytail",
        ]
    result = subprocess.run(
        command, cwd=project, capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[fallow] not installed: package changes disabled" in result.stdout
    assert not (project / ".cache/vibehelper-tools").exists()
    assert not (project / "vibe_scripts").exists()


@pytest.fixture
def owned_runtime(project):
    def install(provider="codex"):
        relative = f"vibe_scripts/{provider}/fallow.py"
        wrapper = project / relative
        wrapper.parent.mkdir(parents=True)
        wrapper.write_bytes(b"# previous managed wrapper\n")
        wrapper.chmod(0o755)
        receipt = project / f".cache/vibehelper-install/{provider}.json"
        receipt.parent.mkdir(parents=True)
        receipt.write_text(
            json.dumps({relative: hashlib.sha256(wrapper.read_bytes()).hexdigest()})
        )
        return wrapper, receipt

    return install


def refresh_fallow(project, provider, *args):
    return subprocess.run(
        [
            sys.executable,
            str(ROOT / "templates/vibe_scripts/managed-install.py"),
            "fallow-refresh",
            "--provider",
            provider,
            "--root",
            str(project),
            *args,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize("provider", ["codex", "claude"])
def test_fallow_refresh_preserves_project(project, owned_runtime, provider):
    wrapper, receipt = owned_runtime(provider)
    name = wrapper.relative_to(project).as_posix()
    runtime = wrapper.parent
    hook = runtime / "quality-hook.py"
    hook.write_text("# custom policy\n")
    owned = json.loads(receipt.read_text())
    owned[hook.relative_to(project).as_posix()] = "f" * 64
    receipt.write_text(json.dumps(owned))
    previous, old_receipt = wrapper.read_bytes(), receipt.read_bytes()
    (runtime / "Makefile").write_text("custom-target:\n")
    (project / "package-lock.json").write_text("{}\n")
    protected = [
        hook,
        runtime / "Makefile",
        project / "package.json",
        project / "package-lock.json",
        project / "src/tracking.ts",
    ]
    snapshot = {p: p.read_bytes() for p in protected}

    preview = refresh_fallow(project, provider, "--dry-run")
    assert preview.returncode == 0 and "1 assets" in preview.stdout
    assert (wrapper.read_bytes(), receipt.read_bytes()) == (previous, old_receipt)
    assert list(receipt.parent.iterdir()) == [receipt]
    result = refresh_fallow(project, provider)
    assert result.returncode == 0, result.stderr
    (backup,) = receipt.parent.glob(f"fallow-backup-{provider}-*")
    assert (backup / "files" / name).read_bytes() == previous
    assert (backup / "receipt.json").read_bytes() == old_receipt
    assert wrapper.read_bytes() == Path(FALLOW.__file__).read_bytes()
    assert wrapper.stat().st_mode & 0o777 == 0o755
    assert json.loads(receipt.read_text()) == owned | {
        name: hashlib.sha256(wrapper.read_bytes()).hexdigest()
    }
    timestamps = (wrapper.stat().st_mtime_ns, receipt.stat().st_mtime_ns)
    repeat = refresh_fallow(project, provider)
    assert repeat.returncode == 0 and "already current" in repeat.stdout
    assert (wrapper.stat().st_mtime_ns, receipt.stat().st_mtime_ns) == timestamps
    assert list(receipt.parent.glob(f"fallow-backup-{provider}-*")) == [backup]
    assert {p: p.read_bytes() for p in protected} == snapshot


@pytest.mark.parametrize(
    "state", ["missing", "no receipt", "unowned", "modified", "symlink", "active"]
)
def test_fallow_refresh_requires_owned_file(project, owned_runtime, state):
    wrapper, receipt = owned_runtime()
    if state == "missing":
        wrapper.unlink()
    elif state == "no receipt":
        receipt.unlink()
    elif state == "unowned":
        receipt.write_text("{}")
    elif state == "modified":
        wrapper.write_bytes(b"custom\n")
    elif state == "symlink":
        wrapper.unlink()
        wrapper.symlink_to(project / "src/tracking.ts")
    else:
        (receipt.parent / "codex.lock").mkdir()
    before = {p: p.read_bytes() if p.exists() else None for p in (wrapper, receipt)}
    result = refresh_fallow(project, "codex")
    assert result.returncode != 0
    assert {p: p.read_bytes() if p.exists() else None for p in before} == before
    assert not list(receipt.parent.glob("*-backup-*"))


def test_fallow_refresh_rolls_back(project, owned_runtime, monkeypatch):
    wrapper, receipt = owned_runtime()
    spec = importlib.util.spec_from_file_location(
        "managed_install", ROOT / "templates/vibe_scripts/managed-install.py"
    )
    manager = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manager)
    before = wrapper.read_bytes(), receipt.read_bytes()
    write = Path.write_text

    def fail_receipt(path, *args, **kwargs):
        if path == receipt:
            assert wrapper.read_bytes() == Path(FALLOW.__file__).read_bytes()
            raise OSError("receipt write interrupted")
        return write(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_receipt)
    with pytest.raises(OSError, match="receipt write interrupted"):
        manager.install_usage_tracker(project, "codex", fallow=True)
    assert (wrapper.read_bytes(), receipt.read_bytes()) == before


@pytest.mark.parametrize("provider", ["codex", "claude"])
@pytest.mark.parametrize("version", [FALLOW.PREVIOUS_VERSION, FALLOW.VERSION])
@pytest.mark.parametrize("delivery", ["installed", "refreshed", "template"])
def test_live_fallow_reports_preserve_sources_and_config(
    project, provider, version, delivery
):
    fixture = ROOT / ".cache/fallow-test"
    executable = fixture / version / "node_modules/.bin/fallow"
    if not executable.is_file():
        legacy = fixture / "node_modules/.bin/fallow"
        if (
            not legacy.is_file()
            or f"fallow {version}"
            not in subprocess.check_output(
                [legacy, "--version"], text=True
            ).splitlines()
        ):
            pytest.skip(f"Optional real Fallow {version} fixture is unavailable")
        executable = legacy
    assert (
        f"fallow {version}"
        in subprocess.check_output([executable, "--version"], text=True).splitlines()
    )
    tool_root = (
        FALLOW.cache(project, version)
        if version == FALLOW.PREVIOUS_VERSION
        else project
    )
    local = tool_root / "node_modules/.bin/fallow"
    local.parent.mkdir(parents=True)
    local.symlink_to(executable.resolve())
    relative = Path("vibe_scripts") / provider
    runtime = project / relative
    runtime.mkdir(parents=True)
    source = ROOT / ("templates/vibe_scripts" if delivery == "template" else relative)
    if delivery != "template" and not (source / "fallow.py").is_file():
        pytest.skip(f"Install the {provider} helper to test its delivered runtime")
    for name in (
        "fallow.py",
        "agent-verify.sh",
        "agent-check-edited.py",
        "ai-quality-wrapper.py",
    ):
        shutil.copy2(source / name, runtime / name)
    if delivery == "refreshed":
        receipt = Path(".cache/vibehelper-install") / f"{provider}.json"
        copied_receipt = project / receipt
        copied_receipt.parent.mkdir(parents=True)
        shutil.copy2(ROOT / receipt, copied_receipt)
        wrapper = runtime / "fallow.py"
        template = Path(FALLOW.__file__).read_bytes()
        if wrapper.read_bytes() == template:
            # Exercise an actual owned upgrade even after the host has upgraded.
            name = (relative / "fallow.py").as_posix()
            owned = json.loads(copied_receipt.read_text())
            assert owned[name] == hashlib.sha256(template).hexdigest()
            wrapper.write_bytes(template + b"\n# Previous fixture revision\n")
            owned[name] = hashlib.sha256(wrapper.read_bytes()).hexdigest()
            copied_receipt.write_text(json.dumps(owned))
        result = refresh_fallow(project, provider)
        assert result.returncode == 0, result.stderr
        assert "Fallow refreshed" in result.stdout
        assert wrapper.read_bytes() == template
    command = [str(runtime / "agent-verify.sh"), "fallow", "--files", "src/tracking.ts"]
    (project / "package-lock.json").write_text("{}\n")
    (project / ".fallowrc.json").write_text(json.dumps({"entry": ["src/index.ts"]}))
    (project / "src/index.ts").write_text(
        "import {used} from './tracking'; console.log(used(3));\n"
    )

    def report(expected_exit=0):
        paths = [
            *project.glob("src/*"),
            project / ".fallowrc.json",
            project / "package.json",
            project / "package-lock.json",
        ]
        before = {p: p.read_bytes() for p in paths}
        result = subprocess.run(
            command,
            cwd=project,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == expected_exit, result.stdout + result.stderr
        assert {p: p.read_bytes() for p in before} == before
        return result.stdout

    (project / "src/tracking.ts").write_text(
        "export function used(input: number) { return input + 1; }\n"
    )
    assert report().count("reported 0 scoped items") == 2
    body = (
        "export function used(input: number) {\n"
        + "\n".join(f"  input += {n};" for n in range(16))
        + "\n  return input;\n}\n"
    )
    (project / "src/tracking.ts").write_text(body + "export const unused = 1;\n")
    (project / "src/other.ts").write_text(body)
    output = report()
    assert "unused" in output and "clone_groups" in output

    local.unlink()
    fake_binary(project, dead={"kind": "wrong"})
    assert "tool_failure" in report(expected_exit=2)
    fake_binary(project, code=2)
    assert "tool_failure" in report(expected_exit=2)
