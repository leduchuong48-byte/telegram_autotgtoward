from __future__ import annotations

from forwarding.models import DeliveryResult, DeliveryStatus, TransportMode


class ForwardExecutor:
    def __init__(self, transport, media_materializer) -> None:
        self._transport = transport
        self._media_materializer = media_materializer

    async def execute(self, plan, messages) -> DeliveryResult:
        try:
            if plan.transport == TransportMode.NATIVE_FORWARD:
                await self._transport.native_forward(plan, messages)
            else:
                media_files = await self._media_materializer.materialize(
                    plan.job_id, messages
                )
                await self._transport.rebuild_send(plan, messages, media_files)
            return DeliveryResult(DeliveryStatus.SUCCEEDED)
        except Exception as exc:
            return DeliveryResult(DeliveryStatus.FAILED, str(exc))

