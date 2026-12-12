"""Telegram request helpers for resilient long polling."""

import asyncio
import time
from collections.abc import Callable
from datetime import timedelta

import httpx
import structlog
from telegram.error import NetworkError, RetryAfter, TelegramError, TimedOut
from telegram.request import HTTPXRequest

from .poll_liveness import record_poll_activity

logger = structlog.get_logger()

# Minimum interval between reset warnings during a sustained outage.
# Without this, every failed poll (~5s apart) emits a warning, flooding logs.
_RESET_WARN_INTERVAL_S: float = 30.0

# Consecutive resets with no successful request in between mean the link is
# really down, not that one connection was dropped. A lone drop is routine on
# a laptop link (WiFi roam, NAT rebind, VPN rekey) and PTB recovers on the next
# request, so it is logged at info; only a sustained run warrants a warning.
_WARN_AFTER_CONSECUTIVE_RESETS: int = 3

# Upper bound on the wait taken for a 429 RetryAfter on the polling lane.
# PTB's network retry loop sleeps `retry_after` seconds SILENTLY (its only
# log for the branch is at debug level and its error callback is not
# invoked), so a large or repeated retry_after on getUpdates parks the
# updater with no long poll held and no log line at all. That silent sleep
# is the terminal state of the 2026-12-11 updater wedge (task-75). ccgram
# caps the wait and logs it instead; the still-required delay is honored
# up to the cap, then the poll retries.
_RETRY_AFTER_CAP_S: float = 30.0


class ResilientPollingHTTPXRequest(HTTPXRequest):
    """Reset a Telegram HTTP client after transient transport failures.

    PTB uses one instance for ``getUpdates`` and another shared instance for
    normal Bot API traffic. Rebuilding a stuck client gives the next request a
    fresh pool. Concurrent failures from the same stale client must perform one
    reset only; otherwise a late failure can close the replacement client.

    An isolated reset (one the next request recovers from) logs at info.
    Once `_WARN_AFTER_CONSECUTIVE_RESETS` resets happen with no successful
    request in between, the link is really down and resets log at warning,
    throttled to one per `_RESET_WARN_INTERVAL_S` to avoid flooding.
    """

    def __init__(
        self,
        *args,
        on_success: Callable[[], None] | None = None,
        request_name: str = "Telegram",
        poll_lane: bool = False,
        retry_after_cap_s: float = _RETRY_AFTER_CAP_S,
        **kwargs,
    ) -> None:  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self._on_success = on_success
        self.request_name = request_name
        self._poll_lane = poll_lane
        self._retry_after_cap_s = retry_after_cap_s
        self._last_reset_warn_ts: float | None = None
        self._consecutive_resets = 0
        self._consecutive_retry_after = 0
        self._reset_lock = asyncio.Lock()
        self._client_close_tasks: set[asyncio.Task[None]] = set()

    async def _reset_client(
        self, *, failed_client: httpx.AsyncClient, reason: str
    ) -> bool:
        async with self._reset_lock:
            if self._client is not failed_client:
                return False
            self._client = self._build_client()

        close_task = asyncio.create_task(failed_client.aclose())
        self._client_close_tasks.add(close_task)

        def discard_close_task(task: asyncio.Task[None]) -> None:
            self._client_close_tasks.discard(task)
            if not task.cancelled():
                task.exception()

        close_task.add_done_callback(discard_close_task)
        try:
            async with asyncio.timeout(1.0):
                await asyncio.shield(close_task)
        except asyncio.CancelledError:
            raise
        except (TimeoutError, RuntimeError, OSError, httpx.HTTPError) as exc:
            logger.debug(
                "Ignoring error while closing stale Telegram client after %s: %s",
                reason,
                exc,
            )
        return True

    def _should_warn_for_reset(self, now: float) -> bool:
        """Warn only for a sustained outage, at most once per interval."""
        if self._consecutive_resets < _WARN_AFTER_CONSECUTIVE_RESETS:
            return False
        if (
            self._last_reset_warn_ts is None
            or now - self._last_reset_warn_ts >= _RESET_WARN_INTERVAL_S
        ):
            self._last_reset_warn_ts = now
            return True
        return False

    async def post(self, *args, **kwargs):  # type: ignore[override]
        try:
            result = await super().post(*args, **kwargs)
        except RetryAfter as exc:
            if not self._poll_lane:
                raise
            waited_s = await self._handle_poll_retry_after(exc)
            record_poll_activity()
            raise TimedOut(
                f"getUpdates rate limited; waited {waited_s:.1f}s"
                f" (retry_after capped at {self._retry_after_cap_s:.0f}s)"
            ) from exc
        except TelegramError:
            # A TelegramError answer means the request completed and Telegram
            # spoke to us; a cycle ended. Cancellation and transport-level
            # surprises that never reached Telegram must not refresh the
            # wedge-detection clock.
            if self._poll_lane:
                record_poll_activity()
            raise
        # BaseRequest.post validates the Bot API response before returning.
        self._last_reset_warn_ts = None
        self._consecutive_resets = 0
        self._consecutive_retry_after = 0
        if self._poll_lane:
            record_poll_activity()
        if self._on_success is not None:
            self._on_success()
        return result

    async def _handle_poll_retry_after(self, exc: RetryAfter) -> float:
        """Cap and log a 429 on the polling lane instead of sleeping silently.

        PTB's network retry loop would sleep `retry_after` seconds with no
        log above debug and no error callback, holding no long poll while it
        sleeps. Waiting here honors the required delay up to the cap; the
        re-raised TimedOut makes the loop retry immediately afterwards.

        Consecutive capped 429s double the effective cap (bounded by the
        delay Telegram itself asked for), so a client cannot sit in a tight
        capped-retry cycle against active flood control: the escalation
        converges to honoring the full retry_after within a few rounds.
        Returns the seconds actually waited.
        """
        retry_after = exc.retry_after
        wait_s = (
            retry_after.total_seconds()
            if isinstance(retry_after, timedelta)
            else float(retry_after)
        )
        effective_cap_s = min(
            self._retry_after_cap_s * (2**self._consecutive_retry_after), wait_s
        )
        self._consecutive_retry_after += 1
        clamped_s = min(max(wait_s, 0.0), effective_cap_s)
        logger.warning(
            "getUpdates rate limited by Telegram; retrying in %.1fs"
            " (retry_after=%.1fs, cap=%.1fs, consecutive=%d)",
            clamped_s,
            wait_s,
            self._retry_after_cap_s,
            self._consecutive_retry_after,
        )
        if clamped_s > 0:
            await asyncio.sleep(clamped_s)
        return clamped_s

    async def do_request(self, *args, **kwargs):  # type: ignore[override]
        failed_client = self._client
        try:
            return await super().do_request(*args, **kwargs)
        except (TimedOut, NetworkError) as exc:
            if await self._reset_client(
                failed_client=failed_client, reason=exc.__class__.__name__
            ):
                self._consecutive_resets += 1
                log = (
                    logger.warning
                    if self._should_warn_for_reset(time.monotonic())
                    else logger.info
                )
                log(
                    "Reset Telegram HTTP client (%s) after %s: %s",
                    self.request_name,
                    exc.__class__.__name__,
                    exc,
                )
            raise
