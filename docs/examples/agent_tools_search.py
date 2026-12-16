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
