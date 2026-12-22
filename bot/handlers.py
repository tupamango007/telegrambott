"""Обработчики Telegram: бизнес-сообщения, оповещения и команды владельца."""

import asyncio
import html
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    BusinessConnection,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from .panel import EMOJI, mood_for, options, panel
from .ai import AiResponder
from .context import ChatContext, History
from .config import Config
from .replies import Reply, TemplateStore, choose_followup, choose_reply, is_important
from .storage import Connection, Storage

log = logging.getLogger(__name__)

CONTENT_LABELS = {
    "sticker": "[стикер]",
    "photo": "[фото]",
    "video": "[видео]",
    "voice": "[голосовое]",
    "video_note": "[кружок]",
    "audio": "[аудио]",
    "document": "[файл]",
    "animation": "[гифка]",
    "location": "[геолокация]",
    "contact": "[контакт]",
}
NOTIFY_PREVIEW_LIMIT = 1500
PAUSE_BUTTON_MINUTES = 60
EMOTIONS = ("смех", "радость", "смущение", "сарказм", "забота", "удивление", "обида", "любовь")
STICKER_TAG = re.compile(r"(?m)^[ \t]*\[\[sticker:([^\]\n]*)\]\][ \t]*$")

# «Человеческий» ритм ответа
TYPING_CHARS_PER_SECOND = (4.0, 7.0)  # скорость набора на телефоне
MAX_TYPING_SECONDS = 7.0
READING_PAUSE_SECONDS = (1.0, 3.0)  # прочитал — подумал — начал печатать
BETWEEN_MESSAGES_SECONDS = (0.5, 1.5)


@dataclass(frozen=True)
class Incoming:
    text: str  # текст или подпись — по нему подбираются шаблоны
    display: str  # как показать сообщение в оповещении
    is_sticker: bool
    message_id: int = 0
    is_animation: bool = False


def message_text(message: Message) -> str:
    return message.text or message.caption or ""


def incoming_from_message(message: Message) -> Incoming:
    text = message_text(message)
    label = CONTENT_LABELS.get(message.content_type, "") if not message.text else ""
    display = " ".join(p for p in (label, text) if p) or f"[{message.content_type}]"
    return Incoming(text, display, message.sticker is not None, message.message_id, message.animation is not None)


def connection_from_telegram(bc: BusinessConnection) -> Connection:
    can_reply = bc.rights.can_reply if bc.rights is not None else bc.can_reply
    return Connection(
        id=bc.id,
        owner_id=bc.user.id,
        owner_chat_id=bc.user_chat_id,
        can_reply=bool(can_reply),
        is_enabled=bc.is_enabled,
    )


def chat_keyboard(chat_id: int, ignored: bool) -> InlineKeyboardMarkup:
    toggle = (
        InlineKeyboardButton(text="✅ Снова отвечать тут", callback_data=f"unignore:{chat_id}")
        if ignored
        else InlineKeyboardButton(text="🔕 Не отвечать тут", callback_data=f"ignore:{chat_id}")
    )
    pause = InlineKeyboardButton(text=f"⏸ Пауза {PAUSE_BUTTON_MINUTES} мин", callback_data=f"pause:{chat_id}")
    return InlineKeyboardMarkup(inline_keyboard=[[toggle, pause]])


def format_notification(
    sender: str, sender_id: int, items: list[Incoming], reply: Reply | None, status: str | None, important: bool
) -> str:
    who = f'<a href="tg://user?id={sender_id}">{html.escape(sender)}</a>'
    head = f"🚨 <b>Важное</b> от {who}" if important else f"💬 {who}"
    body = "\n".join(i.display for i in items)
    if len(body) > NOTIFY_PREVIEW_LIMIT:
        body = body[:NOTIFY_PREVIEW_LIMIT] + "…"
    lines = [head, html.escape(body), ""]
    if reply is not None:
        preview = " / ".join(reply.messages)
        texts = html.escape(preview[:1500] + ("…" if len(preview) > 1500 else ""))
        answer = " + ".join(p for p in (texts, reply.sticker and "[стикер]") if p)
        lines.append(f"🤖 Ответил: {answer}")
    elif status:
        lines.append(f"🤐 Не ответил: {status}")
    return "\n".join(lines).strip()


