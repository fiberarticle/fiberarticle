"""The loop, against a model that makes every mistake models make."""

import asyncio
import json

import litellm
from pydantic import BaseModel

import db
from harness import runner, store
from harness.tools import TOOLS
from harness.tools.base import Result, Tool, ToolError
from llm.chat import CannotSee, ContextTooLong
from tests.agent_kit import in_world, says


class Words(BaseModel):
    text: str = ""


def fake(world, name, run, **options):
    async def call(ctx, a):
        result = run(ctx, a)
        return await result if asyncio.iscoroutine(result) else result

    tool = Tool(name, "A test tool.", Words, call, lambda a: f"{name} {a.text}".strip(), **options)
    world.monkeypatch.setitem(TOOLS, name, tool)
    return tool


def well_formed(messages):
    """What every provider insists on: each call followed by its result."""
    waiting = []
    for m in messages:
        if m["role"] == "tool":
            assert m["tool_call_id"] in waiting
            waiting.remove(m["tool_call_id"])
        else:
            assert not waiting, "a call without its result"
        for call in m.get("tool_calls") or []:
            json.loads(call["function"]["arguments"])
            waiting.append(call["id"])
    assert not waiting


@in_world
async def test_a_plain_answer(world):
    world.script(says("Hello."))
    await world.chat("hi")
    session = await world.run()
    assert session["status"] == "idle" and await world.answer() == "Hello."


@in_world
async def test_tools_run_and_their_results_come_back(world):
    fake(world, "look", lambda ctx, a: f"saw {a.text}")
    script = world.script(says("", ("look", {"text": "a"}), ("look", {"text": "b"})), says("Done."))
    await world.chat("look")
    await world.run()
    assert [m["content"] for m in script.seen[1] if m["role"] == "tool"] == ["saw a", "saw b"]
    for messages in script.seen:
        well_formed(messages)


@in_world
async def test_reading_runs_together_and_changes_one_by_one(world):
    running, most = 0, {"read": 0, "change": 0}

    def work(kind):
        async def run(ctx, a):
            nonlocal running
            running += 1
            most[kind] = max(most[kind], running)
            await asyncio.sleep(0.05)
            running -= 1
            return "ok"

        return run

    fake(world, "read", work("read"))
    fake(world, "change", work("change"), changes=True)
    world.script(
        says("", *[("read", {"text": str(i)}) for i in range(3)], *[("change", {"text": str(i)}) for i in range(3)])
    )
    await world.chat("go")
    await world.run()
    assert most == {"read": 3, "change": 1}


@in_world
async def test_every_wrong_call_gets_a_useful_answer(world):
    fake(world, "look", lambda ctx, a: "saw it")

    def broken(ctx, a):
        raise RuntimeError("secret inner detail")

    def refuses(ctx, a):
        raise ToolError("Take the other door.")

    fake(world, "broken", broken)
    fake(world, "refuses", refuses)
    script = world.script(
        says(
            "",
            ("no_such_tool", {}),
            ("look", "{not json"),
            ("look", {"text": ["wrong type"]}),
            ("broken", {}),
            ("refuses", {}),
            ("functions.Look", '{"text": "fine",}'),
        ),
        says("Done."),
    )
    await world.chat("go")
    await world.run()
    got = [m["content"] for m in script.seen[1] if m["role"] == "tool"]
    assert "no tool called no_such_tool" in got[0] and "look" in got[0]
    assert "not valid JSON" in got[1]
    assert "do not fit look" in got[2] and '"text"' in got[2]
    assert "RuntimeError" in got[3] and "secret" not in got[3]
    assert got[4] == "Take the other door."
    assert got[5] == "saw it"
    well_formed(script.seen[1])


@in_world
async def test_the_same_call_over_and_over_is_stopped(world):
    count = 0

    def look(ctx, a):
        nonlocal count
        count += 1
        return "same"

    fake(world, "look", look)
    script = world.script(*[says("", ("look", {"text": "x"})) for _ in range(9)])
    script.replies.append(says("never reached"))
    await world.chat("go")
    await world.run()
    assert count == 2
    assert script.tools[-1] == []  # made to answer without tools
    assert "same step repeated" in script.seen[-1][-1]["content"]


