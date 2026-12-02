"""Настройки бота. Всё берётся из переменных окружения (локально — из файла .env)."""
import os
from dataclasses import dataclass
from typing import FrozenSet, Tuple

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv нужен только для локального запуска
    pass


def _get(name, default, cast=str):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return cast(raw.strip())
    except ValueError:
        raise RuntimeError("Некорректное значение переменной %s: %r" % (name, raw))


def _first_env(*names) -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def _id_set(name: str) -> FrozenSet[int]:
    result = set()
    for part in os.getenv(name, "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            result.add(int(part))
        except ValueError:
            raise RuntimeError("Некорректный ID в переменной %s: %r" % (name, part))
    return frozenset(result)


def _default_aliases(bot_name: str) -> str:
    name = bot_name.lower()
    aliases = [name]
    # «Гоша» -> ещё и основа «гош», чтобы ловить «Гошу», «Гоше» и т.п.
    if len(name) > 3 and name[-1] in "аяеоуыюи":
        aliases.append(name[:-1])
    aliases.append("бот")
    return ",".join(aliases)


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    groq_api_key: str
    groq_model: str
    bot_name: str
    bot_aliases: Tuple[str, ...]
    allowed_chat_ids: FrozenSet[int]
    history_size: int
    random_reply_probability: float
    spontaneous_min_gap: float
    spontaneous_min_messages: int
    direct_user_cooldown: float
    max_replies_per_hour: int
    max_reply_chars: int
    max_output_tokens: int
    temperature: float
    groq_timeout: float
    groq_concurrency: int
    log_level: str


def load_settings() -> Settings:
    token = _first_env("TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "TOKEN")
    groq_key = _first_env("GROQ_API_KEY")
    if not token:
        raise RuntimeError("Не задана переменная окружения TELEGRAM_BOT_TOKEN")
    if not groq_key:
        raise RuntimeError("Не задана переменная окружения GROQ_API_KEY")

    bot_name = _get("BOT_NAME", "Гоша")
    aliases_raw = _get("BOT_ALIASES", _default_aliases(bot_name))
    aliases = tuple(a.strip().lower() for a in aliases_raw.split(",") if a.strip())

    probability = min(max(_get("RANDOM_REPLY_PROBABILITY", 0.06, float), 0.0), 1.0)

    return Settings(
        telegram_token=token,
        groq_api_key=groq_key,
        groq_model=_get("GROQ_MODEL", "llama-3.3-70b-versatile"),
        bot_name=bot_name,
        bot_aliases=aliases,
        allowed_chat_ids=_id_set("ALLOWED_CHAT_IDS"),
        history_size=max(5, _get("HISTORY_SIZE", 30, int)),
        random_reply_probability=probability,
        spontaneous_min_gap=max(0.0, _get("SPONTANEOUS_MIN_GAP_SECONDS", 120.0, float)),
        spontaneous_min_messages=max(1, _get("SPONTANEOUS_MIN_MESSAGES", 3, int)),
        direct_user_cooldown=max(0.0, _get("DIRECT_USER_COOLDOWN_SECONDS", 3.0, float)),
        max_replies_per_hour=max(1, _get("MAX_REPLIES_PER_HOUR", 40, int)),
        max_reply_chars=min(max(100, _get("MAX_REPLY_CHARS", 600, int)), 4000),
        max_output_tokens=max(50, _get("MAX_OUTPUT_TOKENS", 300, int)),
        temperature=min(max(_get("TEMPERATURE", 0.95, float), 0.0), 2.0),
        groq_timeout=max(5.0, _get("GROQ_TIMEOUT_SECONDS", 20.0, float)),
        groq_concurrency=max(1, _get("GROQ_CONCURRENCY", 4, int)),
        log_level=_get("LOG_LEVEL", "INFO"),
    )
