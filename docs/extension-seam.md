# Extension seam (fork-local)

The loader, the `ExtensionApi` surface and the domain events are described in the docstrings of `src/ccgram/extensions.py`. This note covers the parts whose rules a docstring alone does not carry.

## Mini App routes

`ExtensionApi.register_miniapp_routes(registrar)` stores a registrar; nothing runs at registration time. When the Mini App server is built, `miniapp.server.build_app` calls `apply_miniapp_routes(app, bot_token=...)` as its last step, which hands every registrar the aiohttp `Application` and one `MiniappContext`. Extensions register in `create_bot()`, which runs before `post_init` starts the Mini App server, so every registrar is in place when `build_app` runs.

`MiniappContext` carries three callables. The bot token is not handed out as a value (the token checks close over it); extensions are trusted in-process code, so this is not a security boundary.

- `verify_token(token)` checks the path token's signature and expiry and returns its `TokenPayload`.
- `authorize(token, init_data)` does the same and also requires Telegram `initData` (read it from the `X-Telegram-Init-Data` header, as the core transcript routes do) whose user matches the token's user; it is ccgram's `authorize_api_request`.
- `window_cwd(window_id)` returns the window's working directory, or `None` for an unknown window and for a window with no working directory. A data route treats `None` as nothing to serve and never falls back to another directory (an empty path handed to a directory walk would resolve to the bridge process's own working directory).

Both token checks raise `InvalidTokenError`; answer it with a 403.

The rule: a route that returns project data calls `authorize`, never `verify_token` alone. The token travels in the URL and can leak; `initData` binds the request to the Telegram user inside the WebApp container. `verify_token` alone is for a shell page that carries no project data.

A registrar that raises is logged (`extension miniapp routes failed`) and skipped; the server still starts with the core routes and the other registrars' routes. Routes the failing registrar added before the exception stay registered: nothing is rolled back. So a registrar does everything that can fail first and adds its routes last.
