"""GrooveMap stats tools — graph_stats, genre_tree."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any


StatsFn = Callable[[Any], Awaitable[dict[str, Any]]]
TreeFn = Callable[[Any], Awaitable[list[dict[str, Any]]]]


async def get_graph_stats(*, driver: Any, stats_fn: StatsFn) -> dict[str, Any]:
    """Return the resolver's graph statistics unchanged.

    Kept so both consumers call one named tool with one keyword signature.
    """
    return await stats_fn(driver)


async def get_genre_tree(*, driver: Any, tree_fn: TreeFn) -> dict[str, Any]:
    """Wrap the resolver's genre tree as ``{"genres": tree}``, the shape both consumers return."""
    tree = await tree_fn(driver)
    return {"genres": tree}
