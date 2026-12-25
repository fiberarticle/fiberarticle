"""The agent's chats: one place where people ask for anything.

A message starts a turn that runs on by itself (harness/runner.py). The page
only looks on: it can be closed, opened again or opened twice.
"""

import asyncio
import csv
import io
import json
import mimetypes
import os
import re
import tempfile
import zipfile
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from db import execute, fetch_all, fetch_one
from harness import connectors, files, runner, sandbox, store, tables
from harness.skills import SKILLS
from harness.tools.base import ToolError
from harness.tools.work import content_type
from harness.tools.write import undo
from llm.abilities import learn, levels
from llm.chat import can_see, window_of
from llm.client import LlmNotConfigured, resolve_for_agent
from llm.titles import schedule_title
from models import ExtractionOut

from security import AgentUser

Effort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]

router = APIRouter(prefix="/v1/agent", tags=["agent"])


class Session(BaseModel):
    id: str
    title: str
    pinned: bool
    status: str
    error: str | None
    plan: list[dict[str, Any]]
    permission: str
    picked: str | None
    effort: str | None
    temporary: bool
    created_at: datetime
    updated_at: datetime


def _session(row: dict) -> Session:
    return Session(**{**{k: row[k] for k in Session.model_fields}, "id": str(row["id"])})


async def _own(session_id: str, user_id: str) -> dict:
    try:
        row = await store.get_session(session_id, user_id)
    except Exception:
        row = None
    if row is None:
        raise HTTPException(404, "This chat does not exist any more.")
    return row


@router.get("/about")
async def about(user_id: str = AgentUser) -> dict:
    """What the page needs before anything is typed."""
    try:
        llm = await learn(await resolve_for_agent(user_id))
        model = {
            "name": llm.model.split("/", 1)[-1], "mode": llm.mode, "window": window_of(llm), "sees": can_see(llm),
            "levels": levels(llm),
        }
    except LlmNotConfigured as exc:
        model = {"problem": str(exc)}
    return {
        "model": model,
        "skills": [{"name": s.name, "title": s.title, "use": s.use} for s in SKILLS.values()],
        "memory": await store.memory(user_id),
        "runs_code": await sandbox.available(),
        "limit": files.LIMIT,
        "files_at_once": files.AT_ONCE,
        "piece": files.PIECE,
    }


@router.put("/memory")
async def put_memory(body: list[str], user_id: str = AgentUser) -> list[str]:
    notes = [n.strip()[:200] for n in body if n.strip()][:25]
    await store.set_memory(user_id, notes)
    return notes


# ------------------------------------------------------------------- chats


@router.get("/sessions")
async def list_sessions(
    q: str | None = Query(default=None, max_length=200),
    before: datetime | None = None,
    user_id: str = AgentUser,
) -> list[Session]:
    where, values = " AND NOT temporary", []
    if q:
        where += " AND (title ILIKE %s OR EXISTS (SELECT 1 FROM agent_messages m WHERE m.session_id = s.id AND m.role <> 'tool' AND m.content ILIKE %s))"
        values += [f"%{q}%", f"%{q}%"]
    if before:
        where += " AND updated_at < %s"
        values.append(before)
    rows = await fetch_all(
        f"SELECT * FROM agent_sessions s WHERE user_id = %s{where} ORDER BY updated_at DESC LIMIT 60",
        user_id,
        *values,
    )
    return [_session(r) for r in rows]


class NewMessage(BaseModel):
    text: str = Field(default="", max_length=2_000_000)
    file_ids: list[str] = Field(default_factory=list, max_length=files.AT_ONCE)
    # Only for the first message.
    skill: str | None = None
    permission: Literal["ask", "auto"] | None = None
    effort: Effort | None = None
    temporary: bool = False


@router.post("/sessions", status_code=201)
async def create_session(body: NewMessage, user_id: str = AgentUser) -> Session:
    """A new chat, with its first message."""
    await _check(body, user_id)
    row = await fetch_one(
        """
        INSERT INTO agent_sessions (user_id, title, picked, permission, effort, temporary)
        VALUES (%s, %s, %s, %s, %s, %s) RETURNING *
        """,
        user_id,
        "Temporary chat" if body.temporary else " ".join(body.text.split())[:80] or "New chat",
        body.skill if body.skill in SKILLS else None,
        body.permission or "ask",
        body.effort,
        body.temporary,
    )
    try:
        await _add(row, body, user_id)
    except HTTPException:
        # A chat that could not begin is not left in the list.
        await execute("DELETE FROM agent_sessions WHERE id = %s", row["id"])
        raise
    if body.text.strip() and not body.temporary:
        schedule_title("agent", str(row["id"]), user_id, body.text)
    return _session(await store.get_session(str(row["id"])))


