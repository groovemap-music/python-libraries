"""Tests that the agent_tools package and its top-level exports load."""

from __future__ import annotations

import pytest


def test_package_imports_cleanly() -> None:
    import common.agent_tools as at

    assert hasattr(at, "__all__")


def test_schemas_module_imports() -> None:
    from common.agent_tools import schemas

    assert schemas is not None


@pytest.mark.asyncio
async def test_error_convention_not_found_is_dict_and_bad_call_raises() -> None:
    """docs/agent-tools.md: not-found returns {"error"}; a malformed argument raises ValueError."""
    from unittest.mock import AsyncMock

    import common.agent_tools as agent_tools

    missing = await agent_tools.get_artist_details(driver=object(), name="x", handler=AsyncMock(return_value=None))
    assert missing == {"error": "artist 'x' not found"}
    no_trends = await agent_tools.get_trends(driver=object(), entity_type="bogus", name="x", handler=None)
    assert no_trends == {"error": "Unknown trends type: bogus"}
    with pytest.raises(ValueError, match="unknown media ids"):
        agent_tools.validate_media_filter(["not_a_medium"])
