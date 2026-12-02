"""Защита от спама и слишком частых ответов."""
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

from app.config import Settings
from app.store import ChatState

OK = "ok"
COOLDOWN = "cooldown"
HOURLY = "hourly"


class RateLimiter:
    def __init__(self, settings: Settings) -> None:
        self._s = settings
        self._user_last = {}  # type: Dict[Tuple[int, int], float]
        self._chat_replies = defaultdict(deque)  # type: Dict[int, Deque[float]]

    def _window(self, chat_id: int, now: float) -> Deque[float]:
        dq = self._chat_replies[chat_id]
        while dq and now - dq[0] > 3600:
            dq.popleft()
        return dq

    def _cleanup(self, now: float) -> None:
        if len(self._user_last) > 5000:
            self._user_last = {k: v for k, v in self._user_last.items() if now - v < 600}
        if len(self._chat_replies) > 1000:
            for chat_id in list(self._chat_replies.keys()):
                if not self._window(chat_id, now):
                    del self._chat_replies[chat_id]

    def check_direct(self, chat_id: int, user_id: int) -> str:
        """Прямое обращение: кулдаун на пользователя + часовой лимит на чат."""
        now = time.monotonic()
        key = (chat_id, user_id)
        last = self._user_last.get(key)
        if last is not None and now - last < self._s.direct_user_cooldown:
            return COOLDOWN
        if len(self._window(chat_id, now)) >= self._s.max_replies_per_hour:
            return HOURLY
        self._user_last[key] = now
        self._cleanup(now)
        return OK

    def check_spontaneous(self, chat_id: int, state: ChatState) -> bool:
        """Самопроизвольное вмешательство: правила строже, чтобы бот не спамил."""
        now = time.monotonic()
        if state.msgs_since_bot < self._s.spontaneous_min_messages:
            return False
        if state.last_spontaneous and now - state.last_spontaneous < self._s.spontaneous_min_gap:
            return False
        window = self._window(chat_id, now)
        return len(window) < max(1, self._s.max_replies_per_hour // 2)

    def register_reply(self, chat_id: int) -> None:
        now = time.monotonic()
        self._window(chat_id, now).append(now)
