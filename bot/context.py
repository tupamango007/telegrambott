"""Краткая история успешно отправленных ИИ-ответов в памяти процесса."""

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
