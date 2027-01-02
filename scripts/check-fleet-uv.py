"""Fail unless this shell runs the fleet uv and every tracked `uv.lock` has the revision it writes.

This is the rule of the `Require the fleet uv version` step in groovemap-music/automation's reusable
CI (docs/interfaces.md, "Fleet uv version"), run before CI so that a lock written by another uv is
caught locally. uv stamps its own lock revision whenever it rewrites a lock (uv 0.12.21 writes 3,
0.13.7 writes 5), so a `uv` other than the `.mise.toml` pin silently changes the lock. Commitizen's
`uv` version provider runs the `uv` on `PATH`, which is how `just bump` once wrote revision 3.

Standard library only, so that it runs before and without uv: `python3 -I scripts/check-fleet-uv.py`. It must also
parse on any `python3`, so that an old one stops with the one-line message below instead of a SyntaxError: no
parenthesis-free `except A, B` (Python 3.14 only) and no module-level import that needs a newer interpreter.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


try:
    import tomllib
except ImportError:  # `python3` on PATH is older than 3.11, so it is not the mise-pinned interpreter
    raise SystemExit(
        f"ERROR needs Python 3.11 or newer to read .mise.toml, found {sys.version.split()[0]} on PATH; "
        'activate mise (`mise install`, then `eval "$(mise activate)"`) or run `mise exec -- just setup`'
    ) from None


ROOT = Path(__file__).resolve().parents[1]
# The lock revision each fleet uv writes; keep in step with the automation interface documentation.
LOCK_REVISIONS = {"0.13.7": 5}


def pinned_version(root: Path = ROOT) -> str:
    """Return the uv version pinned in `.mise.toml`."""
    tools = tomllib.loads((root / ".mise.toml").read_text(encoding="utf-8")).get("tools", {})
    version = tools.get("uv")
    if not isinstance(version, str):
        raise SystemExit("uv is not pinned in .mise.toml")
    return version


def running_version() -> str | None:
    """Return the version `uv --version` reports on `PATH`, or None when uv is unavailable."""
    try:
        reported = subprocess.run(["uv", "--version"], check=True, capture_output=True, text=True).stdout.split()  # noqa: S607 -- the PATH uv is the one under test
    except OSError:
        return None
    except subprocess.CalledProcessError:
        return None
    return reported[1] if len(reported) >= 2 else None


def tracked_locks(root: Path = ROOT) -> list[Path]:
    """Return every tracked `uv.lock`."""
    listing = subprocess.run(["git", "ls-files", "-z", "--", ":(glob)**/uv.lock"], cwd=root, check=True, capture_output=True, text=True).stdout  # noqa: S607
    return [root / name for name in listing.split("\0") if name]


def problems(root: Path = ROOT, *, running: str | None = None, check_tool: bool = True) -> list[str]:
    """Return what differs from the fleet uv: the running uv and each tracked lock's revision."""
    version = pinned_version(root)
    if version not in LOCK_REVISIONS:
        return [f".mise.toml pins uv {version}, which this check has no lock revision for; add it to LOCK_REVISIONS"]
    found: list[str] = []
    if check_tool:
        reported = running if running is not None else running_version()
        if reported is None:
            found.append(f"fleet uv is {version}, but uv is not available; pin uv in .mise.toml and run `mise install`")
        elif reported != version:
            found.append(f"fleet uv is {version}, but this shell runs uv {reported}; run through mise (`mise exec -- just ...`)")
    for lock in tracked_locks(root):
        revision = tomllib.loads(lock.read_text(encoding="utf-8")).get("revision", "none")
        if revision != LOCK_REVISIONS[version]:
            found.append(
                f"{lock.relative_to(root)} has lock revision {revision}, but fleet uv {version} writes {LOCK_REVISIONS[version]}; run `mise exec -- uv lock --refresh`"
            )
    return found


def main(argv: list[str]) -> int:
    """Print every difference and return nonzero when there is one; `--locks-only` skips the uv check."""
    found = problems(check_tool="--locks-only" not in argv)
    sys.stderr.writelines(f"ERROR {line}\n" for line in found)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
