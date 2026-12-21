"""Guard: path literals in tests/ and scripts/ must match tracked files in exact case.

macOS filesystems are case-insensitive by default, so ``ROOT / "justfile"`` passes there and
fails on Linux CI when the tracked file is ``Justfile``. This catches that class on any host.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("tests", "scripts")


def tracked_paths() -> set[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout  # noqa: S607
    files = {p for p in out.split("\0") if p}
    dirs = {str(parent) for f in files for parent in Path(f).parents if str(parent) != "."}
    return files | dirs


def _div_chain(node: ast.AST) -> list[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return [*_div_chain(node.left), *_div_chain(node.right)]
    return [node]  # type: ignore[list-item]


def path_literals(tree: ast.AST) -> list[tuple[int, str]]:
    """Return (line, relative path) for ``root / "a" / "b"`` chains and "a/b" constants."""
    found: list[tuple[int, str]] = []
    chain_children: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and id(node) not in chain_children:
            parts = _div_chain(node)
            for sub in ast.walk(node):
                chain_children.add(id(sub))
            consts = [p.value for p in parts if isinstance(p, ast.Constant) and isinstance(p.value, str)]
            if len(consts) == len(parts) - 1 and not isinstance(parts[0], ast.Constant) and consts:
                found.append((node.lineno, "/".join(consts)))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "/" in node.value and not any(c.isspace() for c in node.value):
            found.append((node.lineno, node.value.strip("/")))
    return found


def case_only_mismatches(source: str, tracked: set[str]) -> list[str]:
    folded = {}
    for p in tracked:
        folded.setdefault(p.casefold(), set()).add(p)
    bad = []
    for line, rel in path_literals(ast.parse(source)):
        if rel in tracked:
            continue
        matches = folded.get(rel.casefold())
        if matches:
            bad.append(f"line {line}: {rel!r} matches only case-insensitively ({', '.join(sorted(matches))})")
    return bad


def test_path_literals_match_tracked_case() -> None:
    tracked = tracked_paths()
    problems = []
    for top in SCANNED:
        for py in sorted((ROOT / top).rglob("*.py")):
            rel = py.relative_to(ROOT).as_posix()
            if rel not in tracked:
                continue
            problems += [f"{rel}: {m}" for m in case_only_mismatches(py.read_text(encoding="utf-8"), tracked)]
    assert not problems, "case-only path mismatches:\n" + "\n".join(problems)


def test_guard_detects_the_justfile_regression() -> None:
    tracked = {"Justfile", "README.md", "docs/Guide.md"}
    assert case_only_mismatches('(ROOT / "justfile").read_text()', tracked)
    assert case_only_mismatches('open("docs/guide.md")', tracked)
    assert not case_only_mismatches('(ROOT / "Justfile").read_text()', tracked)
    assert not case_only_mismatches('(ROOT / "missing.txt")', tracked)
