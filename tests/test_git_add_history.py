"""Reviewed recommendations retain their exact bytes without staging anything."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from test_project_memory import load

WRITER = load("write-git-add")


def test_current_and_history_match_and_preserve_old_recommendation(tmp_path):
    current = tmp_path / "git-add.txt"
    current.write_bytes(b"previous recommendation\n")
    first = b':(top,literal)file with spaces.py\n":(top,literal)quoted\\"file.py"\n'
    history = WRITER.write_manifest(tmp_path, first)
    assert current.read_bytes() == history.read_bytes() == first
    assert (
        next(history.parent.glob("*-previous.txt")).read_bytes()
        == b"previous recommendation\n"
    )
    later = WRITER.write_manifest(tmp_path, b":(top,literal)next.py\n")
    assert later != history and history.read_bytes() == first
    assert current.read_bytes() == later.read_bytes()
    assert len(list(history.parent.glob("*.txt"))) == 4


def test_history_failure_preserves_current_recommendation(tmp_path, monkeypatch):
    current = tmp_path / "git-add.txt"
    current.write_bytes(b"keep\n")
    original = Path.open

    def fail(path, *args, **kwargs):
        if path.parent.name == "git-add-history":
            raise OSError("disk full")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail)
    with pytest.raises(OSError, match="disk full"):
        WRITER.write_manifest(tmp_path, b"new\n")
    assert current.read_bytes() == b"keep\n"


@pytest.fixture
def git(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    def run(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path)

    run("init", "--quiet")
    run("config", "user.name", "Reviewer")
    run("config", "user.email", "test@example.invalid")
    return run


def test_five_missed_commits_then_commit_stage_and_revert(tmp_path, git):
    current = tmp_path / "git-add.txt"
    (tmp_path / "unrelated").write_text("private")
    expected = b""
    for number in range(5):
        (tmp_path / str(number)).write_text("reviewed")
        spec = f":(top,literal){number}\n".encode()
        WRITER.update(tmp_path, spec * 2)
        expected += spec
        assert current.read_bytes() == expected
    WRITER.update(tmp_path, b"", check=True)
    assert git("ls-files") == b""
    git("add", "0")
    git("commit", "-qm", "first")
    git("add", "1")
    (tmp_path / "2").unlink()
    WRITER.update(tmp_path, b"")
    assert current.read_bytes() == b":(top,literal)3\n:(top,literal)4\n"
    assert git("diff", "--cached", "--name-only") == b"1\n"


def test_concurrent_cli_updates_keep_both_reviews(tmp_path, git):
    command = [sys.executable, WRITER.__file__, "--root", str(tmp_path)]
    for name in ("app", "test"):
        (tmp_path / name).touch()

    def save(name):
        subprocess.check_output(command, input=f":(top,literal){name}\n".encode())

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(save, ["app", "test"]))
    assert b"2 pending files" in subprocess.check_output([*command, "--check"])
    assert git("ls-files") == b""


def test_new_edits_or_partial_staging_need_another_review(tmp_path, git, capsys):
    path = tmp_path / "app"
    spec = b":(top,literal)app\n"
    current = tmp_path / "git-add.txt"
    path.write_text("original")
    git("add", "app")
    git("commit", "-qm", "initial")
    path.write_text("reviewed")
    WRITER.update(tmp_path, spec)
    path.write_text("different")
    with pytest.raises(ValueError, match="Selection changed"):
        WRITER.update(tmp_path, b"", check=True)
    assert current.read_bytes() == spec
    git("add", "app")
    path.write_text("reviewed")
    WRITER.update(tmp_path, b"")
    assert "Review again" in capsys.readouterr().err
    assert current.read_bytes() == b""
    WRITER.update(tmp_path, spec)
    WRITER.update(tmp_path, b"", check=True)
    assert current.read_bytes() == spec
    assert git("show", ":app") == b"different"
    path.chmod(0o755)
    with pytest.raises(ValueError, match="Selection changed"):
        WRITER.update(tmp_path, b"", check=True)


def test_legacy_and_invalid_entries_do_not_expand_scope(tmp_path, git):
    current = tmp_path / "git-add.txt"
    current.write_text("old\n:(top,literal)other\n")
    (tmp_path / "old").write_text("old")
    (tmp_path / "other").write_text("other")
    (tmp_path / ".gitignore").write_text("ignored\n")
    (tmp_path / "ignored").touch()
    WRITER.update(tmp_path, b":(top,literal)old\n")
    for invalid in (
        "other",
        ":(glob)*",
        ":(top,literal)ignored",
        ":(top,literal)git-add.txt",
        ":(top,literal)notes",
    ):
        with pytest.raises(ValueError, match="literal"):
            WRITER.update(tmp_path, invalid.encode())
        assert current.read_bytes() == b":(top,literal)old\n"
    current.write_bytes(current.read_bytes() + b":(top,literal)other\n")
    with pytest.raises(ValueError, match="Selection changed"):
        WRITER.update(tmp_path, b"", check=True)
    (tmp_path / "old").unlink()
    (tmp_path / "old").mkdir()
    (tmp_path / "old/private").touch()
    WRITER.update(tmp_path, b"")
    assert current.read_bytes() == b""


def test_reviewed_project_notes_are_distinct_from_local_history(tmp_path, git):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "design.md").write_text("project documentation")
    spec = b":(top,literal)notes/design.md\n"
    WRITER.update(tmp_path, spec)
    for name in ("queries.md", "conversation-log.md", "git-add-history/reviewed.json"):
        (notes / name).touch()
        with pytest.raises(ValueError, match="literal"):
            WRITER.update(tmp_path, f":(top,literal)notes/{name}\n".encode())
    WRITER.update(tmp_path, b"", check=True)
    assert (tmp_path / "git-add.txt").read_bytes() == spec
    assert git("ls-files") == b""


def test_rename_deletion_and_quoted_paths_match_git_preview(tmp_path, git):
    (tmp_path / "old").write_text("tracked")
    git("add", "old")
    git("commit", "-qm", "original")
    (tmp_path / "old").rename(tmp_path / "new *.py")
    (tmp_path / "new unrelated.py").touch()
    (tmp_path / 'a"b\\c\nd').touch()
    spec = (
        b':(top,literal)old\n:(top,literal)new *.py\n":(top,literal)a\\"b\\\\c\\nd"\n'
    )
    WRITER.update(tmp_path, spec)
    WRITER.update(tmp_path, b"")
    WRITER.update(tmp_path, b"", check=True)
    preview = git("add", "--dry-run", "--pathspec-from-file=git-add.txt")
    assert b"old" in preview and b"new *.py" in preview and b"unrelated" not in preview
    assert git("ls-files") == b"old\n"
    git("add", "--pathspec-from-file=git-add.txt")
    assert git("ls-files", "-z") == b'a"b\\c\nd\0new *.py\0'
