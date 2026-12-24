"""The agent's addresses, as the page uses them."""

import asyncio
import json

import httpx
from fastapi import FastAPI

import db
from harness import files, runner, store
from routers import agent
from security import get_agent_user_id
from tests.agent_kit import in_world, says


def page(world, user=None) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(agent.router)
    if user is not False:
        app.dependency_overrides[get_agent_user_id] = lambda: user or world.user

    async def resolve(_):
        return world.llm

    world.monkeypatch.setattr(agent, "resolve_for_agent", resolve)
    world.monkeypatch.setattr(agent, "schedule_title", lambda *_: None)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/v1/agent")


async def quiet(session_id):
    task = runner._turns.get(session_id)
    if task:
        await asyncio.wait([task], timeout=10)


async def upload(client, name, data, kind=""):
    made = (await client.post("/files", json={"name": name, "size": len(data), "type": kind})).json()
    half = len(data) // 2
    for start, end in ((0, half), (half, len(data))):
        answer = await client.put(f"/files/{made['id']}?offset={start}", content=data[start:end])
        assert answer.status_code == 200, answer.text
    return made["id"]


@in_world
async def test_a_chat_from_the_first_message_to_the_last(world):
    async with page(world) as client:
        world.script(says("Hello."), says("Again."))
        made = (await client.post("/sessions", json={"text": "hi there"})).json()
        await quiet(made["id"])
        assert (await client.post(f"/sessions/{made['id']}/messages", json={"text": "more"})).status_code == 202
        await quiet(made["id"])
        (listed,) = (await client.get("/sessions")).json()
        assert listed["status"] == "idle" and listed["title"] == "hi there"
        assert len((await client.get("/sessions?q=again")).json()) == 1 and (await client.get("/sessions?q=zebra")).json() == []
        changed = await client.patch(f"/sessions/{made['id']}", json={"title": "Eyes", "pinned": True, "permission": "auto"})
        assert changed.json()["title"] == "Eyes" and changed.json()["permission"] == "auto"
        assert (await client.post("/sessions", json={"text": "  "})).status_code == 422
        assert (await client.delete(f"/sessions/{made['id']}")).status_code == 204
        assert (await client.patch(f"/sessions/{made['id']}", json={"pinned": True})).status_code == 404


@in_world
async def test_nobody_reaches_anothers_chat_or_files(world):
    async with page(world) as mine:
        world.script(says("Hello."))
        made = (await mine.post("/sessions", json={"text": "hi"})).json()
        await quiet(made["id"])
        file_id = await upload(mine, "a.txt", b"some words here")
    async with page(world, "someone-else") as other:
        s, f = f"/sessions/{made['id']}", f"/files/{file_id}"
        calls = [
            other.get(f"{s}/stream"), other.post(f"{s}/messages", json={"text": "x"}), other.patch(s, json={"pinned": True}),
            other.delete(s), other.post(f"{s}/stop"), other.post(f"{s}/again"), other.post(f"{s}/answer", json={"call_id": "x", "allow": True}),
            other.get(f), other.get(f"{f}/content"), other.put(f"{f}?offset=0", content=b"x"), other.delete(f), other.get("/sessions/not-an-id/stream"),
        ]
        for call in calls:
            assert (await call).status_code == 404
        # Attaching a file by its id does not work either.
        assert (await other.post("/sessions", json={"text": "x", "file_ids": [file_id]})).status_code == 409
        assert (await other.get("/sessions")).json() == [] or all(x["id"] != made["id"] for x in (await other.get("/sessions")).json())
    async with page(world, False) as stranger:
        assert (await stranger.get("/sessions")).status_code == 401


