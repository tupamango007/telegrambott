import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.ai import AiResponder, DEFAULT_SYSTEM_PROMPT
from bot.context import ChatContext


@pytest.mark.asyncio
async def test_context_isolated_and_bounded():
    key = ("a", 1)
    ctx = ChatContext(1)
    ctx.remember(key, "one", "first")
    ctx.remember(key, "two", "second")
    assert ctx.get(key) == (("two", "second"),)
    assert not ctx.get(("a", 2))
    assert not ctx.get(("b", 1))
    ctx.clear(key)
    assert not ctx.get(key)


@pytest.mark.asyncio
async def test_expiry_and_disabled():
    key = ("a", 1)
    ctx = ChatContext(0)
    ctx.remember(key, "one", "first")
    assert not ctx.get(key)
    ctx = ChatContext(2, ttl=0)
    ctx.remember(key, "one", "first")
    await asyncio.sleep(0.01)
    assert not ctx.get(key)


@pytest.mark.asyncio
async def test_gemini_context_and_style():
    ai = AiResponder("gemini", "", None, "model", "", 10, personality="Тепло")
    session = MagicMock()
    resp = session.post.return_value.__aenter__.return_value
    resp.raise_for_status = MagicMock()
    resp.json = AsyncMock(return_value={"choices": [{"message": {"content": "ok"}}]})
    assert await ai._request(session, "now", (("one", "first"),)) == "ok"
    messages = session.post.call_args.kwargs["json"]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert DEFAULT_SYSTEM_PROMPT in messages[0]["content"]
    assert "Тепло" in messages[0]["content"]
    assert [m["content"] for m in messages[1:]] == ["<message>one</message>", "first", "now"]
