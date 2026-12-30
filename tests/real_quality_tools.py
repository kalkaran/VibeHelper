"""Opt-in compatibility checks against installed quality tools, in disposable projects."""

import os

import pytest
from test_quality_delivery import CHECKER, TEMPLATES, WRAPPER

ROOT = TEMPLATES.parents[1]


@pytest.fixture
def project(tmp_path, monkeypatch):
    for folder in ("node_modules", ".venv", "vendor"):
        if (ROOT / folder).is_dir():
            (tmp_path / folder).symlink_to(ROOT / folder, target_is_directory=True)
    monkeypatch.setenv(
        "PATH", str(ROOT / ".venv/bin") + os.pathsep + os.environ["PATH"]
    )
    (tmp_path / ".markdownlint.json").write_bytes(
        (ROOT / ".markdownlint.json").read_bytes()
    )
    return tmp_path


@pytest.mark.parametrize(
    "filename,broken,rule,clean",
    [
        ("example.py", "import os\n", "F401", "answer=42\n"),
        ("example.sh", "#!/bin/sh\necho $1\n", "SC2086", '#!/bin/sh\necho    "$1"\n'),
        ("example.js", "const value = ;\n", "example.js", "console.log(42)\n"),
        (
            "example.html",
            '<div id="a" id="b"></div>\n',
            "attr-no-duplication",
            "<!DOCTYPE html>\n<html><head><title>OK</title></head><body></body></html>\n",
        ),
        (
            "example.md",
            "# One\n\n### Three\n",
            "MD001",
            "# One\n\n" + "word " * 30 + "end\n",
        ),
        (
            "example.php",
            "<?php\nfunction broken(\n",
            "Parse error",
            "<?php\n\necho 'ok';\n",
        ),
    ],
)
def test_real_file_checks(project, filename, broken, rule, clean):
    path = project / filename
    path.write_text(broken)
    failure = CHECKER.check_files(project, [filename], mode="lint")
    assert failure["status"] == "findings", failure["summary"]
    assert rule in "\n".join(failure["summary"]), failure["summary"]
    assert path.read_text() == broken

    path.write_text(clean)
    for attempt in range(2):
        fixed = CHECKER.check_files(project, [filename])
        assert fixed["status"] == "passed", fixed["summary"]
        if attempt == 0:
            formatted = path.read_bytes()
        else:
            assert path.read_bytes() == formatted


def test_real_phpstan(project):
    phpstan = CHECKER.executable(project, "phpstan")
    assert phpstan, "Use a tool root with PHPStan installed"
    source = project / "example.php"
    for code, expected in (
        ("undefined_example();", "findings"),
        ("echo 42;", "passed"),
    ):
        source.write_text(f"<?php\n{code}\n")
        result = WRAPPER.run_quality(
            [phpstan, "analyse", "--no-progress", "--error-format=json", source.name],
            label="type-phpstan",
            cwd=project,
            adapter="native:phpstan-json",
        )
        assert result["status"] == expected, result["summary"]
        if expected == "findings":
            assert "undefined_example" in WRAPPER.render_result(result)
