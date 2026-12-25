"""Going back in a chat, taking it apart, and what it remembers when its older
part no longer fits into the model."""

import asyncio
import json

import db
from harness import files, runner, sandbox, store
from harness.context import _MADE, _WORDS
from llm.chat import Reply
from tests.agent_kit import in_world, says
from tests.test_agent_routes import page, quiet, upload


async def users(world, session=None):
    log = store.DbLog(session or world.session, world.user)
    await log.refresh()
    return [m for m in log.messages if m.role == "user"]


async def words(world, session=None):
    log = store.DbLog(session or world.session, world.user)
    await log.refresh()
    return [(m.role, m.content) for m in log.messages]


async def talk(world, client, *said):
    """A chat of plain questions and answers, over the real addresses."""
    world.script(*(says(f"Answer to {s}.", tokens_in=100, tokens_out=10) for s in said))
    world.session = (await client.post("/sessions", json={"text": said[0]})).json()["id"]
    await quiet(world.session)
    for s in said[1:]:
        assert (await client.post(f"/sessions/{world.session}/messages", json={"text": s})).status_code == 202
        await quiet(world.session)
    return world.session


async def news(session, after=0):
    from routers import agent

    return await agent._news(session, after)


# ------------------------------------------------------------ rewind and edit


@in_world
async def test_rewind_takes_out_the_message_and_all_after_it(world):
    async with page(world) as client:
        s = await talk(world, client, "one", "two", "three")
        _, two, _ = await users(world)
        got = await client.post(f"/sessions/{s}/messages/{two.id}/rewind")
        assert got.json() == {"text": "two", "files": []}
        assert await words(world) == [("user", "one"), ("assistant", "Answer to one.")]
        # Gone is gone, for a second click too.
        assert (await client.post(f"/sessions/{s}/messages/{two.id}/rewind")).status_code == 404
        script = world.script(says("Fresh."))
        await client.post(f"/sessions/{s}/messages", json={"text": "other"})
        await quiet(s)
        assert "two" not in json.dumps(script.seen) and (await words(world))[-1] == ("assistant", "Fresh.")


@in_world
async def test_a_page_that_was_away_learns_what_was_taken_out(world):
    async with page(world) as client:
        s = await talk(world, client, "one", "two")
        seen = (await news(s))["messages"][-1]["id"]
        one, two = await users(world)
        await client.post(f"/sessions/{s}/messages/{two.id}/rewind")
        world.script(says("New."))
        await client.post(f"/sessions/{s}/messages", json={"text": "later"})
        await quiet(s)
        late = await news(s, seen)
        assert one.id < late["kept"] < two.id and late["after"] == seen
        assert [m.get("text") for m in late["messages"]] == ["later", "New."]


@in_world
async def test_rewind_to_the_first_message_leaves_an_empty_chat_that_works(world):
    async with page(world) as client:
        s = await talk(world, client, "one", "two")
        await client.post(f"/sessions/{s}/messages/{(await users(world))[0].id}/rewind")
        assert await words(world) == []
        assert (await news(s))["messages"] == []
        world.script(says("Hi."))
        await client.post(f"/sessions/{s}/messages", json={"text": "again"})
        await quiet(s)
        assert await words(world) == [("user", "again"), ("assistant", "Hi.")]


@in_world
async def test_rewind_stops_the_agent_at_work(world):
    async with page(world) as client:
        s = await talk(world, client, "one")

        async def slow(_):
            await asyncio.sleep(30)

        world.script(slow)
        await client.post(f"/sessions/{s}/messages", json={"text": "two"})
        await asyncio.sleep(0.1)
        assert runner.is_working(s)
        await client.post(f"/sessions/{s}/messages/{(await users(world))[1].id}/rewind")
        session = await store.get_session(s)
        assert not runner.is_working(s) and session["status"] == "idle" and session["error"] is None
        assert await words(world) == [("user", "one"), ("assistant", "Answer to one.")]


