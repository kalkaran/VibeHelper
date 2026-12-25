"""Model-facing reports preserve evidence without replaying console output."""

import json
import subprocess
import sys

import pytest
from test_quality_delivery import TEMPLATES, WRAPPER, command


def test_pytest_failure_extracts_diagnosis_and_keeps_complete_log(tmp_path):
    output = "===== FAILURES =====\n___ test_browser ___\nprogress noise\nE AssertionError: expected visible, got hidden\ntests/browser.py:42: AssertionError\nFAILED tests/browser.py::test_browser - AssertionError\n1 failed, 4 passed\n"
    value = command(tmp_path, f"print({output!r}); raise SystemExit(1)")
    shown = WRAPPER.render_result(value)
    assert "expected visible, got hidden" in shown
    assert "tests/browser.py:42" in shown and "log:5:" in shown
    assert "=====" not in shown and "progress noise" not in shown
    assert value["returncode"] == 1
    from pathlib import Path

    assert output in Path(value["log"]).read_text()


def test_unknown_and_excessive_output_are_flagged_not_truncated(tmp_path):
    value = command(tmp_path, "print('unrecognized chatter'); raise SystemExit(1)")
    assert "UNPARSED FAILURE" in WRAPPER.render_result(value)
    assert "unrecognized chatter" not in WRAPPER.render_result(value)
    text = "\n".join(f"file.py:{n}: error: issue {n}" for n in range(100))
    records = WRAPPER.parse_text_diagnostics(text, 1)
    assert len(records) == 100
    shown = WRAPPER.render_result(WRAPPER.result("findings", "large", records))
    assert "REVIEW NEEDED" in shown and "issue 99" not in shown
    assert "chars omitted" not in shown and "output lines omitted" not in shown


def test_success_notice_has_counts_without_chatter(tmp_path):
    value = command(tmp_path, "print('banner chatter'); print('12 passed in 1.2s')")
    shown = WRAPPER.render_result(value)
    assert "passed" in shown and "12 passed" in shown
    assert "banner chatter" not in shown
    assert WRAPPER.parse_text_diagnostics("All checks passed!", 0) == ["PASS"]
    assert "UNPARSED" not in str(
        WRAPPER.parse_text_diagnostics("3 files left unchanged", 0)
    )


def test_rtk_success_uses_original_counts_when_filter_format_is_unknown(monkeypatch):
    calls = []
    monkeypatch.setattr(WRAPPER.shutil, "which", lambda _: "/usr/bin/rtk")

    def filtered(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "unfamiliar RTK banner", "")

    monkeypatch.setattr(WRAPPER.subprocess, "run", filtered)
    lines, error = WRAPPER.adapter_summary(
        "rtk:ruff-check", "All checks passed!", 0, 20
    )
    assert calls == [["/usr/bin/rtk", "pipe", "--filter", "ruff-check"]]
    assert lines == ["PASS"] and error is None


