"""Verify that every groovemap-music/automation pin is the release its version comment names.

A caller pins the shared automation as `@<40 lowercase hex> # vX.Y.Z`. The SHA is what runs; the
comment is what Dependabot moves. This script fails closed on anything it cannot read with certainty,
and `--verify` asks automation's own tag refs whether the SHA is the commit the tag peels to:

    git ls-remote https://github.com/groovemap-music/automation.git refs/tags/vX.Y.Z refs/tags/vX.Y.Z^{}

The SHA itself is never resolved: that would also resolve commits that only exist in forks.

Standard library only (`python3 -I scripts/verify-automation-pin.py [--verify] [WORKFLOW]`). With a
WORKFLOW name such as `reusable-ci.yml`, it prints the one verified SHA that pins that workflow.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REMOTE = "https://github.com/groovemap-music/automation.git"
NAMED = "groovemap-music/automation"
PIN = re.compile(
    r"[ \t]*(?:-[ \t]+)?uses:[ \t]+groovemap-music/automation/\.github/workflows/([A-Za-z0-9._-]+\.yml)@([0-9a-f]{40}) # (v[0-9]+\.[0-9]+\.[0-9]+)"
)
# Any other action must still be a plain, unquoted `owner/repo[/path]@<40 lowercase hex>` use.
OTHER_USE = re.compile(r"[ \t]*(?:-[ \t]+)?uses:[ \t]+[A-Za-z0-9._/-]+@[0-9a-f]{40}(?:[ \t]+#.*)?")
USES_KEY = re.compile(r"(?<![A-Za-z0-9_-])uses(?![A-Za-z0-9_-])", re.IGNORECASE)
LINE_BREAKS = {"\x85", "\u2028", "\u2029"}


class PinError(Exception):
    """A pin, or the file around it, that this verifier refuses to trust."""


def problems(name: str, text: str) -> list[str]:
    """Return every reason `text` of the workflow `name` cannot be read with certainty."""
    found: list[str] = []
    for char in sorted(set(text)):
        if (unicodedata.category(char) == "Cc" and char not in "\n\t\r") or char in LINE_BREAKS:
            found.append(f"{name}: control or line-break character U+{ord(char):04X} could hide a reference")
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    for number, line in enumerate(lines, 1):
        if "\r" in line:
            found.append(f"{name}:{number}: bare carriage return")
    for number, line in enumerate(lines, 1):
        where = f"{name}:{number}"
        if "\t" in line:
            found.append(f"{where}: tab character")
        if "\\" in line:
            found.append(f"{where}: backslash (escapes and line folding could hide a reference)")
        if re.match(r"[ ]*(?:-[ ]+)*[?:]([ ]|$)", line):
            found.append(f"{where}: explicit key or value indicator at line start")
        if NAMED in line.lower() and not PIN.fullmatch(line):
            found.append(f"{where}: names {NAMED} but is not exactly `uses: ...@<40 lowercase hex> # vX.Y.Z`")
        elif USES_KEY.search(line) and not (PIN.fullmatch(line) or OTHER_USE.fullmatch(line)):
            found.append(f"{where}: a `uses` token outside a plain `uses: owner/repo@<40 hex>` line (quoted, flow, anchored, split or commented)")
    return found


def pins(text: str) -> list[tuple[str, str, str]]:
    """Return (workflow file, SHA, tag) for each automation pin line of a checked workflow."""
    return [match.groups() for line in text.replace("\r\n", "\n").split("\n") if (match := PIN.fullmatch(line))]  # type: ignore[misc]


def peeled(output: str, tag: str) -> str:
    """Return the commit `tag` peels to from `git ls-remote` output, or raise PinError."""
    direct: str | None = None
    annotated: str | None = None
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{40}", parts[0]):
            raise PinError(f"unreadable ls-remote line: {line!r}")
        sha, ref = parts
        if ref == f"refs/tags/{tag}":
            if direct is not None:
                raise PinError(f"duplicate ref for {tag}")
            direct = sha
        elif ref == f"refs/tags/{tag}^{{}}":
            if annotated is not None:
                raise PinError(f"duplicate peeled ref for {tag}")
            annotated = sha
        else:
            raise PinError(f"unexpected ref {ref!r} while looking up {tag}")
    if direct is None:
        raise PinError(f"{tag} is not a tag of {NAMED}" if annotated is None else f"{tag} has a peeled ref but no tag object")
    return annotated or direct


def check(sha: str, tag: str, output: str) -> None:
    """Raise PinError unless `sha` is the commit `tag` peels to in `output`."""
    actual = peeled(output, tag)
    if actual != sha:
        raise PinError(f"{tag} peels to {actual}, not the pinned {sha}")


def ls_remote(tag: str) -> str:
    """Return the tag and peeled-tag refs of automation's own repository."""
    refs = [f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"]
    result = subprocess.run(  # noqa: S603
        ["git", "ls-remote", REMOTE, *refs],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        env={"GIT_TERMINAL_PROMPT": "0", "PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/")},
    )
    if result.returncode != 0:
        raise PinError(f"git ls-remote failed: {result.stderr.strip()}")
    return result.stdout


def collect(workflows: Path) -> list[tuple[str, str, str, str]]:
    """Return (file, workflow, SHA, tag) for every automation pin, raising PinError on any problem."""
    files = sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")])
    found: list[str] = []
    result: list[tuple[str, str, str, str]] = []
    for path in files:
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            found.append(f"{path.name}: not valid UTF-8")
            continue
        found.extend(problems(path.name, text))
        result.extend((path.name, *pin) for pin in pins(text))
    if found:
        raise PinError("\n".join(found))
    if not result:
        raise PinError(f"no {NAMED} pin found under {workflows}")
    return result


def main(argv: list[str]) -> int:
    """Return nonzero when a pin is malformed or, with --verify, is not the release it names."""
    verify = "--verify" in argv
    names = [argument for argument in argv if not argument.startswith("--")]
    try:
        found = collect(ROOT / ".github/workflows")
        if verify:
            for tag in sorted({tag for *_, tag in found}):
                output = ls_remote(tag)
                for _, _, sha, pinned in found:
                    if pinned == tag:
                        check(sha, tag, output)
        if names:
            shas = {sha for _, workflow, sha, _ in found if workflow == names[0]}
            if len(shas) != 1:
                raise PinError(f"{names[0]} must be pinned to exactly one SHA, found {len(shas)}")
            sys.stdout.write(f"{shas.pop()}\n")
    except (PinError, subprocess.TimeoutExpired) as error:
        sys.stderr.write(f"ERROR automation pin: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
