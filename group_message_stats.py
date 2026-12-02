"""Calendar activity-period message counts per platform instance and group."""

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, date, timedelta
import re
import warnings

GroupKey = tuple[str, str]
PeriodKey = tuple[date, int]
ActivitySchedule = tuple[tuple[int, str], ...]
DEFAULT_ACTIVITY_SCHEDULE_TEXT = """01:00=5
08:00=20
11:00=30-40
23:00=10"""


def parse_activity_schedule(value: object) -> ActivitySchedule:
    """Parse start times and percentage ranges; the next start ends each period."""
    def parse(text: str) -> ActivitySchedule:
        entries = {}
        for line in text.splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*=\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?\s*%?\s*", line)
            if not match:
                raise ValueError("expected HH:MM=percentage or HH:MM=min-max")
            h, m, low = map(int, match.groups()[:3])
            high = int(match[4]) if match[4] is not None else low
            minute = h * 60 + m
            if h > 23 or m > 59 or not 0 <= low <= high <= 100 or minute in entries:
                raise ValueError("invalid or duplicate activity period")
            entries[minute] = f"约 {low}%" if low == high else f"约 {low}%–{high}%"
        if not entries:
            raise ValueError("empty activity schedule")
        return tuple(sorted(entries.items()))
    if value is None:
        return parse(DEFAULT_ACTIVITY_SCHEDULE_TEXT)
    try:
        return parse(str(value))
    except ValueError as exc:
        warnings.warn(f"Invalid activity schedule; using defaults: {exc}", RuntimeWarning, stacklevel=2)
        return parse(DEFAULT_ACTIVITY_SCHEDULE_TEXT)


_PERIODS = parse_activity_schedule(None)


def _period(minute: int, schedule: ActivitySchedule) -> tuple[int, str]:
    for period in reversed(schedule):
        if minute >= period[0]:
            return period
    return schedule[-1]


def activity_period_label(hour: int, minute: int = 0, schedule: ActivitySchedule = _PERIODS) -> str:
    start, _ = _period(hour * 60 + minute, schedule)
    index = next(i for i, item in enumerate(schedule) if item[0] == start)
    end = schedule[(index + 1) % len(schedule)][0]
    prefix = "次日 " if end <= start else ""
    return f"{start // 60:02d}:{start % 60:02d}–{prefix}{end // 60:02d}:{end % 60:02d}"


def activity_reference(hour: int, minute: int = 0, schedule: ActivitySchedule = _PERIODS) -> str:
    return _period(hour * 60 + minute, schedule)[1]


def activity_period_key(now: datetime, schedule: ActivitySchedule = _PERIODS) -> PeriodKey:
    minute = now.hour * 60 + now.minute
    start = _period(minute, schedule)[0]
    day = now.date()
    if minute < start:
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
        self._schedule = _PERIODS
        self._groups: OrderedDict[GroupKey, _GroupWindow] = OrderedDict()

    def configure(self, schedule: ActivitySchedule) -> None:
        # Frequency-only changes preserve counts; changed time boundaries reset them.
        if tuple(x[0] for x in schedule) != tuple(x[0] for x in self._schedule):
            self._groups.clear()
        self._schedule = schedule

    def record(
        self,
        group: GroupKey,
        *,
        sent_by_bot: bool = False,
        message_id: str = "",
        max_groups: int = 500,
    ) -> None:
        period = activity_period_key(self._clock(), self._schedule)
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
            now if now is not None else self._clock(), self._schedule
        ):
            return MessageCounts()
        return MessageCounts(window.bot_messages, window.total_messages)