@in_world
async def test_the_step_limit_ends_with_an_honest_answer(world):
    world.monkeypatch.setattr(runner.get_settings(), "agent_steps", 4)
    fake(world, "look", lambda ctx, a: "more")
    world.script(*[says("", ("look", {"text": str(i)})) for i in range(4)], says("This is what I have."))
    await world.chat("go")
    session = await world.run()
    assert session["status"] == "idle" and await world.answer() == "This is what I have."


@in_world
async def test_open_steps_empty_and_cut_replies_are_sent_back(world):
    script = world.script(
        says("", ("update_plan", {"steps": [{"title": "Read", "status": "doing"}]})),
        says(""),
        says("All done!"),
        says("", ("update_plan", {"steps": [{"title": "Read", "status": "done"}]})),
        says("First half", finish="length"),
        says("second half."),
    )
    await world.chat("go")
    await world.run()
    told = [m["content"] for m in script.seen[-1] if m["role"] == "user"]
    assert any("still has open steps: Read" in t for t in told)
    assert any("empty" in t for t in told) and any("cut off" in t for t in told)
    assert await world.answer() == "second half."


@in_world
async def test_a_promise_without_action_is_sent_back(world):
    fake(world, "look", lambda ctx, a: "saw")
    script = world.script(says("Good question. Let me search for that."), says("", ("look", {})), says("Found it."))
    await world.chat("go")
    await world.run()
    assert len(script.seen) == 3 and await world.answer() == "Found it."


@in_world
async def test_an_invented_source_number_is_never_left_standing(world):
    async def look(ctx, a):
        return f"[{await ctx.source({'title': 'A real paper about eyes', 'doi': '10.1/x'})}] A real paper"

    fake(world, "look", look)
    script = world.script(says("", ("look", {})), says("Proved in [1] and [7]."), says("Proved in [1]."))
    await world.chat("go")
    await world.run()
    assert "[7]" in script.seen[2][-1]["content"]
    assert "Proved in [1] and [7]." not in json.dumps(script.seen[2])
    assert await world.answer() == "Proved in [1]."


@in_world
async def test_the_same_paper_keeps_its_number(world):
    numbers = []

    async def look(ctx, a):
        numbers.append(await asyncio.gather(*(
            ctx.source({"title": f"Paper number {i} about retinal images", "doi": f"10.1/{i}"}) for i in range(12)
        )))
        return "ok"

    fake(world, "look", look)
    world.script(says("", ("look", {"text": "1"}), ("look", {"text": "2"})))
    await world.chat("go")
    await world.run()
    assert numbers[0] == numbers[1] and sorted(numbers[0]) == list(range(1, 13))


@in_world
async def test_words_sent_while_it_works_change_its_direction(world):
    gate = asyncio.Event()

    async def slow(ctx, a):
        await gate.wait()
        return "slow result"

    fake(world, "slow", slow)
    script = world.script(says("", ("slow", {})), says("Changed."))
    await world.chat("go")
    runner.start(world.session)
    await asyncio.sleep(0.1)
    await store.add_message(world.session, world.user, "user", "Only after 2020!", {"steer": True})
    gate.set()
    await asyncio.wait([runner._turns[world.session]], timeout=10)
    assert [m["role"] for m in script.seen[1][-2:]] == ["tool", "user"]
    assert script.seen[1][-1]["content"] == "Only after 2020!"
    well_formed(script.seen[1])


@in_world
async def test_permission_waits_and_only_a_yes_runs_the_tool(world):
    ran = []

    async def asks(ctx, a):
        return {"title": "Send it?"}

    fake(world, "send", lambda ctx, a: ran.append(a.text) or "sent", changes=True, asks=asks)
    for choice, runs in (({"allow": True}, 1), ({"allow": False}, 1), (None, 1)):
        script = world.script(says("", ("send", {"text": "x"})), says("Ok."))
        await world.chat("go")
        session = await world.run()
        assert session["status"] == "waiting"
        (request,) = await store.open_requests(world.session)
        if choice is None:
            await world.say("No, write a poem", steer=True)
        else:
            assert await store.answer(world.session, request["call_id"], choice)
            await world.run()
        assert len(ran) == runs
        assert len(script.seen) == 2
        well_formed(script.seen[1])
        if choice != {"allow": True}:
            assert "did not allow" in next(m["content"] for m in script.seen[1] if m["role"] == "tool")