@in_world
async def test_the_page_can_come_and_go(world):
    gate = asyncio.Event()

    async def slow(messages):
        await gate.wait()
        return says("Finished.", thoughts="Thinking about it")

    async with page(world) as client:
        world.script(lambda m: slow(m))
        made = (await client.post("/sessions", json={"text": "hi"})).json()
        await asyncio.sleep(0.1)
        response = await agent.stream(made["id"], None, 0, world.user)
        frames = response.body_iterator

        async def following(kind):
            async for frame in frames:
                if frame.startswith("data:"):
                    event = json.loads(frame[5:])
                    if event["type"] == kind:
                        return event

        first = await following("messages")
        assert first["session"]["status"] == "working" and first["messages"][0]["text"] == "hi"
        gate.set()
        while True:
            event = await asyncio.wait_for(following("messages"), 5)
            if event["session"]["status"] == "idle":
                break
        await frames.aclose()
        assert not runner.hub(made["id"]).readers
        # Opened later, it holds everything.
        again = (await agent.stream(made["id"], None, 0, world.user)).body_iterator
        whole = json.loads((await anext(again))[5:])
        assert [m["text"] for m in whole["messages"]] == ["hi", "Finished."] and whole["messages"][1]["thoughts"] == "Thinking about it"
        await again.aclose()


@in_world
async def test_questions_are_answered_through_the_page(world):
    async with page(world) as client:
        world.script(says("", ("ask_user", {"questions": [{"topic": "Years", "question": "Which years?", "options": [{"label": "New"}, {"label": "All"}]}]})), says("Ok."))
        made = (await client.post("/sessions", json={"text": "review"})).json()
        await quiet(made["id"])
        (request,) = (await agent._news(made["id"], 0))["requests"]
        body = {"call_id": request["call_id"], "answers": [{"picked": ["New"], "text": ""}]}
        assert (await client.post(f"/sessions/{made['id']}/answer", json=body)).status_code == 200
        await quiet(made["id"])
        assert (await client.post(f"/sessions/{made['id']}/answer", json=body)).status_code == 409
        assert (await store.get_session(made["id"]))["status"] == "idle"


@in_world
async def test_files_in_pieces_reach_the_model(world):
    async with page(world) as client:
        file_id = await upload(client, "../../notes.txt", b"The answer is forty two. " * 20)
        await files.ready([file_id], world.user)
        got = (await client.get(f"/files/{file_id}")).json()
        assert got["name"] == "notes.txt" and got["status"] == "ready"
        assert (await client.put(f"/files/{file_id}?offset=0", content=b"x")).json()["status"] == "ready"
        script = world.script(says("42."))
        made = (await client.post("/sessions", json={"text": "What is the answer?", "file_ids": [file_id]})).json()
        await quiet(made["id"])
        content = script.seen[0][-1]["content"]
        assert "forty two" in content[0]["text"] and content[-1]["text"] == "What is the answer?"
        assert (await client.get(f"/files/{file_id}/content")).content.startswith(b"The answer")
        assert (await client.delete(f"/files/{file_id}")).status_code == 409
        place = files.folder(file_id)
        assert place.exists()
        await client.delete(f"/sessions/{made['id']}")
        assert not place.exists() and await db.fetch_one("SELECT 1 FROM agent_files WHERE id = %s", file_id) is None


@in_world
async def test_uploads_that_go_wrong(world):
    async with page(world) as client:
        assert (await client.post("/files", json={"name": "a.pdf", "size": 10**10})).status_code == 413
        made = (await client.post("/files", json={"name": "a.txt", "size": 10})).json()
        assert json.loads((await client.put(f"/files/{made['id']}?offset=5", content=b"x")).json()["detail"]) == {"received": 0}
        assert (await client.put(f"/files/{made['id']}?offset=0", content=b"x" * 11)).status_code == 413
        assert (await client.post("/sessions", json={"text": "x", "file_ids": [made["id"]]})).status_code == 409
        assert (await client.post("/sessions", json={"text": "x", "file_ids": ["a"] * 31})).status_code == 422
        assert (await client.get("/sessions")).json() == []
        broken = await upload(client, "a.pdf", b"%PDF-1.7 broken")
        (row,) = await files.ready([broken], world.user)
        assert row["status"] == "failed" and "damaged" in row["error"]
        world.monkeypatch.setattr(files, "_KEEP_FREE", 10**15)
        assert (await client.post("/files", json={"name": "b.txt", "size": 10})).status_code == 507
        world.monkeypatch.setattr(files, "_KEEP_FREE", 0)
        html = await upload(client, "page.html", b"<script>alert(1)</script> hello there")
        assert (await client.get(f"/files/{html}/content")).headers["content-type"] == "application/octet-stream"
        assert (await client.delete(f"/files/{html}")).status_code == 204
        assert (await client.post("/speech", content=b"x")).status_code == 422