@in_world
async def test_rewind_into_the_middle_of_a_turn_leaves_no_step_open(world):
    """A message sent while the agent works stands between a step and its
    result. Without an end the step would run again."""
    async with page(world) as client:
        await world.chat("start")
        await store.add_message(
            world.session, world.user, "assistant", "",
            {"calls": [{"id": "c1", "name": "calculate", "arguments": '{"expression": "1+1"}', "label": "Calculating"}]},
        )
        steer = await store.add_message(world.session, world.user, "user", "faster", {"steer": True})
        await store.add_message(world.session, world.user, "tool", "2", {"call_id": "c1", "name": "calculate"})
        await client.post(f"/sessions/{world.session}/messages/{steer.id}/rewind")
        log = await world.log()
        assert [m.role for m in log] == ["user", "assistant", "tool", "assistant"]
        assert log[2].data["stopped"] and log[2].data["call_id"] == "c1"


@in_world
async def test_open_questions_go_with_the_message_that_led_to_them(world):
    async with page(world) as client:
        question = {"questions": [{"topic": "Kind", "question": "Which?", "options": [{"label": "A", "about": ""}, {"label": "B", "about": ""}]}]}
        world.script(says("", ("ask_user", question)))
        await world.chat("do it")
        assert (await world.run())["status"] == "waiting"
        await client.post(f"/sessions/{world.session}/messages/{(await users(world))[0].id}/rewind")
        assert (await store.get_session(world.session))["status"] == "idle"
        assert await store.open_requests(world.session) == []


@in_world
async def test_sources_found_later_are_taken_out_and_older_ones_keep_their_number(world):
    async with page(world) as client:
        s = await talk(world, client, "one")
        await store.add_source(s, "a", {"title": "Early"})
        world.script(says("Two."))
        await client.post(f"/sessions/{s}/messages", json={"text": "two"})
        await quiet(s)
        await store.add_source(s, "b", {"title": "Late"})
        await store.add_source(s, "a", {"title": "Early", "year": 2020})
        await client.post(f"/sessions/{s}/messages/{(await users(world))[1].id}/rewind")
        assert [(x["n"], x["title"]) for x in await store.sources(s)] == [(1, "Early")]


@in_world
async def test_tokens_stay_counted_after_a_rewind(world):
    world.llm.mode = "fiberarticle_ai"
    async with page(world) as client:
        s = await talk(world, client, "one", "two")

        async def used():
            return (await db.fetch_one("SELECT tokens FROM agent_usage WHERE user_id = %s", world.user))["tokens"]

        assert await used() == 220
        await client.post(f"/sessions/{s}/messages/{(await users(world))[0].id}/rewind")
        assert await used() == 220
        world.script(says("x", tokens_in=100, tokens_out=10))
        await client.post(f"/sessions/{s}/messages", json={"text": "three"})
        await quiet(s)
        assert await used() == 330
        made = (await client.post(f"/sessions/{s}/messages/{(await users(world))[0].id}/fork")).json()["id"]
        world.script(says("y", tokens_in=100, tokens_out=10))
        await client.post(f"/sessions/{made}/messages", json={"text": "four"})
        await quiet(made)
        assert await used() == 440


@in_world
async def test_edit_sends_the_new_words_with_the_same_files(world):
    async with page(world) as client:
        file = await upload(client, "notes.txt", b"The sky is green in this file.")
        await files.start_reading(file)
        world.script(says("First."), says("Second."), says("Third."))
        s = world.session = (await client.post("/sessions", json={"text": "read it", "file_ids": [file]})).json()["id"]
        await quiet(s)
        await client.post(f"/sessions/{s}/messages", json={"text": "and more"})
        await quiet(s)
        first = (await users(world))[0]
        script = world.script(says("Changed."))
        assert (await client.post(f"/sessions/{s}/messages/{first.id}/edit", json={"text": "read it well"})).status_code == 202
        await quiet(s)
        assert await words(world) == [("user", "read it well"), ("assistant", "Changed.")]
        assert (await users(world))[0].data["files"][0]["id"] == file
        assert "green in this file" in json.dumps(script.seen[0]) and "and more" not in json.dumps(script.seen[0])


