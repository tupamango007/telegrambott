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
async def test_openai_context_and_style():
    ai = AiResponder("openai", "", None, "model", "", 10, personality="Тепло")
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


@pytest.mark.asyncio
async def test_native_gemini_context_and_errors():
    ai = AiResponder("gemini", "test-only", None, "models/example", "", 10, personality="Тепло")
    session = MagicMock()
    resp = session.post.return_value.__aenter__.return_value
    resp.status = 200
    parts = [{"text": "hidden", "thought": True}, {"text": "ok"}]
    resp.json = AsyncMock(return_value={"candidates": [{"content": {"parts": parts}}]})
    assert await ai._request(session, "now", (("one", "first"),)) == "ok"
    call = session.post.call_args
    assert call.args[0] == "https://generativelanguage.googleapis.com/v1beta/models/example:generateContent"
    assert call.kwargs["headers"] == {"x-goog-api-key": "test-only"}
    body = call.kwargs["json"]
    assert "Тепло" in body["systemInstruction"]["parts"][0]["text"]
    assert [m["role"] for m in body["contents"]] == ["user", "model", "user"]
    assert [m["parts"][0]["text"] for m in body["contents"]] == ["<message>one</message>", "first", "now"]
    resp.status = 400
    from unittest.mock import patch
    with patch("bot.ai.aiohttp.ClientSession") as client:
        client.return_value.__aenter__.return_value = session
        resp.json.return_value = {"error": {"message": "secret", "details": [{"reason": "API_KEY_INVALID"}]}}
        result = await ai.diagnose()
        assert "ключ" in result and "secret" not in result and "400" in result
        resp.json.return_value = {"error": {"message": "User location is not supported"}}
        assert "регион" in await ai.diagnose()
        assert await ai.generate("", "hello") is None
