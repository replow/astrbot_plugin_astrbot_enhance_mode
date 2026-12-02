from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from astrbot.api.event import MessageChain
from astrbot.api.platform import MessageType

from astrbot_plugin_astrbot_enhance_mode import main as main_module
from astrbot_plugin_astrbot_enhance_mode.group_message_delivery import track_group_delivery
from astrbot_plugin_astrbot_enhance_mode.group_message_stats import (
    GroupMessageStats,
    MessageCounts,
    activity_reference,
    activity_period_label,
    parse_activity_schedule,
)
from astrbot_plugin_astrbot_enhance_mode.main import Main
from astrbot_plugin_astrbot_enhance_mode.plugin_config import parse_plugin_config
from astrbot_plugin_astrbot_enhance_mode.runtime_state import RuntimeState


@pytest.mark.parametrize(
    ("hour", "reference"),
    [
        (0, "约 10%"), (1, "约 5%"), (7, "约 5%"), (8, "约 20%"),
        (10, "约 20%"), (11, "约 30%–40%"), (22, "约 30%–40%"), (23, "约 10%"),
    ],
)
def test_reference_at_time_boundaries(hour, reference):
    assert activity_reference(hour) == reference


def test_period_counts_and_group_isolation():
    tz = ZoneInfo("Asia/Shanghai")
    now = [datetime(2026, 11, 26, 11, 0, tzinfo=tz)]
    stats = GroupMessageStats(lambda: now[0])
    group = ("onebot", "123")
    other_group = ("onebot", "456")
    other_platform = ("onebot-alt", "123")

    stats.record(group, message_id="1")
    stats.record(group, message_id="1")
    stats.record(other_group, message_id="1")
    stats.record(other_platform, message_id="1")
    now[0] += timedelta(hours=5)
    stats.record(group, sent_by_bot=True)
    assert stats.snapshot(group) == MessageCounts(1, 2)
    assert stats.snapshot(other_group) == stats.snapshot(other_platform) == MessageCounts(0, 1)

    now[0] = datetime(2026, 11, 26, 23, 0, tzinfo=tz)
    assert stats.snapshot(group) == stats.snapshot(other_group) == MessageCounts()
    stats.record(group, message_id="1")
    now[0] = datetime(2026, 11, 27, 0, 30, tzinfo=tz)
    stats.record(group, sent_by_bot=True)
    assert stats.snapshot(group) == MessageCounts(1, 2)
    for hour in (1, 8, 11, 23):
        now[0] = datetime(2026, 11, 27, hour, 0, tzinfo=tz)
        assert stats.snapshot(group) == MessageCounts()
        stats.record(group, message_id="1")
        assert stats.snapshot(group) == MessageCounts(0, 1)


class _Event:
    def __init__(self, origin="onebot:GroupMessage:123", *, group="123", message_id="1", sender="user"):
        self.group = group
        self.sender = sender
        self.unified_msg_origin = origin
        self.session_id = group
        self.message_str = "大家觉得周末几点集合好？"
        self.message_obj = SimpleNamespace(
            message_id=message_id, message=MessageChain().message(self.message_str).chain,
            sender=SimpleNamespace(nickname="测试用户"),
        )
        self.is_at_or_wake_command = False
        self.extra = {}
        self.native_streaming = False
        self.request_llm = lambda **kwargs: kwargs

    def get_extra(self, key, default=None):
        return self.extra.get(key, default)

    def set_extra(self, key, value):
        self.extra[key] = value

    def get_message_type(self):
        return MessageType.GROUP_MESSAGE if self.group else MessageType.FRIEND_MESSAGE

    def get_platform_id(self):
        return "onebot"

    def get_group_id(self):
        return self.group

    def get_sender_id(self):
        return self.sender

    def get_self_id(self):
        return "bot"

    def get_messages(self):
        return self.message_obj.message

    async def send(self, message):
        if message.get_plain_text() == "failure":
            raise OSError("adapter failed")

    async def send_streaming(self, generator, use_fallback=False):
        async for chain in generator:
            if not self.native_streaming:
                await self.send(chain)


@pytest.mark.asyncio
async def test_delivery_counts_success_and_avoids_streaming_double_count():
    stats = GroupMessageStats(lambda: datetime(2026, 11, 26, 12, 0))
    group = ("onebot", "123")
    event = _Event()
    track_group_delivery(event, stats, group, 10)
    track_group_delivery(event, stats, group, 10)
    await event.send(MessageChain().message("hi"))
    await event.send(MessageChain().message("  "))
    with pytest.raises(OSError):
        await event.send(MessageChain().message("failure"))
    assert stats.snapshot(group) == MessageCounts(1, 1)

    async def chunks():
        yield MessageChain().message("one")
        yield MessageChain().message("two")

    async def empty_chunks():
        yield MessageChain().message("  ")

    await event.send_streaming(chunks(), True)
    assert stats.snapshot(group) == MessageCounts(3, 3)
    event.native_streaming = True
    await event.send_streaming(chunks())
    await event.send_streaming(empty_chunks())
    assert stats.snapshot(group) == MessageCounts(4, 4)


