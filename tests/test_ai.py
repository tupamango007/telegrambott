from unittest.mock import AsyncMock

import pytest

from bot.ai import AiResponder, GeminiError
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
async def test_fallback_and_stickers(monkeypatch):
    monkeypatch.setattr("bot.ai.asyncio.sleep", AsyncMock())
    ai = AiResponder("gemini", "", None, "model", "", 10)
    ai._request = AsyncMock(side_effect=TimeoutError)
    sticker = Reply("sticker", "Привет")
    assert await personalize_reply(sticker, ai, "", "текст", True) is sticker
    ai._request.assert_not_called()
    original = Reply("default", "Принято")
    offline = await personalize_reply(original, ai, "", "Отчёт готов", False)
    assert offline.key == "offline" and offline.text != original.text
    assert ai._request.await_count == 3


@pytest.mark.asyncio
async def test_diagnostics(monkeypatch):
    monkeypatch.setattr("bot.ai.asyncio.sleep", AsyncMock())
    from aiohttp import ClientResponseError

    ai = AiResponder("gemini", "", None, "model", "", 10)
    ai._request = AsyncMock(side_effect=[
        "4", "", TimeoutError(), TimeoutError(), TimeoutError(), ClientResponseError(None, (), status=429, message="private")
    ])
    assert "✅" in await ai.diagnose()
    assert "пустой" in await ai.diagnose()
    assert "время" in await ai.diagnose()
    error = await ai.diagnose()
    assert "429" in error and "private" not in error


@pytest.mark.asyncio
@pytest.mark.parametrize("outage", [False, True])
async def test_continuous_chat(tmp_path, monkeypatch, outage):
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
    monkeypatch.setenv("NOTIFY_OWNER", "important" if outage else "off")
    monkeypatch.setattr("bot.handlers.MAX_TYPING_SECONDS", 0)
    store = Storage(tmp_path / "test.db")
    store.save_connection(Connection("c", 2, 2, True, True))
    store.mark_sent(1, "default")
    store.mark_sent(1, "followup")
    ai = AiResponder("gemini", "", None, "model", "", 10)
    ai._request = AsyncMock(return_value='print("Hello, World!")')
    if outage:
        ai._request = AsyncMock(side_effect=TimeoutError)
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
        if outage:
            reply, alert = bot.send_message.await_args_list
            assert reply.args[0] == 1
            assert alert.args[0] == 2 and "/aitest" in alert.args[1]
            assert ai._request.await_count == 3
            return
        assert bot.send_message.await_count == 3
        assert bot.send_message.await_args.args[1] == 'print("Hello, World!")'
        assert len(ai._request.await_args.args[2]) == 2
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 403, 429])
async def test_permanent_error_is_not_retried(status):
    ai = AiResponder("gemini", "", None, "primary", "", 10)
    ai._request = AsyncMock(side_effect=GeminiError(status, {}))
    assert str(status) in await ai.diagnose()
    ai._request.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("errors,models", [
    ([GeminiError(503, {})], ["primary", "backup"]),
    ([TimeoutError(), GeminiError(502, {})], ["primary", "backup", "primary"]),
    ([GeminiError(404, {}), TimeoutError()], ["primary", "backup", "backup"]),
    ([TimeoutError(), GeminiError(404, {})], ["primary", "backup", "primary"]),
])
async def test_model_recovery(errors, models, monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("bot.ai.asyncio.sleep", sleep)
    ai = AiResponder("gemini", "", None, "primary", "", 10, fallback_model="backup")
    ai._request = AsyncMock(side_effect=[*errors, "4", "4"])
    result = await ai.diagnose()
    assert models[-1] in result and f"попытка {len(models)}" in result
    assert [call.kwargs["model"] for call in ai._request.await_args_list] == models
    assert sleep.await_count == len(errors)
    assert "primary" in await ai.diagnose()


@pytest.mark.asyncio
async def test_history_preserved_on_retry(monkeypatch):
    monkeypatch.setattr("bot.ai.asyncio.sleep", AsyncMock())
    ai = AiResponder("gemini", "", None, "primary", "", 10, fallback_model="")
    ai._request = AsyncMock(side_effect=[TimeoutError(), "ответ"])
    history = (("вопрос", "ответ"),)
    assert await ai.generate("", "ещё", history) == "ответ"
    assert all(call.args[2] == history and call.kwargs["model"] == "primary"
               for call in ai._request.await_args_list)


@pytest.mark.asyncio
async def test_native_fallback_endpoint(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.setattr("bot.ai.asyncio.sleep", AsyncMock())
    client = MagicMock()
    monkeypatch.setattr("bot.ai.aiohttp.ClientSession", client)
    session = client.return_value.__aenter__.return_value
    session.post = MagicMock()
    responses = []
    for status, body in [(503, {}), (200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})]:
        request = MagicMock()
        response = request.__aenter__.return_value
        response.status = status
        response.json = AsyncMock(return_value=body)
        responses.append(request)
    session.post.side_effect = responses
    ai = AiResponder("gemini", "", None, "models/primary", "", 10)
    assert await ai.generate("", "question", (("one", "two"),)) == "ok"
    first, second = session.post.call_args_list
    assert first.args[0].endswith("/models/primary:generateContent")
    assert second.args[0].endswith("/models/gemini-flash-lite-latest:generateContent")
    assert first.kwargs["json"] == second.kwargs["json"]


@pytest.mark.asyncio
async def test_groq_routing_and_recovery(monkeypatch):
    from unittest.mock import MagicMock, patch

    monkeypatch.setattr("bot.ai.asyncio.sleep", AsyncMock())
    clock = MagicMock()
    clock.monotonic.return_value = 10
    monkeypatch.setattr("bot.ai.time", clock)
    ai = AiResponder("gemini", "primary-test", None, "main", "", 60, groq_api_key="backup-test")
    assert ai._timeout.total == 15
    ai._request = AsyncMock(side_effect=[TimeoutError(), GeminiError(503, {}), "recovered"])
    session = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.raise_for_status = MagicMock()
    response.json = AsyncMock(return_value={"choices": [{"message": {"content": "answer"}}]})
    with patch("bot.ai.aiohttp.ClientSession") as client:
        client.return_value.__aenter__.return_value = session
        for _ in range(2):
            assert await ai.generate_with_source("A", "test", (("one", "two"),)) == ("answer", "groq")
        assert ai._request.await_count == 2
        call = session.post.call_args
        assert call.args[0] == "https://api.groq.com/openai/v1/chat/completions"
        assert call.kwargs["headers"] == {"Authorization": "Bearer backup-test"}
        assert call.kwargs["json"]["messages"][2]["content"] == "two"
        clock.monotonic.return_value += 61
        assert await ai.generate_with_source("A", "test") == ("recovered", "ai")
        assert session.post.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 403, 429])
