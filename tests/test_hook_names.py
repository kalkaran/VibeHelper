"""Hook labels survive installation and refresh without changing execution."""

import copy
import json
import os
import subprocess
import tomllib

import pytest
from test_codex_config import function
from test_project_memory import INSTALL, MANAGED, ROOT


def handlers(data):
    return [
        hook
        for groups in data["hooks"].values()
        if isinstance(groups, list)
        for group in groups
        for hook in group.get("hooks", [])
    ]


def without_names(data):
    result = copy.deepcopy(data)
    for hook in handlers(result):
        hook.pop("statusMessage", None)
    return result


@pytest.mark.parametrize("provider", ["codex", "claude"])
def test_memory_labels_backfill_and_preserve_custom_names(tmp_path, provider):
    path = tmp_path / ("config.toml" if provider == "codex" else "settings.json")
    data = {"hooks": INSTALL.update_hooks({}, tmp_path, provider, cleanup=True)}
    assert all(hook["statusMessage"].strip() for hook in handlers(data))
    handlers(data)[0]["statusMessage"] = " \t "
    handlers(data)[1]["statusMessage"] = "My memory session"
    handlers(data)[2]["statusMessage"] = "My cache cleanup"
    data["hooks"]["Stop"].append(
        {"hooks": [{"type": "command", "command": "echo custom"}]}
    )
    path.write_text(
        "".join(
            INSTALL.render(event, group)
            for event, groups in data["hooks"].items()
            for group in groups
        )
        if provider == "codex"
        else json.dumps(data)
    )
    INSTALL.configure(path, tmp_path, provider, cleanup=True)
    first = path.read_bytes()
    updated = (
        tomllib.loads(path.read_text())
        if provider == "codex"
        else json.loads(path.read_text())
    )
    # Refresh may move managed groups; compare handlers by command within events.
    for event, groups in data["hooks"].items():
        before = {h["command"]: h for g in groups for h in g["hooks"]}
        after = {h["command"]: h for g in updated["hooks"][event] for h in g["hooks"]}
        assert before.keys() == after.keys()
        for command, hook in before.items():
            assert {k: v for k, v in hook.items() if k != "statusMessage"} == {
                k: v for k, v in after[command].items() if k != "statusMessage"
            }
            if command == "echo custom":
                assert after[command] == hook
            elif (hook.get("statusMessage") or "").strip():
                assert after[command]["statusMessage"] == hook["statusMessage"]
            else:
                assert after[command]["statusMessage"].strip()
    INSTALL.configure(path, tmp_path, provider, cleanup=True)
    assert path.read_bytes() == first


@pytest.mark.parametrize(
    "layout", ["inline_handlers", "nested", "indented", "inline_event"]
)
def test_codex_merge_backfills_labels_without_changing_hook_settings(tmp_path, layout):
    path = tmp_path / "config.toml"
    hooks = [
        {
            "type": "command",
            "command": "managed",
            "timeout": 8,
            "async": True,
            "statusMessage": " ",
        },
        {"type": "command", "command": "named", "statusMessage": "Custom title"},
        {"type": "command", "command": "unrelated"},
    ]
    group = {"matcher": "custom", "hooks": hooks}
    text = (
        INSTALL.render("Stop", group)
        if layout != "nested"
        else (
            '[[hooks.Stop]]\nmatcher = "custom"\n'
            + "".join(
                "[[hooks.Stop.hooks]]\n"
                + "\n".join(k + " = " + INSTALL.toml_value(v) for k, v in h.items())
                + "\n"
                for h in hooks
            )
        )
    )
    if layout == "indented":
        text = "\n".join("  " + line for line in text.splitlines()) + "\n"
    elif layout == "inline_event":
        text = "[hooks]\nStop = " + INSTALL.toml_value([group]) + "\n"
    path.write_text(
        '[features]\nhooks = false\n[hooks.state.keep]\ntrusted_hash = "keep"\nenabled = false\n'
        + text
    )
    before = tomllib.loads(path.read_text())
    desired = INSTALL.render(
        "Stop",
        {
            "hooks": [
                {
                    "type": "command",
                    "command": "managed",
                    "statusMessage": "Managed check",
                },
                {
                    "type": "command",
                    "command": "named",
                    "statusMessage": "Default check",
                },
            ]
        },
    )
    MANAGED.merge_codex(path, desired)
    first = path.read_bytes()
    after = tomllib.loads(path.read_text())
    assert without_names(after) == without_names(before)
    assert [h.get("statusMessage") for h in handlers(after)] == [
        "Managed check",
        "Custom title",
        None,
    ]
    MANAGED.merge_codex(path, desired)
    assert path.read_bytes() == first


