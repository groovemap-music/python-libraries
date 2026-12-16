import asyncio

from common import WriteAdmission


async def main() -> None:
    admission = WriteAdmission(2)  # at most 2 database writes at once: size it to the pool
    running = peak = 0

    async def callback() -> None:
        nonlocal running, peak
        async with admission.handler():  # tracks the whole callback so drain() can wait for it
            async with admission.slot():  # take a slot before acquiring a connection
                running += 1
                peak = max(peak, running)
                await asyncio.sleep(0.01)
                running -= 1

    await asyncio.gather(*(callback() for _ in range(6)))
    assert peak == 2
    assert await admission.drain(timeout=1.0)  # True: every callback has finished


asyncio.run(main())
