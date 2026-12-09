"""Request-body size limit, enforced while the body is still arriving."""

from __future__ import annotations

import asyncio
import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import config

# A multipart upload carries a little more than the file itself (boundaries, form fields).
MULTIPART_OVERHEAD = 1024 * 1024
# Everything else in this API is a small JSON document.
MAX_JSON_BODY = 256 * 1024

UPLOAD_PATH = "/api/upload"

# After answering 413 the client may still be sending.  We read and throw that away, within these
# limits (see _drain).
DRAIN_MAX_BYTES = 64 * 1024 * 1024
DRAIN_MAX_SECONDS = 20


class BodyTooLarge(Exception):
    """Raised from inside the request when more bytes arrive than the route accepts."""


def limit_for(path: str) -> int:
    """How many body bytes ``path`` accepts."""
    if path.rstrip("/") == UPLOAD_PATH:
        return config.MAX_FILE_SIZE + MULTIPART_OVERHEAD
    return MAX_JSON_BODY


class BodyLimitMiddleware:
    """
    Reject an oversized request body early.

    The route handlers also check what they were sent, but by then the framework has already
    read the whole body (and spooled a big upload to disk).  Here a request that announces a
    too-large ``Content-Length`` is refused before reading anything, and one that does not
    announce a length (chunked encoding) is cut off as soon as it passes the limit.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = limit_for(scope["path"])
        headers = dict(scope["headers"])
        declared = headers.get(b"content-length", b"")
        # A client that sent `Expect: 100-continue` has not started sending the body; reading
        # would invite it to.  Everyone else is already sending.
        sending = headers.get(b"expect", b"").lower() != b"100-continue"
        if declared.isdigit() and int(declared) > limit:
            await _reject(send, receive, limit, drain=sending)
            return

        received = 0
        exceeded = False  # we cut the body off
        answered = False  # something has been sent to the client

        async def counting_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal answered
            if exceeded:
                # FastAPI turns any error while reading the body into "400 error parsing the
                # body".  That is not what happened: swap in the real answer, once.
                if not answered:
                    answered = True
                    await _reject(send, receive, limit)
                return
            answered = answered or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counting_receive, guarded_send)
        except BodyTooLarge:
            if not answered:  # the error went straight through: nothing was answered
                await _reject(send, receive, limit)


async def _reject(send: Send, receive: Receive, limit: int, *, drain: bool = True) -> None:
    """
    Answer 413, then let the client finish what it is sending.

    Closing a connection that still has unread data makes the operating system reset it, and the
    client then reports a network error instead of showing the 413 it was sent.  So the reply goes
    out at once (a client that reads while it writes sees it immediately) and the rest of the
    body is read and discarded, never stored.
    """
    detail = f"The request body exceeds the {limit // 1024} KB limit for this endpoint."
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": True})
    try:
        if drain:
            await _drain(receive)
    finally:
        await send({"type": "http.response.body", "body": b"", "more_body": False})


async def _drain(receive: Receive) -> None:
    """Read and discard the rest of the request body, up to a size and time limit."""
    drained = 0
    try:
        async with asyncio.timeout(DRAIN_MAX_SECONDS):
            while drained < DRAIN_MAX_BYTES:
                message = await receive()
                if message["type"] != "http.request":
                    return  # the client went away
                drained += len(message.get("body", b""))
                if not message.get("more_body", False):
                    return
    except TimeoutError:
        return
