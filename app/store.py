"""Отдельный контекст (история, последние реплики бота, счётчики) для каждого чата."""
import asyncio
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Deque, Optional


@dataclass
class Entry:
    user_id: int
    name: str
    text: str
    is_bot: bool = False
    reply_to: Optional[str] = None


@dataclass
class ChatState:
    history: Deque[Entry]
    recent_replies: Deque[str]
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    msgs_since_bot: int = 0
    last_spontaneous: float = 0.0
    last_notice: float = 0.0


class ChatStore:
    """Хранит состояние чатов в памяти. При перезапуске бота контекст сбрасывается."""

    def __init__(self, history_size: int, max_chats: int = 500) -> None:
        self._history_size = history_size
        self._max_chats = max_chats
        self._chats = OrderedDict()  # type: OrderedDict[int, ChatState]

    def get(self, chat_id: int) -> ChatState:
        state = self._chats.get(chat_id)
        if state is None:
            state = ChatState(
                history=deque(maxlen=self._history_size),
                recent_replies=deque(maxlen=12),
            )
            self._chats[chat_id] = state
            while len(self._chats) > self._max_chats:
                self._chats.popitem(last=False)
        else:
            self._chats.move_to_end(chat_id)
        return state

    def reset(self, chat_id: int) -> None:
        state = self.get(chat_id)
        state.history.clear()
        state.recent_replies.clear()
        state.msgs_since_bot = 0
        state.last_spontaneous = 0.0
