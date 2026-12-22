import re

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

MOODS = ("авто", "заботливая", "ехидная", "смущённая", "сонная", "без изменений")
EMOJI = {"смех": "😂", "радость": "😊", "смущение": "😳", "сарказм": "🙄",
         "забота": "🫂", "удивление": "😮", "обида": "😒", "любовь": "❤️"}


def mood_for(mode, text, history, hour):
    if mode != "авто":
        return "" if mode == "без изменений" else mode
    recent = history[-1][0] if history else ""
    if re.search(r"больно|устал|плохо|груст|страшно|болею|умер|помоги|срочно", text + " " + recent, re.I):
        return "заботливая, без подколов"
    if re.search(r"люблю|скучаю|красив|обнимаю|❤️", text, re.I):
        return "смущённая"
    if re.search(r"хаха|ахах|😂|🤣|шутк", text, re.I):
        return "ехидная"
    return "сонная" if hour < 6 else "слегка язвительная"


def options(config, groq):
    values = {"mood": ("Настроение", MOODS), "emoji": ("Эмодзи", (True, False)),
              "stickers": ("Стикеры ИИ", (True, False)),
              "delay": ("Задержка, с", tuple(dict.fromkeys((config.reply_delay_seconds, 1, 3, 5, 10)))),
              "pause": ("Пауза после тебя, мин", tuple(dict.fromkeys((config.owner_takeover_minutes, 1, 5, 15, 30))))}
    if groq:
        values["provider"] = ("ИИ", ("авто", "Groq"))
    return values


def panel(prefs, choices, turns, confirm=False):
    def button(label, key):
        return InlineKeyboardButton(text=label, callback_data="panel:" + key)

    if confirm:
        return ("Удалить сохранённую историю всех твоих чатов вместе с именами и хобби и выключить память?",
                InlineKeyboardMarkup(inline_keyboard=[[button("Удалить", "erase"), button("Отмена", "back")]]))
    rows = []
    for key, (title, values) in choices.items():
        current = prefs.get(key, values[0])
        label = ("вкл" if current else "выкл") if isinstance(current, bool) else str(current)
        rows.append([button(f"{title} · {label}", key)])
    if turns:
        rows.append([button("Память · выключить и очистить" if prefs.get("memory") else "Память · включить", "memory")])
    text = ("Настройки автоответов\nНажми для смены значения. /stickers — привязка стикеров.\n"
            "/ignore и /unignore — управление чатами.\n"
            f"Отправлено ИИ-ответов с установки панели — {prefs.get('count', 0)}.\n")
    text += (f"При включении памяти последние {min(turns, 6)} пар реплик каждого чата, имя и хобби сохраняются "
             "в SQLite открытым текстом и передаются ИИ даже после перезапуска."
             if turns else "Для памяти задай AI_CONTEXT_TURNS больше нуля.")
    return text, InlineKeyboardMarkup(inline_keyboard=rows)