async def personalize_reply(
    reply: Reply, ai: AiResponder, name: str, text: str, all_replies: bool, history: History = (),
    reactions: dict[str, str] | None = None, emoji: bool = False, mood: str = "",
    facts: dict[str, str] | None = None,
) -> Reply:
    if not text.strip() or reply.key == "sticker":
        return reply
    if not all_replies and reply.key != "default":
        return reply
    available = reactions or {}
    emotions = tuple(e for e in EMOTIONS if emoji or e in available)
    generated, source = await ai.generate_with_source(name, text, history=history, emotions=emotions, mood=mood, facts=facts)
    if generated:
        tags = STICKER_TAG.findall(generated)
        clean = STICKER_TAG.sub("", generated).strip()
        if clean:
            sticker = None
            if len(tags) == 1 and STICKER_TAG.fullmatch(generated.strip().splitlines()[-1]):
                emotion = tags[0].strip().lower()
                if emotion in emotions:
                    sticker = available.get(emotion)
                    if not sticker and emoji and EMOJI[emotion] not in clean:
                        clean += " " + EMOJI[emotion]
            return Reply(source, clean, sticker)
    return Reply("offline", random.choice((
        "Ну вот, связь опять капризничает. Попробуй чуть позже, ладно?",
        "Эх, техника подвела. Давай ещё раз через минутку?",
        "Вот же ж… Сейчас не получается ответить. Попробуй чуть позже.",
    )))


