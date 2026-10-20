"""Discord progress cleanup respects the final-delivery boundary (#21889)."""
import asyncio
from types import MethodType, SimpleNamespace

import pytest

from gateway.config import Platform, PlatformConfig
from gateway.platforms.base import BasePlatformAdapter
from gateway.session import SessionSource
from plugins.platforms.discord.adapter import DiscordAdapter
from tests.gateway.test_run_cleanup_progress import (
    CleanupCaptureAdapter,
    FailingAgent,
    ProgressAgent,
    _fire_post_delivery_cb,
    _install_fakes,
    _make_runner,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [False, True])
async def test_discord_only_cleans_progress_after_successful_delivery(monkeypatch, tmp_path, failed):
    adapter = object.__new__(DiscordAdapter)
    BasePlatformAdapter.__init__(adapter, PlatformConfig(enabled=True), Platform.DISCORD)
    adapter._client = SimpleNamespace()
    adapter.sent, adapter.edits = [], []
    # Keep the real class and deletion method; fake only outbound transport.
    for method in ("send", "edit_message", "send_typing", "stop_typing", "_mint_id"):
        monkeypatch.setattr(adapter, method, MethodType(getattr(CleanupCaptureAdapter, method), adapter), raising=False)
    deleted = []
    completed = asyncio.Event()
    expected = set()

    class Channel:
        def get_partial_message(self, mid):
            async def delete():
                deleted.append(str(mid))
                if set(deleted) == expected:
                    completed.set()
            return SimpleNamespace(delete=delete)

    async def resolve(chat_id):
        assert chat_id == "123"
        return Channel()

    monkeypatch.setattr(adapter, "_resolve_channel", resolve)
    runner = _make_runner(adapter)
    gateway_run = _install_fakes(
        monkeypatch, FailingAgent if failed else ProgressAgent,
        cleanup_on=True, cleanup_platform=Platform.DISCORD,
    )
    monkeypatch.setattr(gateway_run, "_hermes_home", tmp_path)
    monkeypatch.setattr(gateway_run, "_load_gateway_config", lambda: {
        "display": {"platforms": {"discord": {
            "cleanup_progress": True, "tool_progress": "all",
        }}},
    })
    key = "agent:main:discord:channel:123"
    result = await runner._run_agent(
        message="hello", context_prompt="", history=[],
        source=SessionSource(platform=Platform.DISCORD, chat_id="123"),
        session_id="discord-cleanup", session_key=key,
    )
    expected.update(row["message_id"] for row in adapter.sent)
    assert expected, "the turn must emit progress"
    assert deleted == [], "cleanup must wait for final delivery"
    callback = adapter.pop_post_delivery_callback(key)
    if failed:
        assert result.get("failed") is True
        if callback is not None:
            await _fire_post_delivery_cb(callback)
        await asyncio.sleep(0)  # Flush tasks scheduled by any unrelated callback.
        assert deleted == []
        return
    assert result["final_response"] == "done"
    final = await adapter.send("123", result["final_response"])
    assert callable(callback)
    await _fire_post_delivery_cb(callback)
    await asyncio.wait_for(completed.wait(), timeout=5)
    assert set(deleted) == expected
    assert final.message_id not in deleted
