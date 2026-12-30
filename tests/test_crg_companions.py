"""Exercise the actual Claude installer step with an independently upgraded CRG."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("debug-issue", "explore-codebase", "refactor-safely", "review-changes")


@pytest.fixture
def installation(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    bindir = tmp_path / "bin"
    subprocess.run(
        [sys.executable, ROOT / "tests/fixtures/crg_tool.py", bindir], check=True
    )
    cli = bindir / "code-review-graph"
    version = tmp_path / "crg-version"
    version.write_text("1")
    return repo, cli, version


def rerun(installation, platform, *, fresh=False, dry=False, enabled=True):
    repo, cli, version = installation
    source = (ROOT / "ClaudeHelper" / platform / "part1.sh").read_text()
    function = source[source.index("install_crg() {") :].split("\n}\n", 1)[0] + "\n}\n"
    harness = """
set -eu
log() { echo "$*"; }
warn() { echo "$*" >&2; }
record_failure() { echo "$*" >&2; exit 1; }
"""
    return subprocess.run(
        ["bash", "-c", harness + function + "\ninstall_crg"],
        cwd=repo,
        env=os.environ
        | {
            "CRG_VERSION_FILE": str(version),
            "PATH": str(cli.parent) + os.pathsep + os.environ["PATH"],
            "RUN_CRG": str(int(enabled)),
            "RUN_CRG_BUILD": "0",
            "REFRESH_TOOLS": "0",
            "EXISTING_HELPER_INSTALL": str(int(not fresh)),
            "FRESH_INSTALL": "0",
            "DRY_RUN": str(int(dry)),
            "TEMPLATE_ROOT": str(ROOT / "ClaudeHelper/templates"),
        },
        capture_output=True,
        text=True,
        check=True,
    )


def snapshot(repo):
    return {
        p.relative_to(repo): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in repo.rglob("*")
        if p.is_file()
    }


@pytest.mark.parametrize("platform", ["MacOS", "WSL"])
def test_external_upgrade(installation, platform):
    repo, _, version = installation
    (repo / ".mcp.json").write_text("project configuration")
    (repo / "untouched.py").write_text("print('untouched')\n")
    protected = snapshot(repo)
    rerun(installation, platform, fresh=True)
    skill_root = repo / ".claude/skills"
    assert (skill_root / "debug-issue/SKILL.md").read_text() == "debug-issue from 1\n"
    custom = skill_root / "review-changes/SKILL.md"
    custom.write_text("custom workflow")
    # The upgrade happens before the next installer process starts.
    version.write_text("2")
    before = snapshot(repo)
    rerun(installation, platform, enabled=False)
    assert snapshot(repo) == before
    preview = rerun(installation, platform, dry=True)
    assert snapshot(repo) == before
    result = rerun(installation, platform)
    after = snapshot(repo)
    for name in SKILLS[:-1]:
        assert (skill_root / name / "SKILL.md").read_text() == f"{name} from 2\n"
        (backup,) = (skill_root / name).glob("SKILL.md.bak.*")
        assert backup.read_text() == f"{name} from 1\n"
    assert "debug-issue" in preview.stdout and "review-changes" in result.stdout
    assert "--no-skills" in (repo / "crg-calls").read_text()
    assert after[custom.relative_to(repo)] == before[custom.relative_to(repo)]
    assert after[Path("crg-calls")] == before[Path("crg-calls")]
    assert all(after[path] == state for path, state in protected.items())
    rerun(installation, platform)
    assert snapshot(repo) == after


def test_unreceipted_and_linked_skills(installation, tmp_path):
    repo, _, _ = installation
    skills = repo / ".claude/skills"
    customized = skills / "debug-issue/skill.md"
    customized.parent.mkdir(parents=True)
    customized.write_text("custom instructions")
    current = skills / "explore-codebase/skill.md"
    current.parent.mkdir()
    current.write_text("explore-codebase from 1\n")
    external = tmp_path / "external"
    external.mkdir()
    (skills / "refactor-safely").symlink_to(external, target_is_directory=True)
    link = skills / "review-changes/SKILL.md"
    link.parent.mkdir()
    link.symlink_to(external / "missing")
    before = customized.stat().st_mtime_ns
    rerun(installation, "WSL")
    assert customized.read_text() == "custom instructions"
    assert customized.stat().st_mtime_ns == before
    assert [p.name for p in current.parent.iterdir()] == ["SKILL.md"]
    assert link.is_symlink() and list(external.iterdir()) == []


def test_receipt_failure_leaves_project_intact(installation):
    repo, _, version = installation
    rerun(installation, "MacOS", fresh=True)
    version.write_text("2")
    receipt = repo / ".cache/vibehelper-install/crg-companions.json"
    receipt.write_text("{truncated")
    before = snapshot(repo)
    with pytest.raises(subprocess.CalledProcessError) as error:
        rerun(installation, "MacOS")
    assert "companion refresh failed" in error.value.stderr
    assert snapshot(repo) == before


def test_flat_companion_and_stock_duplicate(installation):
    repo, _, _ = installation
    skills = repo / ".claude/skills"
    skills.mkdir(parents=True)
    for name in SKILLS:
        (skills / f"{name}.md").write_text(f"{name} from 1\n")
    nested = skills / "debug-issue/SKILL.md"
    nested.parent.mkdir()
    nested.write_bytes((skills / "debug-issue.md").read_bytes())
    original = nested.stat().st_mtime_ns
    rerun(installation, "WSL")
    for name in SKILLS:
        assert not (skills / f"{name}.md").exists()
        assert (skills / name / "SKILL.md").read_text() == f"{name} from 1\n"
    assert nested.stat().st_mtime_ns == original
    (backup,) = skills.glob("debug-issue.md.bak.*")
    assert backup.read_bytes() == nested.read_bytes()