def create_router(
    config: Config, storage: Storage, templates: TemplateStore, ai: AiResponder | None = None
) -> Router:
    router = Router()
    context = ChatContext(config.ai_context_turns)
    alerts: dict[tuple[int, str], float] = {}

    async def alert_owner(bot: Bot, owner: int, source: str) -> None:
        if config.notify_mode == "off" or source not in {"groq", "offline"}:
            return
        now = time.monotonic()
        if alerts.get((owner, source), 0) > now:
            return
        alerts[owner, source] = now + 300
        notice = ("⚠️ Gemini временно недоступен. Ответил Groq." if source == "groq" else
                  "⚠️ ИИ не ответил. Включён локальный ответ. Проверь /aitest.")
        try:
            await bot.send_message(owner, notice)
        except TelegramAPIError:
            log.warning("Не удалось уведомить владельца о сбое ИИ")

    pending: dict[tuple[str, int], asyncio.Task] = {}
    # Сообщения собеседника, пришедшие за время ожидания перед ответом.
    unanswered: dict[tuple[str, int], list[Incoming]] = {}
    # Последний отправленный вариант в каждом чате — чтобы не повторяться подряд.
    last_variant: dict[tuple[str, int], str] = {}

    def is_owner(user_id: int) -> bool:
        return user_id == config.owner_id or storage.is_owner(user_id)

    async def get_connection(bot: Bot, connection_id: str) -> Connection:
        conn = storage.get_connection(connection_id)
        if conn is None:
            conn = connection_from_telegram(await bot.get_business_connection(connection_id))
            storage.save_connection(conn)
        return conn

    def why_not_reply(chat_id: int, conn: Connection) -> str | None:
        """Причина, по которой бот не отвечает в чате, или None, если отвечать можно."""
        if not conn.is_enabled or not conn.can_reply:
            return "у бота нет права отвечать (Telegram Business)"
        if not storage.is_enabled():
            return "автоответы выключены (/on)"
        if storage.is_ignored(chat_id):
            return "чат в списке «не отвечать»"
        if storage.is_paused(chat_id):
            return "пауза в этом чате"
        return None

    async def show_action(bot: Bot, chat_id: int, conn: Connection, action: str, seconds: float) -> None:
        # Статус «печатает…» в Telegram гаснет через ~5 секунд, поэтому обновляем его.
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while True:
            await bot.send_chat_action(chat_id, action, business_connection_id=conn.id)
            left = end - loop.time()
            if left <= 4.0:
                await asyncio.sleep(max(left, 0))
                return
            await asyncio.sleep(4.0)

    async def send_reply(bot: Bot, chat_id: int, conn: Connection, reply: Reply, read_message_id: int) -> bool:
        """Отвечает как человек: прочитал, подумал, напечатал. Возвращает, ушло ли хоть что-то."""
        if config.mark_as_read and read_message_id:
            try:
                await bot.read_business_message(conn.id, chat_id, read_message_id)
            except TelegramAPIError as e:
                log.debug("Не удалось отметить прочитанным: %s", e)
        await asyncio.sleep(random.uniform(*READING_PAUSE_SECONDS))

        sent = False
        for part in reply.messages:
            # Владелец мог подключиться к разговору в любой момент.
            if why_not_reply(chat_id, conn):
                return sent
            if sent:
                await asyncio.sleep(random.uniform(*BETWEEN_MESSAGES_SECONDS))
            typing_time = min(1 + len(part) / random.uniform(*TYPING_CHARS_PER_SECOND), MAX_TYPING_SECONDS)
            await show_action(bot, chat_id, conn, "typing", typing_time)
            if why_not_reply(chat_id, conn):
                return sent
            await bot.send_message(chat_id, part, business_connection_id=conn.id)
            sent = True
        if reply.sticker:
            if why_not_reply(chat_id, conn):
                return sent
            await show_action(bot, chat_id, conn, "choose_sticker", random.uniform(1.0, 2.5))
            if why_not_reply(chat_id, conn):
                return sent
            try:
                await bot.send_sticker(chat_id, reply.sticker, business_connection_id=conn.id)
            except TelegramAPIError:
                if not sent:
                    raise
                log.warning("Текст доставлен, отправить стикер не удалось")
                return True
            if reply.key in {"ai", "groq"}:
                storage.mark_sent(chat_id, "ai_sticker")
            sent = True
        return sent

    async def process_later(bot: Bot, message: Message, conn: Connection) -> None:
        chat_id = message.chat.id
        key = (conn.id, chat_id)
        # Ждём: собеседник может дописать ещё сообщения или владелец ответит сам.
        # Задержка немного «плавает», чтобы ответ не приходил секунда в секунду.
        prefs = storage.preferences(conn.owner_id)
        await asyncio.sleep(prefs.get("delay", config.reply_delay_seconds) * random.uniform(0.7, 1.5))
        items = unanswered.pop(key, [])
        if not items or storage.is_paused(chat_id):
            return

        tpl = templates.get()
        text = "\n".join(i.text for i in items if not i.is_sticker)
        only_sticker = all(i.is_sticker for i in items)
        important = is_important(tpl, text)
        name = message.from_user.first_name if message.from_user else ""

        reply: Reply | None = None
        status = why_not_reply(chat_id, conn)
        if status is None and not text.strip() and all(i.is_animation for i in items):
            status = "гифка без подписи"
        if status is None:
            now = datetime.now(timezone.utc)
            cooldown = config.reply_cooldown_minutes * 60
            direct = False
            reply = choose_reply(tpl, text, name, now, only_sticker, avoid=last_variant.get(key))
            if reply is not None and ai is not None and not only_sticker:
                prefs = storage.preferences(conn.owner_id)
                history = (storage.recall(conn.owner_id, *key)[-context.turns:] if prefs.get("memory") and context.turns
                           else context.get(key))
                direct = prefs.get("provider") == "Groq" and ai.groq is not None
                react = not important and not storage.sent_recently(chat_id, "ai_sticker", 120)
                reply = await personalize_reply(
                    reply, ai.groq if direct else ai, name, text, config.ai_all_replies, history,
                    facts=storage.facts(conn.owner_id, *key) if history and prefs.get("memory") else None,
                    reactions={e: random.choice(ids) for e, ids in storage.sticker_choices(conn.owner_id).items()}
                    if react and prefs.get("stickers", True) else {},
                    emoji=react and prefs.get("emoji", True),
                    mood=mood_for(prefs.get("mood", "авто"), text, history, now.astimezone(tpl.timezone).hour),
                )
                if direct and reply.key == "ai":
                    reply = Reply("groq", reply.text, reply.sticker)
            source = reply.key if reply else ""
            if source == "offline":
                if storage.sent_recently(chat_id, "offline", 60):
                    reply = None
                    status = "ИИ временно недоступен"
            elif reply is not None and reply.key not in {"ai", "groq"} and storage.sent_recently(chat_id, reply.key, cooldown):
                # Собеседник пишет снова — один раз отвечаем уточнением («я тут, просто занят»),
                # дальше молчим, чтобы не превращаться в спам.
                followup = None
                if reply.key != "sticker" and not storage.sent_recently(chat_id, "followup", cooldown):
                    followup = choose_followup(tpl, name, now, avoid=last_variant.get(key))
                reply = followup
                status = None if followup else "уже отвечал недавно"
            elif reply is None:
                status = "ответ не нужен"

            if reply is not None:
                if not await send_reply(bot, chat_id, conn, reply, items[-1].message_id):
                    return  # владелец подключился к разговору
                if reply.key in {"ai", "groq"} and reply.text:
                    current = storage.preferences(conn.owner_id)
                    storage.configure(conn.owner_id, count=current.get("count", 0) + 1)
                    if prefs.get("memory"):
                        storage.remember(conn.owner_id, *key, prefs["revision"], context.turns, text, reply.text)
                    elif current.get("revision") == prefs.get("revision"):
                        context.remember(key, text, reply.text)
                else:
                    storage.mark_sent(chat_id, reply.key)
                if reply.variant:
                    last_variant[key] = reply.variant
                log.info("Ответил в чат %s (%s)", chat_id, reply.key)
            if source != "groq" or not direct:
                await alert_owner(bot, conn.owner_chat_id, source)

        mode = config.notify_mode
        if mode == "off" or storage.is_paused(chat_id):
            return
        if not (important or mode == "all" or (mode == "replies" and reply is not None)):
            return
        await bot.send_message(
            conn.owner_chat_id,
            format_notification(
                message.chat.full_name or str(chat_id), chat_id, items, reply, status, important
            ),
            parse_mode="HTML",
            reply_markup=chat_keyboard(chat_id, storage.is_ignored(chat_id)),
            disable_web_page_preview=True,
        )

    @router.business_connection()
    async def on_business_connection(bc: BusinessConnection, bot: Bot) -> None:
        conn = connection_from_telegram(bc)
        storage.save_connection(conn)
        if not conn.is_enabled:
            status = "Бот отключён от вашего аккаунта."
        elif conn.can_reply:
            status = "Бот подключён и будет отвечать на сообщения за вас. /help — команды."
        else:
            status = "Бот подключён, но без права отвечать. Включите «Отвечать на сообщения» в настройках Telegram Business."
        await bot.send_message(conn.owner_chat_id, status)

    @router.business_message()
    async def on_business_message(message: Message, bot: Bot) -> None:
        if message.business_connection_id is None or message.from_user is None:
            return
        # Наши собственные ответы приходят обратно как бизнес-сообщения.
        if message.sender_business_bot is not None:
            return

        conn = await get_connection(bot, message.business_connection_id)
        chat_id = message.chat.id
        key = (conn.id, chat_id)

        if message.from_user.id == conn.owner_id:
            # Владелец ответил сам — даём ему вести разговор.
            unanswered.pop(key, None)
            context.clear((conn.id, chat_id))
            storage.pause_chat(chat_id, storage.preferences(conn.owner_id).get("pause", config.owner_takeover_minutes) * 60)
            if task := pending.pop(key, None):
                task.cancel()
            return

        if message.from_user.is_bot or storage.is_paused(chat_id):
            return

        unanswered.setdefault(key, []).append(incoming_from_message(message))
        if task := pending.pop(key, None):
            task.cancel()
        task = asyncio.create_task(process_later(bot, message, conn))
        pending[key] = task
        task.add_done_callback(lambda t: pending.pop(key, None) if pending.get(key) is t else None)

    # --- кнопки под оповещениями ---

    @router.callback_query(F.data.regexp(r"^(ignore|unignore|pause):-?\d+$"))
    async def on_chat_button(callback: CallbackQuery) -> None:
        if not is_owner(callback.from_user.id):
            await callback.answer()
            return
        action, raw_id = callback.data.split(":")
        chat_id = int(raw_id)
        if action == "pause":
            storage.pause_chat(chat_id, PAUSE_BUTTON_MINUTES * 60)
            answer = f"Бот молчит в этом чате {PAUSE_BUTTON_MINUTES} мин"
        else:
            storage.set_ignored(chat_id, action == "ignore")
            answer = "Бот больше не отвечает в этом чате" if action == "ignore" else "Бот снова отвечает в этом чате"
        await callback.answer(answer)
        if action == "pause" or not isinstance(callback.message, Message):
            return
        keyboard = chat_keyboard(chat_id, storage.is_ignored(chat_id))
        if callback.message.reply_markup == keyboard:
            return
        try:
            await callback.message.edit_reply_markup(reply_markup=keyboard)
        except TelegramBadRequest as error:
            # При двойном нажатии Telegram уже мог применить первое изменение.
            if "message is not modified" not in error.message.lower():
                raise

    # --- команды владельца в личном чате с ботом ---

    private_chat = F.chat.type == "private"

    def panel_owner(owner):
        return owner == config.owner_id if config.owner_id else storage.active_owner(owner)

    def panel_options():
        return options(config, ai is not None and ai.groq is not None)

    @router.message(private_chat, Command("panel"))
    async def cmd_panel(message: Message) -> None:
        owner = message.from_user.id
        if panel_owner(owner):
            body, markup = panel(storage.preferences(owner), panel_options(), context.turns)
            await message.answer(body, reply_markup=markup)

    @router.callback_query(F.data.startswith("panel:"))
    async def on_panel(callback: CallbackQuery) -> None:
        owner = callback.from_user.id
        msg = callback.message
        if not isinstance(msg, Message) or msg.chat.type != "private" or msg.chat.id != owner or not panel_owner(owner):
            await callback.answer("Нет доступа")
            return
        action = callback.data.split(":", 1)[1]
        prefs = storage.preferences(owner)
        choices = panel_options()
        confirm = False
        if action in choices:
            values = choices[action][1]
            old = prefs.get(action, values[0])
            index = values.index(old) if old in values else -1
            storage.configure(owner, **{action: values[(index + 1) % len(values)]})
        elif action == "memory" and context.turns:
            if prefs.get("memory"):
                confirm = True
            else:
                storage.configure(owner, memory=True)
                context.clear_connections(storage.connections_for(owner))
        elif action == "erase" and prefs.get("memory"):
            storage.configure(owner, memory=False)
            context.clear_connections(storage.connections_for(owner))
        await callback.answer()
        body, markup = panel(storage.preferences(owner), choices, context.turns, confirm)
        try:
            await msg.edit_text(body, reply_markup=markup)
        except TelegramBadRequest as error:
            if "message is not modified" not in error.message.lower():
                raise

    @router.message(private_chat, Command("start", "help"))
    async def cmd_help(message: Message) -> None:
        if not is_owner(message.from_user.id):
            await message.answer(
                "Привет! Этот бот отвечает на сообщения за своего владельца.\n"
                "Чтобы подключить его к своему аккаунту: Настройки → Telegram Business → Чат-боты.\n\n"
                f"Ваш Telegram ID: <code>{message.from_user.id}</code> — если это ваш бот, "
                "укажите его в переменной OWNER_ID.",
                parse_mode="HTML",
            )
            return
        await message.answer(
            "Команды:\n"
            "/on — включить автоответы\n"
            "/off — выключить автоответы\n"
            "/stickers — настроить стикеры по эмоциям\n"
            "/groqtest — проверить резервный Groq\n"
            "/aitest — проверить соединение с ИИ\n"
            "/status — текущее состояние\n"
            "/ignore <code>chat_id</code> — не отвечать в этом чате\n"
            "/unignore <code>chat_id</code> — снова отвечать в этом чате\n\n"
            "/panel — характер, паузы, память и реакции\n"
            "Пришлите мне стикер — я покажу его ID для replies.toml.\n\n"
            "Если вы сами напишете в чате, бот замолчит там на "
            f"{storage.preferences(message.from_user.id).get('pause', config.owner_takeover_minutes)} мин.",
            parse_mode="HTML",
        )

    @router.message(private_chat, Command("on", "off"))
    async def cmd_toggle(message: Message, command: CommandObject) -> None:
        if not is_owner(message.from_user.id):
            return
        storage.set_enabled(command.command == "on")
        await message.answer("✅ Автоответы включены" if storage.is_enabled() else "⏸ Автоответы выключены")

    @router.message(private_chat, Command("groqtest"))
    async def cmd_groqtest(message: Message) -> None:
        if not is_owner(message.from_user.id):
            return
        if ai is None or ai.groq is None:
            await message.answer("Резерв Groq выключен. Нужны прямой Gemini и GROQ_API_KEY.")
            return
        await message.answer(await ai.groq.diagnose())

    @router.message(private_chat, Command("aitest"))
    async def cmd_aitest(message: Message) -> None:
        if not is_owner(message.from_user.id):
            return
        if ai is None:
            await message.answer("ИИ выключен. Для API_KEY задай AI_PROVIDER=gemini или используй GEMINI_API_KEY.")
            return
        await message.answer(await ai.diagnose())

    @router.message(private_chat, Command("status"))
    async def cmd_status(message: Message) -> None:
        if not is_owner(message.from_user.id):
            return
        state = "включены" if storage.is_enabled() else "выключены"
        ai_state = f"{config.ai_provider}, {config.ai_model}" if ai is not None else "выключен"
        await message.answer(
            f"Автоответы {state}.\nОповещения: {config.notify_mode}.\nШаблоны: {config.replies_file}.\nИИ: {ai_state}.\n"
            f"Контекст (пар): {config.ai_context_turns if ai else 0}."
        )

    @router.message(private_chat, Command("ignore", "unignore"))
    async def cmd_ignore(message: Message, command: CommandObject) -> None:
        if not is_owner(message.from_user.id):
            return
        try:
            chat_id = int((command.args or "").strip())
        except ValueError:
            await message.answer(f"Укажите id чата: /{command.command} 123456789")
            return
        ignored = command.command == "ignore"
        storage.set_ignored(chat_id, ignored)
        await message.answer(f"Чат {chat_id}: " + ("бот не отвечает" if ignored else "бот снова отвечает"))

    @router.message(private_chat, Command("sticker", "addsticker", "stickers", "unsticker"))
    async def cmd_reactions(message: Message, command: CommandObject) -> None:
        owner = message.from_user.id
        if not is_owner(owner):
            return
        emotion = (command.args or "").strip().lower()
        if command.command == "stickers" or emotion not in EMOTIONS:
            active = ", ".join(sorted(storage.reactions(owner))) or "нет"
            await message.answer(
                "Эмоции: " + ", ".join(EMOTIONS) + "\nНазначены: " + active
                + "\nОтветь на свой стикер командой /sticker смех. "
                "Для ещё одного варианта — /addsticker смех. Удалить — /unsticker смех."
            )
            return
        if command.command == "unsticker":
            storage.set_reaction(owner, emotion, None)
            await message.answer(f"Стикер для эмоции «{emotion}» отключён.")
            return
        original = message.reply_to_message
        if not original or not original.sticker or original.sticker.type != "regular":
            await message.answer("Отправь обычный стикер и ответь на него командой /sticker " + emotion)
            return
        if command.command == "addsticker":
            storage.add_sticker(owner, emotion, original.sticker.file_id)
        else:
            storage.set_reaction(owner, emotion, original.sticker.file_id)
        await message.answer(f"Стикер сохранён для эмоции «{emotion}».")

    @router.message(private_chat, F.sticker)
    async def on_sticker_in_private(message: Message) -> None:
        # ID стикера не секрет — показываем всем, чтобы не зависеть от того, узнал ли бот владельца.
        file_id = message.sticker.file_id
        await message.answer(
            "Для реакции ответь на свой стикер командой /sticker смех. Список — /stickers.\n\n"
            f"ID стикера:\n<code>{file_id}</code>\n\n"
            "Добавьте его в replies.toml, например:\n"
            f'<pre>[on_sticker]\nstickers = ["{file_id}"]</pre>',
            parse_mode="HTML",
        )

    return router
