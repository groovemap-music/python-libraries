import asyncio
from contextlib import nullcontext
from unittest.mock import AsyncMock

from common import DeliveryResult, FailureKind, Settlement, run_delivery


class Observer:  # hooks for tracing and metrics; the settlement itself does not depend on them
    def consume(self, destination, headers):
        return nullcontext()

    def settled(self, *, entity, result, duration_s, span):
        print(entity, result.outcome)


async def store() -> DeliveryResult:  # the handler decides; run_delivery performs the one broker call
    return DeliveryResult(Settlement.ACK, "stored")


message = AsyncMock()  # stands in for a broker message with ack() and nack(requeue=...)
classify = lambda error: FailureKind.TRANSIENT if isinstance(error, ConnectionError) else FailureKind.DETERMINISTIC
result = asyncio.run(run_delivery(message, store, classifier=classify, observer=Observer(), destination="releases", entity="release"))
assert result.settlement is Settlement.ACK
message.ack.assert_awaited_once()
