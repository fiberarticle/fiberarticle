"""Keeps turns going: after the browser is closed, and after the API restarts.

A turn is a task in this process. What it did is in the database, so when the
process ends the turn is simply started again, and the engine goes on from the
last saved step.
"""

import asyncio
import logging
import re
import time

import telemetry
from app_settings import app_settings
from config import get_settings
from db import execute, fetch_all, fetch_one
from harness import connectors, files, sandbox, store
from harness.context import View, breakdown, holds
from harness.engine import Engine, Limits, Screen
from harness.prompt import system_prompt
from harness.tools.connected import section
from harness.tools import CONNECTED, RUNS_CODE, TOOLS
from harness.tools.base import Context, ToolError
from llm import bridge
from llm.abilities import learn, levels
from llm.chat import window_of
from llm.client import LlmNotConfigured, resolve_for_agent

logger = logging.getLogger("fiberarticle.agent")

_AT_ONCE_EACH = 3
_RESTARTS = 4

_turns: dict[str, asyncio.Task] = {}
_stopped: set[str] = set()


class Hub(Screen):
    """Live news of one session, for whoever is looking. Only what is not
    saved yet: a page that opens later gets the saved messages and this."""

    def __init__(self) -> None:
        self.words = ""
        self.thinking = ""
        self.steps: dict[str, dict] = {}
        # The older part of the chat is being made into notes right now.
        self.compacting = False
        self.readers: set[asyncio.Queue] = set()

    def send(self, event: dict) -> None:
        for queue in self.readers:
            if queue.qsize() < 2000:
                queue.put_nowait(event)

    def snapshot(self) -> dict:
        return {"type": "live", "text": self.words, "thoughts": self.thinking, "steps": list(self.steps.values()), "compacting": self.compacting}

    async def text(self, piece: str) -> None:
        self.words += piece
        self.send({"type": "text", "text": piece})

    async def thought(self, piece: str) -> None:
        self.thinking += piece
        self.send({"type": "thought", "text": piece})

    async def restart(self) -> None:
        self.words = self.thinking = ""
        self.send(self.snapshot())

    async def step(self, call: dict) -> None:
        self.steps[call["id"]] = {"id": call["id"], "name": call["name"], "label": call["label"], "since": time.time()}
        self.send({"type": "step", **self.steps[call["id"]]})

    async def say(self, call_id: str, line: str, facts: dict) -> None:
        step = self.steps.setdefault(call_id, {"id": call_id})
        step.update(line=line, facts=facts)
        self.send({"type": "progress", "id": call_id, "line": line, "facts": facts})

    async def compact(self, on: bool) -> None:
        self.compacting = on
        self.send({"type": "compacting", "on": on})
        if not on:
            self.saved()

    def saved(self) -> None:
        """Something was written to the database: readers fetch it there."""
        self.send({"type": "saved"})


_hubs: dict[str, Hub] = {}


def hub(session_id: str) -> Hub:
    return _hubs.setdefault(session_id, Hub())


class _LiveLog(store.DbLog):
    """Tells the readers about each message once it is saved."""

    def __init__(self, session_id: str, user_id: str, live: Hub) -> None:
        super().__init__(session_id, user_id)
        self._live = live

    async def add(self, role, content="", data=None):
        message = await super().add(role, content, data)
        if role == "assistant":
            self._live.words = self._live.thinking = ""
        elif role == "tool":
            self._live.steps.pop((data or {}).get("call_id"), None)
        self._live.saved()
        return message

    async def mark(self, message, **data):
        await super().mark(message, **data)
        self._live.saved()


def is_working(session_id: str) -> bool:
    task = _turns.get(session_id)
    return task is not None and not task.done()


async def working_for(user_id: str) -> int:
    row = await fetch_one(
        "SELECT count(*) AS n FROM agent_sessions WHERE user_id = %s AND status = 'working'", user_id
    )
    return row["n"]


async def room_for(user_id: str) -> bool:
    return await working_for(user_id) < _AT_ONCE_EACH


def crowded() -> bool:
    """Whether the machine has as many chats at work as it can take."""
    return sum(not t.done() for t in _turns.values()) >= get_settings().agent_at_once


def start(session_id: str) -> None:
    if not is_working(session_id):
        _stopped.discard(session_id)
        _turns[session_id] = asyncio.create_task(_turn(session_id))


async def stop(session_id: str) -> bool:
    """The stop button. What was done so far stays."""
    task = _turns.get(session_id)
    if task is not None and not task.done():
        _stopped.add(session_id)
        task.cancel()
        await asyncio.wait([task], timeout=10)
        return True
    session = await store.get_session(session_id)
    if session and session["status"] in ("working", "waiting"):
        await _close(session, hub(session_id))
        return True
    return False


