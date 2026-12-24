"""A model on the user's own computer, through a pretend browser tab."""

import asyncio
import json

import pytest

import billing
import db
from app_settings import forget as forget_settings
from config import get_settings
from harness import runner, store
from llm import bridge
from llm.chat import chat
from llm.client import ResolvedLlm, resolve_llm
from llm.trial import try_out
from tests.agent_kit import in_world, says
from tests.test_agent_routes import page, quiet


def laptop(user: str) -> ResolvedLlm:
    return ResolvedLlm(
        model="openai/qwen", api_key="local", api_base="http://localhost:11434/v1", mode="local", typed_address=True,
        on_laptop=True, user_id=user,
    )


def piece(delta: dict, finish: str | None = None) -> bytes:
    choice = {"index": 0, "delta": delta, "finish_reason": finish}
    return b"data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "q", "choices": [choice]}).encode() + b"\n\n"


async def tab(user: str, *answers, seen: list | None = None, browser: str = ""):
    """Answers each request with the pieces of one script."""
    queue = bridge.join(user, browser)
    try:
        for pieces in answers:
            ask = await queue.get()
            if seen is not None:
                seen.append(ask)
            if "url" in ask and "/api/" in ask["url"]:
                bridge.deliver(user, ask["id"], "error", "no")
                ask = await queue.get()
            if isinstance(pieces, str):
                bridge.deliver(user, ask["id"], "error", pieces)
                continue
            bridge.deliver(user, ask["id"], "head", {"status": 200, "type": "text/event-stream"})
            for p in pieces:
                bridge.deliver(user, ask["id"], "data", p)
            bridge.deliver(user, ask["id"], "end", None)
        await asyncio.sleep(20)
    finally:
        bridge.leave(user, queue)


def test_the_answer_comes_through_the_tab():
    async def go():
        seen, words = [], []

        async def on_text(t):
            words.append(t)

        open_tab = asyncio.create_task(tab("u1", [piece({"content": "Good "}), piece({"content": "morning."}, "stop"), b"data: [DONE]\n\n"], seen=seen))
        reply = await chat(laptop("u1"), [{"role": "user", "content": "hi"}], [], on_text=on_text)
        open_tab.cancel()
        assert reply.text == "Good morning." and "".join(words).strip() == "Good morning."
        assert seen[0]["url"] == "http://localhost:11434/v1/chat/completions" and json.loads(seen[0]["body"])["stream"] is True
        assert not bridge._asked and not bridge.deliver("u1", seen[0]["id"], "data", b"late")

    asyncio.run(go())


def test_a_silent_tab_is_given_up_and_a_new_one_takes_over(monkeypatch):
    monkeypatch.setattr(bridge, "_HEARD", 0.1)
    monkeypatch.setattr(bridge.BrowserTransport.__init__, "__defaults__", (0.1,))
    monkeypatch.setattr(bridge.browser_client, "__defaults__", (0.1,))
    monkeypatch.setattr("llm.chat._RETRY_DELAYS", (0, 0, 0))

    async def go():
        dead = bridge.join("u5", "firefox")
        ask = asyncio.create_task(chat(laptop("u5"), [{"role": "user", "content": "hi"}], []))
        with pytest.raises(bridge.Unreached):
            await ask
        assert not bridge.is_open("u5") and dead not in bridge._tabs.get("u5", [])
        # Reopened in the middle of an answer.
        monkeypatch.setattr(bridge, "_HEARD", 5)
        old = bridge.join("u5", "firefox")
        ask = asyncio.create_task(chat(laptop("u5"), [{"role": "user", "content": "hi"}], []))
        await old.get()
        new = asyncio.create_task(tab("u5", *[[piece({"content": "Back."}, "stop"), b"data: [DONE]\n\n"]] * 2, browser="firefox"))
        assert (await ask).text == "Back."
        new.cancel()

    asyncio.run(go())


def test_nobody_answers_for_somebody_else():
    async def go():
        queue = bridge.join("mine")
        ask = asyncio.create_task(chat(laptop("mine"), [{"role": "user", "content": "hi"}], []))
        sent = await queue.get()
        assert not bridge.deliver("theirs", sent["id"], "data", b"x")
        ask.cancel()
        with pytest.raises(asyncio.CancelledError):
            await ask
        assert (await asyncio.wait_for(queue.get(), 2)) == {"id": sent["id"], "cancel": True}
        bridge.leave("mine", queue)

    asyncio.run(go())


