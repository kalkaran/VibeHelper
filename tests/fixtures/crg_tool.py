"""Install a local CRG stand-in for installer tests, without a network or host client."""

import os
import shutil
import sys
import venv
from pathlib import Path


def version():
    path = os.environ.get("CRG_VERSION_FILE")
    return Path(path).read_text().strip() if path else "1.0.0"


def generate_skills(root):
    for name in (
        "debug-issue",
        "explore-codebase",
        "refactor-safely",
        "review-changes",
    ):
        path = root / ".claude/skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name} from {version()}\n")


def cli():
    if sys.argv[1:] == ["--version"]:
        print("code-review-graph", version())
    else:
        with Path(os.environ.get("CRG_CALLS", "crg-calls")).open("a") as log:
            print(" ".join(sys.argv[1:]), file=log)
        if sys.argv[1] == "install" and "--no-skills" not in sys.argv:
            generate_skills(Path.cwd())


def install(bindir):
    env = bindir.parent / "crg-env"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(env)
    (site,) = (env / "lib").glob("python*/site-packages")
    package = site / "code_review_graph"
    package.mkdir()
    (package / "__init__.py").touch()
    shutil.copyfile(__file__, package / "skills.py")
    bindir.mkdir(exist_ok=True)
    entry = bindir / "code-review-graph"
    entry.write_text(
        f"#!{env / 'bin/python'}\nfrom code_review_graph.skills import cli\ncli()\n"
    )
    entry.chmod(0o755)


if __name__ == "__main__":
    install(Path(sys.argv[1]))
