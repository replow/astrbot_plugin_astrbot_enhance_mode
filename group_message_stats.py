"""Rolling message counts per platform instance and group."""

from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic

GroupKey = tuple[str, str]
WINDOW_SECONDS = 3600


@dataclass(frozen=True, slots=True)
class MessageCounts:
    bot_messages: int = 0
    total_messages: int = 0


@dataclass(slots=True)
class _GroupWindow:
    messages: deque[tuple[float, bool, str]] = field(default_factory=deque)
    seen_message_ids: set[str] = field(default_factory=set)
    bot_messages: int = 0

    def expire(self, cutoff: float) -> None:
        while self.messages and self.messages[0][0] <= cutoff:
            _, sent_by_bot, message_id = self.messages.popleft()
            self.bot_messages -= sent_by_bot
            if message_id:
                self.seen_message_ids.discard(message_id)


class GroupMessageStats:
    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._groups: OrderedDict[GroupKey, _GroupWindow] = OrderedDict()

    def record(
        self,
        group: GroupKey,
        *,
        sent_by_bot: bool = False,
        message_id: str = "",
        max_groups: int = 500,
    ) -> None:
        now = self._clock()
        window = self._groups.get(group)
        if window is None:
            window = self._groups[group] = _GroupWindow()
        self._groups.move_to_end(group)
        while len(self._groups) > max_groups:
            self._groups.popitem(last=False)
        window.expire(now - WINDOW_SECONDS)
        if message_id:
            if message_id in window.seen_message_ids:
                return
            window.seen_message_ids.add(message_id)
        window.messages.append((now, sent_by_bot, message_id))
        window.bot_messages += sent_by_bot

    def snapshot(self, group: GroupKey | None) -> MessageCounts:
        window = self._groups.get(group) if group is not None else None
        if window is None:
            return MessageCounts()
        window.expire(self._clock() - WINDOW_SECONDS)
        return MessageCounts(window.bot_messages, len(window.messages))


def activity_reference(hour: int) -> str:
    if 1 <= hour < 8:
        return "约 15%"
    if 8 <= hour < 11:
        return "约 30%"
    if 11 <= hour < 23:
        return "约 40%–50%"
    return "约 20%"
