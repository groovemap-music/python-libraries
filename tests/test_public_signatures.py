"""Every public callable can be introspected at run time.

`inspect.signature` and `typing.get_type_hints` are what FastAPI `Depends`, pydantic `validate_call` and
documentation tools call. Python 3.14 evaluates annotations lazily, so an annotation name imported only
under `TYPE_CHECKING` looks fine until one of them asks for it and gets a `NameError`.
"""

from __future__ import annotations

import inspect
import typing
from typing import Any

import pytest

import common
import common.agent_tools as agent_tools


def _public_members(owner: type) -> list[tuple[str, Any]]:
    members = []
    for name, value in vars(owner).items():
        if name.startswith("_") and name not in {"__init__", "__call__"}:
            continue
        raw = value.__func__ if isinstance(value, classmethod | staticmethod) else value
        if isinstance(raw, property):
            raw = raw.fget
        if inspect.isfunction(raw):
            members.append((name, raw))
    return members


def _callables() -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    for owner in (common, agent_tools):
        found.extend(_from_all(owner))
    return found


def _from_all(owner: Any) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    for name in owner.__all__:
        value = getattr(owner, name)
        if not callable(value):
            continue
        if isinstance(value, type) and issubclass(value, BaseException):
            continue  # builtin exception types have no introspectable signature, with or without annotations
        found.append((name, value))
        if isinstance(value, type):
            found.extend((f"{name}.{member}", func) for member, func in _public_members(value))
    return found


CALLABLES = _callables()


def test_the_public_api_is_not_empty() -> None:
    assert len(CALLABLES) > 50


@pytest.mark.parametrize("target", [target for _, target in CALLABLES], ids=[name for name, _ in CALLABLES])
def test_signature_and_type_hints_resolve(target: Any) -> None:
    inspect.signature(target)
    typing.get_type_hints(target)