def test_what_the_user_is_told(monkeypatch):
    monkeypatch.setattr(bridge.BrowserTransport.__init__, "__defaults__", (0.05,))

    async def go():
        monkeypatch.setattr(bridge, "browser_client", lambda user, wait=0.05: bridge.httpx.AsyncClient(transport=bridge.BrowserTransport(user, 0.05), timeout=None))
        with pytest.raises(bridge.Unreached, match="no Fiberarticle tab"):
            await chat(laptop("u2"), [{"role": "user", "content": "hi"}], [])
        open_tab = asyncio.create_task(tab("u3", *["Ollama is not running."] * 4))
        await asyncio.sleep(0)
        with pytest.raises(bridge.Unreached, match="not running"):
            await chat(laptop("u3"), [{"role": "user", "content": "hi"}], [])
        open_tab.cancel()

    asyncio.run(go())


@pytest.mark.parametrize("url,yes", [
    ("http://localhost:11434/v1", True), ("http://127.0.0.1:1234/v1", True), ("http://[::1]:1/v1", True),
    ("https://models.example.com/v1", False), ("http://192.168.1.4:11434/v1", False), ("http://localhost.evil.com/v1", False), ("", False),
])
def test_which_addresses_are_this_computer(url, yes):
    assert bridge.on_this_computer(url) is yes


@in_world
async def test_a_chat_goes_on_when_the_tab_is_back(world):
    async with page(world) as client:
        world.script(says("Hello."))
        made = (await client.post("/sessions", json={"text": "hi"})).json()
        await quiet(made["id"])
        await store.add_message(made["id"], world.user, "user", "and now?")
        await store.update_session(made["id"], status="failed", error=bridge.NO_TAB)
        world.script(says("Back again."))
        await runner.go_on(world.user, bridge.NO_TAB)
        await quiet(made["id"])
        assert (await store.get_session(made["id"]))["status"] == "idle"


@in_world
async def test_the_owner_sets_model_limit_and_door(world):
    from fastapi import HTTPException

    from app_settings import AppSettings, save
    from security import get_agent_user_id
    import security

    forget_settings()
    await save(AppSettings(model="big", fast_model="small", context=64_000, sees=True, efforts=["low", "high"], daily_tokens=100))
    llm = await resolve_llm(world.user)
    assert (llm.model, llm.window, llm.sees, llm.levels) == ("openai/small", 64_000, True, ["low", "high"])
    from llm.client import resolve_for_agent
    assert (await resolve_for_agent(world.user)).model == "openai/big"
    assert not await runner.used_up(world.user, "fiberarticle_ai")
    await db.execute("INSERT INTO agent_usage (user_id, day, tokens) VALUES (%s, current_date, 100)", world.user)
    assert await runner.used_up(world.user, "fiberarticle_ai") and not await runner.used_up(world.user, "byok")

    async def somebody(_):
        return {"sub": world.user, "role": "user"}

    kept = security.get_current_claims
    security.get_current_claims = somebody
    try:
        # Open to every paid account, unless the owner closes it.
        assert await get_agent_user_id(None) == world.user
        await save(AppSettings(model="big", agent_closed=True))
        with pytest.raises(HTTPException) as no:
            await get_agent_user_id(None)
        assert no.value.status_code == 404
        await save(AppSettings(model="big"))
        await db.execute("UPDATE \"user\" SET access = 'locked' WHERE id = %s", world.user)
        billing.forget_access(world.user)
        with pytest.raises(HTTPException) as pay:
            await get_agent_user_id(None)
        assert pay.value.status_code == 402
    finally:
        security.get_current_claims = kept
        await db.execute("DELETE FROM app_settings")
        forget_settings()


@in_world
async def test_a_trial_tells_good_from_weak(world):
    world.script(says("", ("look_up_year", {"journal": "Nature"})), says("Nature was founded in 1871."), says("In 1869."))
    good = await try_out(world.llm)
    assert good.result == "full" and "works" in good.note
    assert (await try_out(world.llm)).result == "weak"


@in_world
async def test_a_full_machine_says_so(world):
    from fastapi import HTTPException

    from routers.agent import _room

    await _room(world.user)
    waiting = [asyncio.create_task(asyncio.sleep(60)) for _ in range(get_settings().agent_at_once)]
    runner._turns.update({f"other-{i}": task for i, task in enumerate(waiting)})
    try:
        with pytest.raises(HTTPException) as full:
            await _room(world.user)
        assert full.value.status_code == 429 and "busy" in full.value.detail
    finally:
        for i, task in enumerate(waiting):
            task.cancel()
            runner._turns.pop(f"other-{i}")
