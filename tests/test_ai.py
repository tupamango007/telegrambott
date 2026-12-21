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
    assert "Принято" not in prompt and "Отчёт готов" in prompt
    assert result.key == "ai" and result.sticker is None
    assert result.messages == ["Про отчёт понял || Спасибо"]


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


@pytest.mark.asyncio
async def test_diagnostics():
    from aiohttp import ClientResponseError

    ai = AiResponder("gemini", "", None, "model", "", 10)
    ai._request = AsyncMock(side_effect=[
        "4", "", TimeoutError(), ClientResponseError(None, (), status=429, message="private")
    ])
    assert "✅" in await ai.diagnose()
    assert "пустой" in await ai.diagnose()
    assert "время" in await ai.diagnose()
    error = await ai.diagnose()
    assert "429" in error and "private" not in error


@pytest.mark.asyncio
async def test_continuous_chat(tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime
    from pathlib import Path
    from unittest.mock import patch

    from aiogram.types import Chat, Message, User

    from bot.config import Config
    from bot.handlers import create_router
    from bot.replies import TemplateStore
    from bot.storage import Connection, Storage

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test")
    monkeypatch.setenv("AI_ALL_REPLIES", "true")
    monkeypatch.setenv("AI_CONTEXT_TURNS", "3")
    monkeypatch.setenv("NOTIFY_OWNER", "off")
    monkeypatch.setattr("bot.handlers.MAX_TYPING_SECONDS", 0)
    store = Storage(tmp_path / "test.db")
    store.save_connection(Connection("c", 2, 2, True, True))
    store.mark_sent(1, "default")
    store.mark_sent(1, "followup")
    ai = AiResponder("gemini", "", None, "model", "", 10)
    ai._request = AsyncMock(return_value='print("Hello, World!")')
    bot = AsyncMock()
    router = create_router(Config.from_env(), store, TemplateStore(Path("replies.example.toml")), ai)
    receive = router.business_message.handlers[0].callback
    create_task = asyncio.create_task
    tasks = []
    try:
        with patch("bot.handlers.asyncio.sleep", new=AsyncMock()), patch(
            "bot.handlers.asyncio.create_task", side_effect=lambda coro: tasks.append(create_task(coro)) or tasks[-1]
        ):
            for i in range(3):
                message = Message(message_id=i+1, date=datetime.now(), chat=Chat(id=1, type="private"),
                                  from_user=User(id=1, is_bot=False, first_name="A"),
                                  business_connection_id="c", text="Напиши Hello World на Python")
                await receive(message, bot)
                await tasks[-1]
        assert bot.send_message.await_count == 3
        assert bot.send_message.await_args.args[1] == 'print("Hello, World!")'
        assert len(ai._request.await_args.args[2]) == 2
    finally:
        store.close()
