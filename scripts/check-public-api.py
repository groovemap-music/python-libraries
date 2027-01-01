"""Tie the compatibility-controlled API surface to the version that ships it.

Consumers pin an immutable commit together with an exact version (`groovemap-runtime==<version>`).
If a name in `common.__all__` or `common.agent_tools.__all__` breaks while the version stays the
same, two commits that both claim that version disagree, and a consumer that moves its commit pin
breaks with no version change to warn it. This check prevents that.

`docs/public-api.json` records every public name, the parameters each callable accepts (names,
kinds and whether a default exists; annotations are not compared), the public members of each
class, and the version the surface belongs to. `--check` (the default) fails when:

- the current surface breaks the recorded one (a removed name, member or keyword, a new required
  parameter, a moved positional parameter, a sync function that became async or the reverse, a base
  class that was dropped, a changed constant or enum value, a new method on an exported `Protocol`,
  a changed `__call__` or context-manager method, a name that moved to another module, ...)
  and the version has not taken the bump a breaking change needs: the minor version while on 0.x,
  the major version from 1.0;
- the same holds against the recording in the newest release tag reachable from HEAD, so deleting or
  hand-editing `docs/public-api.json` cannot hide a break from the version that already shipped;
- the recording is otherwise out of date: an additive change, or a version bump not yet recorded.

Beside `__all__`, the recording covers the names in SERVICE_IMPORTS: helpers and constants that GrooveMap
services import by their module path although they are not exported. A name that is gone is reported as
removed, never as a traceback.

`--write` rewrites the recording, and refuses a breaking change the version has not been bumped for.
It also refuses while the recording is missing but the last release has one: restore it with
`git checkout <tag> -- docs/public-api.json` first.
"""

from __future__ import annotations

import annotationlib
import argparse
import ast
import importlib
import inspect
import json
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from packaging.version import InvalidVersion, Version


if TYPE_CHECKING:
    from collections.abc import Callable


ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "docs/public-api.json"
MODULES = ("common", "common.agent_tools")
# Names outside `__all__` that GrooveMap services import by their module path (found by reading the imports
# of the consumers' main branches). They keep their compatibility promise while they exist. `None` means
# every public name the module defines, for a module that services import whole.
SERVICE_IMPORTS: dict[str, tuple[str, ...] | None] = {
    "common.agent_tools.discovery": ("validate_media_filter",),
    "common.batch": ("DEFAULT_MAX_WRITE_S", "WRITE_CANCEL_GRACE_S"),
    "common.config": (
        "_build_amqp_url",
        "_build_neo4j_uri",
        "_build_postgres_connstr",
        "_build_valkey_url",
        "_coerce_port",
        "_is_truthy",
        "get_secret",
        "resolve_postgres_pool_sizes",
        "valkey_tls_query",
    ),
    "common.credit_roles": ("ALL_CATEGORIES", "ROLE_CATEGORIES", "categorize_role"),
    "common.delivery": ("requeues_spent",),
    "common.health_server": ("HealthHandler",),
    "common.postgres_resilient": ("is_permanent_operational_error",),
    "common.query_debug": ("log_explain_result", "log_profile_result"),
    "common.runtime_metrics": None,
    "common.telemetry": ("provider_generation", "tracer_provider"),
}
# Special methods that are part of a class's contract: what implementers define and callers use.
CONTRACT_DUNDERS = ("__call__", "__enter__", "__exit__", "__aenter__", "__aexit__", "__iter__", "__aiter__", "__await__")
_PLAIN_CONSTANTS = (bool, int, float, str, bytes, type(None))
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


def call_style(target: Any) -> str:
    """Return how a callable runs: a plain call, a coroutine to await, or a (async) generator to iterate."""
    function = inspect.unwrap(target)
    if inspect.isasyncgenfunction(function):
        return "async_generator"
    if inspect.iscoroutinefunction(function):
        return "coroutine"
    if inspect.isgeneratorfunction(function):
        return "generator"
    return "sync"


def describe_member(owner: type, name: str) -> dict[str, Any]:
    """Describe one public member of a class."""
    raw = inspect.getattr_static(owner, name)
    if isinstance(raw, property):
        return {"kind": "property"}
    if isinstance(raw, (staticmethod, classmethod)) or inspect.isfunction(raw):
        target = getattr(owner, name)
        return {"kind": "method", "signature": render_signature(target), "call": call_style(target)}
    if inspect.isclass(raw):
        return {"kind": "class"}
    if issubclass(owner, Enum) and name in owner.__members__:
        return {"kind": "attribute", "value": repr(owner.__members__[name].value)}
    return {"kind": "attribute"}