async def _close(session: dict, live: Hub) -> None:
    """End a turn the user stopped, leaving a whole conversation behind."""
    session_id, user_id = str(session["id"]), session["user_id"]
    log = store.DbLog(session_id, user_id)
    await log.refresh()
    if live.words.strip():
        await log.add("assistant", live.words.strip(), {"calls": [], "stopped": True})
    await _finish(log)
    await _count(session_id, log, user_id, await _mode(user_id))
    live.words, live.thinking = "", ""
    live.steps.clear()
    live.compacting = False
    await store.update_session(session_id, status="idle", restarts=0)
    live.saved()


async def _mode(user_id: str) -> str:
    try:
        return (await resolve_for_agent(user_id)).mode
    except LlmNotConfigured:
        return ""


async def _finish(log: store.DbLog) -> None:
    """No step may stay without an end: it would be run when the chat goes on."""
    session_id = log.session_id
    done = {m.data.get("call_id") for m in log.messages if m.role == "tool"}
    for message in log.messages:
        for call in message.calls:
            if call["id"] not in done:
                await log.add(
                    "tool", "The user stopped this step.",
                    {"call_id": call["id"], "name": call["name"], "label": call["label"], "show": {}, "stopped": True},
                )
    await execute("UPDATE agent_requests SET answer = '{\"stopped\": true}' WHERE session_id = %s AND answer IS NULL", session_id)
    if log.messages and log.messages[-1].role != "assistant":
        await log.add("assistant", "", {"calls": [], "stopped": True})


async def said(session_id: str, message_id: int) -> dict | None:
    """A message the user wrote in this chat, with its files."""
    row = await fetch_one(
        "SELECT id, content, data FROM agent_messages WHERE id = %s AND session_id = %s AND role = 'user' AND NOT data ? 'nudge'",
        message_id, session_id,
    )
    return {"id": row["id"], "text": row["content"], "files": row["data"].get("files") or []} if row else None


async def rewind(session_id: str, message_id: int) -> None:
    """Stop, and take this message and everything after it out of the chat.
    Files, articles and research that were made in the meantime stay."""
    await stop(session_id)
    session = await store.get_session(session_id)
    log = store.DbLog(session_id, session["user_id"])
    await log.refresh()
    # What was used stays used, also when its messages are gone.
    await _count(session_id, log, session["user_id"], await _mode(session["user_id"]))
    await store.cut(session_id, message_id)
    log = store.DbLog(session_id, session["user_id"])
    await log.refresh()
    if log.messages:
        await _finish(log)
    kept = [c for c in session["compactions"] if c["upto"] < message_id]
    sent, got = _tokens(log, kept)
    await store.update_session(
        session_id, status="idle", error=None, plan=[], restarts=0, compactions=kept,
        summary=kept[-1]["summary"] if kept else None, summary_upto=kept[-1]["upto"] if kept else 0,
        cleared_upto=min(session["cleared_upto"], message_id - 1), tokens_in=sent, tokens_out=got,
    )
    hub(session_id).saved()


async def fork(session: dict, message_id: int) -> tuple[str, dict]:
    """A new chat that knows everything said before a message. Returns its id
    and the message, for the user to send there as it is or changed."""
    source, user_id = str(session["id"]), session["user_id"]
    if not await files.room_on_disk(await asyncio.to_thread(sandbox.taken, source)):
        raise ToolError("There is no room for a copy of this chat right now. Try again later.")
    message = await said(source, message_id)
    made = await store.copy_until(session, message_id, f"{session['title'][:190]} (fork)")
    try:
        log = store.DbLog(made, user_id)
        await log.refresh()
        if log.messages:
            await _finish(log)
        held = [f["id"] for m in log.messages for f in m.data.get("files") or []] + [f["id"] for f in message["files"]]
        new = await files.copy(list(dict.fromkeys(held)), user_id, made)
        for before, after in new.items():
            await execute(
                """
                UPDATE agent_messages SET content = replace(content, %s, %s), data = replace(data::text, %s, %s)::jsonb
                 WHERE session_id = %s AND (content LIKE %s OR data::text LIKE %s)
                """,
                before, after, before, after, made, f"%{before}%", f"%{before}%",
            )
            await execute(
                "UPDATE agent_sessions SET summary = replace(summary, %s, %s), compactions = replace(compactions::text, %s, %s)::jsonb WHERE id = %s",
                before, after, before, after, made,
            )
        message["files"] = [{**f, "id": new[f["id"]]} for f in message["files"] if f["id"] in new]
        await sandbox.copy(source, made)
        # Its past was paid for in the first chat.
        sent, got = _tokens(log, (await store.get_session(made))["compactions"])
        await store.update_session(made, tokens_in=sent, tokens_out=got)
    except BaseException:
        await forget(made)
        raise
    return made, message


