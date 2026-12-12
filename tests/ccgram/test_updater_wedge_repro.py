"""End-to-end reproduction of the task-75 updater wedge.

Drives a real ``Updater`` polling loop against a local fake Bot API server
through the real ``ResilientPollingHTTPXRequest``. The storm phase holds each
long poll open past the read timeout (the incident's TimedOut resets); the
rate-limit phase answers getUpdates with a 429 carrying a large retry_after,
which is what Telegram serves once the zero-interval retry loop trips flood
control. The updater must go back to receiving updates once the server
recovers, without a process restart.
"""

import asyncio
import contextlib
import datetime as dtm
import json
from collections.abc import AsyncIterator

import pytest
from telegram.ext import Updater
from telegram.request import HTTPXRequest

from ccgram.telegram_request import ResilientPollingHTTPXRequest

STORM_POLLS = 4
RATE_LIMITED_POLLS = 3
HOLD_SECONDS = 1.2
RETRY_AFTER_SECONDS = 3600
RECOVERY_WAIT_S = 10.0

_FAKE_BOT = {
    "id": 12345,
    "is_bot": True,
    "first_name": "ccgram-test",
    "username": "ccgram_test_bot",
}

_FAKE_UPDATE = {
    "update_id": 1000,
    "message": {
        "message_id": 5,
        "from": {"id": 42, "is_bot": False, "first_name": "Tester"},
        "date": 1765500000,
        "chat": {"id": -1001234, "type": "group", "title": "Pilot"},
        "text": "hello after the storm",
    },
}


class _FakeBotApiServer:
    """Minimal asyncio Bot API fake with scripted getUpdates phases."""

    def __init__(self) -> None:
        self.get_updates_count = 0
        self.port: int = 0
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        self.port = int(port)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def _phase(self) -> str:
        if self.get_updates_count <= STORM_POLLS:
            return "storm"
        if self.get_updates_count <= STORM_POLLS + RATE_LIMITED_POLLS:
            return "rate_limited"
        return "ok"

    async def _read_request(self, reader: asyncio.StreamReader) -> str | None:
        request_line = await asyncio.wait_for(reader.readline(), timeout=10)
        parts = request_line.decode().split()
        if len(parts) < 2:
            return None
        method = parts[1].rstrip("/").rsplit("/", 1)[-1]
        content_length = 0
        while True:
            header = await asyncio.wait_for(reader.readline(), timeout=10)
            if header in (b"\r\n", b"\n", b""):
                break
            if header.lower().startswith(b"content-length:"):
                content_length = int(header.split(b":", 1)[1])
        if content_length:
            await asyncio.wait_for(reader.readexactly(content_length), timeout=10)
        return method

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            method = await self._read_request(reader)
            if method is None:
                return

            if method == "getUpdates":
                self.get_updates_count += 1
                phase = self._phase()
                if phase == "storm":
                    # Hold the long poll open past the client read timeout,
                    # then drop the connection. The client sees TimedOut.
                    await asyncio.sleep(HOLD_SECONDS)
                    return
                if phase == "rate_limited":
                    self._respond(
                        writer,
                        429,
                        {
                            "ok": False,
                            "error_code": 429,
                            "description": "Too Many Requests: retry after "
                            f"{RETRY_AFTER_SECONDS}",
                            "parameters": {"retry_after": RETRY_AFTER_SECONDS},
                        },
                    )
                    return
                self._respond(writer, 200, {"ok": True, "result": [_FAKE_UPDATE]})
                return

            if method == "getMe":
                self._respond(writer, 200, {"ok": True, "result": _FAKE_BOT})
                return
            self._respond(writer, 200, {"ok": True, "result": True})
        except asyncio.TimeoutError, ConnectionError, asyncio.IncompleteReadError:
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    def _respond(self, writer: asyncio.StreamWriter, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        writer.write(
            b"HTTP/1.1 %d %s\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: %d\r\n"
            b"Connection: keep-alive\r\n"
            b"\r\n" % (code, b"OK" if code == 200 else b"Too Many Requests", len(body))
        )
        writer.write(body)


@pytest.fixture
async def fake_bot_api() -> AsyncIterator[_FakeBotApiServer]:
    server = _FakeBotApiServer()
    await server.start()
    yield server
    await server.close()


class TestUpdaterRecoversAfterStorm:
    async def test_updater_receives_updates_after_timeout_storm_and_rate_limit(
        self, fake_bot_api: _FakeBotApiServer
    ) -> None:
        poll_request = ResilientPollingHTTPXRequest(
            connection_pool_size=1,
            read_timeout=0.2,
            request_name="getUpdates",
            poll_lane=True,
            retry_after_cap_s=0.2,
        )
        shared_request = ResilientPollingHTTPXRequest(
            read_timeout=5, request_name="Bot API"
        )
        queue: asyncio.Queue = asyncio.Queue()
        bot = _build_bot(fake_bot_api.port, poll_request, shared_request)
        updater = Updater(bot, queue)
        await updater.initialize()
        await updater.start_polling(
            poll_interval=0.05,
            timeout=dtm.timedelta(seconds=0.5),
            allowed_updates=None,
        )

        received: object = None
        try:
            received = await asyncio.wait_for(queue.get(), timeout=RECOVERY_WAIT_S)
        finally:
            # A wedged updater sleeps unboundedly in the retry loop, so a
            # clean stop() can hang; bound it and cancel the loop task.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(updater.stop(), timeout=2)
            polling_task = getattr(updater, "_Updater__polling_task", None)
            if polling_task is not None:
                polling_task.cancel()
                with contextlib.suppress(BaseException):
                    await polling_task
            for request in (poll_request, shared_request):
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(request.shutdown(), timeout=2)

        assert received is not None, (
            "updater never received an update after the storm: "
            f"getUpdates requests={fake_bot_api.get_updates_count}"
        )


def _build_bot(port: int, poll_request: HTTPXRequest, shared_request: HTTPXRequest):  # type: ignore[no-untyped-def]
    from telegram import Bot

    return Bot(
        token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        base_url=f"http://127.0.0.1:{port}/bot",
        request=shared_request,
        get_updates_request=poll_request,
    )