@pytest.mark.asyncio
async def test_model_judges_with_current_time_and_per_group_counts(monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 26, 2, 0, tzinfo=tz)

    monkeypatch.setattr(main_module.datetime, "datetime", FixedDatetime)
    plugin = Main.__new__(Main)
    plugin.runtime = RuntimeState()
    plugin._resolve_tzinfo = lambda: ZoneInfo("Asia/Shanghai")
    plugin.group_message_stats = GroupMessageStats(
        clock=lambda: main_module.datetime.datetime.now(plugin._resolve_tzinfo())
    )
    plugin._resolve_persona_mask = AsyncMock(return_value=("assistant", "聊天助理"))
    judge = SimpleNamespace(text_chat=AsyncMock(side_effect=[
        SimpleNamespace(completion_text="REPLY with explanation"),
        SimpleNamespace(completion_text="SKIP"),
        SimpleNamespace(completion_text="reply"),
    ]))
    plugin._resolve_model_choice_provider = lambda *_: judge
    plugin.context = SimpleNamespace(
        get_using_provider=lambda *_: judge,
        conversation_manager=SimpleNamespace(
            get_curr_conversation_id=AsyncMock(return_value="conversation"),
            get_conversation=AsyncMock(return_value=object()),
        ),
    )
    cfg = parse_plugin_config({
        "group_features": {"react_mode_enable": True},
        "active_reply": {
            "enable": True,
            "mode": "model_choice",
            "model_stack_size": 1,
            "model_history_messages": 2,
            "model_choice_prompt": "{persona_name} {messages} {history_context}",
        },
    })
    plugin._cfg = lambda: cfg

    first = _Event(message_id="10")
    other_session = _Event(origin="onebot:GroupMessage:userA_123", message_id="11")
    other_group = _Event(origin="onebot:GroupMessage:456", group="456", message_id="10")
    self_echo = _Event(sender="bot", message_id="12")
    received = [item async for item in plugin.on_group_message(first)]
    assert received == []
    await first.send(MessageChain().message("可以约在下午。"))

    other_session.is_at_or_wake_command = True
    for obs in (other_session, self_echo):
        assert [item async for item in plugin.on_group_message(obs)] == []
    assert [item async for item in plugin.on_group_message(other_group)] == []
    assert "群消息共 1 条" in judge.text_chat.await_args.kwargs["prompt"]

    third = _Event(message_id="13")
    generated = [item async for item in plugin.on_group_message(third)]
    assert len(generated) == 1
    prompt = judge.text_chat.await_args.kwargs["prompt"]
    assert "2026-11-26T02:00:00+08:00 (Asia/Shanghai)" in prompt
    assert "主动回复活跃度参考 约 5%" in prompt
    assert "当前时段 01:00–08:00 开始至今" in prompt
    assert "群消息共 4 条，其中机器人发了 1 条" in prompt
    assert "只输出 REPLY 或 SKIP" in prompt
    assert prompt.count("#msg13") == 1

    reply_request = SimpleNamespace(prompt="原消息", contexts=["existing context"])
    await plugin.inject_group_context(third, reply_request)
    assert "#msg13" in reply_request.prompt
    assert "Choose the message(s)" in reply_request.prompt
    assert reply_request.contexts == ["existing context"]


def test_configurable_schedule_and_counter_boundaries():
    cfg = parse_plugin_config({"active_reply": {
        "activity_schedule": "02:30=7\n09:15=25-35\n22:45=12",
        "model_stack_size": 5, "followup_stack_size": 4,
    }})
    schedule = cfg.active_reply.activity_schedule
    assert cfg.active_reply.model_stack_size == 5
    assert cfg.active_reply.followup_stack_size == 4
    assert activity_reference(9, 14, schedule) == "约 7%"
    assert activity_reference(9, 15, schedule) == "约 25%–35%"
    assert activity_period_label(0, 0, schedule) == "22:45–次日 02:30"
    now = [datetime(2026, 11, 26, 9, 14)]
    stats = GroupMessageStats(lambda: now[0])
    stats.configure(schedule)
    group = ("onebot", "123")
    stats.record(group)
    now[0] += timedelta(minutes=1)
    assert stats.snapshot(group) == MessageCounts()
    stats.record(group)
    stats.configure(parse_activity_schedule("02:30=8\n09:15=40\n22:45=12"))
    assert stats.snapshot(group) == MessageCounts(0, 1)
    stats.configure(parse_activity_schedule("02:30=8\n09:00=40\n22:45=12"))
    assert stats.snapshot(group) == MessageCounts()
    with pytest.warns(RuntimeWarning):
        assert parse_activity_schedule("25:00=120") == parse_activity_schedule(None)
