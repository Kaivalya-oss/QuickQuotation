"""Refuses text the database can't store, before any endpoint sees it.

PostgreSQL rejects the null character, and a broken half of an emoji (a lone surrogate) can't be encoded at all.
Both used to reach the database and come back as "Something went wrong". This checks the path, the query string and
JSON bodies of every request in one place and answers with an ordinary validation error instead.
"""
import json
from urllib.parse import unquote_plus

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from qq.errors import _error_body

MESSAGE = "Some text has hidden or broken characters (for example from a copy and paste). Please retype it."


def _bad(text: str) -> bool:
    if "\x00" in text:
        return True
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _bad_json(value) -> bool:
    if isinstance(value, str):
        return _bad(value)
    if isinstance(value, dict):
        return any(_bad(k) or _bad_json(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_bad_json(v) for v in value)
    return False


class CleanInput:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        bad = _bad(scope.get("path", "")) or _bad(unquote_plus(scope.get("query_string", b"").decode("latin-1"),
                                                              errors="replace"))
        content_type = dict(scope.get("headers") or []).get(b"content-type", b"")
        if not bad and b"json" in content_type:
            # Read the body once, check it, then hand the same messages on to the app.
            messages: list[Message] = []
            while True:
                message = await receive()
                messages.append(message)
                if message["type"] != "http.request" or not message.get("more_body", False):
                    break
            body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.request")
            try:
                bad = _bad_json(json.loads(body)) if body else False
            except ValueError:
                bad = False  # not JSON at all: the endpoint's own validation answers that
            pending = iter(messages)

            async def replay() -> Message:
                return next(pending, None) or await receive()

            receive = replay
        if bad:
            payload = json.dumps(_error_body("VALIDATION_ERROR", MESSAGE)).encode()
            await send({"type": "http.response.start", "status": 422,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(payload)).encode())]})
            await send({"type": "http.response.body", "body": payload})
            return
        await self.app(scope, receive, send)
