# `groovemap-agent-tools` contract

`groovemap-agent-tools` supplies framework-neutral async orchestration through
`common.agent_tools`. Its supported interpreter lines are Python 3.14, pinned to Python 3.14.7 in
CI, and Python 3.15. It installs no console command and requires the exact same released version of
`groovemap-runtime`.

## Stable imports

The names in `common.agent_tools.__all__` are the stable public import surface.

| Capability | Stable names | Consumer supplies |
| --- | --- | --- |
| Discovery | `search` (with an optional `media` filter), `get_collaborators`, `get_trends` | Search, collaborator, or trend resolver plus its database handles |
| Media filter validation | `validate_media_filter` | Nothing — pure taxonomy lookup |
| Entity details | `get_artist_details`, `get_genre_details`, `get_label_details`, `get_release_details`, `get_style_details` | Driver and entity handler |
| Typed media access | `media_of` | Nothing — pure accessor over a release dict |
| Graph traversal | `find_path` | Driver and path resolver; optional label-id resolver |
| Graph summaries | `get_genre_tree`, `get_graph_stats` | Driver and summary resolver |

`find_path` takes optional `from_label_id` and `to_label_id`. When one is set and that end's type
is `label`, the end resolves by id through the consumer's `resolve_label_id(driver, label_id)`
callable, so labels that share a name can be told apart. Passing an id on a label end without
`resolve_label_id` raises `ValueError`. Calls without ids use `resolve_name` exactly as before.

All functions are asynchronous. They adapt typed inputs and resolver results into stable
dictionary response shapes; they do not open connections, read credentials, select web
frameworks, or register API/MCP routes. Resolver implementations and application error policy
remain consumer responsibilities.

## Why the functions are thin, and how they report errors

Each function exists to give `catalog-api` and `mcp-server` one named, keyword-only signature and
one response shape, while the resolver stays the consumer's:

- `get_graph_stats` returns the resolver's dictionary unchanged. It is a deliberate pass-through
  so both consumers share one entry point.
- `get_genre_tree`, `get_collaborators`, and `get_trends` wrap the resolver's list as
  `{"genres": ...}`, `{"collaborators": ...}`, and `{"trends": ...}`.
- The five entity getters share one helper that adds `_entity_type` to the stored fields.
- `search` and `validate_media_filter` add media validation; `find_path` adds label-id resolution.

One convention covers errors. A well-formed request that finds nothing returns
`{"error": "<message>"}` (an unknown entity, an unresolved path end, no path, an unknown trends
type). A malformed argument raises `ValueError` (an unknown media id, a label id without
`resolve_label_id`). Callers handle the dictionary for "not found" and the exception for "wrong
call".

The package's submodules and helper type aliases are implementation details unless they are added
to `common.agent_tools.__all__` and documented here.

```mermaid
sequenceDiagram
    participant Consumer as catalog-api / mcp-server
    participant Tools as common.agent_tools
    participant Resolver as consumer resolver
    Consumer->>Tools: await stable tool(..., resolver)
    Tools->>Resolver: await supplied operation(...)
    Resolver-->>Tools: service-owned result
    Tools-->>Consumer: stable dictionary shape
```

## Example

`search` validates the `media` filter, then calls the resolver you supply. The test suite runs this
script from `docs/examples/` as written.

```python
import asyncio

from common.agent_tools import search


async def search_fn(**arguments):  # your resolver: it owns the database handles and the query
    return {"results": [], "received": arguments}


async def main() -> None:
    response = await search(
        pool=None, valkey=None, q="kind of blue", types=["release"], genres=[], year_min=None, year_max=None,
        limit=10, offset=0, search_fn=search_fn, media=["vinyl"],
    )  # fmt: skip
    assert response["received"]["media"] == ["vinyl"]  # a validated filter reaches the resolver
    try:
        await search(
            pool=None, valkey=None, q="x", types=[], genres=[], year_min=None, year_max=None, limit=1, offset=0, search_fn=search_fn, media=["wax"]
        )
    except ValueError as error:
        print(error)  # an invented medium is named, not silently empty


asyncio.run(main())
```

## Media filter and typed media

`search` accepts an optional `media` list holding family or medium ids from the canonical media
taxonomy that [ADR 0007 in the `design`
repository](https://github.com/groovemap-music/design/blob/main/docs/adr/0007-canonical-media-taxonomy.md)
defines, for example `["vinyl", "optical_cd"]`. The ids are validated against the taxonomy
before the query runs, so an agent that invents a medium gets one `ValueError` naming every
unknown id rather than an empty result set that reads as "no such records". Validate a filter
ahead of a call with `validate_media_filter` (re-exported at `common.agent_tools.validate_media_filter`),
and enumerate the accepted ids with `common.family_ids()` and `common.medium_ids()`.

A validated filter reaches the consumer's search resolver as a `media` keyword argument, which
the catalog-api search route sends on as repeated `media` query parameters. `None` and an empty
list both mean "no media filter", and in that case `media` is not passed to the resolver at all,
so a consumer whose search implementation predates the parameter keeps working until it adds
one.

`get_release_details` passes through the `media` key a release carries, exactly as the store
holds it. It is the canonical media block, typed as `MediaBlock` in
`common.agent_tools.schemas` alongside `MediaItem`, `MediaSource`, and `MediaUnmapped`. The key
is absent for a release written before the block existed, so read it with `media_of`
(re-exported at `common.agent_tools.media_of`), which returns the typed block or `None`.
Derive a best-effort block from the legacy format names with `common.legacy_format_names_to_media`
when one is needed and none is stored.

## Compatibility boundary

Agent tools and runtime are versioned together. A release is valid only when both PEP 621 versions
match and `groovemap-agent-tools` pins `groovemap-runtime` to that exact version. See the repository
[compatibility and release policy](compatibility-and-releases.md).
