"""Calendar activity-period message counts per platform instance and group."""

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, date, timedelta

GroupKey = tuple[str, str]
PeriodKey = tuple[date, int]
# Start hour, display label and target share are kept together.
_PERIODS = (
    (1, "01:00–08:00", "约 15%"),
    (8, "08:00–11:00", "约 30%"),
    (11, "11:00–23:00", "约 40%–50%"),
    (23, "23:00–次日 01:00", "约 20%"),
)


def _period(hour: int) -> tuple[int, str, str]:
    for period in reversed(_PERIODS):
        if hour >= period[0]:
            return period
    return _PERIODS[-1]


def activity_period_label(hour: int) -> str:
    return _period(hour)[1]


def activity_reference(hour: int) -> str:
    return _period(hour)[2]


def activity_period_key(now: datetime) -> PeriodKey:
    start = _period(now.hour)[0]
    day = now.date()
    if now.hour < 1:
        day -= timedelta(days=1)
    return day, start


@dataclass(frozen=True, slots=True)
class MessageCounts:
    bot_messages: int = 0
    total_messages: int = 0


@dataclass(slots=True)
class _GroupWindow:
    period: PeriodKey
    seen_message_ids: set[str] = field(default_factory=set)
    bot_messages: int = 0
    total_messages: int = 0


class GroupMessageStats:
    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._groups: OrderedDict[GroupKey, _GroupWindow] = OrderedDict()

    def record(
        self,
        group: GroupKey,
        *,
        sent_by_bot: bool = False,
        message_id: str = "",
        max_groups: int = 500,
    ) -> None:
        period = activity_period_key(self._clock())
        window = self._groups.get(group)
        if window is None or window.period != period:
            window = self._groups[group] = _GroupWindow(period)
        self._groups.move_to_end(group)
        while len(self._groups) > max_groups:
            self._groups.popitem(last=False)
        if message_id:
            if message_id in window.seen_message_ids:
                return
            window.seen_message_ids.add(message_id)
        window.total_messages += 1
        window.bot_messages += int(sent_by_bot)

    def snapshot(
        self, group: GroupKey | None, *, now: datetime | None = None
    ) -> MessageCounts:
        window = self._groups.get(group) if group is not None else None
        if window is None or window.period != activity_period_key(
            now if now is not None else self._clock()
        ):
            return MessageCounts()
        return MessageCounts(window.bot_messages, window.total_messages)
