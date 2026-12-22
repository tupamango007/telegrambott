from unittest.mock import AsyncMock

import pytest

from bot.ai import AiResponder
from bot.handlers import personalize_reply
from bot.replies import Reply
from bot.storage import Storage


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["ai", "groq"])
@pytest.mark.parametrize("tag,expected", [
    ("", None), ("[[sticker:смех]]", "local-id"), ("[[sticker:unknown]]", None),
    ("[[sticker:смех]]\n[[sticker:смех]]", None),
])
async def test_context_sticker(source, tag, expected):
    ai = AsyncMock()
    ai.generate_with_source.return_value = ("Ха!\n" + tag, source)
    result = await personalize_reply(Reply("default"), ai, "", "шутка", True, reactions={"смех": "local-id"})
    assert result == Reply(source, "Ха!", expected)
    assert ai.generate_with_source.await_args.kwargs["emotions"] == ("смех",)


@pytest.mark.asyncio
async def test_only_emotions_sent():
    ai = AiResponder("gemini", "", None, "test", "", 5)
    ai._request = AsyncMock(return_value="Ух ты!\n[[sticker:радость]]")
    result = await personalize_reply(Reply("default"), ai, "", "ура", True, reactions={"радость": "local-id"})
    prompt = ai._request.await_args.args[1]
    assert "радость" in prompt and "local-id" not in prompt
    assert result.sticker == "local-id"


def test_reaction_storage(tmp_path):
    path = tmp_path / "test.db"
    db = Storage(path)
    db.set_reaction(1, "смех", "old")
    db.set_reaction(1, "смех", "new")
    db.close()
    db = Storage(path)
    assert db.reactions(2) == {}
    assert db.reactions(1) == {"смех": "new"}
    db.set_reaction(1, "смех", None)
    assert not db.reactions(1)
    db.close()


@pytest.mark.asyncio
async def test_register_and_send_once(monkeypatch, tmp_path):
    import asyncio
    from datetime import datetime
    from pathlib import Path
    from unittest.mock import MagicMock, patch

    from aiogram.filters import CommandObject
    from aiogram.types import Chat, Message, Sticker, User

    from bot.handlers import create_router
    from bot.replies import TemplateStore
    from bot.storage import Connection

    config = MagicMock(owner_id=2, notify_mode="off", ai_context_turns=0, reply_delay_seconds=0,
                       reply_cooldown_minutes=60, mark_as_read=False, ai_all_replies=True)
    db = Storage(tmp_path / "test.db")
    db.save_connection(Connection("c", 2, 2, True, True))
    ai = AsyncMock()
    ai.generate_with_source.return_value = ("Ха!\n[[sticker:смех]]", "ai")
    router = create_router(config, db, TemplateStore(Path("replies.example.toml")), ai)
    cmd = next(h.callback for h in router.message.handlers if h.callback.__name__ == "cmd_reactions")
    owner = AsyncMock()
    owner.from_user.id = 2
    owner.reply_to_message.sticker = Sticker(file_id="abc", file_unique_id="xyz", type="regular",
                                            width=1, height=1, is_animated=False, is_video=False)
    await cmd(owner, CommandObject(command="sticker", args="смех"))
    assert db.reactions(2) == {"смех": "abc"}
    bot = AsyncMock()
    monkeypatch.setattr("bot.handlers.MAX_TYPING_SECONDS", 0)
    tasks = []
    create = asyncio.create_task
    with patch("bot.handlers.asyncio.sleep", new=AsyncMock()), patch(
        "bot.handlers.asyncio.create_task", side_effect=lambda coro: tasks.append(create(coro)) or tasks[-1]
    ):
        for i in range(2):
            msg = Message(message_id=i+1, date=datetime.now(), chat=Chat(id=1, type="private"),
                          business_connection_id="c", from_user=User(id=1, is_bot=False, first_name="A"),
                          text="шутка")
            await router.business_message.handlers[0].callback(msg, bot)
            await tasks[-1]
    assert [c.args[1] for c in bot.send_message.await_args_list] == ["Ха!", "Ха!"]
    bot.send_sticker.assert_awaited_once_with(1, "abc", business_connection_id="c")
    db.close()
