import asyncio
import os

from common import AsyncPostgreSQLPool


async def main() -> None:
    pool = AsyncPostgreSQLPool(
        {"host": os.environ.get("POSTGRES_HOST", "localhost"), "dbname": "groovemap", "user": "groovemap"},
        min_connections=1,
        max_connections=4,
    )
    await pool.initialize()
    try:
        async with pool.connection() as connection, connection.cursor() as cursor:
            await cursor.execute("SELECT 1")
            assert (await cursor.fetchone())[0] == 1
    finally:
        await pool.close()


asyncio.run(main())