async def _check(body: NewMessage, user_id: str) -> None:
    if not body.text.strip() and not body.file_ids:
        raise HTTPException(422, "Write something first.")
    try:
        llm = await resolve_for_agent(user_id)
    except LlmNotConfigured as exc:
        raise HTTPException(409, str(exc))
    if await runner.used_up(user_id, llm.mode):
        raise HTTPException(
            429,
            "Today's share of Fiberarticle AI is used up. It opens again tomorrow. With your own key or your own "
            "model, set in Settings, there is no limit.",
        )


async def _room(user_id: str) -> None:
    if not await runner.room_for(user_id):
        raise HTTPException(429, "Three of your chats are working already. Wait for one to finish, or stop it.")
    if runner.crowded():
        raise HTTPException(429, "The agent is very busy right now. Please send this again in a minute.")


async def _add(session: dict, body: NewMessage, user_id: str, room: bool = True) -> None:
    session_id = str(session["id"])
    attached = []
    if body.file_ids:
        rows = await fetch_all(
            """
            UPDATE agent_files SET session_id = %s
             WHERE id::text = ANY(%s) AND user_id = %s AND status <> 'uploading'
               AND (session_id IS NULL OR session_id = %s) RETURNING id, name, kind, size
            """,
            session_id, body.file_ids, user_id, session_id,
        )
        found = {str(r["id"]): {"id": str(r["id"]), "name": r["name"], "kind": r["kind"], "size": r["size"]} for r in rows}
        attached = [found[i] for i in body.file_ids if i in found]
        if len(attached) < len(set(body.file_ids)):
            raise HTTPException(409, "A file has not finished uploading. Wait a moment and send again.")
    working = runner.is_working(session_id)
    if room and not working:
        await _room(user_id)
    await store.add_message(
        session_id, user_id, "user", body.text.strip(),
        {**({"files": attached} if attached else {}), **({"steer": True} if working or session["status"] == "waiting" else {})},
    )
    runner.hub(session_id).saved()
    runner.start(session_id)


@router.post("/sessions/{session_id}/messages", status_code=202)
async def send(session_id: str, body: NewMessage, user_id: str = AgentUser) -> dict:
    """Another message. While the agent works it is read after the current
    step, so the user can change its direction."""
    session = await _own(session_id, user_id)
    await _check(body, user_id)
    await _add(session, body, user_id)
    return {"ok": True}


async def _message(session_id: str, message_id: int, user_id: str) -> tuple[dict, dict]:
    session = await _own(session_id, user_id)
    message = await runner.said(session_id, message_id)
    if message is None:
        raise HTTPException(404, "This message is not in the chat any more.")
    return session, message


@router.post("/sessions/{session_id}/messages/{message_id}/rewind")
async def rewind(session_id: str, message_id: int, user_id: str = AgentUser) -> dict:
    """Take a message and everything after it out of the chat. Returns the
    message, so that nothing the user wrote is lost."""
    _, message = await _message(session_id, message_id, user_id)
    await runner.rewind(session_id, message_id)
    return {"text": message["text"], "files": message["files"]}


class Changed(BaseModel):
    text: str = Field(max_length=2_000_000)


@router.post("/sessions/{session_id}/messages/{message_id}/edit", status_code=202)
async def edit(session_id: str, message_id: int, body: Changed, user_id: str = AgentUser) -> dict:
    """Send a message again with other words, and go on from there."""
    session, message = await _message(session_id, message_id, user_id)
    new = NewMessage(text=body.text, file_ids=[f["id"] for f in message["files"]])
    # Everything that could refuse it comes first: afterwards the old message
    # is gone.
    await _check(new, user_id)
    if not runner.is_working(session_id):
        await _room(user_id)
    await runner.rewind(session_id, message_id)
    await _add(await _own(session_id, user_id), new, user_id, room=False)
    return {"ok": True}


