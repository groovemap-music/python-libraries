"""Fail when `release.yml` grants less than the reusable release workflow it calls declares.

GitHub refuses to start a workflow whose called workflow asks for a permission its caller does not
grant (`startup_failure`, no jobs, no log). That happened to the v0.3.0 release: the pinned
`reusable-release.yml` declares `packages: write` and `release.yml` did not grant it. This reads the
reusable workflow at the pinned commit (fetched once into the git directory, like the hygiene
script) and compares its workflow-level and job-level permissions with the caller's.

Standard library only: `python3 -I scripts/check-release-permissions.py [--callee FILE]`.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CALLER = ".github/workflows/release.yml"
USES = re.compile(
    r"^[ \t]*uses:[ \t]+groovemap-music/automation/(\.github/workflows/[\w.-]+\.yml)@([0-9a-f]{40}) # v[0-9]+\.[0-9]+\.[0-9]+[ \t]*$", re.MULTILINE
)
VERIFIER = ROOT / "scripts/verify-automation-pin.py"
LEVEL = {"none": 0, "read": 1, "write": 2}
ALL = {"read-all": "read", "write-all": "write"}
SCOPES = [
    *("actions", "attestations", "checks", "contents", "deployments", "discussions", "id-token", "issues", "models"),
    *("packages", "pages", "pull-requests", "repository-projects", "security-events", "statuses"),
]


def declared(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """Return (workflow-level, union of job-level) permissions of a workflow, as scope -> level."""
    workflow: dict[str, str] = {}
    jobs: dict[str, str] = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)permissions:\s*(\S*)\s*(#.*)?$", line)
        if not match:
            continue
        indent, scalar = len(match.group(1)), match.group(2)
        target = workflow if indent == 0 else jobs
        grants: dict[str, str] = {}
        if scalar in ALL:
            grants = dict.fromkeys(SCOPES, ALL[scalar])
        elif not scalar:
            for entry in lines[index + 1 :]:
                item = re.match(r"^(\s+)([\w-]+):\s*(\w+)\s*(#.*)?$", entry)
                if not item or len(item.group(1)) <= indent:
                    break
                grants[item.group(2)] = item.group(3)
        for scope, level in grants.items():
            if LEVEL.get(level, 0) > LEVEL.get(target.get(scope, "none"), 0):
                target[scope] = level
    return workflow, jobs


def shortfalls(caller: str, callee: str) -> list[str]:
    """Return each permission the callee declares that the caller does not grant."""
    granted, _ = declared(caller)
    workflow, jobs = declared(callee)
    wanted = dict(jobs)
    for scope, level in workflow.items():
        if LEVEL.get(level, 0) > LEVEL.get(wanted.get(scope, "none"), 0):
            wanted[scope] = level
    return [
        f"{scope}: {level} is declared by the reusable workflow, but {CALLER} grants {granted.get(scope, 'none')}"
        for scope, level in sorted(wanted.items())
        if LEVEL.get(level, 0) > LEVEL.get(granted.get(scope, "none"), 0)
    ]


def _git(*args: str, cwd: Path | None = None) -> str:
    """Run git with a fixed argv and return its stdout."""
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout  # noqa: S603, S607


def fetch(path: str, pin: str, root: Path = ROOT) -> str:
    """Return `path` of groovemap-music/automation at `pin`, cached under the git directory."""
    common = Path(_git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root).strip())
    cache = common / "release-permissions" / pin / path
    if not cache.is_file():
        verified = subprocess.run([sys.executable, "-I", str(VERIFIER), "--verify"], check=False, capture_output=True, text=True)  # noqa: S603
        if verified.returncode != 0:
            raise SystemExit(verified.stderr.strip() or "ERROR automation pin is not verified; refusing to fetch it")
        cache.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache.parent) as work:
            source = f"--git-dir={work}/source"
            _git("init", "--quiet", "--bare", f"{work}/source")
            _git(source, "fetch", "--quiet", "--depth=1", "--no-tags", "https://github.com/groovemap-music/automation.git", pin)
            Path(work, "callee").write_text(_git(source, "show", f"{pin}:{path}"), encoding="utf-8")
            Path(work, "callee").replace(cache)
    return cache.read_text(encoding="utf-8")


def main(argv: list[str]) -> int:
    """Return nonzero when the caller grants less than the pinned reusable workflow declares."""
    caller = (ROOT / CALLER).read_text(encoding="utf-8")
    called = USES.search(caller)
    if not called:
        sys.stderr.write(f"ERROR {CALLER} must call a groovemap-music/automation reusable workflow at a full commit SHA with a `# vX.Y.Z` comment\n")
        return 1
    callee = Path(argv[argv.index("--callee") + 1]).read_text(encoding="utf-8") if "--callee" in argv else fetch(called.group(1), called.group(2))
    found = shortfalls(caller, callee)
    sys.stderr.writelines(f"ERROR {line}\n" for line in found)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
