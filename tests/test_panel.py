from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.types import Message

from bot.handlers import create_router, personalize_reply
from bot.panel import mood_for
from bot.replies import Reply
from bot.storage import Storage


def test_persistent_history(tmp_path):
    path = tmp_path / "bot.db"
    db = Storage(path)
    db.configure(1, memory=True)
    db.remember(1, "x", 2, 1, 2, "Меня зовут Аня. Я увлекаюсь шахматами!", "Привет")
    for i in range(3):
        db.remember(1, "x", 2, 1, 2, str(i), "a" * 800)
    db.close()
    db = Storage(path)
    assert db.facts(1, "x", 2) == {"имя": "Аня", "хобби": "шахматами"}
    assert db.recall(1, "x", 2) == (("1", "a" * 350), ("2", "a" * 350))
    for other in [(2, "x", 2), (1, "z", 2), (1, "x", 3)]:
        assert not db.recall(*other) and not db.facts(*other)
    db.configure(1, memory=False)
    db.configure(1, memory=True)
    db.remember(1, "x", 2, 1, 2, "late", "reply")
    assert not db.recall(1, "x", 2) and not db.facts(1, "x", 2)
    db.close()


@pytest.mark.asyncio
async def test_panel_access():
    db = Storage(":memory:")
    router = create_router(MagicMock(owner_id=7, ai_context_turns=3), db, MagicMock())
    handler = router.callback_query.handlers[-1].callback
    cb = AsyncMock()
    cb.message = MagicMock(spec=Message)
    cb.message.chat = MagicMock(type="private")
    cb.message.edit_text = AsyncMock()
    cb.message.chat.id = cb.from_user.id = 8
    cb.data = "panel:memory"
    await handler(cb)
    assert not db.preferences(8)
    cb.message.chat.id = cb.from_user.id = 7
    await handler(cb)
    await handler(cb)
    assert db.preferences(7)["memory"]
    cb.data = "panel:erase"
    await handler(cb)
    assert not db.preferences(7)["memory"]


@pytest.mark.asyncio
async def test_emoji_and_mood():
    ai = AsyncMock()
    ai.generate_with_source.return_value = ("Ладно\n[[sticker:смех]]", "ai")
    reply = await personalize_reply(Reply("default", "x"), ai, "Аня", "ахах", True, emoji=True)
    assert reply.text == "Ладно 😂"
    ai.generate_with_source.assert_awaited_once()
    assert "заботливая" in mood_for("авто", "ахах", (("мне плохо", "что случилось"),), 1)
    assert mood_for("авто", "привет", (), 2) == "сонная"


def test_sticker_pool():
    db = Storage(":memory:")
    for value in ["a", "b", "b"]:
        db.add_sticker(1, "смех", value)
    assert db.sticker_choices(1) == {"смех": ["a", "b"]}
    db.set_reaction(1, "смех", None)
    assert not db.sticker_choices(1)