def plain_repr(value: Any) -> str | None:
    """Return a stable text for a constant built only from plain values (tuples and frozensets included), else None."""
    if isinstance(value, _PLAIN_CONSTANTS):
        return repr(value)
    if isinstance(value, tuple):
        parts = [plain_repr(item) for item in value]
        return None if None in parts else "(" + ", ".join(str(part) for part in parts) + ("," if len(parts) == 1 else "") + ")"
    if isinstance(value, frozenset):
        parts = [plain_repr(item) for item in value]
        return None if None in parts else "frozenset({" + ", ".join(sorted(str(part) for part in parts)) + "})"
    return None


def _is_contract_member(owner: type, name: str) -> bool:
    return (not name.startswith("_") or name in CONTRACT_DUNDERS) and _defined_in_common(owner, name)


def describe(value: Any) -> dict[str, Any]:
    """Describe one exported name."""
    if inspect.isclass(value):
        members = {
            name: describe_member(value, name)
            for name in sorted({*dir(value), *CONTRACT_DUNDERS})
            if hasattr(value, name) and _is_contract_member(value, name)
        }
        bases = [base.__qualname__ for base in inspect.getmro(value)[1:] if base is not object]
        return {
            "kind": "class",
            "signature": render_signature(value),
            "bases": bases,
            "protocol": bool(getattr(value, "_is_protocol", False)),
            # Marks a recording that lists the special methods too; older ones did not, so a `__call__` is not news to them.
            "special_methods": True,
            "members": members,
        }
    if callable(value):
        return {"kind": "function", "signature": render_signature(value), "call": call_style(value)}
    described: dict[str, Any] = {"kind": "value", "type": type(value).__name__}
    text = plain_repr(value)
    if text is not None:
        described["value"] = text
    return described


def public_names(module: Any) -> list[str]:
    """Return the public names a module defines itself: its classes and functions, and its plain constants."""
    names = []
    for name, value in vars(module).items():
        if name.startswith("_") or inspect.ismodule(value):
            continue
        if inspect.isclass(value) or inspect.isroutine(value):
            if getattr(value, "__module__", None) == module.__name__:
                names.append(name)
        elif plain_repr(value) is not None and name.isupper() and name != "TYPE_CHECKING":
            names.append(name)
    return sorted(names)


_MISSING = object()


def home_of(module_name: str, module: Any, name: str, value: Any) -> str | None:
    """Return the module an exported name is defined in, the path services import it by."""
    if module_name == "common":
        return module._EXPORTS[name][0]
    return value.__module__ if inspect.isclass(value) or inspect.isroutine(value) else None


def current_surface() -> dict[str, dict[str, Any]]:
    """Describe every name in the `__all__` of each compatibility-controlled module, and the SERVICE_IMPORTS.

    A name that is no longer there is left out, so the comparison reports it as removed.
    """
    surface: dict[str, dict[str, Any]] = {}
    for module_name in MODULES:
        module = importlib.import_module(module_name)
        entries: dict[str, dict[str, Any]] = {}
        for name in sorted(module.__all__):
            value = getattr(module, name, _MISSING)
            if value is _MISSING:
                continue
            entries[name] = describe(value)
            home = home_of(module_name, module, name, value)
            if home is not None:
                entries[name]["home"] = home
        surface[module_name] = entries
    for module_name, names in SERVICE_IMPORTS.items():
        module = importlib.import_module(module_name)
        wanted = public_names(module) if names is None else sorted(names)
        surface[module_name] = {name: describe(getattr(module, name)) for name in wanted if hasattr(module, name)}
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
    problems: list[str] = []
    if "value" in old and "value" in new and old["value"] != new["value"]:
        problems.append(f"{path} changed value from {old['value']} to {new['value']}")
    if "call" in old and "call" in new and old["call"] != new["call"]:
        problems.append(f"{path} changed from {old['call']} to {new['call']}: callers that await or iterate it break")
    problems.extend(f"{path}: {problem}" for problem in signature_breaks(old.get("signature"), new.get("signature")))
    if "bases" in old and "bases" in new:
        problems.extend(f"{path} no longer derives from {base}" for base in old["bases"] if base not in new["bases"])
    old_members = old.get("members", {})
    new_members = new.get("members", {})
    for name, member in old_members.items():
        problems.extend(entry_breaks(f"{path}.{name}", member, new_members.get(name)))
    if new.get("protocol") and "members" in old:
        # Every implementer of the protocol now lacks the new member.
        recorded_special = old.get("special_methods", False)
        problems.extend(
            f"{path} is a Protocol and gained the member {name!r}, which its implementers lack"
            for name in new_members
            if name not in old_members and (recorded_special or not name.startswith("__"))
        )
    return problems


