#!/usr/bin/env python3
# CodexHelper-Version: 2026-12-27-v21
"""Check or refresh managed AI skills and plugins."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

try:
    from datetime import UTC
except ImportError:
    from datetime import timedelta, timezone

    UTC = timezone(timedelta(0))

ROOT = Path(__file__).resolve().parents[2]
LOCK_PATH = ROOT / "skills-lock.json"


DEFAULT_LOCK: dict[str, Any] = {
    "version": 2,
    "skills": {
        "humanizer": {
            "source": "blader/humanizer",
            "reviewedVersion": "5.0.2",
            "sourceType": "github",
            "skillPath": "SKILL.md",
            "updatePolicy": "manual",
            "providers": {
                "codex": {
                    "installedPaths": [
                        ".agents/skills/humanizer",
                        "~/.codex/skills/humanizer",
                    ],
                    "installCommand": [
                        "npx",
                        "--yes",
                        "skills",
                        "add",
                        "blader/humanizer",
                        "--agent",
                        "codex",
                        "--yes",
                    ],
                },
                "claude-code": {
                    "installedPaths": [
                        ".claude/skills/humanizer",
                        "~/.claude/skills/humanizer",
                    ],
                    "installCommand": [
                        "npx",
                        "--yes",
                        "skills",
                        "add",
                        "blader/humanizer",
                        "--agent",
                        "claude-code",
                        "--yes",
                    ],
                },
            },
        },
        "graphify": {
            "source": "graphifyy",
            "sourceType": "python-cli",
            "skillPath": "SKILL.md",
            "updatePolicy": "on-helper-upgrade",
            "providers": {
                "codex": {
                    "installedPaths": [
                        "~/.agents/skills/graphify",
                        "~/.codex/skills/graphify",
                    ],
                    "installCommand": ["graphify", "install", "--platform", "codex"],
                },
                "claude-code": {
                    "installedPaths": ["~/.claude/skills/graphify"],
                    "installCommand": ["graphify", "install", "--platform", "claude"],
                },
            },
        },
        "impeccable": {
            "source": "impeccable",
            "reviewedVersion": "4.13.21",
            "sourceType": "npm-cli",
            "skillPath": "SKILL.md",
            "updatePolicy": "manual",
            "providers": {
                "codex": {
                    "installedPaths": [".agents/skills/impeccable"],
                    "installCommand": [
                        "npx",
                        "impeccable",
                        "skills",
                        "install",
                        "-y",
                        "--providers=codex",
                        "--scope=project",
                    ],
                    "updateCommand": [
                        "npx",
                        "impeccable",
                        "skills",
                        "install",
                        "-y",
                        "--providers=codex",
                        "--scope=project",
                        "--force",
                    ],
                },
                "claude-code": {
                    "installedPaths": [".claude/skills/impeccable"],
                    "installCommand": [
                        "npx",
                        "impeccable",
                        "skills",
                        "install",
                        "-y",
                        "--providers=claude-code",
                        "--scope=project",
                    ],
                    "updateCommand": [
                        "npx",
                        "impeccable",
                        "skills",
                        "install",
                        "-y",
                        "--providers=claude-code",
                        "--scope=project",
                        "--force",
                    ],
                },
            },
        },
    },
    "plugins": {
        "i-have-adhd": {
            "reviewedVersion": "0.5.0",
            "providers": {
                "codex": {
                    "pluginId": "i-have-adhd@i-have-adhd",
                    "checkCommand": ["codex", "plugin", "list", "--json"],
                }
            },
        },
        "ponytail": {
            "reviewedVersion": "5.4.0",
            "source": "DietrichGebert/ponytail",
            "sourceType": "plugin-marketplace",
            "updatePolicy": "manual",
            "providers": {
                "codex": {
                    "pluginId": "ponytail@ponytail",
                    "marketplaceName": "ponytail",
                    "checkCommand": ["codex", "plugin", "list", "--json"],
                    "marketplaceCheckCommand": [
                        "codex",
                        "plugin",
                        "marketplace",
                        "list",
                    ],
                    "installCommand": [
                        "codex",
                        "plugin",
                        "marketplace",
                        "add",
                        "DietrichGebert/ponytail",
                    ],
                    "updateCommand": [
                        "codex",
                        "plugin",
                        "marketplace",
                        "upgrade",
                        "ponytail",
                    ],
                    "manualNote": "Open /plugins to install Ponytail and /hooks to review/trust its hooks.",
                },
                "claude-code": {
                    "pluginId": "ponytail@ponytail",
                    "checkCommand": ["claude", "plugin", "list", "--json"],
                    "installCommand": [
                        "claude",
                        "plugin",
                        "marketplace",
                        "add",
                        "DietrichGebert/ponytail",
                    ],
                    "updateCommand": [
                        "claude",
                        "plugin",
                        "update",
                        "ponytail@ponytail",
                    ],
                    "manualNote": "Run claude plugin install ponytail@ponytail if needed, then review hooks in /hooks.",
                },
            },
        },
    },
}


@dataclass
class Finding:
    kind: str
    name: str
    provider: str
    status: str
    detail: str
    action: list[str] | None = None
    policy: str = "manual"


def deep_merge(default: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = json.loads(json.dumps(default))
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_lock() -> dict[str, Any]:
    if not LOCK_PATH.exists():
        return DEFAULT_LOCK
    try:
        lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"skills-lock.json is invalid JSON: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    return deep_merge(DEFAULT_LOCK, lock)


def resolve_path(raw: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    return path


def hash_path(path: Path) -> str | None:
    if not path.exists():
        return None
    files = (
        [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    )
    digest = hashlib.sha256()
    for file_path in files:
        if ".git" in file_path.parts or "__pycache__" in file_path.parts:
            continue
        rel = file_path.relative_to(path if path.is_dir() else path.parent)
        digest.update(str(rel).encode())
        digest.update(b"\0")
        digest.update(file_path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def skill_version(path: Path) -> str:
    if path.is_file() and path.name == "SKILL.md":
        header = path.read_text(encoding="utf-8").split("\n---", 1)[0]
        match = re.search(r"""(?m)^\s*version:\s*["']?([\w.+-]+)""", header)
        if match:
            return match[1]
    return ""