async def _turn(session_id: str) -> None:
    session = await store.get_session(session_id)
    if session is None:
        return
    user_id, live = session["user_id"], hub(session_id)
    # What people write here and attach stays between them and the model.
    telemetry.bind(user_id, "agent", session_id=session_id, private=True)
    started, outcome = time.monotonic(), "failed"
    try:
        await store.update_session(session_id, status="working", error=None)
        live.saved()
        owner = await fetch_one('SELECT role, access FROM "user" WHERE id = %s', user_id)
        llm = await learn(await resolve_for_agent(user_id))
        llm.effort = session["effort"] if session["effort"] in levels(llm) else None
        settings = get_settings()
        log = _LiveLog(session_id, user_id, live)

        async def save(**values) -> None:
            await store.update_session(session_id, **values)

        window = window_of(llm)
        context = Context(
            session_id, user_id, (owner or {}).get("role") == "admin", llm, log, live.say,
            room=max(4000, min(24_000, int(window * 0.35))),
            auto=session["permission"] == "auto",
        )

        async def open_steps() -> list[str]:
            row = await store.get_session(session_id)
            return [s["title"] for s in row["plan"] if s["status"] in ("pending", "doing")]

        engine = Engine(
            context,
            await system_prompt(user_id, session["picked"], session["temporary"]),
            await tools_for(session),
            View(session["summary"] or "", session["summary_upto"], session["cleared_upto"], session["compactions"], save, live.compact),
            Limits(
                steps=settings.agent_steps,
                # Only the model we pay for has a limit.
                tokens=settings.agent_tokens if llm.mode == "fiberarticle_ai" else None,
            ),
            live,
            open_steps,
        )
        while True:
            outcome = await engine.run()
            await _count(session_id, log, user_id, llm.mode)
            await store.update_session(session_id, status="waiting" if outcome == "waiting" else "idle", restarts=0)
            # A message that came in at the very last moment is not left lying.
            await log.refresh()
            if outcome == "waiting" or log.messages[-1].role != "user":
                break
            await store.update_session(session_id, status="working")
    except asyncio.CancelledError:
        outcome = "stopped"
        if session_id in _stopped:
            await asyncio.shield(_close(session, live))
        # Otherwise the API is shutting down: the session stays "working", and
        # pick_up() goes on with it after the start.
        raise
    except (LlmNotConfigured, ToolError, bridge.Unreached) as exc:
        await _fail(session_id, str(exc))
    except Exception as exc:
        logger.exception("agent session %s failed", session_id)
        await _fail(session_id, reason(exc))
    finally:
        _turns.pop(session_id, None)
        _stopped.discard(session_id)
        live.steps.clear()
        live.words = live.thinking = ""
        live.compacting = False
        live.saved()
        telemetry.capture(
            user_id, "agent turn finished",
            {"session_id": session_id, "outcome": outcome, "minutes": round((time.monotonic() - started) / 60, 1)},
        )


async def tools_for(session: dict) -> dict:
    out = set() if await sandbox.available() else set(RUNS_CODE)
    if session["temporary"]:
        out.add("remember")
    if not await connectors.ready(session["user_id"]):
        out |= CONNECTED
    return {name: tool for name, tool in TOOLS.items() if name not in out}


async def context_of(session: dict, llm) -> dict:
    """What fills the model's window in this chat (harness/context.py)."""
    session_id, user_id = str(session["id"]), session["user_id"]
    log = store.DbLog(session_id, user_id)
    await log.refresh()
    tools = await tools_for(session)
    view = View(session["summary"] or "", session["summary_upto"], session["cleared_upto"])
    system = await system_prompt(user_id, session["picked"], session["temporary"])
    engine = Engine(Context(session_id, user_id, False, llm, log, hub(session_id).say), system, tools, view, Limits())
    return breakdown(system, await section(user_id), log, view, engine.specs, holds(llm), await engine.attached(wait=False))


def _tokens(log: store.Log, compactions: list[dict]) -> tuple[int, int]:
    """What the answers of a chat and the notes on it have used."""
    tokens = [m.data.get("tokens") or [0, 0] for m in log.messages if m.role == "assistant"]
    tokens += [c.get("tokens") or [0, 0] for c in compactions]
    return sum(t[0] for t in tokens), sum(t[1] for t in tokens)


async def _count(session_id: str, log: store.Log, user_id: str, mode: str) -> None:
    before = await store.get_session(session_id)
    sent, got = _tokens(log, before["compactions"])
    await store.update_session(session_id, tokens_in=sent, tokens_out=got)
    fresh = sent + got - before["tokens_in"] - before["tokens_out"]
    if mode == "fiberarticle_ai" and fresh > 0:
        # Kept by day, so deleting a chat does not give its tokens back.
        await execute(
            """
            INSERT INTO agent_usage (user_id, day, tokens) VALUES (%s, current_date, %s)
            ON CONFLICT (user_id, day) DO UPDATE SET tokens = agent_usage.tokens + EXCLUDED.tokens
            """,
            user_id, fresh,
        )