async def test_no_forward_on_rejection(status):
    ai = AiResponder("gemini", "", None, "main", "", 10, groq_api_key="test")
    ai._request = AsyncMock(side_effect=GeminiError(status, {}))
    ai.groq._request = AsyncMock()
    assert await ai.generate("A", "text") is None
    ai.groq._request.assert_not_called()


@pytest.mark.asyncio
async def test_groq_model_discovery_and_cache():
    from unittest.mock import MagicMock

    ai = AiResponder("gemini", "", None, "main", "", 10, groq_api_key="test", groq_model="old")
    session = MagicMock()
    listing = session.get.return_value.__aenter__.return_value
    listing.status = 200
    listing.json = AsyncMock(return_value={"data": [
        {"id": "whisper"}, {"id": "llama-3.1-8b-instant", "active": False}, {"id": "openai/gpt-oss-20b"}
    ]})
    bad, good = MagicMock(), MagicMock()
    bad.__aenter__.return_value.status = 404
    bad.__aenter__.return_value.json = AsyncMock(return_value={"error": {"code": "model_not_found"}})
    good.__aenter__.return_value.status = 200
    good.__aenter__.return_value.raise_for_status = MagicMock()
    good.__aenter__.return_value.json = AsyncMock(return_value={"choices": [{"message": {"content": "ok"}}]})
    session.post.side_effect = [bad, good, good]
    for attempt in (2, 1):
        assert await ai.groq._groq_complete(session, "hello", ()) == ("ok", "openai/gpt-oss-20b", attempt)
    session.get.assert_called_once_with("https://api.groq.com/openai/v1/models",
                                        headers={"Authorization": "Bearer test"}, allow_redirects=False)
    assert [c.kwargs["json"]["model"] for c in session.post.call_args_list] == [
        "old", "openai/gpt-oss-20b", "openai/gpt-oss-20b"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 404])
async def test_groq_diagnose_error(status):
    from unittest.mock import MagicMock, patch
    from aiohttp import ClientResponseError

    ai = AiResponder("gemini", "", None, "main", "", 10, groq_api_key="test")
    ai.groq._request = AsyncMock(side_effect=ClientResponseError(None, (), status=status, message="secret"))
    session = MagicMock()
    session.get.return_value.__aenter__.return_value.status = 404
    with patch("bot.ai.aiohttp.ClientSession") as client:
        client.return_value.__aenter__.return_value = session
        result = await ai.groq.diagnose()
    assert "Groq" in result and "secret" not in result
    if status == 401:
        session.get.assert_not_called()
        assert "GROQ_API_KEY" in result
    else:
        assert "/models" in result
