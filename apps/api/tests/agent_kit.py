"""A model that says exactly what a test tells it to, and a session to say it in."""

import asyncio
import json
import os
import uuid

import pytest

import db
from harness import runner, store
from llm.chat import Reply, ToolCall
from llm.client import ResolvedLlm

needs_database = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="set TEST_DATABASE_URL to run these"
)


def says(text="", *calls, finish="stop", **more) -> Reply:
    """A reply. A call is (tool name, arguments)."""
    return Reply(
        text,
        [
            ToolCall(f"call_{uuid.uuid4().hex[:8]}", name, args if isinstance(args, str) else json.dumps(args))
            for name, args in calls
        ],
        finish=finish,
        **more,
    )


class Script:
    """Replies in order. A function gets the messages and returns the reply;
    an exception is raised. What the model was shown is kept in .seen."""

    def __init__(self, *replies) -> None:
        self.replies, self.seen, self.tools = list(replies), [], []

    async def __call__(self, llm, messages, tools, on_text=None, on_restart=None, on_thought=None, **_) -> Reply:
        self.seen.append(json.loads(json.dumps(messages)))
        self.tools.append([t["function"]["name"] for t in tools])
        await asyncio.sleep(0)
        reply = self.replies.pop(0) if self.replies else says("The end.")
        if callable(reply):
            reply = reply(messages)
            if asyncio.iscoroutine(reply):
                reply = await reply
        if isinstance(reply, BaseException):
            raise reply
        if on_text and reply.text:
            await on_text(reply.text)
        return reply


class World:
    """One user with one chat on a clean database."""

    def __init__(self, monkeypatch) -> None:
        self.monkeypatch = monkeypatch
        self.user = f"user-{uuid.uuid4().hex[:8]}"

    async def __aenter__(self):
        await db.open_pool()
        await db.execute(
            'CREATE TABLE IF NOT EXISTS "user" (id TEXT PRIMARY KEY, role TEXT, access TEXT, email TEXT)'
        )
        await db.execute("INSERT INTO \"user\" (id, role, access) VALUES (%s, 'user', 'full')", self.user)
        self.llm = ResolvedLlm(model="openai/test", api_key="k", api_base=None, mode="byok", window=128_000, sees=False)

        async def resolve(_):
            return self.llm

        self.monkeypatch.setattr(runner, "resolve_for_agent", resolve)
        return self

    async def __aexit__(self, *_):
        await runner.shut_down()
        await db.execute("DELETE FROM agent_sessions WHERE user_id = %s", self.user)
        await db.close_pool()

    def script(self, *replies) -> Script:
        script = Script(*replies)
        self.monkeypatch.setattr("harness.engine.chat", script)
        self.monkeypatch.setattr("harness.context.chat", script)
        self.monkeypatch.setattr("llm.trial.chat", script)
        return script

    async def chat(self, text: str, **session) -> str:
        row = await db.fetch_one("INSERT INTO agent_sessions (user_id) VALUES (%s) RETURNING id", self.user)
        self.session = str(row["id"])
        if session:
            await store.update_session(self.session, **session)
        await self.say(text, wait=False)
        return self.session

    async def say(self, text: str, wait: bool = True, **data) -> None:
        await store.add_message(self.session, self.user, "user", text, data)
        if wait:
            await self.run()

    async def run(self) -> dict:
        """Let the agent work until it stops or asks."""
        runner.start(self.session)
        await asyncio.wait([runner._turns[self.session]], timeout=20)
        return await store.get_session(self.session)

    async def log(self) -> list[store.Message]:
        log = store.DbLog(self.session, self.user)
        await log.refresh()
        return log.messages

    async def answer(self) -> str:
        return [m for m in await self.log() if m.role == "assistant" and not m.data.get("replaced")][-1].content


def in_world(test):
    """Runs an async test with a World."""

    def run(monkeypatch):
        async def go():
            async with World(monkeypatch) as world:
                await test(world)

        asyncio.run(go())

    run.__name__, run.__doc__ = test.__name__, test.__doc__
    return needs_database(run)