@in_world
async def test_an_edit_that_is_refused_changes_nothing(world):
    async with page(world) as client:
        s = await talk(world, client, "one", "two")
        before = await words(world)
        one = (await users(world))[0]
        assert (await client.post(f"/sessions/{s}/messages/{one.id}/edit", json={"text": "  "})).status_code == 422
        world.monkeypatch.setattr(runner, "crowded", lambda: True)
        assert (await client.post(f"/sessions/{s}/messages/{one.id}/edit", json={"text": "new"})).status_code == 429
        assert await words(world) == before


@in_world
async def test_nobody_else_can_touch_a_message(world):
    async with page(world) as client:
        s = await talk(world, client, "one")
        one, answer = (await world.log())[:2]
        async with page(world, user="somebody") as other:
            for what, body in (("rewind", None), ("fork", None), ("edit", {"text": "x"})):
                assert (await other.post(f"/sessions/{s}/messages/{one.id}/{what}", json=body)).status_code == 404
        async with page(world) as client:
            # Nor can an answer be edited, or a message of another chat.
            assert (await client.post(f"/sessions/{s}/messages/{answer.id}/rewind")).status_code == 404
            row = await db.fetch_one("INSERT INTO agent_sessions (user_id) VALUES (%s) RETURNING id", world.user)
            assert (await client.post(f"/sessions/{row['id']}/messages/{one.id}/rewind")).status_code == 404
        assert len(await words(world)) == 2


# ----------------------------------------------------------------------- fork


@in_world
async def test_a_fork_knows_the_past_and_leaves_the_first_chat_alone(world):
    async with page(world) as client:
        file = await upload(client, "notes.txt", b"Remember the number 4711.")
        await files.start_reading(file)
        world.script(says("First."), says("Second."))
        s = world.session = (await client.post("/sessions", json={"text": "one", "file_ids": [file]})).json()["id"]
        await quiet(s)
        await store.add_source(s, "a", {"title": "Early"})
        sandbox.write_text(s, "out/table.csv", "a,b\n1,2\n")
        await client.post(f"/sessions/{s}/messages", json={"text": "two"})
        await quiet(s)
        before = await words(world)
        made = (await client.post(f"/sessions/{s}/messages/{(await users(world))[1].id}/fork")).json()
        assert made["text"] == "two" and made["id"] != s
        assert await words(world) == before
        assert await words(world, made["id"]) == [("user", "one"), ("assistant", "First.")]
        assert (await store.get_session(made["id"]))["title"].endswith("(fork)")
        assert [x["title"] for x in await store.sources(made["id"])] == ["Early"]
        # Each chat has files of its own: the first one can be deleted.
        copied = (await users(world, made["id"]))[0].data["files"][0]["id"]
        assert copied != file
        assert (await client.delete(f"/sessions/{s}")).status_code == 204
        assert not files.folder(file).exists() and files.folder(copied).exists()
        assert sandbox.read_bytes(made["id"], "out/table.csv", 100) == b"a,b\n1,2\n"
        script = world.script(says("Yes."))
        await client.post(f"/sessions/{made['id']}/messages", json={"text": "which number?"})
        await quiet(made["id"])
        assert "4711" in json.dumps(script.seen[0]) and "First." in json.dumps(script.seen[0])
        await client.delete(f"/sessions/{made['id']}")
        assert not sandbox.workspace(made["id"]).exists()


@in_world
async def test_a_fork_of_a_message_with_files_brings_them_along(world):
    async with page(world) as client:
        s = await talk(world, client, "one")
        file = await upload(client, "a.txt", b"Alpha is the word here.")
        await files.start_reading(file)
        world.script(says("Two."), says("Sent."))
        await client.post(f"/sessions/{s}/messages", json={"text": "look", "file_ids": [file]})
        await quiet(s)
        made = (await client.post(f"/sessions/{s}/messages/{(await users(world))[1].id}/fork")).json()
        (ref,) = made["files"]
        assert ref["id"] != file and ref["name"] == "a.txt"
        sent = await client.post(f"/sessions/{made['id']}/messages", json={"text": made["text"], "file_ids": [ref["id"]]})
        assert sent.status_code == 202, sent.text
        await quiet(made["id"])
        assert (await words(world, made["id"]))[-1] == ("assistant", "Sent.")


