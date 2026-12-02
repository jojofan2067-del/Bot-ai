"""Вспомогательные функции: очистка текста, разбиение сообщений, поиск повторов."""
import re
from difflib import SequenceMatcher
from typing import Iterable, List, Optional, Pattern

TG_LIMIT = 4096

_THINK_CLOSED_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>.*", re.DOTALL | re.IGNORECASE)
_ID_RE = re.compile(r"[\(\[]\s*id\s*[:=]?\s*\d+\s*[\)\]]", re.IGNORECASE)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def build_alias_regex(aliases: Iterable[str]) -> Optional[Pattern]:
    """Регулярка для обращений по имени. Допускает до двух букв окончания («Гошу», «ботом»)."""
    parts = [re.escape(a) for a in aliases if a]
    if not parts:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")\w{0,2}(?!\w)", re.IGNORECASE)


def collapse(text: str, limit: int) -> str:
    """Схлопывает пробелы и переносы строк, обрезает до limit символов."""
    text = _CTRL_RE.sub("", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def display_name(user) -> str:
    name = collapse(getattr(user, "full_name", "") or "", 32)
    if not name:
        name = collapse(getattr(user, "username", "") or "", 32)
    return name or "Аноним"


def truncate(text: str, limit: int) -> str:
    """Обрезает по границе предложения (или слова), чтобы не рвать на полуслове."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    idx = max(cut.rfind(c) for c in ".!?…\n")
    if idx >= limit * 0.5:
        return cut[: idx + 1].rstrip()
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip(",;:- ") + "…"


def sanitize_reply(text: str, bot_name: str, max_chars: int) -> str:
    """Чистит ответ модели: служебные теги, префикс с именем, markdown, лишняя длина."""
    if not text:
        return ""
    text = _THINK_CLOSED_RE.sub("", text)
    text = _THINK_OPEN_RE.sub("", text)
    text = text.strip()

    prefix = re.compile(r"^\s*%s\s*(?:\([^)]{0,40}\))?\s*:\s*" % re.escape(bot_name), re.IGNORECASE)
    text = prefix.sub("", text, count=1)
    text = _ID_RE.sub("", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    for opening, closing in (('"', '"'), ("«", "»"), ("“", "”")):
        if len(text) >= 2 and text.startswith(opening) and text.endswith(closing):
            inner = text[1:-1]
            if opening not in inner and closing not in inner:
                text = inner.strip()
                break

    return truncate(text, max_chars)


def is_skip(text: str) -> bool:
    """Модель решила промолчать (ответила SKIP)."""
    stripped = (text or "").strip()
    return len(stripped) <= 60 and re.match(r"^\W*skip\b", stripped, re.IGNORECASE) is not None


def split_message(text: str, limit: int = TG_LIMIT) -> List[str]:
    """Режет длинный текст на куски не длиннее лимита Telegram (4096 символов)."""
    text = (text or "").strip()
    if not text:
        return []
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit * 0.5:
            cut = text.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", text.lower())).strip()


def is_repeat(text: str, recent: Iterable[str], threshold: float = 0.75) -> bool:
    """Слишком похоже на одну из недавних реплик бота."""
    norm = _norm(text)
    if not norm:
        return False
    for old in recent:
        if SequenceMatcher(None, norm, _norm(old)).ratio() >= threshold:
            return True
    return False
