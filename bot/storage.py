"""SQLite-хранилище: бизнес-подключения, состояние чатов и настройки."""

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .context import History, extract_facts

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    owner INTEGER, connection TEXT, chat INTEGER, turns TEXT NOT NULL, facts TEXT NOT NULL,
    PRIMARY KEY (owner, connection, chat)
);
CREATE TABLE IF NOT EXISTS connections (
    id           TEXT PRIMARY KEY,
    owner_id     INTEGER NOT NULL,
    owner_chat_id INTEGER NOT NULL,
    can_reply    INTEGER NOT NULL,
    is_enabled   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    chat_id      INTEGER PRIMARY KEY,
    paused_until REAL NOT NULL DEFAULT 0,
    ignored      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sent_replies (
    chat_id  INTEGER NOT NULL,
    key      TEXT NOT NULL,
    sent_at  REAL NOT NULL,
    PRIMARY KEY (chat_id, key)
);
CREATE TABLE IF NOT EXISTS extra_stickers (
    owner_id INTEGER, emotion TEXT, file_id TEXT,
    PRIMARY KEY (owner_id, emotion, file_id)
);
CREATE TABLE IF NOT EXISTS reactions (
    owner_id INTEGER NOT NULL,
    emotion TEXT NOT NULL,
    file_id TEXT NOT NULL,
    PRIMARY KEY (owner_id, emotion)
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Connection:
    id: str
    owner_id: int
    owner_chat_id: int
    can_reply: bool
    is_enabled: bool


class Storage:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    # --- подключения ---

    def save_connection(self, conn: Connection) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO connections VALUES (?, ?, ?, ?, ?)",
                (conn.id, conn.owner_id, conn.owner_chat_id, int(conn.can_reply), int(conn.is_enabled)),
            )

    def get_connection(self, connection_id: str) -> Connection | None:
        row = self._db.execute(
            "SELECT id, owner_id, owner_chat_id, can_reply, is_enabled FROM connections WHERE id = ?",
            (connection_id,),
        ).fetchone()
        if row is None:
            return None
        return Connection(row[0], row[1], row[2], bool(row[3]), bool(row[4]))

    def is_owner(self, user_id: int) -> bool:
        row = self._db.execute("SELECT 1 FROM connections WHERE owner_id = ? LIMIT 1", (user_id,)).fetchone()
        return row is not None

    # --- отправленные автоответы ---

    def mark_sent(self, chat_id: int, key: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO sent_replies VALUES (?, ?, ?)", (chat_id, key, time.time())
            )

    def sent_recently(self, chat_id: int, key: str, seconds: float) -> bool:
        row = self._db.execute(
            "SELECT sent_at FROM sent_replies WHERE chat_id = ? AND key = ?", (chat_id, key)
        ).fetchone()
        return row is not None and row[0] > time.time() - seconds

    # --- состояние чатов ---

    def _ensure_chat(self, chat_id: int) -> None:
        self._db.execute("INSERT OR IGNORE INTO chats (chat_id) VALUES (?)", (chat_id,))

    def pause_chat(self, chat_id: int, seconds: float) -> None:
        with self._db:
            self._ensure_chat(chat_id)
            self._db.execute(
                "UPDATE chats SET paused_until = ? WHERE chat_id = ?", (time.time() + seconds, chat_id)
            )

    def is_paused(self, chat_id: int) -> bool:
        row = self._db.execute("SELECT paused_until FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return row is not None and row[0] > time.time()

    def set_ignored(self, chat_id: int, ignored: bool) -> None:
        with self._db:
            self._ensure_chat(chat_id)
            self._db.execute("UPDATE chats SET ignored = ? WHERE chat_id = ?", (int(ignored), chat_id))

    def is_ignored(self, chat_id: int) -> bool:
        row = self._db.execute("SELECT ignored FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return row is not None and bool(row[0])

    # --- глобальный выключатель ---

    def set_enabled(self, enabled: bool) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO settings VALUES ('enabled', ?)", ("1" if enabled else "0",)
            )

    def is_enabled(self) -> bool:
        row = self._db.execute("SELECT value FROM settings WHERE key = 'enabled'").fetchone()
        return row is None or row[0] == "1"

    def set_reaction(self, owner_id: int, emotion: str, file_id: str | None) -> None:
        with self._db:
            self._db.execute("DELETE FROM extra_stickers WHERE owner_id=? AND emotion=?", (owner_id, emotion))
            if file_id is None:
                self._db.execute("DELETE FROM reactions WHERE owner_id=? AND emotion=?", (owner_id, emotion))
            else:
                self._db.execute("INSERT OR REPLACE INTO reactions VALUES (?, ?, ?)", (owner_id, emotion, file_id))

    def reactions(self, owner_id: int) -> dict[str, str]:
        return dict(self._db.execute("SELECT emotion, file_id FROM reactions WHERE owner_id=?", (owner_id,)))

    def preferences(self, owner: int) -> dict:
        row = self._db.execute("SELECT value FROM settings WHERE key=?", (f"panel:{owner}",)).fetchone()
        return json.loads(row[0]) if row else {}

    def configure(self, owner: int, **changes) -> None:
        prefs = self.preferences(owner)
        prefs.update(changes)
        with self._db:
            if "memory" in changes:
                self._db.execute("DELETE FROM memories WHERE owner=?", (owner,))
                prefs["revision"] = prefs.get("revision", 0) + 1
            self._db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                             (f"panel:{owner}", json.dumps(prefs)))

    def recall(self, owner: int, connection: str, chat: int) -> History:
        row = self._db.execute("SELECT turns FROM memories WHERE owner=? AND connection=? AND chat=?",
                               (owner, connection, chat)).fetchone()
        return tuple(map(tuple, json.loads(row[0]))) if row else ()

    def facts(self, owner: int, connection: str, chat: int) -> dict[str, str]:
        row = self._db.execute("SELECT facts FROM memories WHERE owner=? AND connection=? AND chat=?",
                               (owner, connection, chat)).fetchone()
        return json.loads(row[0]) if row else {}

    def remember(self, owner: int, connection: str, chat: int, revision: int,
                 turns: int, text: str, answer: str) -> None:
        prefs = self.preferences(owner)
        if not turns or not prefs.get("memory") or prefs.get("revision") != revision:
            return
        history = self.recall(owner, connection, chat) + ((text[:350], answer[:350]),)
        facts = self.facts(owner, connection, chat) | extract_facts(text)
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO memories VALUES (?,?,?,?,?)",
                             (owner, connection, chat, json.dumps(history[-min(6, turns):], ensure_ascii=False),
                              json.dumps(facts, ensure_ascii=False)))

    def connections_for(self, owner):
        return {r[0] for r in self._db.execute("SELECT id FROM connections WHERE owner_id=?", (owner,))}

    def active_owner(self, owner):
        return bool(self._db.execute("SELECT 1 FROM connections WHERE owner_id=? AND is_enabled=1", (owner,)).fetchone())

    def add_sticker(self, owner: int, emotion: str, file_id: str) -> None:
        primary = self.reactions(owner).get(emotion)
        if not primary:
            self.set_reaction(owner, emotion, file_id)
        elif primary != file_id:
            with self._db:
                self._db.execute("INSERT OR IGNORE INTO extra_stickers VALUES (?,?,?)", (owner, emotion, file_id))

    def sticker_choices(self, owner: int) -> dict[str, list[str]]:
        result = {key: [value] for key, value in self.reactions(owner).items()}
        for emotion, file_id in self._db.execute("SELECT emotion,file_id FROM extra_stickers WHERE owner_id=?", (owner,)):
            result[emotion].append(file_id)
        return result