async def used_up(user_id: str, mode: str) -> bool:
    """Whether today's share of the model we pay for is gone."""
    most = (await app_settings()).daily_tokens
    if mode != "fiberarticle_ai" or not most:
        return False
    row = await fetch_one("SELECT tokens FROM agent_usage WHERE user_id = %s AND day = current_date", user_id)
    return row is not None and row["tokens"] >= most


async def go_on(user_id: str, after: str) -> None:
    """Start again what failed for this one reason, now that it is gone."""
    rows = await fetch_all(
        "SELECT id FROM agent_sessions WHERE user_id = %s AND status = 'failed' AND error = %s ORDER BY updated_at DESC LIMIT %s",
        user_id, after, _AT_ONCE_EACH,
    )
    for row in rows:
        if await room_for(user_id):
            await store.update_session(str(row["id"]), status="working", restarts=0)
            start(str(row["id"]))


async def forget_user(user_id: str) -> None:
    """Everything the agent keeps about one person."""
    for row in await fetch_all("SELECT id FROM agent_sessions WHERE user_id = %s", user_id):
        await forget(str(row["id"]))
    left = await fetch_all("SELECT id FROM agent_files WHERE user_id = %s", user_id)
    for table in ("agent_files", "agent_memory", "agent_usage", "connectors"):
        await execute(f"DELETE FROM {table} WHERE user_id = %s", user_id)
    await files.discard([str(r["id"]) for r in left])


async def _fail(session_id: str, why: str) -> None:
    await store.update_session(session_id, status="failed", error=why[:600])


def _own_words(exc: Exception) -> str:
    """What the provider itself wrote, without anything that looks like a key."""
    text = str(exc).replace("\\n", " ").replace('\\"', '"')
    found = re.search(r'"message"\s*:\s*"([^"]{3,300})"', text) or re.search(r"Exception - ([^{\n]{3,300})", text)
    if not found:
        return ""
    said = re.sub(r"\S*(?:sk-|gsk_|AIza|key-)\S*", "[key]", found.group(1))
    return re.sub(r"\S{28,}", "[...]", " ".join(said.split()))[:200].strip()


def reason(exc: Exception) -> str:
    """What went wrong with the model, in words the user can act on."""
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__
    if re.search(r"missing \w* ?api key", str(exc), re.IGNORECASE):
        return "No key is saved for this AI provider. Add it in Settings, under AI Model."
    if status in (401, 403) or "Authentication" in name:
        said = _own_words(exc)
        return (
            "The AI provider refused the key" + (f' and says: "{said}"' if said else ".")
            + " Make a new key with the provider and save it in Settings, under AI Model."
        )
    if status == 404:
        return "The AI provider does not know this model. Check the model name in Settings."
    if status == 402 or "insufficient" in str(exc).lower():
        return "The AI account has no credit left. Add credit with the provider, or choose another model in Settings."
    if status == 429:
        return "The AI provider is busy or its limit is reached. Try again in a few minutes."
    if isinstance(exc, TimeoutError) or "Connection" in name or "Timeout" in name:
        return "The AI model did not answer. Check that it is running and reachable, then try again."
    return "Something went wrong while the model was answering. Your work so far is saved. Try again."


async def pick_up() -> None:
    """After a start of the API: go on with what the last one left."""
    await files.pick_up()
    await clear_temporary()
    rows = await fetch_all("SELECT id, restarts FROM agent_sessions WHERE status = 'working'")
    for row in rows:
        session_id = str(row["id"])
        if row["restarts"] >= _RESTARTS:
            await _fail(session_id, "This was interrupted several times. Press Try again to go on from the last saved step.")
            continue
        await store.update_session(session_id, restarts=row["restarts"] + 1)
        start(session_id)


async def clear_temporary() -> None:
    """Temporary chats go a day after their last word, and when the page
    leaves them (routers/agent.py)."""
    old = await fetch_all(
        "SELECT id FROM agent_sessions WHERE temporary AND status <> 'working' AND updated_at < now() - interval '1 day'"
    )
    for row in old:
        await forget(str(row["id"]))


async def forget(session_id: str) -> None:
    """Delete a chat with everything that belongs to it."""
    await stop(session_id)
    kept = await fetch_all("SELECT id FROM agent_files WHERE session_id = %s", session_id)
    await execute("DELETE FROM agent_sessions WHERE id = %s", session_id)
    await files.discard([str(r["id"]) for r in kept])
    await sandbox.discard(session_id)
    live = _hubs.pop(session_id, None)
    if live is not None:
        live.saved()


async def shut_down() -> None:
    """Let go of the running turns before the database closes."""
    tasks = [t for t in _turns.values() if not t.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=8)
