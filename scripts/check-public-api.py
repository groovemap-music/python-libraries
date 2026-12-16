"""Tie the compatibility-controlled API surface to the version that ships it.

Consumers pin an immutable commit together with an exact version (`groovemap-runtime==<version>`).
If a name in `common.__all__` or `common.agent_tools.__all__` breaks while the version stays the
same, two commits that both claim that version disagree, and a consumer that moves its commit pin
breaks with no version change to warn it. This check prevents that.

`docs/public-api.json` records every public name, the parameters each callable accepts (names,
kinds and whether a default exists; annotations are not compared), the public members of each
class, and the version the surface belongs to. `--check` (the default) fails when:

- the current surface breaks the recorded one (a removed name, member or keyword, a new required
  parameter, a moved positional parameter, ...) and the version has not taken the bump a breaking
  change needs: the minor version while on 0.x, the major version from 1.0;
- the recording is otherwise out of date: an additive change, or a version bump not yet recorded.

`--write` rewrites the recording, and refuses a breaking change the version has not been bumped for.
"""

from __future__ import annotations

import annotationlib
import argparse
import ast
import importlib
import inspect
import json
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.version import Version


ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "docs/public-api.json"
MODULES = ("common", "common.agent_tools")
SCHEMA_VERSION = 1


class _Default:
    """Render every default as `...`: the presence of a default is the contract, not its value."""

    def __repr__(self) -> str:
        return "..."


_DEFAULT = _Default()


def render_signature(target: Any) -> str | None:
    """Return the signature of `target` without annotations or default values, or None if it has none."""
    try:
        # Annotations are not compared; FORWARDREF avoids evaluating names imported only for type checking.
        signature = inspect.signature(target, annotation_format=annotationlib.Format.FORWARDREF)
    except TypeError, ValueError:
        return None
    parameters = [
        parameter.replace(
            annotation=inspect.Parameter.empty,
            default=_DEFAULT if parameter.default is not inspect.Parameter.empty else inspect.Parameter.empty,
        )
        for parameter in signature.parameters.values()
    ]
    return str(signature.replace(parameters=parameters, return_annotation=inspect.Signature.empty))


def _defined_in_common(owner: type, name: str) -> bool:
    """Return whether `name` is defined on a class of `owner`'s MRO that belongs to these packages."""
    for base in inspect.getmro(owner):
        if name in vars(base):
            return base.__module__.split(".")[0] == "common"
    return False


def describe_member(owner: type, name: str) -> dict[str, Any]:
    """Describe one public member of a class."""
    raw = inspect.getattr_static(owner, name)
    if isinstance(raw, property):
        return {"kind": "property"}
    if isinstance(raw, (staticmethod, classmethod)) or inspect.isfunction(raw):
        return {"kind": "method", "signature": render_signature(getattr(owner, name))}
    if inspect.isclass(raw):
        return {"kind": "class"}
    return {"kind": "attribute"}


def describe(value: Any) -> dict[str, Any]:
    """Describe one exported name."""
    if inspect.isclass(value):
        members = {name: describe_member(value, name) for name in sorted(dir(value)) if not name.startswith("_") and _defined_in_common(value, name)}
        return {"kind": "class", "signature": render_signature(value), "members": members}
    if callable(value):
        return {"kind": "function", "signature": render_signature(value)}
    return {"kind": "value", "type": type(value).__name__}


def current_surface() -> dict[str, dict[str, Any]]:
    """Describe every name in the `__all__` of each compatibility-controlled module."""
    surface: dict[str, dict[str, Any]] = {}
    for module_name in MODULES:
        module = importlib.import_module(module_name)
        surface[module_name] = {name: describe(getattr(module, name)) for name in sorted(module.__all__)}
    return surface


