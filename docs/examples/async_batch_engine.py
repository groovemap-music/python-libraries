import asyncio
from unittest.mock import AsyncMock, MagicMock

from common import AsyncBatchEngine, BatchItemResult, BatchPolicy, FailureKind, Settlement


written = []


class Sink:
    async def write(self, key, payloads):  # one call per batch: return one result per payload
        written.extend(payloads)
        return [BatchItemResult(Settlement.ACK, "stored") for _ in payloads]


async def main() -> None:
    policy = BatchPolicy(10, 0.05, 100, 1, 1, 0.1, 1.0, 2.0, 3, 3)  # sizes, intervals, backoff, retry limits
    engine = AsyncBatchEngine(["release"], policy=policy, sink=Sink(), classifier=lambda e: FailureKind.TRANSIENT, observer=MagicMock())
    messages = [AsyncMock() for _ in range(3)]  # stand in for broker messages
    for record, message in zip("abc", messages):
        await engine.submit("release", record, message)
    assert await engine.flush("release")  # True: nothing is still pending
    assert written == ["a", "b", "c"]
    assert all(message.ack.await_count == 1 for message in messages)


asyncio.run(main())
