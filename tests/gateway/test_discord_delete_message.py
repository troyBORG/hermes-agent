"""Discord deletion contract for temporary progress cleanup (issue #21889)."""
from types import SimpleNamespace

import pytest

from gateway.config import Platform
from plugins.platforms.discord.adapter import DiscordAdapter


class Message:
    deleted = False

    async def delete(self):
        self.deleted = True


class Channel:
    def __init__(self, message):
        self.message = message
        self.requested_ids = []

    def get_partial_message(self, message_id):
        self.requested_ids.append(message_id)
        return self.message


def make_adapter(client):
    adapter = object.__new__(DiscordAdapter)
    adapter._client = client
    adapter.platform = Platform.DISCORD
    return adapter


@pytest.mark.asyncio
async def test_delete_uses_partial_message_without_history_fetch(monkeypatch):
    message = Message()
    channel = Channel(message)
    adapter = make_adapter(SimpleNamespace())

    async def resolve(chat_id):
        assert chat_id == "123"
        return channel

    monkeypatch.setattr(adapter, "_resolve_channel", resolve)
    assert await adapter.delete_message("123", "456") is True
    assert channel.requested_ids == [456]
    assert message.deleted is True


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["disconnected", "resolve", "delete", "invalid_id"])
async def test_delete_failures_are_nonfatal(monkeypatch, failure):
    adapter = make_adapter(None if failure == "disconnected" else SimpleNamespace())

    async def reject():
        raise PermissionError("forbidden")

    message = Message()
    if failure == "delete":
        message.delete = reject

    async def resolve(_chat_id):
        if failure == "disconnected":
            pytest.fail("disconnected adapter must not resolve a channel")
        if failure == "resolve":
            raise PermissionError("channel unavailable")
        return Channel(message)

    monkeypatch.setattr(adapter, "_resolve_channel", resolve)
    message_id = "invalid" if failure == "invalid_id" else "456"
    assert await adapter.delete_message("123", message_id) is False
    assert message.deleted is False