@in_world
async def test_questions_with_options_typed_answers_and_skipping(world):
    ask = {
        "questions": [
            {"topic": "Years", "question": "Which years?", "options": [{"label": "Last 5"}, {"label": "All"}]},
            {"topic": "Kind", "question": "What kind of review?", "options": [{"label": "Short"}, {"label": "Full"}]},
        ]
    }
    cases = (
        ({"answers": [{"picked": ["Last 5"]}, {"picked": [], "text": "only trials"}]}, ("Last 5", "only trials")),
        ({"skip": True}, ("skipped",)),
    )
    for answer, expected in cases:
        script = world.script(says("", ("ask_user", ask)), says("Thanks."))
        await world.chat("go")
        assert (await world.run())["status"] == "waiting"
        (request,) = await store.open_requests(world.session)
        assert request["kind"] == "question" and request["body"]["questions"][0]["options"][0]["label"] == "Last 5"
        await store.answer(world.session, request["call_id"], answer)
        assert (await world.run())["status"] == "idle"
        result = next(m["content"] for m in script.seen[1] if m["role"] == "tool")
        assert all(words in result for words in expected)


@in_world
async def test_a_restart_in_the_middle_loses_and_repeats_nothing(world):
    runs, gate = [], asyncio.Event()

    async def once(ctx, a):
        runs.append("once")
        await gate.wait()
        return "never"

    async def resumes(ctx, a):
        kept = await ctx.progress()
        if not kept.get("id"):
            runs.append("made")
            await ctx.keep(id="r1")
            await gate.wait()
        return f"finished {(await ctx.progress())['id']}"

    fake(world, "look", lambda ctx, a: runs.append("look") or "saw")
    fake(world, "once", once, changes=True)
    fake(world, "long", resumes, changes=True, resumes=True)
    for name, expected in (("once", "may or may not have been done"), ("long", "finished r1")):
        runs.clear()
        world.script(says("", ("look", {})), says("", (name, {})))
        await world.chat("go")
        runner.start(world.session)
        await asyncio.sleep(0.25)
        await runner.shut_down()
        assert (await store.get_session(world.session))["status"] == "working"
        # The API comes back.
        script = world.script(says("Finished after all."))
        await runner.pick_up()
        await asyncio.wait([runner._turns[world.session]], timeout=10)
        assert runs == ["look", "once" if name == "once" else "made"]
        well_formed(script.seen[0])
        assert expected in script.seen[0][-1]["content"]
        assert (await store.get_session(world.session))["status"] == "idle"


@in_world
async def test_a_turn_that_keeps_crashing_the_server_is_given_up(world):
    world.script(says("ok"))
    await world.chat("go", status="working", restarts=4)
    await runner.pick_up()
    session = await store.get_session(world.session)
    assert session["status"] == "failed" and "Try again" in session["error"]


@in_world
async def test_the_stop_button(world):
    async def slow(ctx, a):
        await asyncio.sleep(30)

    fake(world, "slow", slow)
    world.script(says("Starting.", ("slow", {})))
    await world.chat("go")
    runner.start(world.session)
    await asyncio.sleep(0.15)
    assert await runner.stop(world.session)
    assert (await store.get_session(world.session))["status"] == "idle"
    script = world.script(says("Sure."))
    await world.say("go on")
    well_formed(script.seen[0])
    assert "stopped this step" in json.dumps(script.seen[0])


@in_world
async def test_a_long_session_is_shortened_and_keeps_its_goal(world):
    world.llm.window = 9000
    fake(world, "look", lambda ctx, a: f"result {a.text} " + "word " * 700)
    script = world.script(
        *[says("", ("look", {"text": str(i)})) for i in range(7)],
        *[lambda m: says("GOAL: find eyes. DONE: a lot.") if "keep the memory" in m[0]["content"] else says("", ("look", {"text": f"b{len(m)}"})) for _ in range(40)],
    )
    world.monkeypatch.setattr(runner.get_settings(), "agent_steps", 14)
    await world.chat("Find eyes")
    session = await world.run()
    assert session["cleared_upto"] > 0
    summarised = [m for m in script.seen if "keep the memory" in m[0]["content"]]
    assert summarised and "USER: Find eyes" in summarised[0][1]["content"]
    assert "GOAL: find eyes" in session["summary"]
    for messages in script.seen:
        well_formed(messages)
        assert sum(len(m.get("content") or "") for m in messages) / 3.4 < 9000


