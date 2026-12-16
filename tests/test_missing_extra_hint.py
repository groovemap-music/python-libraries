"""A lazy export whose optional dependency is absent names the extra to install."""

import builtins
import sys

import pytest

import common


@pytest.mark.parametrize(
    ("export", "package", "extra"),
    [
        ("AsyncPostgreSQLPool", "psycopg", "postgres"),
        ("ResilientNeo4jDriver", "neo4j", "neo4j"),
        ("AsyncResilientRabbitMQ", "aio_pika", "rabbitmq"),
    ],
)
def test_missing_extra_names_the_install_hint(monkeypatch, export, package, extra):
    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name.partition(".")[0] == package:
            raise ModuleNotFoundError(f"No module named {package!r}", name=package)
        return real_import(name, *args, **kwargs)

    for module in [m for m in sys.modules if m.partition(".")[0] == package or m.startswith("common.")]:
        if module != "common":
            monkeypatch.delitem(sys.modules, module)
    monkeypatch.delitem(vars(common), export, raising=False)
    monkeypatch.setattr(builtins, "__import__", blocked)

    with pytest.raises(ModuleNotFoundError, match=rf"groovemap-runtime\[{extra}\]") as info:
        getattr(common, export)
    assert info.value.name == package


def test_unrelated_missing_module_is_not_relabelled(monkeypatch):
    def broken(_name):
        raise ModuleNotFoundError("No module named 'internal_typo'", name="internal_typo")

    monkeypatch.setattr(common, "import_module", broken)
    monkeypatch.delitem(vars(common), "OutageBackoff", raising=False)
    with pytest.raises(ModuleNotFoundError, match="internal_typo") as info:
        common.OutageBackoff  # noqa: B018
    assert "groovemap-runtime[" not in str(info.value)
