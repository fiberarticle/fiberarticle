"""The agent's conversations in Postgres.

A session is a list of messages in the order they happened: what the user
wrote, what the model answered or asked for, and what each tool returned.
"""

import asyncio
from dataclasses import dataclass, field
from typing import Any

from db import execute, fetch_all, fetch_one, jsonb

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS agent_sessions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT 'New chat',
        pinned BOOLEAN NOT NULL DEFAULT false,
        -- idle | working | waiting (for the user) | failed
        status TEXT NOT NULL DEFAULT 'idle',
        error TEXT,
        plan JSONB NOT NULL DEFAULT '[]',
        skills JSONB NOT NULL DEFAULT '[]',
        -- The skill the user picked on the screen, if any.
        picked TEXT,
        -- ask: before a research task is spent. auto: go ahead. Anything that
        -- leaves Fiberarticle is asked for in both.
        permission TEXT NOT NULL DEFAULT 'ask',
        -- The level of thinking the user set. NULL: the model decides.
        effort TEXT,
        -- Not listed, nothing remembered, deleted soon after.
        temporary BOOLEAN NOT NULL DEFAULT false,
        -- Everything up to this message is told by the summary instead.
        summary TEXT,
        summary_upto BIGINT NOT NULL DEFAULT 0,
        -- Tool results up to this message are left out of what the model sees.
        cleared_upto BIGINT NOT NULL DEFAULT 0,
        -- One entry for each time it was compacted (harness/context.py).
        compactions JSONB NOT NULL DEFAULT '[]',
        tokens_in BIGINT NOT NULL DEFAULT 0,
        tokens_out BIGINT NOT NULL DEFAULT 0,
        -- How often the current turn was picked up after an API restart.
        restarts INT NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE agent_sessions ADD COLUMN IF NOT EXISTS compactions JSONB NOT NULL DEFAULT '[]'",
    "CREATE INDEX IF NOT EXISTS agent_sessions_user_idx ON agent_sessions (user_id, updated_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS agent_messages (
        id BIGSERIAL PRIMARY KEY,
        session_id UUID NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        -- assistant: the tools it asked for. tool: which call this answers,
        -- and what the screen shows for it.
        data JSONB NOT NULL DEFAULT '{}',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS agent_messages_session_idx ON agent_messages (session_id, id)",
    # Where the agent stopped to ask: a permission or a question. One per call.
    """
    CREATE TABLE IF NOT EXISTS agent_requests (
        session_id UUID NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
        call_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        body JSONB NOT NULL,
        answer JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (session_id, call_id)
    )
    """,
    # What a tool that takes long or changes something has done so far, saved
    # while it works, so it is never done twice after a restart.
    """
    CREATE TABLE IF NOT EXISTS agent_progress (
        session_id UUID NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
        call_id TEXT NOT NULL,
        data JSONB NOT NULL,
        PRIMARY KEY (session_id, call_id)
    )
    """,
    # The numbered sources of a session: [3] always means the same paper.
    """
    CREATE TABLE IF NOT EXISTS agent_sources (
        session_id UUID NOT NULL REFERENCES agent_sessions(id) ON DELETE CASCADE,
        n INT NOT NULL,
        key TEXT NOT NULL,
        data JSONB NOT NULL,
        PRIMARY KEY (session_id, n),
        UNIQUE (session_id, key)
    )
    """,
    # When it was found, so that going back in a chat takes it out again. Not
    # known for sources from before this column, which therefore stay.
    "ALTER TABLE agent_sources ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ",
    "ALTER TABLE agent_sources ALTER COLUMN created_at SET DEFAULT now()",
    # An article as it was before each change the agent made.
    """
    CREATE TABLE IF NOT EXISTS document_versions (
        id BIGSERIAL PRIMARY KEY,
        document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        user_id TEXT NOT NULL,
        title TEXT NOT NULL,
        sections JSONB NOT NULL,
        reason TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS document_versions_idx ON document_versions (document_id, id DESC)",
    """
    CREATE TABLE IF NOT EXISTS agent_usage (
        user_id TEXT NOT NULL,
        day DATE NOT NULL,
        tokens BIGINT NOT NULL,
        PRIMARY KEY (user_id, day)
    )
    """,
    # Outside services the user signed in to (harness/connectors.py).
    """
    CREATE TABLE IF NOT EXISTS connectors (
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        -- Sign-in and tokens, encrypted like model keys.
        secret BYTEA,
        tools JSONB NOT NULL DEFAULT '[]',
        instructions TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'signing_in',
        error TEXT,
        enabled BOOLEAN NOT NULL DEFAULT true,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (user_id, name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_settings (
        id INT PRIMARY KEY,
        value JSONB NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_memory (
        user_id TEXT PRIMARY KEY,
        notes JSONB NOT NULL DEFAULT '[]',
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
)


@dataclass
class Message:
    role: str
    content: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    id: int = 0

    @property
    def calls(self) -> list[dict]:
        return self.data.get("calls") or []


class Log:
    """The messages of one piece of work. This one lives in memory, for a
    helper agent; DbLog keeps a session in the database."""

    def __init__(self) -> None:
        self.messages: list[Message] = []

    async def add(self, role: str, content: str = "", data: dict | None = None) -> Message:
        message = Message(role, content, data or {}, len(self.messages) + 1)
        self.messages.append(message)
        return message

    async def refresh(self) -> None:
        """Pick up what others wrote meanwhile, such as the user."""

    async def mark(self, message: Message, **data) -> None:
        """Add a fact to a message that was already written."""
        message.data.update(data)


class DbLog(Log):
    def __init__(self, session_id: str, user_id: str) -> None:
        super().__init__()
        self.session_id, self.user_id = session_id, user_id
        self._reading = asyncio.Lock()

    async def add(self, role: str, content: str = "", data: dict | None = None) -> Message:
        message = await add_message(self.session_id, self.user_id, role, content, data)
        # A message the user sent in the meantime comes before this one.
        await self.refresh()
        return message

    async def refresh(self) -> None:
        async with self._reading:
            last = self.messages[-1].id if self.messages else 0
            rows = await fetch_all(
                """
                SELECT id, role, content, data FROM agent_messages
                 WHERE session_id = %s AND id > %s ORDER BY id
                """,
                self.session_id,
                last,
            )
            self.messages += [Message(r["role"], r["content"], r["data"], r["id"]) for r in rows]

    async def mark(self, message: Message, **data) -> None:
        await super().mark(message, **data)
        await execute(
            "UPDATE agent_messages SET data = data || %s::jsonb WHERE id = %s", jsonb(_clean(data)), message.id
        )


async def add_message(
    session_id: str, user_id: str, role: str, content: str = "", data: dict | None = None
) -> Message:
    # Postgres refuses the null character, which some PDFs and pages contain.
    content = content.replace("\x00", "")
    row = await fetch_one(
        """
        INSERT INTO agent_messages (session_id, user_id, role, content, data)
        VALUES (%s, %s, %s, %s, %s) RETURNING id
        """,
        session_id,
        user_id,
        role,
        content,
        jsonb(_clean(data or {})),
    )
    await execute("UPDATE agent_sessions SET updated_at = now() WHERE id = %s", session_id)
    return Message(role, content, data or {}, row["id"])


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


async def cut(session_id: str, message_id: int) -> None:
    """Take a message and everything after it out of a chat."""
    first = await fetch_one("SELECT created_at FROM agent_messages WHERE id = %s", message_id)
    for table in ("agent_requests", "agent_progress"):
        await execute(
            f"""
            DELETE FROM {table} WHERE session_id = %s AND call_id IN (
                SELECT c->>'id' FROM agent_messages m, jsonb_array_elements(COALESCE(m.data->'calls', '[]')) c
                 WHERE m.session_id = %s AND m.id >= %s)
            """,
            session_id, session_id, message_id,
        )
    await execute("DELETE FROM agent_sources WHERE session_id = %s AND created_at >= %s", session_id, first["created_at"])
    await execute("DELETE FROM agent_messages WHERE session_id = %s AND id >= %s", session_id, message_id)


async def copy_until(source: dict, message_id: int, title: str) -> str:
    """A new chat with everything of another one before a message."""
    old = str(source["id"])
    row = await fetch_one(
        """
        INSERT INTO agent_sessions (user_id, title, skills, picked, permission, effort)
        VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
        """,
        source["user_id"], title, jsonb(source["skills"]), source["picked"], source["permission"], source["effort"],
    )
    new = str(row["id"])
    first = await fetch_one("SELECT created_at FROM agent_messages WHERE id = %s", message_id)
    await execute(
        """
        INSERT INTO agent_messages (session_id, user_id, role, content, data, created_at)
        SELECT %s, user_id, role, content, data, created_at FROM agent_messages
         WHERE session_id = %s AND id < %s ORDER BY id
        """,
        new, old, message_id,
    )
    await execute(
        """
        INSERT INTO agent_sources (session_id, n, key, data, created_at)
        SELECT %s, n, key, data, created_at FROM agent_sources
         WHERE session_id = %s AND (created_at IS NULL OR created_at < %s)
        """,
        new, old, first["created_at"],
    )
    for table, columns in (("agent_requests", "call_id, kind, body, answer, created_at"), ("agent_progress", "call_id, data")):
        await execute(
            f"""
            INSERT INTO {table} (session_id, {columns}) SELECT %s, {columns} FROM {table}
             WHERE session_id = %s AND call_id IN (
                SELECT c->>'id' FROM agent_messages m, jsonb_array_elements(COALESCE(m.data->'calls', '[]')) c
                 WHERE m.session_id = %s)
            """,
            new, old, new,
        )
    # What was compacted stays compacted, with the numbers of the new messages.
    ids = await fetch_all(
        "SELECT session_id::text AS s, id FROM agent_messages WHERE session_id = ANY(%s::uuid[]) AND (session_id = %s OR id < %s) ORDER BY id",
        [old, new], new, message_id,
    )
    place = dict(zip([r["id"] for r in ids if r["s"] == old], [r["id"] for r in ids if r["s"] == new]))

    def here(upto: int) -> int:
        return max((n for o, n in place.items() if o <= upto), default=0)

    kept = [{**c, "upto": here(c["upto"]), "at": here(c["at"])} for c in source["compactions"] if c["upto"] < message_id]
    await update_session(
        new, compactions=kept, summary=kept[-1]["summary"] if kept else None, summary_upto=kept[-1]["upto"] if kept else 0,
        cleared_upto=here(min(source["cleared_upto"], message_id - 1)),
    )
    return new


async def get_session(session_id: str, user_id: str | None = None) -> dict | None:
    row = await fetch_one("SELECT * FROM agent_sessions WHERE id = %s", session_id)
    if row is None or (user_id is not None and row["user_id"] != user_id):
        return None
    return dict(row)


async def update_session(session_id: str, **values: Any) -> None:
    names = ", ".join(f"{name} = %s" for name in values)
    await execute(
        f"UPDATE agent_sessions SET {names}, updated_at = now() WHERE id = %s",
        *(jsonb(v) if isinstance(v, (list, dict)) else v for v in values.values()),
        session_id,
    )


# ------------------------------------------------------- asking the user


async def get_request(session_id: str, call_id: str) -> dict | None:
    return await fetch_one(
        "SELECT * FROM agent_requests WHERE session_id = %s AND call_id = %s", session_id, call_id
    )


async def ask(session_id: str, call_id: str, kind: str, body: dict) -> None:
    await execute(
        """
        INSERT INTO agent_requests (session_id, call_id, kind, body) VALUES (%s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        session_id,
        call_id,
        kind,
        jsonb(_clean(body)),
    )


async def answer(session_id: str, call_id: str, value: dict) -> bool:
    """False when it was answered before: the first answer stands."""
    row = await fetch_one(
        """
        UPDATE agent_requests SET answer = %s
         WHERE session_id = %s AND call_id = %s AND answer IS NULL RETURNING call_id
        """,
        jsonb(_clean(value)),
        session_id,
        call_id,
    )
    return row is not None


async def open_requests(session_id: str) -> list[dict]:
    return await fetch_all(
        """
        SELECT call_id, kind, body FROM agent_requests
         WHERE session_id = %s AND answer IS NULL ORDER BY created_at
        """,
        session_id,
    )


# ---------------------------------------------------------------- progress


async def get_progress(session_id: str, call_id: str) -> dict:
    row = await fetch_one(
        "SELECT data FROM agent_progress WHERE session_id = %s AND call_id = %s", session_id, call_id
    )
    return row["data"] if row else {}


async def set_progress(session_id: str, call_id: str, data: dict) -> None:
    await execute(
        """
        INSERT INTO agent_progress (session_id, call_id, data) VALUES (%s, %s, %s)
        ON CONFLICT (session_id, call_id) DO UPDATE SET data = EXCLUDED.data
        """,
        session_id,
        call_id,
        jsonb(_clean(data)),
    )


# ----------------------------------------------------------------- sources


async def sources(session_id: str) -> list[dict]:
    rows = await fetch_all(
        "SELECT n, data FROM agent_sources WHERE session_id = %s ORDER BY n", session_id
    )
    return [{"n": r["n"], **r["data"]} for r in rows]


async def add_source(session_id: str, key: str, data: dict) -> int:
    """The number of this source, the same one every time it turns up."""
    data = _clean({k: v for k, v in data.items() if v not in (None, "")})
    # Searches run side by side, so two may want the same next number.
    for _ in range(20):
        known = await fetch_one(
            """
            UPDATE agent_sources SET data = data || %s::jsonb
             WHERE session_id = %s AND key = %s RETURNING n
            """,
            jsonb(data),
            session_id,
            key,
        )
        if known:
            return known["n"]
        fresh = await fetch_one(
            """
            INSERT INTO agent_sources (session_id, n, key, data)
            SELECT %s, COALESCE(max(n), 0) + 1, %s, %s FROM agent_sources WHERE session_id = %s
            ON CONFLICT DO NOTHING RETURNING n
            """,
            session_id,
            key,
            jsonb(data),
            session_id,
        )
        if fresh:
            return fresh["n"]
    raise RuntimeError("could not number a source")


# ------------------------------------------------------------------ memory


async def memory(user_id: str) -> list[str]:
    row = await fetch_one("SELECT notes FROM agent_memory WHERE user_id = %s", user_id)
    return list(row["notes"]) if row else []


async def set_memory(user_id: str, notes: list[str]) -> None:
    await execute(
        """
        INSERT INTO agent_memory (user_id, notes) VALUES (%s, %s)
        ON CONFLICT (user_id) DO UPDATE SET notes = EXCLUDED.notes, updated_at = now()
        """,
        user_id,
        jsonb(_clean(notes)),
    )
