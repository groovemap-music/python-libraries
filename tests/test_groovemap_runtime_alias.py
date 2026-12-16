"""``groovemap_runtime`` is a collision-free alias of ``common``, not a copy."""

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

import common
import groovemap_runtime


def test_alias_submodule_is_the_same_module_object() -> None:
    alias = importlib.import_module("groovemap_runtime.config")
    real = importlib.import_module("common.config")
    assert alias is real
    assert real.__spec__.name == "common.config"


def test_alias_exports_match_common() -> None:
    assert groovemap_runtime.__all__ == common.__all__
    assert groovemap_runtime.setup_logging is common.setup_logging
    assert groovemap_runtime.CircuitBreaker is common.CircuitBreaker


def test_from_import_of_submodule_names() -> None:
    from groovemap_runtime import errors
    from groovemap_runtime.errors import describe_exception

    assert errors is importlib.import_module("common.errors")
    assert describe_exception is common.describe_exception


def test_unknown_names_raise_the_normal_errors() -> None:
    with pytest.raises(AttributeError):
        groovemap_runtime.not_a_thing  # noqa: B018
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("groovemap_runtime.not_a_module")


def test_wheel_ships_both_import_packages() -> None:
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert '"src/common"' in text
    assert '"src/groovemap_runtime"' in text
    assert (Path(groovemap_runtime.__file__).parent / "py.typed").is_file()


def test_alias_works_in_a_fresh_interpreter() -> None:
    code = "import groovemap_runtime.config as a, common.config as b; assert a is b; print('ok')"
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False)  # noqa: S603
    assert result.stdout.strip() == "ok", result.stderr