@in_world
async def test_a_fork_while_the_agent_works_does_not_disturb_it(world):
    async with page(world) as client:
        s = await talk(world, client, "one")
        go = asyncio.Event()

        async def slow(_):
            await go.wait()
            return says("Done.")

        world.script(slow)
        await client.post(f"/sessions/{s}/messages", json={"text": "two"})
        await asyncio.sleep(0.1)
        made = (await client.post(f"/sessions/{s}/messages/{(await users(world))[1].id}/fork")).json()["id"]
        assert runner.is_working(s) and (await store.get_session(made))["status"] == "idle"
        go.set()
        await quiet(s)
        assert (await words(world))[-1] == ("assistant", "Done.")


@in_world
async def test_a_temporary_chat_cannot_be_forked(world):
    async with page(world) as client:
        s = await talk(world, client, "one")
        await store.update_session(s, temporary=True)
        assert (await client.post(f"/sessions/{s}/messages/{(await users(world))[0].id}/fork")).status_code == 409


# ----------------------------------------------------------------- compacting

LONG = "The study of retinal photographs went on for many pages. " * 200


def notes(text="GOAL: a review of eye screening.", **more):
    return says(text, tokens_in=5000, tokens_out=300, **more)


async def fill(world, turns, text=LONG):
    """Past turns, written straight into the chat."""
    for i in range(turns):
        await store.add_message(world.session, world.user, "user", f"Question number {i}: keep the colour teal-{i}.")
        await store.add_message(
            world.session, world.user, "assistant", "",
            {"calls": [{"id": f"k{i}", "name": "create_article", "arguments": "{}", "label": "Writing the article"}]},
        )
        await store.add_message(
            world.session, world.user, "tool", text,
            {"call_id": f"k{i}", "name": "create_article", "show": {"document_id": f"doc-{i}", "title": f"Article {i}"}},
        )
        await store.add_message(world.session, world.user, "assistant", f"Here is answer {i}. {text}", {"calls": []})


@in_world
async def test_a_full_chat_is_compacted_and_nothing_of_the_user_is_lost(world):
    world.llm.window = 60_000
    async with page(world) as client:
        await world.chat("The very first wish: write everything in British English.")
        await store.add_message(world.session, world.user, "assistant", "Understood.", {"calls": []})
        await fill(world, 8)
        events = []
        live = runner.hub(world.session)
        world.monkeypatch.setattr(live, "send", lambda e: events.append(e))
        script = world.script(notes(), says("I go on."))
        await world.say("And now the last question.")
        assert await world.answer() == "I go on."
        session = await store.get_session(world.session)
        (entry,) = session["compactions"]
        summary = session["summary"]
        assert entry["before"] > entry["after"] * 1.5 and entry["summary"] == summary
        # The summary of the model, and under it what is copied.
        assert summary.startswith("GOAL: a review") and _WORDS in summary and _MADE in summary
        assert "The very first wish: write everything in British English." in summary
        assert "keep the colour teal-3" in summary and "document_id doc-3" in summary
        # The model gets the notes, the newest turns as they were, and the question.
        shown = json.dumps(script.seen[-1])
        assert "British English" in shown and "And now the last question." in shown and "Here is answer 7" in shown
        assert "Here is answer 0" not in shown
        # Every message is still there for the user.
        assert len([m for m in await world.log() if m.role == "user"]) == 10
        assert [e["on"] for e in events if e["type"] == "compacting"] == [True, False]
        told = await news(world.session)
        assert told["compactions"] == [{k: entry[k] for k in ("at", "time", "before", "after")}]
        got = await client.get(f"/sessions/{world.session}/compactions/{entry['at']}")
        assert got.json()["summary"] == summary
        # The notes cost tokens too.
        assert session["tokens_in"] >= 5000


