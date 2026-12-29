"""Extension seam: load out-of-tree feature packages via entry points.

Fork-local (see ``docs/extension-seam.md``). Packages in the same
environment declare::

    [project.entry-points."ccgram.extensions"]
    main = "my_package:register"

and expose ``register(api: ExtensionApi) -> None``. The core's entire
commitment is this module plus its call sites: ``load_extensions`` in
``bot.create_bot``, ``resolved_allowed_updates`` in ``main.run_bot``, the
``emit`` calls in ``thread_router`` and ``message_queue``, and
``apply_miniapp_routes`` in ``miniapp.server.build_app``. Everything else
a feature needs it takes through the ``ExtensionApi`` surface or ccgram's
public modules.

Isolation rules: a broken ``register`` logs and never blocks boot; a
listener that raises is logged and never blocks the emitting path.
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any, Callable

import structlog
from telegram.ext import BaseHandler, CallbackQueryHandler

if TYPE_CHECKING:
    from .miniapp.auth import TokenPayload

logger = structlog.get_logger()

ENTRY_POINT_GROUP = "ccgram.extensions"

Listener = Callable[..., Any]

_registered_update_types: set[str] = set()
_listeners: dict[str, list[Listener]] = {}


@dataclass(frozen=True, slots=True)
class MiniappContext:
    """What a Mini App registrar may use.

    The bot token is not handed out as a value; the token checks close
    over it. Extensions are trusted in-process code, so this is not a
    security boundary.

    ``verify_token(token)`` checks the path token alone and suits a shell
    page that carries no project data. ``authorize(token, init_data)``
    also requires Telegram initData whose user matches the token's user:
    every data route calls it. Both raise ``InvalidTokenError``.
    ``window_cwd(window_id)`` returns the window's working directory, or
    ``None`` for an unknown window or one with no working directory.
    """

    verify_token: Callable[[str], TokenPayload]
    authorize: Callable[[str, str | None], TokenPayload]
    window_cwd: Callable[[str], str | None]


MiniappRegistrar = Callable[[Any, MiniappContext], None]

_miniapp_registrars: list[tuple[str, MiniappRegistrar]] = []


class ExtensionApi:
    """The registration surface handed to each extension."""

    def __init__(
        self,
        add_handler: Callable[[BaseHandler], None],
        name: str = "",
    ) -> None:
        self._add_handler = add_handler
        self._name = name

    def register_ptb_handler(self, handler: BaseHandler, update_type: str) -> None:
        """Register a PTB handler and claim its update type.

        ``update_type`` lands in ``allowed_updates`` (run_polling filters
        to the listed types, so an unlisted handler would never fire).
        Extensions register BEFORE the built-ins (task-56: PTB keeps one
        handler per group, first registered wins), so a CommandHandler
        using a built-in name silently kills the core command in every
        chat. Warn, do not reject: extensions are the maintainer's own
        and may deliberately override (task-57).
        """
        command = getattr(handler, "commands", None)
        if command:
            # Lazy: registry pulls the whole handler tree. Hoisting
            # would break the from-extensions importers (thread_router,
            # message_queue import emit) with a partially initialized
            # module; keep the seam import-light.
            from .handlers.registry import COMMAND_NAMES

            for name in command:
                if name in COMMAND_NAMES:
                    logger.warning(
                        "extension shadows the built-in command",
                        extension=self._name or "<unknown>",
                        command=name,
                        handler=type(handler).__name__,
                    )
        elif isinstance(handler, CallbackQueryHandler):
            # Core installs exactly one unfiltered CallbackQueryHandler in
            # group 0; an extension one, registered first, would capture
            # every callback query and deaden all core inline keyboards.
            logger.warning(
                "extension registers a group-0 callback-query handler",
                extension=self._name or "<unknown>",
            )
        self._add_handler(handler)
        _registered_update_types.add(update_type)

    def on(self, event: str, listener: Listener) -> None:
        """Subscribe to a core domain event (sync or async listener)."""
        _listeners.setdefault(event, []).append(listener)

    def register_miniapp_routes(self, registrar: MiniappRegistrar) -> None:
        """Add routes to the Mini App server when it is built.

        ``registrar(app, ctx)`` receives the aiohttp Application and a
        :class:`MiniappContext`. Data routes must call ``ctx.authorize``,
        never ``ctx.verify_token`` alone.
        """
        _miniapp_registrars.append((self._name, registrar))


def load_extensions(add_handler: Callable[[BaseHandler], None]) -> int:
    """Discover and register every installed extension. Returns the count.

    Called once from ``create_bot()`` (before ``run_polling`` captures
    allowed_updates). Each entry point resolves to ``register(api)``.
    """
    count = 0
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            register = ep.load()
            register(ExtensionApi(add_handler, name=ep.name))
            count += 1
            logger.info("extension loaded:", extension=ep.name)
        except Exception:  # noqa: BLE001  # one bad package never blocks boot
            logger.exception("extension failed to load", extension=ep.name)
    if count == 0:
        logger.warning(
            "no extensions loaded: a plain install dropped ccgram-ext; "
            "deploy with `uv tool install . --force --with <ccgram-ext path>`"
        )
    return count


def apply_miniapp_routes(
    app: Any,
    *,
    bot_token: str,
    window_cwd: Callable[[str], str | None] | None = None,
) -> int:
    """Run every registered Mini App registrar on ``app``. Returns the count.

    Called at the end of ``miniapp.server.build_app``. A registrar that
    raises is logged and skipped; the server still starts.
    """
    # Lazy: keep the seam import-light; modules that import emit load it
    # early, before window state and the miniapp package are needed.
    from . import window_query
    from .miniapp.auth import authorize_api_request, verify_token

    def _verify(token: str) -> TokenPayload:
        return verify_token(token, bot_token=bot_token)

    def _authorize(token: str, init_data: str | None) -> TokenPayload:
        return authorize_api_request(
            bot_token=bot_token, token=token, init_data=init_data
        )

    def _window_cwd(window_id: str) -> str | None:
        view = window_query.view_window(window_id)
        # WindowView.cwd is a str; "" means unset, never "the current dir".
        if view is None or not view.cwd.strip():
            return None
        return view.cwd

    ctx = MiniappContext(
        verify_token=_verify,
        authorize=_authorize,
        window_cwd=window_cwd or _window_cwd,
    )
    count = 0
    for name, registrar in _miniapp_registrars:
        try:
            registrar(app, ctx)
            count += 1
        except Exception:  # noqa: BLE001  # one bad registrar never blocks the server
            logger.exception(
                "extension miniapp routes failed", extension=name or "<unknown>"
            )
    return count


def resolved_allowed_updates(base: list[str]) -> list[str]:
    """Merge extension-claimed update types into the base list.

    Order-preserving dedup: an extension may legitimately claim an update
    type the base already lists (a CommandHandler claims "message"), and
    getUpdates should receive each type once.
    """
    merged = [*base, *_registered_update_types]
    return list(dict.fromkeys(merged))


def emit(event: str, **payload: Any) -> None:
    """Fire a domain event; sync listeners run, async ones are scheduled.

    Delivery code calls this inline, so listeners must never block: async
    listeners are handed to the running loop instead of awaited here, and
    every failure is contained.
    """
    for listener in _listeners.get(event, ()):
        try:
            result = listener(**payload)
            if inspect.isawaitable(result):
                # ensure_future takes any Awaitable (create_task does not).
                asyncio.ensure_future(result)
        except Exception:  # noqa: BLE001  # listener bugs never block emit
            logger.warning("extension listener failed", event=event, exc_info=True)


def reset_for_testing() -> None:
    """Clear all extension state between tests."""
    _registered_update_types.clear()
    _listeners.clear()
    _miniapp_registrars.clear()
