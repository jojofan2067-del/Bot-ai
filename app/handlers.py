"""Обработчики Telegram: команды и логика «вступать / не вступать в разговор»."""
import asyncio
import logging
import random
import time
from dataclasses import dataclass
from typing import Optional, Pattern

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from app.ai import AIError, GroqClient
from app.antispam import COOLDOWN, HOURLY, RateLimiter
from app.config import Settings
from app.persona import build_messages
from app.store import ChatState, ChatStore, Entry
from app.utils import (
    collapse,
    display_name,
    is_repeat,
    is_skip,
    sanitize_reply,
    split_message,
)

log = logging.getLogger("handlers")
router = Router(name="main")

MAX_ENTRY_CHARS = 400

MEDIA_LABELS = {
    "photo": "фото",
    "video": "видео",
    "video_note": "кружок",
    "voice": "голосовое",
    "audio": "аудио",
    "animation": "гифка",
    "document": "файл",
    "sticker": "стикер",
    "poll": "опрос",
    "location": "геолокация",
    "contact": "контакт",
    "dice": "кубик",
}

FALLBACKS = {
    "rate_limit": [
        "Меня тут лимитами придавило, дай минуту отдышаться, блин.",
        "Лимиты кончились, а мозг без них — овощ. Подожди немного.",
    ],
    "timeout": [
        "Завис, сука, мозг не отвечает. Спроси ещё раз чуть позже.",
        "Думал так долго, что забыл, о чём речь. Повтори позже.",
    ],
    "connection": [
        "У меня отвалился интернет, а вместе с ним и остроумие. Загляни позже.",
    ],
    "default": [
        "Что-то внутри меня сломалось, и, как ни странно, не по моей вине. Попробуй позже.",
    ],
}

EMPTY_FALLBACKS = [
    "Мне нечего сказать, и это, поверь, редкий случай.",
    "Слов нет. Одни эмоции, и те нецензурные.",
]


@dataclass
class Deps:
    settings: Settings
    store: ChatStore
    limiter: RateLimiter
    ai: GroqClient
    bot_id: int
    bot_username: str
    alias_re: Optional[Pattern]


# ---------------------------------------------------------------- вспомогательное


def _allowed(deps: Deps, chat_id: int) -> bool:
    allowed = deps.settings.allowed_chat_ids
    return not allowed or chat_id in allowed


def extract_text(message: Message) -> str:
    """Текст сообщения; для медиа — короткая заглушка вроде «[стикер 😂]»."""
    if message.text:
        return message.text
    ctype = getattr(message.content_type, "value", message.content_type)
    label = MEDIA_LABELS.get(ctype)
    if message.caption:
        return "[%s] %s" % (label or "медиа", message.caption)
    if label is None:
        return ""
    if ctype == "sticker" and message.sticker and message.sticker.emoji:
        label = "стикер %s" % message.sticker.emoji
    return "[%s]" % label


def _describe_reply(message: Message) -> Optional[str]:
    reply = message.reply_to_message
    if reply is None:
        return None
    body = extract_text(reply)
    if not body:
        return None
    who = display_name(reply.from_user) if reply.from_user else "кто-то"
    return "%s: «%s»" % (who, collapse(body, 80))


def _is_reply_to_bot(message: Message, bot_id: int) -> bool:
    reply = message.reply_to_message
    return bool(reply and reply.from_user and reply.from_user.id == bot_id)


def _is_mentioned(text: str, deps: Deps) -> bool:
    if deps.bot_username and ("@" + deps.bot_username) in text.lower():
        return True
    return bool(deps.alias_re and deps.alias_re.search(text))


async def _typing(bot: Bot, message: Message) -> None:
    try:
        thread_id = message.message_thread_id if message.is_topic_message else None
        await bot.send_chat_action(message.chat.id, "typing", message_thread_id=thread_id)
    except TelegramAPIError:
        pass


async def _safe_reply(message: Message, text: str) -> bool:
    """Отправляет текст (разбивая по лимиту Telegram). True — если отправлено."""
    chunks = split_message(text)
    for index, chunk in enumerate(chunks):
        try:
            if index == 0:
                try:
                    await message.reply(chunk)
                except TelegramBadRequest:
                    # например, исходное сообщение уже удалили — пишем без ответа
                    await message.answer(chunk)
            else:
                await message.answer(chunk)
        except TelegramRetryAfter as e:
            log.warning("Telegram просит подождать %s c, ответ пропущен", e.retry_after)
            return False
        except TelegramAPIError as e:
            log.warning("Не удалось отправить сообщение в чат %s: %s", message.chat.id, e)
            return False
    return bool(chunks)


async def _notice(message: Message, state: ChatState, text: str, gap: float = 90.0) -> None:
    """Служебная реплика (лимиты, ошибки) — не чаще, чем раз в gap секунд на чат."""
    now = time.monotonic()
    if state.last_notice and now - state.last_notice < gap:
        return
    state.last_notice = now
    await _safe_reply(message, text)


# ---------------------------------------------------------------- генерация ответа


async def _generate(
    deps: Deps, state: ChatState, mode: str, target: Entry
) -> Optional[str]:
    s = deps.settings
    hint = ""
    last = None
    for _ in range(2):
        raw = await deps.ai.generate(build_messages(s, state, mode, target, hint))
        text = sanitize_reply(raw, s.bot_name, s.max_reply_chars)
        if not text or is_skip(text):
            return None
        if not is_repeat(text, state.recent_replies):
            return text
        last = text
        hint = (
            "Твой прошлый вариант получился слишком похожим на твои старые реплики. "
            "Придумай совсем другой заход, другую шутку и другие слова."
        )
    return None if mode == "spontaneous" else last