def same_object(old_home: str, new_home: str, name: str) -> bool:
    """Return whether `old_home.name` still resolves to the very object `new_home.name` is."""
    try:
        old_value = getattr(importlib.import_module(old_home), name, _MISSING)
        new_value = getattr(importlib.import_module(new_home), name, _MISSING)
    except ImportError:
        return False
    return old_value is not _MISSING and old_value is new_value


def breaking_changes(
    old: dict[str, dict[str, Any]], new: dict[str, dict[str, Any]], resolves: Callable[[str, str, str], bool] = same_object
) -> list[str]:
    """Return every way `new` breaks a caller written against `old`.

    `resolves(old_home, new_home, name)` says whether a name that moved is still reachable at its old path.
    """
    problems: list[str] = []
    for module_name, names in old.items():
        current = new.get(module_name, {})
        for name, entry in names.items():
            found = current.get(name)
            problems.extend(entry_breaks(f"{module_name}.{name}", entry, found))
            old_home, new_home = entry.get("home"), (found or {}).get("home")
            if old_home and new_home and old_home != new_home and not resolves(old_home, new_home, name):
                problems.append(f"{module_name}.{name} moved from {old_home} to {new_home}, and the old path no longer reaches it")
    return problems


def allows_breaking(recorded: str, current: str) -> bool:
    """Return whether moving from `recorded` to `current` is the bump a breaking change needs."""
    old, new = Version(recorded), Version(current)
    if old.major == 0:
        return (new.major, new.minor) > (old.major, old.minor)
    return new.major > old.major


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run git in `root` with fixed arguments and return the finished process."""
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)  # noqa: S603, S607


def release_snapshot(root: Path = ROOT) -> tuple[str, dict[str, Any] | None] | None:
    """Return the newest release tag reachable from HEAD with the recording it carries, or None without a tag.

    The recording is None when that tag has none (a release from before the recording existed).
    """
    found: list[tuple[Version, str]] = []
    for tag in _git(root, "tag", "--merged", "HEAD", "--list", "v*").stdout.split():
        try:
            found.append((Version(tag.removeprefix("v")), tag))
        except InvalidVersion:
            continue
    if not found:
        return None
    tag = max(found)[1]
    shown = _git(root, "show", f"{tag}:docs/public-api.json")
    return tag, (json.loads(shown.stdout) if shown.returncode == 0 else None)


def evaluate(
    snapshot: dict[str, Any] | None,
    surface: dict[str, dict[str, Any]],
    version: str,
    release: tuple[str, dict[str, Any] | None] | None = None,
) -> tuple[list[str], list[str]]:
    """Return (breaking changes that block, reasons the recording is out of date).

    `snapshot` is the recording in the working tree and `release` the newest release tag with the recording
    it carries. A break blocks unless the version has taken the bump it needs over the recording it breaks.
    """
    blocking: list[str] = []
    stale: list[str] = []
    if release is not None and release[1] is not None:
        tag, released = release
        if not allows_breaking(released["version"], version):
            blocking.extend(f"{problem} (against the release {tag})" for problem in breaking_changes(released["modules"], surface))
    if snapshot is None:
        return blocking, [f"{SNAPSHOT.relative_to(ROOT)} is missing"]
    recorded_version = snapshot["version"]
    if not allows_breaking(recorded_version, version):
        blocking.extend(problem for problem in breaking_changes(snapshot["modules"], surface) if problem not in blocking)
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
    release = release_snapshot()
    if release is None:
        print("No release tag is reachable from HEAD, so the surface is compared only with the recording.")
    blocking, stale = evaluate(snapshot, surface, version, release)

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
        if snapshot is None and release is not None and release[1] is not None:
            sys.stderr.write(
                f"ERROR {SNAPSHOT.relative_to(ROOT)} is missing, but the release {release[0]} has one. Restore it with"
                f" `git checkout {release[0]} -- {SNAPSHOT.relative_to(ROOT)}` and write again, so a deleted recording cannot hide a break.\n"
            )
            return 1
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
