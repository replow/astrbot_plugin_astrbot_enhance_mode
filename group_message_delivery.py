"""Count successful sends made through an observed group message event."""

from collections.abc import Callable

from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import Plain

from .group_message_stats import GroupKey, GroupMessageStats

_TRACKING_KEY = "_enhance_group_message_delivery_tracked"
_STREAM_CONTROL_TYPES = {
    "break", "reasoning", "audio_chunk", "tool_call", "agent_stats",
}


def _has_content(chain) -> bool:
    if chain is None or getattr(chain, "type", "") in _STREAM_CONTROL_TYPES:
        return False
    return any(
        not isinstance(part, Plain) or bool(part.text and part.text.strip())
        for part in (getattr(chain, "chain", None) or ())
    )


def track_group_delivery(
    event: AstrMessageEvent, stats: GroupMessageStats, group: GroupKey, max_groups: int,
    on_first_delivery: Callable[[], None] | None = None,
) -> None:
    if event.get_extra(_TRACKING_KEY):
        return
    event.set_extra(_TRACKING_KEY, True)
    send = event.send
    send_streaming = event.send_streaming
    delivered = 0

    def record() -> None:
        nonlocal delivered
        delivered += 1
        stats.record(group, sent_by_bot=True, max_groups=max_groups)
        if delivered == 1 and on_first_delivery is not None:
            on_first_delivery()

    async def counted_send(message, *args, **kwargs):
        result = await send(message, *args, **kwargs)
        if _has_content(message):
            record()
        return result

    async def counted_streaming(generator, *args, **kwargs):
        sent_before = delivered
        content_consumed = False

        async def observe_chunks():
            nonlocal content_consumed
            async for chain in generator:
                content_consumed |= _has_content(chain)
                yield chain

        result = await send_streaming(observe_chunks(), *args, **kwargs)
        # Some adapters implement streaming through event.send. Native streaming
        # adapters can deliver a complete response without calling it.
        if content_consumed and delivered == sent_before:
            record()
        return result

    event.send = counted_send
    event.send_streaming = counted_streaming