async def _respond(
    message: Message,
    bot: Bot,
    deps: Deps,
    state: ChatState,
    mode: str,
    target: Entry,
) -> None:
    s = deps.settings
    async with state.lock:
        await _typing(bot, message)
        if mode == "spontaneous":
            await asyncio.sleep(random.uniform(0.8, 2.5))

        try:
            text = await _generate(deps, state, mode, target)
        except AIError as e:
            log.warning("Ответ не сгенерирован (%s) в чате %s", e.kind, message.chat.id)
            if mode == "direct":
                options = FALLBACKS.get(e.kind, FALLBACKS["default"])
                await _notice(message, state, random.choice(options))
            return

        if not text:
            if mode != "direct":
                return
            text = random.choice(EMPTY_FALLBACKS)

        if not await _safe_reply(message, text):
            return

        state.history.append(Entry(deps.bot_id, s.bot_name, collapse(text, MAX_ENTRY_CHARS), is_bot=True))
        state.recent_replies.append(text)
        state.msgs_since_bot = 0
        deps.limiter.register_reply(message.chat.id)


# ---------------------------------------------------------------- команды


def start_text(deps: Deps) -> str:
    s = deps.settings
    return (
        "Здорово, я %s. Бот, не человек, и не притворяюсь. Сижу в вашем чате, читаю, "
        "какую хрень вы тут несёте, и иногда вставляю свои пять копеек.\n\n"
        "Позови меня по имени или ответь на моё сообщение — отвечу. В остальное время "
        "сам решу, когда влезть, как та тётка из очереди. /help — подробности."
        % s.bot_name
    )


def help_text(deps: Deps) -> str:
    s = deps.settings
    aliases = ", ".join(s.bot_aliases)
    username = ("@" + deps.bot_username) if deps.bot_username else "мой @username"
    return (
        "Как со мной общаться:\n"
        "• Назови меня (%s) или тегни %s — отвечу.\n"
        "• Ответь на моё сообщение — продолжим.\n"
        "• Иногда влезаю сам, но не часто: я не спамер, я художник.\n"
        "• /reset — стереть память чата (только админам).\n"
        "• /help — это сообщение.\n\n"
        "Если я молчу как рыба — админ, отключи Privacy Mode у бота в @BotFather "
        "(/setprivacy → Disable) и добавь бота в группу заново (или сделай его админом)."
        % (aliases, username)
    )


@router.message(CommandStart())
async def cmd_start(message: Message, deps: Deps) -> None:
    if not _allowed(deps, message.chat.id):
        return
    await message.answer(start_text(deps))


@router.message(Command("help"))
async def cmd_help(message: Message, deps: Deps) -> None:
    if not _allowed(deps, message.chat.id):
        return
    await message.answer(help_text(deps))


@router.message(Command("reset"))
async def cmd_reset(message: Message, bot: Bot, deps: Deps) -> None:
    chat, user = message.chat, message.from_user
    if user is None or not _allowed(deps, chat.id):
        return
    if chat.type != "private":
        try:
            member = await bot.get_chat_member(chat.id, user.id)
        except TelegramAPIError:
            return
        status = getattr(member.status, "value", member.status)
        if status not in ("creator", "administrator"):
            await _safe_reply(message, "Память стирать могут только админы. Ты в их число не входишь, смирись.")
            return
    deps.store.reset(chat.id)
    await _safe_reply(message, "Всё, память стёрта. Кто вы вообще такие?")


# ---------------------------------------------------------------- основной обработчик


@router.message()
async def on_message(message: Message, bot: Bot, deps: Deps) -> None:
    chat = message.chat
    user = message.from_user
    if user is None or user.is_bot:
        return
    if chat.type not in ("private", "group", "supergroup"):
        return
    if not _allowed(deps, chat.id):
        return

    plain = (message.text or "").strip()
    if plain.startswith("/"):  # чужие и неизвестные команды в контекст не берём
        return
    text = extract_text(message)
    if not text:  # служебные сообщения (вход/выход участников и т.п.)
        return

    s = deps.settings
    state = deps.store.get(chat.id)
    entry = Entry(
        user_id=user.id,
        name=display_name(user),
        text=collapse(text, MAX_ENTRY_CHARS),
        reply_to=_describe_reply(message),
    )
    state.history.append(entry)
    state.msgs_since_bot += 1

    direct = (
        chat.type == "private"
        or _is_reply_to_bot(message, deps.bot_id)
        or _is_mentioned(text, deps)
    )

    if direct:
        verdict = deps.limiter.check_direct(chat.id, user.id)
        if verdict == COOLDOWN:
            return
        if verdict == HOURLY:
            await _notice(
                message,
                state,
                "Я на этот час наговорился, лимит, блин. Загляните попозже.",
                gap=300.0,
            )
            return
        mode = "direct"
    else:
        if len(plain) < 3:
            return
        chance = s.random_reply_probability
        if plain.endswith("?"):
            chance *= 1.5
        if random.random() >= chance:
            return
        if state.lock.locked() or not deps.limiter.check_spontaneous(chat.id, state):
            return
        state.last_spontaneous = time.monotonic()
        mode = "spontaneous"

    await _respond(message, bot, deps, state, mode, entry)
