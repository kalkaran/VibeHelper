"""Exercise the shipped wrappers with temporary files and predictable tool output."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_quality_delivery import CHECKER, TEMPLATES, WRAPPER, command, executable, git


def test_formatter_rechecks_written_file_and_preserves_lint_failure(tmp_path):
    source = tmp_path / "my file.js"
    other = tmp_path / "unrelated.js"
    source.write_text("bad()   \n")
    other.write_text("other()   \n")
    executable(
        tmp_path / "node_modules/.bin/biome",
        """set -eu
write=no
for arg do
    case "$arg" in
        --write) write=yes ;;
        *.js) [ "$arg" = "./my file.js" ] || exit 2; file=$arg ;;
    esac
done
if [ "$write" = yes ]; then
    line=$(cat "$file")
    printf '%s\\n' "${line%% *}" > "$file"
elif [ "$(cat "$file")" = 'bad()' ]; then
    echo "$file:1:1 error: bad is undefined" >&2
    exit 7
fi
""",
    )
    result = CHECKER.check_files(tmp_path, [source.name])
    assert result["status"] == "findings"
    formatter, lint = result["results"]
    assert formatter["label"] == "format-biome-edited"
    assert formatter["status"] == "passed"
    assert lint["label"] == "lint-biome-edited" and lint["returncode"] == 7
    assert source.read_text() == "bad()\n"
    shown = WRAPPER.render_result(result)
    assert "my file.js:1:1 error: bad is undefined" in shown
    assert lint["summary_log"] in shown
    assert "exit_code=7" in Path(lint["log"]).read_text()

    source.write_text("ok()   \n")
    readonly = CHECKER.check_files(tmp_path, [source.name], mode="lint")
    assert readonly["status"] == "passed"
    assert [step["label"] for step in readonly["results"]] == ["lint-biome-edited"]
    assert source.read_text() == "ok()   \n"
    for _ in range(2):
        assert CHECKER.check_files(tmp_path, [source.name])["status"] == "passed"
        assert source.read_text() == "ok()\n"
    assert other.read_text() == "other()   \n"


@pytest.mark.parametrize("contents,exit_code", [('{"ok": true}', 0), ('{"ok": }', 1)])
def test_json_syntax_cli_and_saved_result(tmp_path, contents, exit_code):
    git(tmp_path, "init", "-q")
    source = tmp_path / "input file.json"
    source.write_text(contents)
    run = subprocess.run(
        [
            sys.executable,
            str(TEMPLATES / "agent-check-edited.py"),
            "--mode",
            "lint",
            "--json",
            "--",
            source.name,
        ],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert run.returncode == exit_code, run.stderr
    result = json.loads(run.stdout)
    assert result["returncode"] == run.returncode
    assert (result["status"] == "passed") == (exit_code == 0)
    assert source.read_text() == contents
    saved = json.loads(Path(result["evidence"]).read_text())
    assert saved["returncode"] == run.returncode
    assert f"exit code: {exit_code}" in Path(result["summary_log"]).read_text()
    assert saved["status"] == result["status"]
    (step,) = saved["results"]
    assert step["label"] == "lint-json-syntax"
    assert step["returncode"] == exit_code
    if exit_code:
        assert "JSONDecodeError" in Path(step["log"]).read_text()


@pytest.mark.parametrize(
    "issues,code", [("0 issues in 0 files", 0), ("1 issue in 1 file", 1)]
)
def test_markdown_single_file_counts_and_diagnostics(tmp_path, issues, code):
    output = (
        "markdownlint-cli2 v0.23.2 (markdownlint v0.41.1)\n"
        "Finding: ./README.md\nLinting: 1 file\n"
        f"Summary: {issues}"
    )
    if code:
        output += "\nREADME.md:4 MD001/heading-increment Heading levels should only increment by one"
    value = command(tmp_path, f"print({output!r}); raise SystemExit({code})")
    assert value["status"] == ("findings" if code else "passed")
    shown = WRAPPER.render_result(value)
    assert issues in shown
    assert "1 file checked" in shown
    assert "UNPARSED" not in shown
    if code:
        assert "README.md:4 MD001/heading-increment" in shown
    assert output in Path(value["log"]).read_text()


def test_markdown_plural_progress_does_not_hide_unrecognized_output():
    lines = WRAPPER.parse_text_diagnostics("Linting: 2 files\nunexpected output", 0)
    assert "2 files checked" in lines[0]
    assert "UNPARSED OUTPUT: 1 lines" in lines[1]


def test_htmlhint_compact_location_and_rule():
    line = "my file.html: line 1, col 12, error - Duplicate attribute. (attr-no-duplication)"
    assert WRAPPER.parse_text_diagnostics(line, 1) == [
        "log:2: my file.html:1:12 [error attr-no-duplication] Duplicate attribute."
    ]


def test_php_stderr_and_stdout_identify_one_syntax_error():
    issue = "Unclosed '(' on line 2 in ./a file.php on line 3"
    output = f"PHP Parse error:  {issue}\n\nParse error: {issue}"
    assert WRAPPER.parse_text_diagnostics(output, 1) == [
        "log:2: ./a file.php:3 Parse error: Unclosed '(' on line 2"
    ]


@pytest.mark.parametrize(
    "adapter,report,diagnostic",
    [
        (
            "native:pyright-json",
            {"generalDiagnostics": [], "fatalErrorOccurred": True},
            "fatalErrorOccurred",
        ),
        (
            "native:pyright-json",
            {"generalDiagnostics": [], "configParseErrorOccurred": True},
            "configParseErrorOccurred",
        ),
        (
            "native:phpstan-json",
            {"totals": {"errors": 1}, "files": {}, "errors": ["Invalid configuration"]},
            "Invalid configuration",
        ),
    ],
)
def test_fatal_report_overrides_zero_exit(tmp_path, adapter, report, diagnostic):
    value = command(tmp_path, f"print({json.dumps(report)!r})", adapter=adapter)
    assert value["returncode"] == 0
    assert value["status"] == "tool_failure"
    assert diagnostic in WRAPPER.render_result(value)
    assert diagnostic in Path(value["summary_log"]).read_text()


def test_clean_batch_cannot_hide_earlier_diagnostic(tmp_path):
    first = {
        "comments": [
            {
                "file": "build.sh",
                "line": 7,
                "column": 3,
                "level": "warning",
                "code": 2086,
                "message": "Quote the variable",
            }
        ]
    }
    output = json.dumps(first) + '\n{"comments": []}'
    value = command(
        tmp_path,
        f"print({output!r}); raise SystemExit(1)",
        adapter="native:shellcheck-json1",
    )
    assert value["status"] == "findings"
    assert "build.sh:7:3 [warning SC2086] Quote the variable" in WRAPPER.render_result(
        value
    )
    assert output in Path(value["log"]).read_text()


def test_unrecognized_second_batch_prevents_clean_result(tmp_path):
    output = '{"comments": []}\n{"unexpected": []}'
    value = command(tmp_path, f"print({output!r})", adapter="native:shellcheck-json1")
    assert value["status"] == "tool_failure"
    assert "schema was not recognized" in WRAPPER.render_result(value)
    assert output in Path(value["log"]).read_text()