@in_world
async def test_compacting_again_builds_on_the_notes_before(world):
    world.llm.window = 60_000
    await world.chat("First wish: always metric units.")
    await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
    await fill(world, 8)
    world.script(notes("GOAL: first notes, fact A."), says("One."))
    await world.say("go on")
    await fill(world, 8)
    script = world.script(notes("GOAL: second notes, fact A and B."), says("Two."))
    await world.say("and on")
    session = await store.get_session(world.session)
    assert len(session["compactions"]) == 2
    asked = script.seen[0][1]["content"]
    assert asked.startswith("[Notes from before]\nGOAL: first notes, fact A.")
    # The copied part is made anew each time, not told again by the model.
    assert "WHAT THE USER WROTE" not in asked
    assert session["summary"].count("WHAT THE USER WROTE") == 1 and "always metric units" in session["summary"]


@in_world
async def test_a_very_long_past_is_read_in_pieces_and_none_is_skipped(world):
    world.llm.window = 30_000
    await world.chat("Begin.")
    await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
    await fill(world, 14)
    seen = []

    def write(messages):
        seen.append(messages[1]["content"])
        return notes(f"GOAL: notes {len(seen)}.")

    world.script(*([write] * 12))
    world.monkeypatch.setattr("harness.engine.chat", _answers("Fine."))
    await world.say("go on")
    everything = "\n".join(seen)
    assert len(seen) > 1 and all(f"Question number {i}:" in everything for i in range(10))
    assert "[Notes from before]\nGOAL: notes 1." in seen[1]


def _answers(text):
    async def chat(*_, **__) -> Reply:
        return says(text)

    return chat


@in_world
async def test_the_chat_goes_on_when_the_notes_cannot_be_written(world):
    world.llm.window = 60_000
    await world.chat("Wish: teal.")
    await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
    await fill(world, 8)
    world.monkeypatch.setattr("harness.engine.chat", _answers("Still here."))

    async def broken(*_, **__):
        raise RuntimeError("busy")

    world.monkeypatch.setattr("harness.context.chat", broken)
    await world.say("go on")
    session = await store.get_session(world.session)
    assert await world.answer() == "Still here." and session["status"] == "idle"
    assert "Wish: teal." in session["summary"] and "Question number 0" in session["summary"]


@in_world
async def test_a_large_window_is_used_almost_to_its_end(world):
    """A million tokens: what the provider counted decides, not our guess."""
    world.llm.window = 1_000_000
    await world.chat("Begin.")
    await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
    await fill(world, 30, LONG * 8)
    guess = 30 * 2 * len(LONG * 8) / 3.4
    assert 1_300_000 < guess < 1_700_000
    # The provider says it was 600,000: there is room, nothing happens.
    async def filled(tokens):
        last = [m for m in await world.log() if m.role == "assistant"][-1]
        await db.execute(
            "UPDATE agent_messages SET data = data || jsonb_build_object('tokens', jsonb_build_array(%s::int, 10)) WHERE id = %s", tokens, last.id
        )

    await filled(600_000)
    world.script(says("Room left."))
    await world.say("next")
    session = await store.get_session(world.session)
    assert session["compactions"] == [] and session["cleared_upto"] == 0
    # At 940,000 it is full. Old results of tools go first; that makes room.
    await filled(940_000)
    world.script(says("Lighter."))
    await world.say("and next")
    session = await store.get_session(world.session)
    assert session["cleared_upto"] > 0 and session["compactions"] == [] and await world.answer() == "Lighter."
    # Full again, and nothing left to leave out: now it is compacted.
    await filled(940_000)
    world.script(*[notes()] * 3, says("On we go."))
    world.monkeypatch.setattr("harness.engine.chat", _answers("On we go."))
    await world.say("and on")
    session = await store.get_session(world.session)
    (entry,) = session["compactions"]
    assert entry["before"] > 900_000 and entry["after"] < 200_000 and await world.answer() == "On we go."