def test_codex_merge_reports_preserved_root_inline_layout(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text(
        'hooks = { Stop = [{hooks = [{command = "managed"}]}] }\n[features]\nhooks = false\n'
    )
    before = path.read_text()
    desired = INSTALL.render(
        "Stop", {"hooks": [{"command": "managed", "statusMessage": "Managed check"}]}
    )
    MANAGED.merge_codex(path, desired)
    assert path.read_text() == before
    assert "needs action: add statusMessage" in capsys.readouterr().out


def run_function(tmp_path, provider, platform, name, stdin="", call=None):
    script = (ROOT / provider / platform / "part1.sh").read_text()
    result = subprocess.run(
        [
            "bash",
            "-c",
            'set -e\nDRY_RUN=0\nROOT="$PWD"\nlog() { :; }\nwarn() { :; }\nbackup_file() { :; }\nrecord_failure() { echo "$*" >&2; }\n'
            + function(script, name)
            + "\n"
            + (call or name),
        ],
        cwd=tmp_path,
        env=os.environ | {"HOME": str(tmp_path)},
        input=stdin,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("platform", ["MacOS", "WSL"])
def test_claude_merge_names_existing_registrations(tmp_path, platform):
    path = tmp_path / ".claude/settings.local.json"
    path.parent.mkdir()
    original = {
        "permissions": {"allow": ["Read"]},
        "hooks": {
            "Stop": [
                {
                    "hooks": [
                        {"type": "command", "command": "managed", "timeout": 17},
                        {
                            "type": "command",
                            "command": "named",
                            "statusMessage": "Custom title",
                        },
                        {"type": "command", "command": "unrelated"},
                    ]
                }
            ]
        },
    }
    path.write_text(json.dumps(original))
    desired = {
        "hooks": {
            "Stop": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": "managed",
                            "statusMessage": "Managed check",
                        },
                        {
                            "type": "command",
                            "command": "named",
                            "statusMessage": "Default check",
                        },
                    ]
                }
            ]
        }
    }
    for _ in range(2):
        run_function(
            tmp_path,
            "ClaudeHelper",
            platform,
            "write_hooks_settings",
            json.dumps(desired),
            'write_hooks_settings "$(cat)"',
        )
        updated = json.loads(path.read_text())
        assert without_names(updated) == without_names(original)
        assert [h.get("statusMessage") for h in handlers(updated)] == [
            "Managed check",
            "Custom title",
            None,
        ]


@pytest.mark.parametrize("platform", ["MacOS", "WSL"])
@pytest.mark.parametrize("plugin", ["ponytail", "impeccable"])
def test_codex_plugin_compatibility_fills_only_missing_titles(
    tmp_path, platform, plugin
):
    if plugin == "ponytail":
        path = (
            tmp_path
            / ".codex/plugins/cache/ponytail/ponytail/test/hooks/claude-codex-hooks.json"
        )
        command = 'node "${CLAUDE_PLUGIN_ROOT}/hooks/ponytail-activate.js"'
        event, function_name = "SessionStart", "patch_codex_ponytail_hooks"
    else:
        path = tmp_path / ".codex/hooks.json"
        command = 'node ".agents/skills/impeccable/scripts/hook.mjs"'
        event, function_name = "Stop", "patch_codex_impeccable_stop_hook"
    path.parent.mkdir(parents=True)
    data = {
        "hooks": {
            event: [
                {
                    "hooks": [
                        {"type": "command", "command": command, "statusMessage": " "},
                        {
                            "type": "command",
                            "command": command,
                            "statusMessage": "Custom title",
                        },
                        {"type": "command", "command": "echo unrelated"},
                    ]
                }
            ]
        }
    }
    path.write_text(json.dumps(data))
    run_function(tmp_path, "CodexHelper", platform, function_name)
    first = path.read_bytes()
    hooks = handlers(json.loads(first))
    assert hooks[0]["statusMessage"] == f"{plugin.title()}: {event}"
    assert hooks[1]["statusMessage"] == "Custom title"
    assert hooks[2] == handlers(data)[2]
    run_function(tmp_path, "CodexHelper", platform, function_name)
    assert path.read_bytes() == first