@in_world
async def test_a_smaller_window_than_thought_is_learned(world):
    fake(world, "look", lambda ctx, a: "word " * 2000)
    world.script(
        *[says("", ("look", {"text": str(i)})) for i in range(6)],
        ContextTooLong("too long"),
        *[lambda m: says("Short notes.") if "keep the memory" in m[0]["content"] else says("Fits now.") for _ in range(4)],
    )
    await world.chat("go")
    assert (await world.run())["status"] == "idle"
    assert world.llm.window < 128_000 and await world.answer() == "Fits now."


@in_world
async def test_a_model_that_cannot_see_is_asked_again_without_pictures(world):
    script = world.script(CannotSee(), says("I cannot see it."))
    await world.chat("what is this")
    await world.run()
    assert len(script.seen) == 2 and await world.answer() == "I cannot see it."


@in_world
async def test_provider_errors_are_told_in_plain_words_and_can_be_retried(world):
    world.script(litellm.AuthenticationError("bad key sk-secret", "openai", "test"))
    await world.chat("go")
    session = await world.run()
    assert session["status"] == "failed" and "refused the key" in session["error"] and "sk-secret" not in session["error"]
    world.script(says("Works now."))
    assert (await world.run())["status"] == "idle"
    assert await world.answer() == "Works now."


@in_world
async def test_helpers_work_apart_and_cannot_change_anything(world):
    fake(world, "look", lambda ctx, a: "saw", helpers=False)
    seen = {}

    def reply(messages):
        if messages[0]["content"].startswith("You are a helper"):
            seen[messages[1]["content"]] = True
            return says(f"Report on {messages[1]['content']}")
        return says("Both read.")

    script = world.script(says("", ("use_helpers", {"tasks": ["read source one", "read source two"]})), reply, reply, reply)
    await world.chat("go")
    await world.run()
    assert seen == {"read source one": True, "read source two": True}
    result = [m for m in await world.log() if m.role == "tool"][0]
    assert "Report on read source one" in result.content and "Report on read source two" in result.content
    helper_tools = next(t for t, m in zip(script.tools, script.seen) if m[0]["content"].startswith("You are a helper"))
    assert not {"edit_article", "start_research", "remember", "use_helpers", "ask_user"} & set(helper_tools)


@in_world
async def test_null_characters_do_not_break_a_turn(world):
    fake(world, "look", lambda ctx, a: Result("a\x00b", {"x": "\x00"}))
    world.script(says("", ("look", {"text": "q"})), says("fi\x00ne"))
    await world.chat("go")
    assert (await world.run())["status"] == "idle"


@in_world
async def test_another_user_cannot_be_reached(world):
    row = await db.fetch_one("INSERT INTO runs (user_id, topic, status, report) VALUES ('someone', 'secret topic', 'completed', 'secret') RETURNING id")
    paper = await db.fetch_one("INSERT INTO papers (user_id, source, title) VALUES ('someone', 'x', 'secret paper') RETURNING id")
    script = world.script(
        says("", ("read_research", {"run_id": str(row["id"])}), ("read_paper", {"paper_id": str(paper["id"])}),
             ("list_my_work", {"kind": "papers"}), ("read_file", {"file_id": str(paper["id"])}),
             ("read_article", {"document_id": "not-an-id"})),
        says("Nothing."),
    )
    await world.chat("go")
    await world.run()
    results = [m["content"] for m in script.seen[1] if m["role"] == "tool"]
    assert len(results) == 5 and not any("secret" in r for r in results)


@in_world
async def test_giving_up_after_one_failure_is_sent_back_once(world):
    def broken(ctx, a):
        raise ToolError("There is no such file.")

    fake(world, "look", broken)
    script = world.script(
        says("", ("look", {})), says("I could not do it."), says("", ("look", {"again": 1})), says("Two ways failed: the file is missing.")
    )
    await world.chat("go")
    await world.run()
    assert len(script.seen) == 4 and "try another way" in script.seen[2][-1]["content"]
    assert await world.answer() == "Two ways failed: the file is missing."


@in_world
async def test_words_beside_the_result_are_the_answer(world):
    fake(world, "show_result", lambda ctx, a: "The user now sees it.")
    script = world.script(says("Here is your map.", ("show_result", {})), says(""), says("never asked"))
    await world.chat("go")
    await world.run()
    assert len(script.seen) == 2 and not [m for m in await world.log() if m.data.get("nudge") or m.data.get("empty")]