@router.post("/sessions/{session_id}/messages/{message_id}/fork", status_code=201)
async def fork(session_id: str, message_id: int, user_id: str = AgentUser) -> dict:
    """A new chat from this point. The first one stays as it is."""
    session, _ = await _message(session_id, message_id, user_id)
    if session["temporary"]:
        raise HTTPException(409, "A temporary chat is not kept, so it cannot be forked.")
    try:
        made, message = await runner.fork(session, message_id)
    except ToolError as exc:
        raise HTTPException(507, str(exc))
    return {"id": made, "text": message["text"], "files": message["files"]}


@router.get("/sessions/{session_id}/compactions/{at}")
async def compaction(session_id: str, at: int, user_id: str = AgentUser) -> dict:
    """The notes that took the place of the older part of a chat."""
    session = await _own(session_id, user_id)
    for entry in session["compactions"]:
        if entry["at"] == at:
            return {"summary": entry["summary"]}
    raise HTTPException(404, "These notes are not there any more.")


class SessionChange(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    pinned: bool | None = None
    permission: Literal["ask", "auto"] | None = None
    effort: Effort | Literal["auto"] | None = None


@router.patch("/sessions/{session_id}")
async def change_session(session_id: str, body: SessionChange, user_id: str = AgentUser) -> Session:
    await _own(session_id, user_id)
    values = body.model_dump(exclude_none=True)
    if values.get("effort") == "auto":
        values["effort"] = None
    if values:
        await store.update_session(session_id, **values)
        # A new name shows at once wherever this chat is open.
        runner.hub(session_id).saved()
    return _session(await _own(session_id, user_id))


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(session_id: str, user_id: str = AgentUser) -> None:
    await _own(session_id, user_id)
    await runner.forget(session_id)


@router.get("/sessions/{session_id}/context")
async def context(session_id: str, user_id: str = AgentUser) -> dict:
    session = await _own(session_id, user_id)
    try:
        llm = await learn(await resolve_for_agent(user_id))
    except LlmNotConfigured as exc:
        raise HTTPException(409, str(exc))
    return await runner.context_of(session, llm)


@router.post("/sessions/{session_id}/stop")
async def stop(session_id: str, user_id: str = AgentUser) -> dict:
    await _own(session_id, user_id)
    return {"stopped": await runner.stop(session_id)}


@router.post("/sessions/{session_id}/again")
async def again(session_id: str, user_id: str = AgentUser) -> dict:
    """Go on after an error, from the last saved step."""
    session = await _own(session_id, user_id)
    if session["status"] != "failed":
        raise HTTPException(409, "There is nothing to try again.")
    await _room(user_id)
    await store.update_session(session_id, restarts=0)
    runner.start(session_id)
    return {"ok": True}


class Answer(BaseModel):
    call_id: str
    allow: bool | None = None
    skip: bool = False
    answers: list[dict[str, Any]] | None = Field(default=None, max_length=4)


@router.post("/sessions/{session_id}/answer")
async def answer(session_id: str, body: Answer, user_id: str = AgentUser) -> dict:
    """The user's click on a permission or their answers to questions."""
    await _own(session_id, user_id)
    request = await store.get_request(session_id, body.call_id)
    if request is None:
        raise HTTPException(404, "This question is not open any more.")
    if request["kind"] == "approval":
        if body.allow is None:
            raise HTTPException(422, "Allow it or not?")
        value: dict = {"allow": body.allow}
    else:
        value = {"skip": True} if body.skip else {"answers": body.answers or []}
    if not await store.answer(session_id, body.call_id, value):
        raise HTTPException(409, "This was answered already.")
    runner.hub(session_id).saved()
    if not await store.open_requests(session_id):
        runner.start(session_id)
    return {"ok": True}


# -------------------------------------------------------- what the page shows


def _shown(m: dict) -> dict:
    data = m["data"] or {}
    out = {"id": m["id"], "role": m["role"], "text": m["content"], "at": m["created_at"].isoformat()}
    if m["role"] == "user":
        out["files"] = data.get("files") or []
    elif m["role"] == "assistant":
        out["thoughts"] = data.get("thoughts") or ""
        out["calls"] = [{k: c.get(k) for k in ("id", "name", "label")} for c in data.get("calls") or []]
        for flag in ("stopped", "limit", "empty"):
            if data.get(flag):
                out[flag] = True
        if data.get("finish") == "length" and not data.get("calls"):
            # It goes on in the next message, in the middle of a sentence.
            out["cut"] = True
    else:
        out = {
            "id": m["id"], "role": "tool", "call_id": data.get("call_id"), "name": data.get("name"),
            "show": data.get("show") or {}, "at": out["at"],
            "error": m["content"][:400] if data.get("error") else None, "stopped": bool(data.get("stopped")),
        }
    return out


async def _news(session_id: str, after: int) -> dict | None:
    session = await store.get_session(session_id)
    if session is None:
        return None
    rows = await fetch_all(
        """
        SELECT id, role, content, data, created_at FROM agent_messages
         WHERE session_id = %s AND id > %s AND NOT data ? 'nudge' AND NOT data ? 'replaced' ORDER BY id
        """,
        session_id,
        after,
    )
    hidden = await fetch_all(
        "SELECT id FROM agent_messages WHERE session_id = %s AND data ? 'replaced'", session_id
    )
    # The newest message the page may still have: what it holds between this
    # one and `after` was taken out by a rewind.
    left = await fetch_one("SELECT max(id) AS id FROM agent_messages WHERE session_id = %s AND id <= %s", session_id, after)
    return {
        "type": "messages",
        "after": after,
        "kept": left["id"] or 0,
        "compactions": [
            {"at": c["at"], "time": c["time"], "before": c["before"], "after": c["after"]} for c in session["compactions"]
        ],
        "session": json.loads(_session(session).model_dump_json()),
        "messages": [_shown(r) for r in rows],
        "hidden": [r["id"] for r in hidden],
        "requests": [{"call_id": r["call_id"], "kind": r["kind"], **r["body"]} for r in await store.open_requests(session_id)],
        "sources": await store.sources(session_id),
    }


@router.get("/sessions/{session_id}/stream")
async def stream(session_id: str, request: Request, after: int = 0, user_id: str = AgentUser) -> StreamingResponse:
    """Everything said so far after a message, then whatever comes, live."""
    await _own(session_id, user_id)
    live = runner.hub(session_id)

    def frame(event: dict) -> str:
        return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    async def generate():
        seen, queue = after, asyncio.Queue()
        live.readers.add(queue)
        try:
            event: dict = {"type": "saved"}
            first = True
            while True:
                if event["type"] == "saved":
                    # Many small saves in a row need only one look.
                    while not queue.empty() and queue._queue[0]["type"] == "saved":
                        queue.get_nowait()
                    news = await _news(session_id, seen)
                    if news is None:
                        yield frame({"type": "gone"})
                        return
                    if news["messages"]:
                        seen = news["messages"][-1]["id"]
                    yield frame(news)
                    if first:
                        # The snapshot holds what queued up while we were
                        # looking; read again it would show twice.
                        now = live.snapshot()
                        while not queue.empty():
                            queue.get_nowait()
                        queue.put_nowait({"type": "saved"})
                        first = False
                        yield frame(now)
                else:
                    yield frame(event)
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                        break
                    except TimeoutError:
                        # Keeps proxies from closing a quiet connection.
                        yield ": still here\n\n"
        finally:
            live.readers.discard(queue)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# -------------------------------------------------------------- connectors


def _service(name: str) -> str:
    if name not in connectors.CATALOG:
        raise HTTPException(404, "There is no such connector.")
    return name


@router.get("/connectors")
async def list_connectors(user_id: str = AgentUser) -> list[dict]:
    return await connectors.listing(user_id)


@router.post("/connectors/{name}/connect")
async def connect(name: str, user_id: str = AgentUser) -> dict:
    try:
        return {"url": await connectors.begin(user_id, _service(name))}
    except connectors.ConnectorError as exc:
        raise HTTPException(502, str(exc))


class CameBack(BaseModel):
    state: str = Field(min_length=10, max_length=400)
    code: str = Field(min_length=1, max_length=8000)
    issuer: str | None = Field(default=None, max_length=500)


@router.post("/connectors/finish")
async def finish_connecting(body: CameBack, user_id: str = AgentUser) -> dict:
    try:
        name = await connectors.finish(user_id, body.state, body.code, body.issuer)
    except connectors.ConnectorError as exc:
        raise HTTPException(400, str(exc))
    return {"name": name, "title": connectors.CATALOG[name].title}


class Switch(BaseModel):
    enabled: bool


@router.patch("/connectors/{name}")
async def switch_connector(name: str, body: Switch, user_id: str = AgentUser) -> list[dict]:
    await connectors.switch(user_id, _service(name), body.enabled)
    return await connectors.listing(user_id)


@router.delete("/connectors/{name}")
async def remove_connector(name: str, user_id: str = AgentUser) -> list[dict]:
    await connectors.remove(user_id, _service(name))
    return await connectors.listing(user_id)


# ------------------------------------------------------------------- files


class NewFile(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    size: int = Field(gt=0)
    type: str = Field(default="", max_length=120)


def _file(row: dict) -> dict:
    facts = row["facts"] or {}
    return {
        "id": str(row["id"]), "name": row["name"], "kind": row["kind"], "size": row["size"], "status": row["status"],
        "error": row["error"], "received": row["received"],
        "facts": {k: facts[k] for k in ("pages", "slides", "sheets", "rows", "seconds", "width", "height", "stills", "scanned") if k in facts},
    }


async def _own_file(file_id: str, user_id: str) -> dict:
    row = await fetch_one("SELECT * FROM agent_files WHERE id::text = %s AND user_id = %s", file_id, user_id)
    if row is None:
        raise HTTPException(404, "This file does not exist any more.")
    return row


@router.post("/files", status_code=201)
async def new_file(body: NewFile, user_id: str = AgentUser) -> dict:
    """Announce a file. Its content follows in pieces."""
    kind = files.kind_of(body.name, body.type)
    if body.size > files.LIMIT:
        raise HTTPException(413, "This file is larger than 1 GB. Split it into parts.")
    if not await files.room_on_disk(body.size):
        raise HTTPException(507, "Our storage is full right now, so this file cannot be added. We are on it.")
    row = await fetch_one(
        "INSERT INTO agent_files (user_id, name, kind, size) VALUES (%s, %s, %s, %s) RETURNING *",
        user_id, body.name.replace("\x00", "").rsplit("/", 1)[-1][-200:], kind, body.size,
    )
    files.folder(str(row["id"])).mkdir(parents=True, exist_ok=True)
    return _file(row)


@router.put("/files/{file_id}")
async def add_piece(file_id: str, request: Request, offset: int = Query(ge=0), user_id: str = AgentUser) -> dict:
    """One piece, in order. After a broken connection the page asks how much
    arrived and goes on from there."""
    row = await _own_file(file_id, user_id)
    if row["status"] != "uploading":
        return _file(row)
    if offset != row["received"]:
        raise HTTPException(409, json.dumps({"received": row["received"]}))
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > files.PIECE or offset + len(data) > row["size"]:
            raise HTTPException(413, "This piece is too large.")
    if not data:
        raise HTTPException(422, "This piece is empty.")
    path = files.folder(file_id) / "original"

    def write() -> None:
        with path.open("r+b" if path.exists() else "wb") as f:
            f.seek(offset)
            f.write(data)
            f.truncate()

    await asyncio.to_thread(write)
    received = offset + len(data)
    row = await fetch_one(
        "UPDATE agent_files SET received = %s, status = %s WHERE id = %s RETURNING *",
        received, "reading" if received == row["size"] else "uploading", file_id,
    )
    if row["status"] == "reading":
        files.start_reading(file_id)
    return _file(row)


@router.get("/files/{file_id}")
async def get_file(file_id: str, user_id: str = AgentUser) -> dict:
    return _file(await _own_file(file_id, user_id))


@router.get("/files/{file_id}/content")
async def file_content(file_id: str, preview: bool = False, user_id: str = AgentUser) -> FileResponse:
    row = await _own_file(file_id, user_id)
    path = files.folder(file_id) / ("still-1.jpg" if preview else "original")
    if not path.exists():
        raise HTTPException(404, "There is nothing to show for this file.")
    if preview:
        return FileResponse(path, media_type="image/jpeg")
    kind = mimetypes.guess_type(row["name"])[0] or "application/octet-stream"
    # Never shown as a page of ours: an attached HTML file could carry a script.
    safe = kind.startswith(("image/", "audio/", "video/")) and "svg" not in kind or kind == "application/pdf"
    return FileResponse(
        path, media_type=kind if safe else "application/octet-stream", filename=row["name"],
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete("/files/{file_id}", status_code=204)
async def delete_file(file_id: str, user_id: str = AgentUser) -> None:
    row = await _own_file(file_id, user_id)
    if row["session_id"] is not None:
        raise HTTPException(409, "This file is part of a chat. Delete the chat to remove it.")
    await execute("DELETE FROM agent_files WHERE id = %s", row["id"])
    await files.discard([file_id])


@router.post("/speech")
async def speech(request: Request, user_id: str = AgentUser) -> dict:
    """The microphone: a short recording in, its words out. Nothing is kept."""
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > 25 * files.MB:
            raise HTTPException(413, "That recording is too long. Attach it as a file instead.")
    if len(data) < 800:
        raise HTTPException(422, "That was too short. Hold on a little longer.")
    try:
        return {"text": await files.write_down(bytes(data))}
    except files.Unreadable as exc:
        raise HTTPException(422, str(exc))


# --------------------------------------------------------------- workspace


@router.get("/sessions/{session_id}/work")
async def work_files(session_id: str, user_id: str = AgentUser) -> list[dict]:
    await _own(session_id, user_id)
    found = await asyncio.to_thread(sandbox.listing, session_id)
    return [{"path": p, "size": size, "changed": when // 1_000_000} for p, (size, when) in found.items()]


@router.get("/sessions/{session_id}/work.zip")
async def work_zip(session_id: str, folder: str = Query(default="", max_length=300), user_id: str = AgentUser) -> FileResponse:
    await _own(session_id, user_id)
    try:
        place = sandbox.inside(session_id, folder)
    except sandbox.Outside:
        raise HTTPException(404, "There is no such folder.") from None
    base = str(place.relative_to(sandbox.workspace(session_id))).strip(".")

    def pack() -> str:
        handle, name = tempfile.mkstemp(suffix=".zip")
        with os.fdopen(handle, "wb") as out, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as box:
            for path in sandbox.listing(session_id):
                if not base or path.startswith(base + "/"):
                    box.writestr(path[len(base) + 1 :] if base else path, sandbox.read_bytes(session_id, path, files.LIMIT))
        return name

    async with sandbox.lock(session_id):
        name = await asyncio.to_thread(pack)
    title = re.sub(r"[^\w-]+", "-", base or "workspace").strip("-") or "workspace"
    return FileResponse(name, media_type="application/zip", filename=f"{title}.zip", background=BackgroundTask(os.unlink, name))


@router.get("/sessions/{session_id}/work/{path:path}")
async def work_file(session_id: str, path: str, user_id: str = AgentUser) -> Response:
    """A file the agent made. The page puts web pages into a locked frame of
    its own; opened directly, they only ever download."""
    await _own(session_id, user_id)
    try:
        data = await asyncio.to_thread(sandbox.read_bytes, session_id, path, files.LIMIT)
    except (OSError, sandbox.Outside):
        raise HTTPException(404, "This file is not there any more.") from None
    kind = content_type(path)
    safe = (kind.startswith("image/") and "svg" not in kind) or kind == "application/pdf"
    name = re.sub(r'[\x00-\x1f"\\]', "", path.rsplit("/", 1)[-1])
    return Response(
        data, media_type=kind if safe else "application/octet-stream",
        headers={
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        },
    )


# ------------------------------------------------------------------ tables


@router.get("/tables/{table_id}", response_model=ExtractionOut)
async def get_table(table_id: str, user_id: str = AgentUser) -> ExtractionOut:
    return tables.shown(await tables.owned(table_id, user_id))


@router.get("/tables/{table_id}/csv")
async def table_csv(table_id: str, user_id: str = AgentUser) -> Response:
    row = await tables.owned(table_id, user_id)
    page = io.StringIO()
    csv.writer(page).writerows(tables.as_rows(row))
    name = re.sub(r"[^a-zA-Z0-9]+", "-", row["name"]).strip("-").lower()[:60] or "table"
    return Response(
        page.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}.csv"'}
    )


# ---------------------------------------------------------------- articles


@router.post("/articles/{document_id}/undo")
async def undo_change(document_id: str, user_id: str = AgentUser) -> dict:
    """The undo button under a change the agent made."""
    reason = await undo(document_id, user_id)
    if reason is None:
        raise HTTPException(409, "There is nothing left to undo.")
    return {"undone": reason}