def test_requested_log_context_is_only_twenty_one_lines(tmp_path):
    log = tmp_path / "failure.log"
    log.write_text("\n".join(f"entry {n}" for n in range(1, 101)))
    result = subprocess.run(
        [
            sys.executable,
            str(TEMPLATES / "ai-quality-wrapper.py"),
            "--label",
            "context",
            "--report-log",
            str(log),
            "--context-line",
            "50",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.splitlines() == [f"{n}: entry {n}" for n in range(40, 61)]


def test_native_diagnostics_are_not_silently_dropped():
    rows = [f"source.py:{n}: [error] failure" for n in range(100)]
    result = WRAPPER.render_native("100 errors", rows, [], 10)
    assert len(result) == 101 and rows[-1] in result


def test_stage_success_does_not_override_failed_exit(tmp_path):
    value = command(tmp_path, "print('PROBE_PASS: startup'); raise SystemExit(3)")
    assert value["returncode"] == 3 and value["status"] != "passed"
    assert "PASS: PROBE_PASS: startup" in str(value["summary"])


def test_capture_entrypoint_preserves_failure(tmp_path):
    import shutil

    scripts = tmp_path / "vibe_scripts" / "codex"
    scripts.mkdir(parents=True)
    receipt = tmp_path / ".cache/quality-tests/codex.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text('{"token": "existing"}')
    for name in ("agent-verify.sh", "ai-quality-wrapper.py"):
        shutil.copy2(TEMPLATES / name, scripts / name)
    result = subprocess.run(
        [
            "bash",
            str(scripts / "agent-verify.sh"),
            "capture",
            "--label",
            "test-probe",
            "--",
            sys.executable,
            "-c",
            "print('RuntimeError: probe failed'); raise SystemExit(7)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 7
    assert receipt.read_text() == '{"token": "existing"}'
    assert "probe failed" in result.stdout
    assert list((tmp_path / ".cache/ai-quality").glob("*.log"))


def test_indented_unknown_output_is_flagged():
    assert (
        "UNPARSED OUTPUT"
        in WRAPPER.parse_text_diagnostics("  unexpected tool response", 0)[0]
    )


def test_capture_policy_timeout_preserves_evidence(tmp_path, monkeypatch, capsys):
    policy = tmp_path / ".codex/hooks/pre_tool_use_policy.py"
    policy.parent.mkdir(parents=True)
    policy.write_text("pass\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("VIBEHELPER_CAPTURE", "1")
    monkeypatch.setattr(
        sys, "argv", ["wrapper", "--label", "probe", "--", "echo", "ok"]
    )

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("policy", 30, output=b"partial evidence")

    monkeypatch.setattr(WRAPPER.subprocess, "run", timeout)
    assert WRAPPER.main() == 2
    shown = capsys.readouterr().out
    assert "TimeoutExpired" in shown and "Traceback" not in shown
    log = next((tmp_path / ".cache/ai-quality").glob("*-capture-policy.log"))
    assert "partial evidence" in log.read_text()


def test_passed_child_notices_survive_aggregation(tmp_path, monkeypatch):
    from test_quality_delivery import CHECKER

    (tmp_path / "demo.py").write_text("pass\n")
    monkeypatch.setattr(
        CHECKER,
        "plan_checks",
        lambda *_args: (
            [(tmp_path, ("fixture", ["unused"], False, 20, "generic"))],
            [],
            {"demo.py": "required checks planned"},
        ),
    )
    monkeypatch.setattr(
        CHECKER.QUALITY,
        "run_quality",
        lambda *_args, **_kwargs: WRAPPER.result(
            "passed",
            "fixture",
            ["UNPARSED OUTPUT: inspect log:2", "2 warnings"],
        ),
    )
    value = CHECKER.check_files(tmp_path, ["demo.py"])
    shown = WRAPPER.render_result(value)
    assert value["status"] == "passed"
    assert "UNPARSED OUTPUT" in shown and "2 warnings" in shown


def test_native_failure_identifies_log_document_start(tmp_path):
    report = {
        "comments": [
            {
                "file": "app.sh",
                "line": 7,
                "column": 2,
                "level": "error",
                "code": 2086,
                "message": "Quote variable",
            }
        ]
    }
    value = command(
        tmp_path,
        f"print({json.dumps(report)!r}); raise SystemExit(1)",
        adapter="native:shellcheck-json1",
    )
    assert any(
        "log:2 (JSON output starts): app.sh:7:2" in row for row in value["summary"]
    )


def test_unknown_residue_counts_and_plain_errors_are_preserved():
    result = WRAPPER.parse_text_diagnostics(
        "Error: boom\n=== 1 failed in 0.2s ===\nunfamiliar reason", 1
    )
    assert any("Error: boom" in row for row in result)
    assert any("1 failed" in row for row in result)
    assert any("UNPARSED FAILURE" in row and "log:4" in row for row in result)
    assert (
        "UNPARSED OUTPUT" in WRAPPER.parse_text_diagnostics("unfamiliar output", 0)[0]
    )


def test_complete_parsed_sidecar_survives_display_budget(tmp_path):
    from pathlib import Path

    output = "\n".join(f"source.py:{n}: error: issue {n}" for n in range(100))
    value = command(tmp_path, f"print({output!r}); raise SystemExit(1)")
    assert "REVIEW NEEDED" in WRAPPER.render_result(value)
    saved = json.loads(Path(value["evidence"]).read_text())
    assert any("issue 99" in row for row in saved["summary"])


def test_huge_context_record_is_flagged_without_a_partial_dump(tmp_path):
    log = tmp_path / "large.log"
    log.write_text("x" * 10000)
    result = subprocess.run(
        [
            sys.executable,
            str(TEMPLATES / "ai-quality-wrapper.py"),
            "--label",
            "context",
            "--report-log",
            str(log),
            "--context-line",
            "1",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "REVIEW NEEDED" in result.stdout and "xxxx" not in result.stdout


def test_reporting_migration_is_scoped_and_backed_up(tmp_path):
    import shutil

    from test_project_memory import MANAGED

    scripts = tmp_path / "vibe_scripts/codex"
    scripts.mkdir(parents=True)
    names = (
        "ai-quality-wrapper.py",
        "agent-check-edited.py",
        "agent-verify.sh",
        "test-verification.py",
        "project-memory.py",
    )
    owned = {}
    for name in names:
        target = scripts / name
        shutil.copy2(TEMPLATES / name, target)
        owned[str(target.relative_to(tmp_path))] = MANAGED.digest(target)
    receipt = tmp_path / ".cache/vibehelper-install/codex.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps(owned))
    untouched = scripts / "Makefile"
    untouched.write_text("custom recipes\n")
    instructions = tmp_path / "AGENTS.md"
    instructions.write_text("Custom instructions remain.\n")
    procedures = tmp_path / "agent/codex/procedures.md"
    procedures.parent.mkdir(parents=True)
    procedures.write_text(
        "Local guidance.\nAfter code changes, create or replace `git-add.txt` at the repository root.\n"
        "Save reviewed pathspecs with `python3 vibe_scripts/codex/write-git-add.py < /path/to/reviewed-manifest.txt`. "
        "This writes git-add.txt and a timestamped copy under notes/git-add-history/, preserving the previous recommendation. Exclude history from staging.\n"
    )
    MANAGED.install_usage_tracker(tmp_path, "codex", reporting=True)
    guidance = procedures.read_text()
    assert guidance.startswith("Local guidance.\n")
    assert "cumulative" in guidance and "write-git-add.py --check" in guidance
    assert (scripts / "write-git-add.py").read_bytes() == (
        TEMPLATES / "write-git-add.py"
    ).read_bytes()
    assert instructions.read_text().startswith("Custom instructions remain.\n")
    assert "concise-logs" in instructions.read_text()
    assert (tmp_path / ".agents/skills/concise-logs/SKILL.md").is_file()
    backups = list(receipt.parent.glob("reporting-backup-*/RESTORE.txt"))
    assert len(backups) == 1
    assert (backups[0].parent / "files/vibe_scripts/codex/project-memory.py").is_file()
    assert untouched.read_text() == "custom recipes\n"
    MANAGED.install_usage_tracker(tmp_path, "codex", reporting=True)
    assert procedures.read_text() == guidance
    assert (
        not {"AGENTS.md", "agent/codex/procedures.md"}
        & json.loads(receipt.read_text()).keys()
    )


@pytest.mark.parametrize("provider", ["codex", "claude"])
def test_reporting_preserves_project_ownership_through_cleanup(tmp_path, provider):
    from test_project_memory import MANAGED

    receipt = tmp_path / f".cache/vibehelper-install/{provider}.json"
    receipt.parent.mkdir(parents=True)
    instruction = "AGENTS.md" if provider == "codex" else "CLAUDE.md"
    procedures = f"agent/{provider}/procedures.md"
    checker = f"vibe_scripts/{provider}/sync-skills.py"
    custom = (instruction, procedures, checker)
    for name in custom:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Project content\n")
    receipt.write_text(json.dumps({procedures: "0" * 64}))
    for _ in range(2):
        MANAGED.install_usage_tracker(tmp_path, provider, reporting=True)
        owned = json.loads(receipt.read_text())
        assert not set(custom).intersection(owned)
    assert (tmp_path / checker).read_text() == "# Project content\n"
    # Recreate an older refresh that incorrectly claimed the merged files.
    for name in custom:
        owned[name] = MANAGED.digest(tmp_path / name)
    backup = next(receipt.parent.glob("reporting-backup-*"))
    saved = backup / "files" / checker
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_bytes((tmp_path / checker).read_bytes())
    receipt.write_text(json.dumps(owned))
    cleanup = [sys.executable, MANAGED.__file__, "cleanup", "--provider", provider]
    preview = subprocess.check_output([*cleanup, "--dry-run"], cwd=tmp_path, text=True)
    assert all(
        f"would remove unchanged managed file {name}" not in preview for name in custom
    )
    assert (
        f"would remove unchanged managed file vibe_scripts/{provider}/agent-verify.sh"
        in preview
    )
    subprocess.run(cleanup, cwd=tmp_path, check=True)
    assert all(
        (tmp_path / name).read_text().startswith("# Project content\n")
        for name in custom
    )
    assert not (tmp_path / f"vibe_scripts/{provider}/agent-verify.sh").exists()
    # A new managed checker at the same path starts its own ownership history.
    (tmp_path / checker).unlink()
    MANAGED.install_usage_tracker(tmp_path, provider, reporting=True)
    assert MANAGED.resource_writable(tmp_path, provider, checker)
    assert not MANAGED.resource_writable(tmp_path, provider, instruction)


def test_reporting_repairs_only_exact_legacy_codex_skill(tmp_path):
    from test_project_memory import MANAGED

    receipt = tmp_path / ".cache/vibehelper-install/codex.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text("{}")
    name = ".agents/skills/concise-logs/SKILL.md"
    skill = tmp_path / name
    skill.parent.mkdir(parents=True)
    template = (TEMPLATES / "concise-logs.md").read_bytes()
    legacy = b"<!-- CodexHelper-Version: 2026-10-19-v45 -->\n" + template
    skill.write_bytes(legacy + b"Custom\n")
    with pytest.raises(ValueError, match="Preserving modified"):
        MANAGED.install_usage_tracker(tmp_path, "codex", reporting=True)
    assert skill.read_bytes() == legacy + b"Custom\n"
    skill.write_bytes(legacy)
    MANAGED.install_usage_tracker(tmp_path, "codex", reporting=True)
    assert skill.read_bytes() == template
    assert json.loads(receipt.read_text())[name] == MANAGED.digest(skill)
    assert (
        next(receipt.parent.glob("reporting-backup-*")) / "files" / name
    ).read_bytes() == legacy


def test_memory_cli_keeps_inventory_on_disk(tmp_path, monkeypatch, capsys):
    from test_project_memory import MEMORY

    value = {
        "classification": {"code": ["a.py"] * 1000},
        "freshness": {
            "crg": {
                "status": "current",
                "paths": [],
                "coverage": {"indexed": ["a.py"] * 1000},
            }
        },
    }
    monkeypatch.setattr(sys, "argv", ["memory", "status", "--root", str(tmp_path)])
    monkeypatch.setattr(MEMORY, "handle", lambda *_args: value)
    monkeypatch.setattr(MEMORY, "run", lambda *_args: str(tmp_path))
    assert MEMORY.main() == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["classification"]["code"] == 1000
    assert shown["freshness"]["crg"]["coverage"]["indexed"] == 1000
    assert len(json.dumps(shown)) < 1000
    assert (
        json.loads((tmp_path / ".cache/project-memory/status-report.json").read_text())
        == value
    )
