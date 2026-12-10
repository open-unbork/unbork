"""``ai.chat_token_limit``: the token cap for autonomous sessions only.

Off, a session a person started (a chat, or an alert investigation from
the Investigate button) has no token cap. Scheduled tasks, alert
investigations started by intake and verify steps keep
``ai.max_tokens_total``.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.ai.loop import AgentLoop, LoopCaps
from app.ai.models import AISession
from app.models.app_setting import AppSetting
from app.settings_service import invalidate_cache
from tests.ai.fake_provider import FakeProvider, ScriptedTurn, call


@pytest.fixture(autouse=True)
async def _clear_settings_cache():
    invalidate_cache()
    yield
    invalidate_cache()


async def _set(db, key: str, value: str) -> None:
    existing = (
        await db.execute(select(AppSetting).where(AppSetting.key == key))
    ).scalar_one_or_none()
    if existing:
        existing.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    await db.flush()
    invalidate_cache(key)


def _session(mode: str, autonomy: str = "read_only", user_id: int | None = None) -> AISession:
    return AISession(
        mode=mode,
        autonomy_level=autonomy,
        mission="m",
        action_run_id=None,
        created_by_user_id=user_id,
    )


AUTONOMOUS = [
    ("scheduled", "read_only"),
    ("scheduled", "full_auto"),
    ("alert_investigation", "read_only"),
    ("alert_investigation", "full_auto"),
    ("verify", "read_only"),
]


class TestCaps:
    async def test_by_default_a_chat_keeps_the_cap(self, db) -> None:
        caps = await LoopCaps.for_session(db, _session("chat"))
        assert caps.max_tokens_total == 200_000

    @pytest.mark.parametrize("autonomy", ["read_only", "approval", "full_auto"])
    async def test_off_a_chat_has_none(self, db, autonomy) -> None:
        await _set(db, "ai.chat_token_limit", "0")
        caps = await LoopCaps.for_session(db, _session("chat", autonomy))
        assert caps.max_tokens_total is None

    @pytest.mark.parametrize("mode,autonomy", AUTONOMOUS)
    async def test_off_autonomous_sessions_keep_it(self, db, mode, autonomy) -> None:
        await _set(db, "ai.chat_token_limit", "0")
        await _set(db, "ai.max_tokens_total", "5000")
        caps = await LoopCaps.for_session(db, _session(mode, autonomy))
        assert caps.max_tokens_total == 5000

    @pytest.mark.parametrize("autonomy", ["read_only", "approval", "full_auto"])
    async def test_off_a_manual_alert_investigation_has_none(self, db, autonomy) -> None:
        """The alert's Investigate button records who pressed it."""
        await _set(db, "ai.chat_token_limit", "0")
        caps = await LoopCaps.for_session(db, _session("alert_investigation", autonomy, 1))
        assert caps.max_tokens_total is None

    async def test_off_a_manual_full_auto_alert_keeps_its_tighter_caps(self, db) -> None:
        await _set(db, "ai.chat_token_limit", "0")
        caps = await LoopCaps.for_session(db, _session("alert_investigation", "full_auto", 1))
        assert caps.max_commands == 15

    async def test_by_default_a_manual_alert_investigation_keeps_the_cap(self, db) -> None:
        caps = await LoopCaps.for_session(db, _session("alert_investigation", "read_only", 1))
        assert caps.max_tokens_total == 200_000

    async def test_off_a_chat_keeps_its_other_caps(self, db) -> None:
        await _set(db, "ai.chat_token_limit", "0")
        caps = await LoopCaps.for_session(db, _session("chat"))
        assert (caps.max_iterations, caps.max_commands, caps.wall_clock_seconds) == (15, 20, 900)


class TestWithoutACap:
    async def test_the_loop_runs_past_any_token_count(self, db, ai_provider, make_session):
        session = await make_session()
        turns = [
            ScriptedTurn(
                tool_calls=[call("list_hosts", f"c{i}")],
                prompt_tokens=400_000,
                completion_tokens=200_000,
            )
            for i in range(3)
        ]
        turns.append(ScriptedTurn(text="Done."))
        caps = LoopCaps(max_tokens_total=None)

        outcome = await AgentLoop(
            db, session, ai_provider, caps, provider=FakeProvider(turns)
        ).run()

        assert outcome.status == "succeeded"
        assert not outcome.stopped_by
        assert session.prompt_tokens + session.completion_tokens > 1_800_000

    def test_tokens_never_refuse_a_follow_up(self) -> None:
        spent = _session("chat")
        spent.iterations, spent.command_count = 0, 0
        spent.prompt_tokens, spent.completion_tokens = 9_000_000, 1
        caps = LoopCaps(max_tokens_total=None)
        assert caps.follow_up_refusal(spent, turns_carry_over=True) is None

    def test_other_limits_still_refuse_a_follow_up(self) -> None:
        spent = _session("chat")
        spent.iterations, spent.command_count = 0, 20
        spent.prompt_tokens, spent.completion_tokens = 9_000_000, 1
        caps = LoopCaps(max_tokens_total=None)
        assert "command limit" in caps.follow_up_refusal(spent, turns_carry_over=True)
