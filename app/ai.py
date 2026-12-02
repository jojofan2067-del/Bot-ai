"""Клиент Groq API с обработкой ошибок, таймаутов и лимитов запросов."""
import asyncio
import logging
import time
from typing import Dict, List, Optional

from groq import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncGroq,
    RateLimitError,
)

from app.config import Settings

log = logging.getLogger("ai")


class AIError(Exception):
    """kind: rate_limit | timeout | connection | status | empty | unknown"""

    def __init__(self, kind: str, message: str = "") -> None:
        super().__init__("%s: %s" % (kind, message))
        self.kind = kind


def _retry_after(exc: RateLimitError) -> float:
    try:
        value = float(exc.response.headers.get("retry-after", ""))
    except (ValueError, AttributeError, TypeError):
        value = 20.0
    return min(max(value, 5.0), 120.0)


class GroqClient:
    def __init__(self, settings: Settings) -> None:
        self._s = settings
        self._client = AsyncGroq(
            api_key=settings.groq_api_key,
            timeout=settings.groq_timeout,
            max_retries=1,
        )
        self._sem = asyncio.Semaphore(settings.groq_concurrency)
        self._blocked_until = 0.0

    async def generate(
        self, messages: List[Dict[str, str]], temperature: Optional[float] = None
    ) -> str:
        if time.monotonic() < self._blocked_until:
            raise AIError("rate_limit", "локальная пауза после ответа 429")

        async with self._sem:
            try:
                resp = await asyncio.wait_for(
                    self._client.chat.completions.create(
                        model=self._s.groq_model,
                        messages=messages,
                        temperature=self._s.temperature if temperature is None else temperature,
                        top_p=0.95,
                        max_tokens=self._s.max_output_tokens,
                    ),
                    timeout=self._s.groq_timeout + 5,
                )
            except RateLimitError as e:
                delay = _retry_after(e)
                self._blocked_until = time.monotonic() + delay
                log.warning("Groq вернул 429, пауза %.0f c", delay)
                raise AIError("rate_limit", "429") from e
            except (APITimeoutError, asyncio.TimeoutError) as e:
                log.warning("Таймаут запроса к Groq")
                raise AIError("timeout") from e
            except APIConnectionError as e:
                log.warning("Ошибка соединения с Groq: %s", e)
                raise AIError("connection", str(e)) from e
            except APIStatusError as e:
                log.error("Groq вернул статус %s: %s", e.status_code, e)
                raise AIError("status", str(e.status_code)) from e
            except Exception as e:  # noqa: BLE001
                log.exception("Неожиданная ошибка при обращении к Groq")
                raise AIError("unknown", str(e)) from e

        if not resp.choices:
            raise AIError("empty", "в ответе нет choices")
        return resp.choices[0].message.content or ""
