"""The browser's side of llm/bridge.py: one stream of requests for the user's
own model, and the way back for its answers."""

import asyncio
import json

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from harness import runner
from llm import bridge
from security import CurrentUser

router = APIRouter(prefix="/v1/bridge", tags=["bridge"])
_PIECE = 8 * 1024 * 1024


@router.get("")
async def listen(browser: str = Query(default="", max_length=64), user_id: str = CurrentUser) -> StreamingResponse:
    async def generate():
        tab = bridge.join(user_id, browser)
        try:
            yield ": open\n\n"
            # Chats that stopped because no tab was open go on.
            await runner.go_on(user_id, bridge.NO_TAB)
            while True:
                try:
                    yield f"data: {json.dumps(await asyncio.wait_for(tab.get(), 15), ensure_ascii=False)}\n\n"
                except TimeoutError:
                    yield ": still here\n\n"
        finally:
            bridge.leave(user_id, tab)

    return StreamingResponse(
        generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


class Head(BaseModel):
    status: int = Field(ge=200, le=599)
    type: str = Field(default="", max_length=200)


class Problem(BaseModel):
    error: str = Field(max_length=500)


def _taken(ok: bool) -> dict:
    if not ok:
        # Stopped meanwhile. The tab then stops the model.
        raise HTTPException(410, "Nobody waits for this answer any more.")
    return {"ok": True}


@router.post("/{request_id}/still")
async def still(request_id: str, user_id: str = CurrentUser) -> dict:
    """The tab has the request, and the model is working on it."""
    return _taken(bridge.deliver(user_id, request_id, "still", None))


@router.post("/{request_id}/head")
async def head(request_id: str, body: Head, user_id: str = CurrentUser) -> dict:
    return _taken(bridge.deliver(user_id, request_id, "head", body.model_dump()))


@router.post("/{request_id}/data")
async def data(request_id: str, request: Request, user_id: str = CurrentUser) -> dict:
    piece = bytearray()
    async for part in request.stream():
        piece += part
        if len(piece) > _PIECE:
            raise HTTPException(413, "This piece is too large.")
    return _taken(bridge.deliver(user_id, request_id, "data", bytes(piece)))


@router.post("/{request_id}/end")
async def end(request_id: str, user_id: str = CurrentUser) -> dict:
    # The model says "done" before its connection ends, so often nobody waits
    # for this any more.
    bridge.deliver(user_id, request_id, "end", None)
    return {"ok": True}


@router.post("/{request_id}/error")
async def error(request_id: str, body: Problem, user_id: str = CurrentUser) -> dict:
    return _taken(bridge.deliver(user_id, request_id, "error", body.error))
