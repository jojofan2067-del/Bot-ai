"""Точка входа. Bothost по умолчанию запускает именно bot.py."""
import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError, TelegramUnauthorizedError
from aiogram.types import ErrorEvent

from app.ai import GroqClient
from app.antispam import RateLimiter
from app.config import load_settings
from app.handlers import Deps, router
from app.store import ChatStore
from app.utils import build_alias_regex

log = logging.getLogger("main")


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = load_settings()
    except RuntimeError as e:
        log.error("Ошибка настроек: %s", e)
        sys.exit(1)

    logging.getLogger().setLevel(getattr(logging, settings.log_level.upper(), logging.INFO))
    for noisy in ("aiogram.event", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    bot = Bot(token=settings.telegram_token)
    try:
        me = await bot.get_me()
    except TelegramUnauthorizedError:
        log.error("Telegram отклонил токен. Проверь TELEGRAM_BOT_TOKEN.")
        await bot.session.close()
        sys.exit(1)
    except TelegramAPIError as e:
        log.error("Не удалось подключиться к Telegram: %s", e)
        await bot.session.close()
        sys.exit(1)

    log.info("Бот запущен: @%s (id %s), модель Groq: %s", me.username, me.id, settings.groq_model)

    deps = Deps(
        settings=settings,
        store=ChatStore(settings.history_size),
        limiter=RateLimiter(settings),
        ai=GroqClient(settings),
        bot_id=me.id,
        bot_username=(me.username or "").lower(),
        alias_re=build_alias_regex(settings.bot_aliases),
    )

    dp = Dispatcher(deps=deps)
    dp.include_router(router)

    @dp.error()
    async def on_error(event: ErrorEvent) -> bool:
        log.error("Необработанная ошибка в обработчике: %s", event.exception, exc_info=event.exception)
        return True

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=["message"])
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