def current_version(root: Path = ROOT) -> str:
    """Return the synchronized version of both distributions."""
    versions = {tomllib.loads((root / relative).read_text())["project"]["version"] for relative in ("pyproject.toml", "agent-tools/pyproject.toml")}
    if len(versions) != 1:
        raise SystemExit(f"ERROR the two distributions disagree on their version: {sorted(versions)}")
    return versions.pop()


@dataclass(frozen=True)
class Parameter:
    """One parameter of a recorded or current signature."""

    name: str
    kind: str
    required: bool

    @property
    def positional(self) -> bool:
        return self.kind in ("POSITIONAL_ONLY", "POSITIONAL_OR_KEYWORD")

    @property
    def keyword(self) -> bool:
        return self.kind in ("POSITIONAL_OR_KEYWORD", "KEYWORD_ONLY")


def parse_signature(text: str) -> list[Parameter]:
    """Parse a rendered signature such as `(a, /, b=..., *args, c, **kwargs)` into its parameters."""
    function = ast.parse(f"def _{text}: pass").body[0]
    assert isinstance(function, ast.FunctionDef)
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    first_default = len(positional) - len(arguments.defaults)
    parameters = [
        Parameter(item.arg, "POSITIONAL_ONLY" if index < len(arguments.posonlyargs) else "POSITIONAL_OR_KEYWORD", index < first_default)
        for index, item in enumerate(positional)
    ]
    if arguments.vararg is not None:
        parameters.append(Parameter(arguments.vararg.arg, "VAR_POSITIONAL", False))
    parameters.extend(
        Parameter(item.arg, "KEYWORD_ONLY", default is None) for item, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
    )
    if arguments.kwarg is not None:
        parameters.append(Parameter(arguments.kwarg.arg, "VAR_KEYWORD", False))
    return parameters


def signature_breaks(old_text: str | None, new_text: str | None) -> list[str]:
    """Return how a call that `old_text` accepted can fail against `new_text`."""
    if old_text is None or old_text == new_text:
        return []
    if new_text is None:
        return ["its signature can no longer be inspected"]
    old, new = parse_signature(old_text), parse_signature(new_text)
    new_positional = [parameter.name for parameter in new if parameter.positional]
    new_by_name = {parameter.name: parameter for parameter in new}
    new_kinds = {parameter.kind for parameter in new}
    problems: list[str] = []
    for index, parameter in enumerate(item for item in old if item.positional):
        if index >= len(new_positional):
            if "VAR_POSITIONAL" not in new_kinds:
                problems.append(f"positional parameter {index + 1} ({parameter.name!r}) was removed")
        elif parameter.name in new_positional and new_positional.index(parameter.name) != index:
            problems.append(f"positional parameter {parameter.name!r} moved from position {index + 1} to {new_positional.index(parameter.name) + 1}")
    for parameter in old:
        if not parameter.keyword:
            continue
        replacement = new_by_name.get(parameter.name)
        if replacement is None and "VAR_KEYWORD" not in new_kinds:
            problems.append(f"keyword argument {parameter.name!r} was removed")
        elif replacement is not None and not replacement.keyword:
            problems.append(f"parameter {parameter.name!r} can no longer be passed by keyword")
    old_kinds = {parameter.kind for parameter in old}
    for kind, label in (("VAR_POSITIONAL", "*args"), ("VAR_KEYWORD", "**kwargs")):
        if kind in old_kinds and kind not in new_kinds:
            problems.append(f"{label} is no longer accepted")
    old_by_name = {parameter.name: parameter for parameter in old}
    old_positional = [parameter for parameter in old if parameter.positional]
    for parameter in new:
        if parameter.kind == "POSITIONAL_ONLY":
            # Callers cannot name a positional-only parameter, so it answers for the old one at its position.
            index = new_positional.index(parameter.name)
            previous = old_positional[index] if index < len(old_positional) else None
        else:
            previous = old_by_name.get(parameter.name)
        if parameter.required and (previous is None or not previous.required):
            problems.append(f"parameter {parameter.name!r} is now required")
    return problems


