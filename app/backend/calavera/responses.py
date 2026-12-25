"""Sending files to the browser: headers, and noticing that a file went out
completely. Also used by the music library (calavera_library/extension.py)."""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from fastapi.responses import Response
from starlette.types import Receive, Scope, Send


def audio_type(suffix: str) -> str:
    return {".flac": "audio/flac", ".m4a": "audio/mp4", ".jpg": "image/jpeg", ".lrc": "text/plain"}.get(
        suffix.lower(), "application/octet-stream")


def attachment(name: str) -> dict[str, str]:
    """Headers that make the browser save a response as `name`."""
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"}


class WhenSent(Response):
    """A response that calls `done` once it went out to its end, and not if
    the browser left before. (The server cannot tell more: not whether the
    browser saved what it got.)

    Starlette's background tasks run in both cases, so this watches for the
    browser leaving itself, while the response is sent.
    """

    def __init__(self, response: Response, done) -> None:  # noqa: D107 (wraps, so no super().__init__)
        self.response = response
        self.done = done
        self.status_code = response.status_code
        self.raw_headers = response.raw_headers
        self.background = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        state = {"complete": False, "left": False}

        async def watch() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass
            if not state["complete"]:
                state["left"] = True

        async def tracked(message) -> None:
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                await asyncio.sleep(0)  # let `watch` see a disconnect that came first
                state["complete"] = not state["left"]

        watcher = asyncio.create_task(watch())
        try:
            await self.response(scope, receive, tracked)
        finally:
            watcher.cancel()
        if state["complete"] and not state["left"]:
            self.done()


def reaches_end(range_header: str | None, size: int) -> bool:
    """Whether a request for a file of `size` bytes asks for it up to its
    last byte: the whole file, or the rest of it when a download resumes."""
    if not range_header:
        return True
    unit, _, spec = range_header.partition("=")
    if unit.strip().lower() != "bytes":
        return True  # not a range FileResponse honours: the whole file is sent
    for part in spec.split(","):
        start, _, end = part.strip().partition("-")
        if start and (not end or (end.isdigit() and int(end) >= size - 1)):
            return True
    return False