@lru_cache(maxsize=8)
def run_capture(command: tuple[str, ...]) -> subprocess.CompletedProcess[str] | None:
    if not command or shutil.which(command[0]) is None:
        return None
    try:
        return subprocess.run(
            command, cwd=ROOT, text=True, capture_output=True, check=False, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def run_action(command: list[str], dry_run: bool) -> int:
    if dry_run:
        print("  would run: " + " ".join(command))
        return 0
    if shutil.which(command[0]) is None:
        print(f"  missing command: {command[0]}", file=sys.stderr)
        return 127
    print("  running: " + " ".join(command))
    return subprocess.run(command, cwd=ROOT, check=False).returncode


def inspect_skill(name: str, data: dict[str, Any], provider: str) -> Finding | None:
    provider_data = data.get("providers", {}).get(provider)
    if not provider_data:
        return None
    policy = data.get("updatePolicy", "manual")
    paths = [resolve_path(raw) for raw in provider_data.get("installedPaths", [])]
    paths = list(dict.fromkeys(p.resolve() for p in paths if p.exists()))
    path = paths[0] if paths else None
    install_action = provider_data.get("installCommand")
    update_action = provider_data.get("updateCommand") or install_action
    if path is None:
        return Finding(
            "skill",
            name,
            provider,
            "missing",
            "no installed skill path found",
            install_action,
            policy,
        )
    skill_path = data.get("skillPath")
    hash_target = path / skill_path if skill_path and path.is_dir() else path
    current_hash = hash_path(hash_target)
    if current_hash is None:
        return Finding(
            "skill", name, provider, "missing", str(hash_target), install_action, policy
        )
    expected = provider_data.get("computedHash") or data.get("computedHash")
    if expected and current_hash and expected != current_hash:
        return Finding(
            "skill",
            name,
            provider,
            "drift",
            f"{hash_target} hash differs from lock",
            update_action,
            policy,
        )
    version = skill_version(hash_target)
    detail = f"{path} {version or 'hash ' + current_hash[:12]}"
    if len(paths) > 1:
        detail += " | other copies: " + ", ".join(map(str, paths[1:]))
        return Finding("skill", name, provider, "duplicate", detail)
    reviewed = data.get("reviewedVersion")
    if reviewed and version and reviewed != version:
        detail += f" (reviewed {reviewed})"
        return Finding("skill", name, provider, "review", detail, update_action, policy)
    return Finding("skill", name, provider, "ok", detail, update_action, policy)


def inspect_plugin(name: str, data: dict[str, Any], provider: str) -> Finding | None:
    provider_data = data.get("providers", {}).get(provider)
    if not provider_data:
        return None
    policy = data.get("updatePolicy", "manual")
    install_action = provider_data.get("installCommand")
    update_action = provider_data.get("updateCommand") or install_action
    check = provider_data.get("checkCommand")
    result = run_capture(tuple(check)) if check else None
    if result is None or result.returncode:
        return Finding(
            "plugin",
            name,
            provider,
            "unknown",
            f"{provider} CLI failed, timed out or unavailable",
            install_action,
            policy,
        )
    plugin_id = provider_data.get("pluginId", name)
    try:
        listing = json.loads(result.stdout)
    except ValueError:
        listing = None
    entries = listing.get("installed") if isinstance(listing, dict) else listing
    if not isinstance(entries, list) or not all(
        isinstance(item, dict) for item in entries
    ):
        return Finding(
            "plugin", name, provider, "unknown", "Unrecognized plugin inventory"
        )
    for item in entries:
        if (
            item.get("pluginId", item.get("id")) != plugin_id
            or item.get("installed") is False
        ):
            continue
        enabled = item.get("enabled")
        status = (
            "ok" if enabled is True else "disabled" if enabled is False else "unknown"
        )
        detail = f"{plugin_id} {item.get('version') or 'version unknown'}"
        reviewed = data.get("reviewedVersion")
        if reviewed and item.get("version") != reviewed:
            detail += f" (reviewed {reviewed})"
            if status == "ok":
                status = "review"
        return Finding("plugin", name, provider, status, detail, update_action, policy)
    marketplace_check = provider_data.get("marketplaceCheckCommand")
    marketplace = run_capture(tuple(marketplace_check)) if marketplace_check else None
    if marketplace_check and (marketplace is None or marketplace.returncode):
        return Finding("plugin", name, provider, "unknown", "Marketplace lookup failed")
    if (
        marketplace
        and marketplace.returncode == 0
        and provider_data.get("marketplaceName", name) in marketplace.stdout
    ):
        note = provider_data.get(
            "manualNote", "finish plugin install and hook trust in the provider UI"
        )
        return Finding("plugin", name, provider, "manual", note, install_action, policy)
    note = provider_data.get(
        "manualNote", "plugin install may require interactive trust"
    )
    return Finding("plugin", name, provider, "missing", note, install_action, policy)


def selected_providers(provider: str) -> set[str]:
    if provider == "all":
        return {"codex", "claude-code"}
    return {provider}


def collect_findings(
    lock: dict[str, Any], provider: str, include_plugins: bool
) -> list[Finding]:
    run_capture.cache_clear()
    providers = selected_providers(provider)
    if provider == "all":
        providers = {
            p
            for p in providers
            if (ROOT / "vibe_scripts" / p.removesuffix("-code")).is_dir()
        }
    findings: list[Finding] = []
    for current in sorted(providers):
        helper = "codex" if current == "codex" else "claude"
        if not (ROOT / "vibe_scripts" / helper).is_dir():
            continue
        directory = ".agents" if current == "codex" else ".claude"
        for name in (
            "concise-logs",
            "release-consistency",
            "deployment-tracker",
            "unlazy",
        ):
            skill = ROOT / directory / "skills" / name / "SKILL.md"
            if name == "unlazy" and not skill.is_file():
                skill = Path.home() / f".{helper}/skills/unlazy/SKILL.md"
            present = (
                skill.is_file() and f"name: {name}" in skill.read_text().splitlines()
            )
            fingerprint = hash_path(skill) if present else None
            detail = (
                f"{skill} hash {fingerprint[:12]}"
                if fingerprint
                else f"Check {name} installation"
            )
            findings.append(
                Finding("skill", name, current, "ok" if present else "missing", detail)
            )
    for name, data in sorted(lock.get("skills", {}).items()):
        for current in sorted(providers):
            finding = inspect_skill(name, data, current)
            if finding:
                findings.append(finding)
    if include_plugins:
        for name, data in sorted(lock.get("plugins", {}).items()):
            for current in sorted(providers):
                finding = inspect_plugin(name, data, current)
                if finding:
                    findings.append(finding)
    return findings


def print_findings(findings: list[Finding]) -> None:
    for finding in findings:
        print(
            f"{finding.status:7} {finding.kind:6} {finding.provider:11} {finding.name}: {finding.detail}"
        )


def should_update(finding: Finding, force: bool, allow_manual: bool) -> bool:
    if finding.action is None:
        return False
    if force:
        return finding.status in {"missing", "drift", "ok", "manual", "review"}
    if finding.status not in {"missing", "drift"}:
        return False
    if finding.policy in {"on-helper-upgrade", "latest"}:
        return True
    return allow_manual and finding.policy == "manual"


def write_checked_timestamp(lock: dict[str, Any]) -> None:
    if not LOCK_PATH.exists():
        return
    lock["lastChecked"] = datetime.now(UTC).isoformat()
    LOCK_PATH.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider", choices=["all", "codex", "claude-code"], default="all"
    )
    parser.add_argument(
        "--check", action="store_true", help="Report status without changing anything."
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Run managed update/install commands when policy allows it.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show update commands without running them.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Refresh every managed item, including installed and manual-policy items.",
    )
    parser.add_argument(
        "--allow-manual",
        action="store_true",
        help="Allow manual-policy items during --update.",
    )
    parser.add_argument("--no-plugins", action="store_true", help="Skip plugin checks.")
    parser.add_argument(
        "--write-checked",
        action="store_true",
        help="Update skills-lock.json lastChecked after a successful check.",
    )
    args = parser.parse_args()

    if args.update and args.check:
        parser.error("--check and --update are mutually exclusive")
    if not args.update:
        args.check = True

    lock = load_lock()
    findings = collect_findings(lock, args.provider, not args.no_plugins)
    print_findings(findings)

    failures = 0
    if args.update:
        for finding in findings:
            if not should_update(finding, args.force, args.allow_manual):
                continue
            assert finding.action is not None
            code = run_action(finding.action, args.dry_run)
            failures += 1 if code else 0
    elif args.write_checked:
        write_checked_timestamp(lock)

    actionable = [f for f in findings if f.status != "ok"]
    if actionable:
        print()
        print(
            "Review the non-ok items above. Use --update for policy-approved updates or --force for explicit refreshes."
        )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
