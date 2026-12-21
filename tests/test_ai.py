from unittest.mock import AsyncMock

import pytest

from bot.ai import AiResponder
from bot.handlers import personalize_reply
from bot.replies import Reply


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["rule:0", "night", "followup"])
async def test_extended_replies(key):
    ai = AiResponder("gemini", "", None, "model", "", 10)
    ai._request = AsyncMock(return_value="Про отчёт понял || Спасибо")
    original = Reply(key, "Принято", "sticker")
    assert await personalize_reply(original, ai, "", "Отчёт готов", False) is original
    ai._request.assert_not_called()
    result = await personalize_reply(original, ai, "", "Отчёт готов", True)
    prompt = ai._request.await_args.args[1]
    assert "Принято" in prompt and "Отчёт готов" in prompt
    assert result.key == key and result.sticker == original.sticker
    assert "Про отчёт понял" in result.text


@pytest.mark.asyncio
async def test_fallback_and_stickers():
    ai = AiResponder("gemini", "", None, "model", "", 10)
    ai._request = AsyncMock(side_effect=TimeoutError)
    sticker = Reply("sticker", "Привет")
    assert await personalize_reply(sticker, ai, "", "текст", True) is sticker
    ai._request.assert_not_called()
    original = Reply("default", "Принято")
    assert await personalize_reply(original, ai, "", "Отчёт готов", False) is original
    ai._request.assert_awaited_once()