@in_world
async def test_only_three_chats_work_at_once(world):
    gate = asyncio.Event()

    async def slow(messages):
        await gate.wait()
        return says("ok")

    async with page(world) as client:
        world.script(*[lambda m: slow(m)] * 4)
        for _ in range(3):
            assert (await client.post("/sessions", json={"text": "hi"})).status_code == 201
            await asyncio.sleep(0.05)
        assert (await client.post("/sessions", json={"text": "hi"})).status_code == 429
        gate.set()


@in_world
async def test_a_temporary_chat_leaves_nothing(world):
    await store.set_memory(world.user, ["Studies nursing"])
    async with page(world) as client:
        script = world.script(says("Hello."))
        made = (await client.post("/sessions", json={"text": "a secret thought", "temporary": True})).json()
        await quiet(made["id"])
        assert made["title"] == "Temporary chat" and (await client.get("/sessions")).json() == []
        assert "Studies nursing" not in script.seen[0][0]["content"] and "remember" not in script.tools[0]
        await db.execute("UPDATE agent_sessions SET updated_at = now() - interval '2 days' WHERE id = %s", made["id"])
        await runner.clear_temporary()
        assert await db.fetch_one("SELECT 1 FROM agent_messages WHERE session_id = %s", made["id"]) is None


@in_world
async def test_the_context_panel_adds_up(world):
    async with page(world) as client:
        world.script(says("Hello there. " * 50))
        made = (await client.post("/sessions", json={"text": "hi " * 500})).json()
        await quiet(made["id"])
        got = (await client.get(f"/sessions/{made['id']}/context")).json()
        assert got["window"] == 128_000 and got["used"] == sum(got["parts"].values())
        assert got["parts"]["tools"] > 1000 and got["parts"]["messages"] > 500 and got["parts"]["files"] == 0


@in_world
async def test_only_levels_the_model_has_are_used(world):
    async with page(world) as client:
        world.llm.levels = ["low", "high"]
        world.script(lambda m: says(str(world.llm.effort)), lambda m: says(str(world.llm.effort)), lambda m: says(str(world.llm.effort)))
        made = (await client.post("/sessions", json={"text": "hi", "effort": "high"})).json()
        await quiet(made["id"])
        for level in ("max", "auto"):
            await client.patch(f"/sessions/{made['id']}", json={"effort": level})
            await client.post(f"/sessions/{made['id']}/messages", json={"text": "again"})
            await quiet(made["id"])
        assert (await client.patch(f"/sessions/{made['id']}", json={"effort": "ultra"})).status_code == 422
        world.session = made["id"]
        assert [m.content for m in await world.log() if m.role == "assistant"] == ["high", "None", "None"]


@in_world
async def test_a_table_filled_from_papers_can_be_opened_and_saved(world):
    rows = [{"paper_id": "p1", "title": "Eyes, a study", "year": 2024, "cells": {"n": {"value": "120", "quote": "We asked 120 people"}}}]
    made = await db.fetch_one(
        "INSERT INTO extractions (user_id, name, columns, paper_ids, rows, status) VALUES (%s, 'My table', %s, %s, %s, 'ready') RETURNING id",
        world.user, db.jsonb([{"name": "n", "description": "How many people"}]), db.jsonb(["p1"]), db.jsonb(rows),
    )
    async with page(world) as client:
        got = (await client.get(f"/tables/{made['id']}")).json()
        assert got["name"] == "My table" and got["rows"] == rows
        page_ = (await client.get(f"/tables/{made['id']}/csv")).text.splitlines()
        assert page_ == ["Paper,Year,n,n (source quote)", '"Eyes, a study",2024,120,We asked 120 people']
        assert (await client.get("/tables/nothing")).status_code == 404
    async with page(world, "someone-else") as other:
        assert (await other.get(f"/tables/{made['id']}")).status_code == 404
        assert (await other.get(f"/tables/{made['id']}/csv")).status_code == 404
