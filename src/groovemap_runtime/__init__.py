"""Collision-free import name for ``groovemap-runtime``.

The runtime's original top-level package is ``common``, a name any service or third-party
distribution may also use. ``groovemap_runtime`` is the same code under a name that belongs to
this distribution. It is an alias, not a copy: ``groovemap_runtime.config`` *is*
``common.config``, so classes, module state and ``isinstance`` checks agree whichever name
imported them. ``common`` keeps working unchanged. New code should prefer ``groovemap_runtime``.
"""

import sys
from importlib import import_module
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from typing import TYPE_CHECKING, Any

import common


if TYPE_CHECKING:
    from types import ModuleType

__all__ = common.__all__
__path__: list[str] = []  # a package, so ``groovemap_runtime.<module>`` resolves through the alias finder

_ALIAS = __name__
_TARGET = common.__name__


class _AliasLoader(Loader):
    """Hand back the real ``common.*`` module object under the ``groovemap_runtime.*`` name."""

    def __init__(self, target: str) -> None:
        self._target = target
        self._module: ModuleType | None = None
        self._spec: ModuleSpec | None = None

    def create_module(self, spec: ModuleSpec) -> ModuleType:  # noqa: ARG002
        self._module = import_module(self._target)
        self._spec = self._module.__spec__
        return self._module

    def exec_module(self, module: ModuleType) -> None:
        # The import machinery stamps the alias spec on the shared module; put the real one back.
        module.__spec__ = self._spec


class _AliasFinder(MetaPathFinder):
    def find_spec(self, fullname: str, path: Any = None, target: ModuleType | None = None) -> ModuleSpec | None:  # noqa: ARG002
        if not fullname.startswith(f"{_ALIAS}."):
            return None
        real = _TARGET + fullname[len(_ALIAS) :]
        try:
            real_spec = import_module(real).__spec__
        except ModuleNotFoundError as exc:
            if exc.name == real or real.startswith(f"{exc.name}."):
                return None  # genuinely absent: normal ModuleNotFoundError for the alias name
            raise  # a missing optional dependency: let its install hint through
        spec = ModuleSpec(fullname, _AliasLoader(real), is_package=real_spec is not None and real_spec.submodule_search_locations is not None)
        return spec


if not any(isinstance(finder, _AliasFinder) for finder in sys.meta_path):
    sys.meta_path.insert(0, _AliasFinder())


def __getattr__(name: str) -> Any:
    """Serve exports and submodules from ``common``."""
    try:
        return getattr(common, name)
    except AttributeError:
        pass
    try:
        return import_module(f"{_ALIAS}.{name}")
    except ModuleNotFoundError as exc:
        if exc.name == f"{_ALIAS}.{name}":
            raise AttributeError(f"module {_ALIAS!r} has no attribute {name!r}") from exc
        raise
