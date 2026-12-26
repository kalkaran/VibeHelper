"""Exercise the release workflow through both provider installers."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fixtures.release import CONFIG, git, put, setup_web

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "templates/vibe_scripts/release.py"


@pytest.mark.parametrize("platform", ["MacOS", "WSL"])
def test_dual_install_refresh_and_cleanup(tmp_path, monkeypatch, platform):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    setup_web()
    before = Path(CONFIG).read_bytes()
    put("Makefile", "# project targets\n")
    put(".github/workflows/release.yml", "# existing CI\n")
    put("records/previous.json", "{}")
    tracker = Path("DEPLOYMENTS.md")
    put(tracker, "# Checkout rollout\n\nProduction upload paused at 18/20.\n")
    history = tracker.read_bytes()
    put(".codex/hooks/project.py", "# custom\n")
    home, binaries = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    binaries.mkdir()
    (binaries / "python3").symlink_to(sys.executable)
    for tool in (
        "npm",
        "npx",
        "codex",
        "claude",
        "graphify",
        "code-review-graph",
        "rtk",
    ):
        put(binaries / tool, "#!/bin/sh\nexit 0\n")
        (binaries / tool).chmod(0o755)
    env = dict(
        os.environ,
        HOME=str(home),
        PATH=f"{binaries}:/usr/bin:/bin",
        WSL_DISTRO_NAME="mock",
    )

    def invoke(*args):
        run = subprocess.run(
            args, env=env, text=True, capture_output=True, timeout=90, check=False
        )
        assert run.returncode == 0, run.stdout + run.stderr
        return run.stdout

    observations = []
    for provider, directory in (("codex", ".agents"), ("claude", ".claude")):
        installer = ROOT / f"{provider.title()}Helper" / platform
        command = [
            "bash",
            installer / "part1.sh",
            "--refresh-managed",
            "--yes",
            "--no-omniroute",
        ]
        skill = Path(directory) / "skills/release-consistency/SKILL.md"
        tracking = Path(directory) / "skills/deployment-tracker/SKILL.md"
        template = ROOT / "templates/skills/deployment-tracker/SKILL.md"
        logging = Path(directory) / "skills/concise-logs/SKILL.md"
        preview = invoke(*command, "--dry-run")
        assert str(skill) in preview and str(logging) in preview
        assert str(tracking) in preview and not tracking.exists()
        assert not skill.exists() and not logging.exists()
        invoke(*command)
        invoke("bash", installer / "part2.sh", "--refresh-managed")
        scripts = Path("vibe_scripts") / provider
        assert (scripts / "release.py").read_bytes() == SCRIPT.read_bytes()
        assert skill.read_text().startswith("---\nname: release-consistency\n")
        assert logging.read_bytes() == SCRIPT.with_name("concise-logs.md").read_bytes()
        assert logging.read_text().startswith("---\nname: concise-logs\n")
        receipt = Path(f".cache/vibehelper-install/{provider}.json")
        owned = json.loads(receipt.read_text())
        assert str(logging) in owned
        assert tracking.read_bytes() == template.read_bytes()
        assert str(tracking) in owned
        assert str(tracker) not in owned
        check = [
            sys.executable,
            scripts / "sync-skills.py",
            "--check",
            "--no-plugins",
            "--provider",
            "codex" if provider == "codex" else "claude-code",
        ]
        assert any(
            line.startswith("ok ") and "concise-logs:" in line
            for line in invoke(*check).splitlines()
        )
        logging.rename(logging.with_suffix(".missing"))
        assert any(
            line.startswith("missing ") and "concise-logs:" in line
            for line in invoke(*check).splitlines()
        )
        logging.with_suffix(".missing").rename(logging)
        reporting = [
            sys.executable,
            SCRIPT.with_name("managed-install.py"),
            "reporting-refresh",
            "--provider",
            provider,
        ]
        assert "Reporting preview" in invoke(*reporting, "--dry-run")
        assert "Reporting backup" in invoke(*reporting)
        assert "concise-logs:" in invoke(*check)
        assert (
            "release-consistency"
            in Path("AGENTS.md" if provider == "codex" else "CLAUDE.md").read_text()
        )
        page = Path("agent") / provider
        assert "release status" in (page / "commands.md").read_text()
        assert (page / "release.md").is_file()
        refresh = [
            sys.executable,
            SCRIPT.with_name("managed-install.py"),
            "release-refresh",
            "--provider",
            provider,
        ]
        tracking.unlink()
        preview = invoke(*refresh, "--dry-run")
        assert str(skill) in preview and str(tracking) in preview
        assert not tracking.exists()
        assert "Release backup" in invoke(*refresh)
        assert tracking.read_bytes() == template.read_bytes()
        assert tracker.read_bytes() == history
        assert (scripts / "release.py").read_bytes() == SCRIPT.read_bytes()
        observations.append(
            json.loads(
                invoke(scripts / "agent-verify.sh", "release", "status", "--json")
            )["components"]
        )
        if provider == "claude":
            put(skill, "# customized\n")
            put(logging, "# project logging\n")
            put(tracking, "# project tracker skill\n")
        instructions = Path("AGENTS.md" if provider == "codex" else "CLAUDE.md")
        custom = (instructions, page / "procedures.md", scripts / "sync-skills.py")
        for path in custom:
            put(path, "# Project-owned\n")
        invoke(*command)
        assert all(path.read_text() == "# Project-owned\n" for path in custom)
        assert all(str(path) not in json.loads(receipt.read_text()) for path in custom)
    assert observations[0] == observations[1]
    for provider in ("codex", "claude"):
        invoke(
            sys.executable,
            SCRIPT.with_name("managed-install.py"),
            "cleanup",
            "--provider",
            provider,
        )
        assert not Path(f"vibe_scripts/{provider}/release.py").exists()
    assert not Path(".agents/skills/release-consistency/SKILL.md").exists()
    assert not Path(".agents/skills/deployment-tracker/SKILL.md").exists()
    assert (
        Path(".claude/skills/deployment-tracker/SKILL.md").read_text()
        == "# project tracker skill\n"
    )
    assert tracker.read_bytes() == history
    assert not Path(".agents/skills/concise-logs/SKILL.md").exists()
    assert (
        Path(".claude/skills/concise-logs/SKILL.md").read_text()
        == "# project logging\n"
    )
    assert (
        Path(".claude/skills/release-consistency/SKILL.md").read_text()
        == "# customized\n"
    )
    assert Path(CONFIG).read_bytes() == before
    assert Path("Makefile").read_text() == "# project targets\n"
    assert Path(".github/workflows/release.yml").read_text() == "# existing CI\n"
    assert Path("records/previous.json").read_text() == "{}"
    assert Path(".codex/hooks/project.py").read_text() == "# custom\n"
