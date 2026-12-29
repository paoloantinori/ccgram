"""Extension seam: Mini App routes contributed by extensions, and the panel entry."""

from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ccgram import extensions as ext
from ccgram import window_query
from ccgram.handlers.commands import panel
from ccgram.miniapp import build_app, sign_token
from ccgram.miniapp.auth import InvalidTokenError

from miniapp._helpers import make_init_data

BOT = "1234:abcdef"


@pytest.fixture(autouse=True)
def _clean_extension_state():
    ext.reset_for_testing()
    yield
    ext.reset_for_testing()


async def test_registrar_routes_are_served(monkeypatch):
    monkeypatch.setattr(
        window_query,
        "view_window",
        lambda wid: SimpleNamespace(cwd="/proj") if wid == "@1" else None,
    )

    def reg(app, ctx):
        async def h(request):
            p = ctx.verify_token(request.match_info["token"])
            return web.json_response(
                {"w": p.window_id, "cwd": ctx.window_cwd(p.window_id)}
            )

        app.router.add_get("/x/{token}", h)

    ext.ExtensionApi(lambda h: None, name="t").register_miniapp_routes(reg)
    tok = sign_token(bot_token=BOT, window_id="@1", user_id=7)
    async with TestClient(TestServer(build_app(bot_token=BOT))) as client:
        resp = await client.get(f"/x/{tok}")
        assert await resp.json() == {"w": "@1", "cwd": "/proj"}


async def test_broken_registrar_does_not_break_the_app():
    def bad(app, ctx):
        raise ZeroDivisionError

    ext.ExtensionApi(lambda h: None, name="bad").register_miniapp_routes(bad)
    async with TestClient(TestServer(build_app(bot_token=BOT))) as client:
        assert (await client.get("/healthz")).status == 200


def _capture_context() -> ext.MiniappContext:
    captured: list[ext.MiniappContext] = []
    ext.ExtensionApi(lambda h: None, name="cap").register_miniapp_routes(
        lambda app, ctx: captured.append(ctx)
    )
    applied = ext.apply_miniapp_routes(
        web.Application(), bot_token=BOT, window_cwd=lambda wid: None
    )
    assert applied == 1
    return captured[0]


def test_authorize_requires_matching_init_data():
    ctx = _capture_context()
    tok = sign_token(bot_token=BOT, window_id="@1", user_id=7)
    with pytest.raises(InvalidTokenError):
        ctx.authorize(tok, None)
    with pytest.raises(InvalidTokenError):
        ctx.authorize(tok, make_init_data(bot_token=BOT, user_id=8))
    payload = ctx.authorize(tok, make_init_data(bot_token=BOT, user_id=7))
    assert payload.window_id == "@1"


def test_backlog_sits_after_dashboard_in_the_panel():
    names = [n for n, _ in panel._SESSION_COMMANDS]
    assert names.index("backlog") == names.index("dashboard") + 1


@pytest.mark.parametrize("cwd", ["", "   "])
def test_window_cwd_is_none_for_a_window_without_a_cwd(monkeypatch, cwd):
    monkeypatch.setattr(
        window_query, "view_window", lambda wid: SimpleNamespace(cwd=cwd)
    )
    captured: list[ext.MiniappContext] = []
    ext.ExtensionApi(lambda h: None, name="cap").register_miniapp_routes(
        lambda app, ctx: captured.append(ctx)
    )
    ext.apply_miniapp_routes(web.Application(), bot_token=BOT)
    assert captured[0].window_cwd("@1") is None