@in_world
async def test_with_our_own_model_a_chat_is_compacted_at_200000(world):
    """It holds a million, but every step would send all of it on our bill."""
    world.llm.window, world.llm.mode = 1_000_000, "fiberarticle_ai"
    await world.chat("Begin.")
    await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
    await fill(world, 30, LONG)

    async def filled(tokens):
        last = [m for m in await world.log() if m.role == "assistant"][-1]
        await db.execute(
            "UPDATE agent_messages SET data = data || jsonb_build_object('tokens', jsonb_build_array(%s::int, 10)) WHERE id = %s", tokens, last.id
        )

    await filled(160_000)
    world.script(says("Room left."))
    await world.say("next")
    session = await store.get_session(world.session)
    assert session["compactions"] == [] and session["cleared_upto"] == 0
    # Close to it, old results of tools go first.
    await filled(185_000)
    world.script(says("Lighter."))
    await world.say("and next")
    session = await store.get_session(world.session)
    assert session["cleared_upto"] > 0 and session["compactions"] == []
    await filled(205_000)
    world.script(*[notes()] * 3)
    world.monkeypatch.setattr("harness.engine.chat", _answers("On we go."))
    await world.say("and on")
    session = await store.get_session(world.session)
    (entry,) = session["compactions"]
    assert 200_000 < entry["before"] < 215_000 and entry["after"] < 100_000 and await world.answer() == "On we go."


def test_what_a_chat_may_grow_to():
    from harness.context import holds
    from llm.client import ResolvedLlm

    def model(mode, window):
        return ResolvedLlm("openai/x", None, None, mode, window=window)

    assert holds(model("fiberarticle_ai", 1_000_000)) == 200_000
    assert holds(model("fiberarticle_ai", 64_000)) == 64_000
    assert holds(model("byok", 1_000_000)) == 1_000_000


@in_world
async def test_both_numbers_are_measured_alike(world):
    """A provider that counts far less than we guess: still, after is less than before."""
    world.llm.window = 60_000
    await world.chat("Begin.")
    await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
    await fill(world, 16)
    last = (await world.log())[-1]
    await db.execute("UPDATE agent_messages SET data = data || '{\"tokens\": [42000, 10]}' WHERE id = %s", last.id)
    world.script(*[notes()] * 4)
    world.monkeypatch.setattr("harness.engine.chat", _answers("Fine."))
    await world.say("go on")
    session = await store.get_session(world.session)
    for entry in session["compactions"]:
        assert entry["after"] < entry["before"]


@in_world
async def test_rewind_to_before_a_compaction_brings_the_whole_past_back(world):
    world.llm.window = 60_000
    async with page(world) as client:
        await world.chat("Begin.")
        await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
        await fill(world, 8)
        world.script(notes(), says("After."))
        await world.say("last one")
        session = await store.get_session(world.session)
        said = await users(world)
        # A message behind the compacted part: the notes still hold.
        await client.post(f"/sessions/{world.session}/messages/{said[-1].id}/rewind")
        assert len((await store.get_session(world.session))["compactions"]) == 1
        # One inside it: the notes tell of things that are gone now.
        third = next(m for m in said if "number 2:" in m.content)
        assert third.id < session["summary_upto"]
        await client.post(f"/sessions/{world.session}/messages/{third.id}/rewind")
        session = await store.get_session(world.session)
        assert session["compactions"] == [] and session["summary"] is None and session["summary_upto"] == 0
        script = world.script(says("Whole."))
        await world.say("go")
        shown = json.dumps(script.seen[0])
        assert "Here is answer 1" in shown and "number 2:" not in shown


@in_world
async def test_a_fork_of_a_compacted_chat_keeps_its_notes(world):
    world.llm.window = 60_000
    async with page(world) as client:
        await world.chat("Begin.")
        await store.add_message(world.session, world.user, "assistant", "Yes.", {"calls": []})
        await fill(world, 8)
        world.script(notes(), says("After."))
        await world.say("last one")
        first = await store.get_session(world.session)
        made = (await client.post(f"/sessions/{world.session}/messages/{(await users(world))[-1].id}/fork")).json()["id"]
        copy = await store.get_session(made)
        assert copy["summary"] == first["summary"] and copy["summary_upto"] != first["summary_upto"]
        ids = [r["id"] for r in await db.fetch_all("SELECT id FROM agent_messages WHERE session_id = %s ORDER BY id", made)]
        assert ids[0] <= copy["summary_upto"] < ids[-1]
        script = world.script(says("Copy."))
        await client.post(f"/sessions/{made}/messages", json={"text": "hello copy"})
        await quiet(made)
        shown = json.dumps(script.seen[-1])
        assert "GOAL: a review" in shown and "hello copy" in shown and "Here is answer 0" not in shown
