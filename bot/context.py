"""Краткая история успешно отправленных ИИ-ответов в памяти процесса."""

import re
import asyncio

ChatKey = tuple[str, int]
History = tuple[tuple[str, str], ...]


class ChatContext:
    def __init__(self, turns: int, ttl: float = 1800):
        self.turns = max(0, min(turns, 10))
        self.ttl = ttl
        self._history: dict[ChatKey, History] = {}
        self._timers: dict[ChatKey, asyncio.TimerHandle] = {}

    def get(self, key: ChatKey) -> History:
        return self._history.get(key, ())

    def clear(self, key: ChatKey) -> None:
        self._history.pop(key, None)
        if timer := self._timers.pop(key, None):
            timer.cancel()

    def remember(self, key: ChatKey, text: str, answer: str) -> None:
        if not self.turns:
            return
        history = self.get(key) + ((text[:1000], answer[:1000]),)
        self.clear(key)
        if len(self._history) >= 500:
            self.clear(next(iter(self._history)))
        self._history[key] = history[-self.turns:]
        self._timers[key] = asyncio.get_running_loop().call_later(self.ttl, self.clear, key)

    def clear_connections(self, connections: set[str]) -> None:
        for key in list(self._history):
            if key[0] in connections:
                self.clear(key)


def extract_facts(text: str) -> dict[str, str]:
    """Только короткие явные представления и увлечения, без вызова модели."""
    facts = {}
    for sentence in re.split(r"[.!?\n]", text[:1500]):
        match = re.fullmatch(r"(меня зовут|я увлекаюсь|моё хобби —) ([а-яёa-z -]{2,48})", sentence.strip(), re.I)
        if match:
            kind = "имя" if match[1].lower() == "меня зовут" else "хобби"
            facts[kind] = match[2].strip()
    return facts