def entry_breaks(path: str, old: dict[str, Any], new: dict[str, Any] | None) -> list[str]:
    """Return the breaking differences between two descriptions of one name or member."""
    if new is None:
        return [f"{path} was removed"]
    if old["kind"] != new["kind"]:
        return [f"{path} changed from a {old['kind']} to a {new['kind']}"]
    if old["kind"] == "value" and old["type"] != new["type"]:
        return [f"{path} changed type from {old['type']} to {new['type']}"]
    problems = [f"{path}: {problem}" for problem in signature_breaks(old.get("signature"), new.get("signature"))]
    for name, member in old.get("members", {}).items():
        problems.extend(entry_breaks(f"{path}.{name}", member, new["members"].get(name)))
    return problems


def breaking_changes(old: dict[str, dict[str, Any]], new: dict[str, dict[str, Any]]) -> list[str]:
    """Return every way `new` breaks a caller written against `old`."""
    problems: list[str] = []
    for module_name, names in old.items():
        current = new.get(module_name, {})
        for name, entry in names.items():
            problems.extend(entry_breaks(f"{module_name}.{name}", entry, current.get(name)))
    return problems


def allows_breaking(recorded: str, current: str) -> bool:
    """Return whether moving from `recorded` to `current` is the bump a breaking change needs."""
    old, new = Version(recorded), Version(current)
    if old.major == 0:
        return (new.major, new.minor) > (old.major, old.minor)
    return new.major > old.major


def evaluate(snapshot: dict[str, Any], surface: dict[str, dict[str, Any]], version: str) -> tuple[list[str], list[str]]:
    """Return (breaking changes that block, reasons the recording is out of date)."""
    recorded_version = snapshot["version"]
    breaks = breaking_changes(snapshot["modules"], surface)
    blocking = [] if allows_breaking(recorded_version, version) else breaks
    stale: list[str] = []
    if recorded_version != version:
        stale.append(f"the recording is for {recorded_version}, the distributions are {version}")
    if snapshot["modules"] != surface:
        stale.append("the public surface changed since it was recorded")
    return blocking, stale


def render(surface: dict[str, dict[str, Any]], version: str) -> str:
    """Return the recording for `surface` at `version`."""
    return json.dumps({"schema_version": SCHEMA_VERSION, "version": version, "modules": surface}, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Check or rewrite the recorded public API surface."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite docs/public-api.json for the current surface and version")
    args = parser.parse_args(argv)

    surface = current_surface()
    version = current_version()
    snapshot = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else None
    if snapshot is not None and snapshot.get("schema_version") != SCHEMA_VERSION:
        sys.stderr.write(f"ERROR {SNAPSHOT.relative_to(ROOT)} has an unknown schema_version\n")
        return 2
    blocking, stale = evaluate(snapshot, surface, version) if snapshot is not None else ([], [f"{SNAPSHOT.relative_to(ROOT)} is missing"])

    if blocking:
        sys.stderr.write(
            f"ERROR the compatibility-controlled API breaks at version {version}, which already shipped it:\n"
            + "".join(f"  {problem}\n" for problem in blocking)
            + "A breaking change carries the version bump in the same change: run `just bump`"
            " (minor on 0.x, major from 1.0), which also re-records the surface. Otherwise restore"
            " the old names and parameters (a deprecated alias keeps callers working).\n"
        )
        return 1
    if args.write:
        SNAPSHOT.write_text(render(surface, version))
        print(f"Recorded the public API surface of {version} in {SNAPSHOT.relative_to(ROOT)}.")
        return 0
    if stale:
        sys.stderr.write(
            f"ERROR {SNAPSHOT.relative_to(ROOT)} is out of date: "
            + "; ".join(stale)
            + ".\nNothing breaks a recorded name; run `just public-api-record` and commit the result.\n"
        )
        return 1
    print(f"The public API surface matches the recording for {version}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
