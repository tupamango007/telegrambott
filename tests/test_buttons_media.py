from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Animation, Chat, Message, User

from bot.handlers import chat_keyboard, create_router
from bot.replies import TemplateStore
from bot.storage import Connection


@pytest.fixture
def setup_router():
    config = MagicMock(owner_id=2, notify_mode="all", ai_context_turns=0, reply_delay_seconds=0,
                       reply_cooldown_minutes=60, mark_as_read=False, ai_all_replies=True)
    storage = MagicMock()
    storage.get_connection.return_value = Connection("c", 2, 2, True, True)
    storage.is_ignored.return_value = storage.is_paused.return_value = storage.sent_recently.return_value = False
    ai = AsyncMock()
    ai.generate_with_source.return_value = ("ok", "ai")
    from pathlib import Path
    return create_router(config, storage, TemplateStore(Path("replies.example.toml")), ai), storage, ai


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["pause", "ignore", "unignore"])
async def test_unchanged_keyboard(setup_router, action):
    router, storage, _ = setup_router
    cb = AsyncMock(data=f"{action}:1")
    cb.from_user.id = 2
    cb.message = MagicMock(spec=Message)
    cb.message.edit_reply_markup = AsyncMock()
    storage.is_ignored.return_value = action == "ignore"
    cb.message.reply_markup = chat_keyboard(1, action == "ignore")
    await router.callback_query.handlers[0].callback(cb)
    cb.answer.assert_awaited_once()
    cb.message.edit_reply_markup.assert_not_called()
    if action == "pause":
        storage.pause_chat.assert_called_once_with(1, 3600)


@pytest.mark.asyncio
async def test_double_click_only_suppresses_duplicate(setup_router):
    router, storage, _ = setup_router
    cb = AsyncMock(data="ignore:1")
    cb.from_user.id = 2
    storage.is_ignored.return_value = True
    cb.message = MagicMock(spec=Message)
    cb.message.reply_markup = chat_keyboard(1, False)
    cb.message.edit_reply_markup = AsyncMock(side_effect=[
        TelegramBadRequest(method=MagicMock(), message="Bad Request: message is not modified"),
        TelegramBadRequest(method=MagicMock(), message="other"),
    ])
    handler = router.callback_query.handlers[0].callback
    await handler(cb)
    cb.message.edit_reply_markup.assert_awaited_once_with(reply_markup=chat_keyboard(1, True))
    with pytest.raises(TelegramBadRequest, match="other"):
        await handler(cb)


@pytest.mark.asyncio
@pytest.mark.parametrize("caption", [None, "что думаешь?"])
async def test_animation(setup_router, caption, monkeypatch):
    router, _, ai = setup_router
    bot = AsyncMock()
    msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=1, type="private"),
                  business_connection_id="c", from_user=User(id=1, is_bot=False, first_name="A"),
                  animation=Animation(file_id="1", file_unique_id="1", width=10, height=10, duration=1),
                  caption=caption)
    monkeypatch.setattr("bot.handlers.MAX_TYPING_SECONDS", 0)
    tasks = []
    with patch("bot.handlers.asyncio.sleep", new=AsyncMock()), patch("bot.handlers.asyncio.create_task") as task:
        task.side_effect = lambda coro: tasks.append(coro) or MagicMock()
        await router.business_message.handlers[0].callback(msg, bot)
        await tasks[0]
    assert [c.args[0] for c in bot.send_message.await_args_list] == ([1, 2] if caption else [2])
    if caption:
        assert ai.generate_with_source.await_args.args[1] == caption
    else:
        ai.generate_with_source.assert_not_awaited()
