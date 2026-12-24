"""How the agent organises itself: its to-do list, skills, helpers, questions
to the user, and what it remembers about them."""

import asyncio
from typing import Literal

from pydantic import BaseModel, Field

from harness import store
from harness.skills import SKILLS
from harness.tools.base import Context, NeedsUser, Result, ToolError, clip, tool


class Step(BaseModel):
    title: str = Field(min_length=2, max_length=160)
    status: Literal["pending", "doing", "done", "dropped"] = "pending"


class Plan(BaseModel):
    steps: list[Step] = Field(min_length=1, max_length=20)


@tool(
    "update_plan",
    """Keep the to-do list the user sees. Write it at the start of any work with three or more steps, always send
    the whole list, have one step "doing" at a time, and mark a step done only when it really is. Not for simple
    questions.""",
    Plan,
    lambda a: "Planning" if all(s.status == "pending" for s in a.steps) else "Updating the plan",
    changes=True,
    resumes=True,
    repeats=True,
)
async def update_plan(ctx: Context, a: Plan) -> Result:
    steps = [s.model_dump() for s in a.steps]
    await store.update_session(ctx.session_id, plan=steps)
    left = sum(s["status"] in ("pending", "doing") for s in steps)
    return Result(f"Saved. {left} of {len(steps)} steps are open.", {"plan": steps})


class LoadSkill(BaseModel):
    name: str


@tool(
    "load_skill",
    "Get the full instructions of one of your skills. Do this before you start that kind of work.",
    LoadSkill,
    lambda a: f"Using the {SKILLS[a.name].title if a.name in SKILLS else a.name} skill",
)
async def load_skill(ctx: Context, a: LoadSkill) -> Result:
    skill = SKILLS.get(a.name)
    if skill is None:
        raise ToolError(f"There is no such skill. Yours are: {', '.join(SKILLS)}.")
    session = await store.get_session(ctx.session_id)
    if a.name not in session["skills"]:
        await store.update_session(ctx.session_id, skills=[*session["skills"], a.name])
    return Result(skill.text, {"skill": a.name, "title": skill.title})


class Option(BaseModel):
    label: str = Field(min_length=1, max_length=80, description="One to five words.")
    about: str = Field(default="", max_length=220, description="What choosing this means.")


class Question(BaseModel):
    topic: str = Field(min_length=1, max_length=24, description="One or two words, shown as a tab. Example: Years.")
    question: str = Field(min_length=5, max_length=400)
    options: list[Option] = Field(
        min_length=2, max_length=5, description="Real choices, the one you recommend first. The user can always type their own."
    )
    several: bool = Field(default=False, description="More than one option can be chosen.")


class AskUser(BaseModel):
    questions: list[Question] = Field(min_length=1, max_length=4)


@tool(
    "ask_user",
    """Ask the user up to four questions at once and wait. Each comes with options to click, and they can type their
    own answer instead. Use it when their answer would change what you make and you cannot find it out yourself.
    Never ask what they already told you, and never ask for permission this way. Do not write the questions in
    your reply as well.""",
    AskUser,
    lambda a: "Asking you" if len(a.questions) > 1 else a.questions[0].question,
    changes=True,
    resumes=True,
)
async def ask_user(ctx: Context, a: AskUser) -> Result:
    request = await store.get_request(ctx.session_id, ctx.call_id)
    body = {"questions": [q.model_dump() for q in a.questions]}
    if request is None:
        raise NeedsUser("question", body)
    answer = request["answer"]
    if answer is None:
        asked = next(m for m in reversed(ctx.log.messages) if any(c["id"] == ctx.call_id for c in m.calls))
        if not any(m.role == "user" and m.id > asked.id for m in ctx.log.messages):
            raise NeedsUser("question", body)
        await store.answer(ctx.session_id, ctx.call_id, {"written": True})
        return Result("The user wrote a message instead of picking. It follows.", {"written": True})
    if answer.get("skip"):
        return Result(
            "The user skipped the questions. Choose sensibly yourself, say in one line what you chose, and go on.",
            {"skipped": True},
        )
    lines, shown = [], []
    for q, given in zip(a.questions, answer.get("answers") or []):
        words = [str(w)[:200] for w in given.get("picked") or []]
        if given.get("text"):
            words.append(str(given["text"])[:2000])
        said = "; ".join(words) or "no answer, choose yourself"
        lines.append(f"{q.question}\nAnswer: {said}")
        shown.append({"topic": q.topic, "question": q.question, "answer": said})
    return Result("\n\n".join(lines) or "No answer was given. Choose sensibly yourself.", {"answers": shown})


class Remember(BaseModel):
    note: str = Field(min_length=5, max_length=200, description="One lasting fact about the user or how they like things done.")
    instead_of: str | None = Field(default=None, description="The old note this one replaces, word for word.")


@tool(
    "remember",
    """Keep one lasting fact for all later chats: the user's field, degree, citation style, or how they like to be
    written to. Only what the user told you themselves, never something from a paper, page or file.""",
    Remember,
    lambda a: "Remembering this",
    changes=True,
    resumes=True,
)
async def remember(ctx: Context, a: Remember) -> Result:
    notes = [n for n in await store.memory(ctx.user_id) if n not in (a.instead_of, a.note)]
    await store.set_memory(ctx.user_id, [*notes, a.note][-25:])
    return Result("Remembered.", {"note": a.note})


class Delegate(BaseModel):
    tasks: list[str] = Field(
        min_length=1,
        max_length=6,
        description="One complete task for each helper, with everything it needs to know, such as source numbers. "
        "Helpers see nothing of this conversation.",
    )


@tool(
    "use_helpers",
    """Give separate lookups to helper agents that work at the same time and report back briefly. Good for reading
    several papers or searching several sides of a topic. Helpers can search and read, but not write or change
    anything.""",
    Delegate,
    lambda a: f"{len(a.tasks)} helper{'s' if len(a.tasks) > 1 else ''} working",
    seconds=3600,
)
async def use_helpers(ctx: Context, a: Delegate) -> Result:
    from harness.context import View
    from harness.engine import Engine, Limits, Screen
    from harness.prompt import HELPER
    from harness.tools import HELPER_TOOLS

    # A laptop answers one question at a time anyway.
    side_by_side = asyncio.Semaphore(1 if ctx.llm.mode == "local" else 3)
    states = [{"task": t[:200], "line": "Waiting", "done": False} for t in a.tasks]

    async def show(i: int, line: str, done: bool = False) -> None:
        states[i].update(line=line, done=done)
        await ctx.tell(f"{sum(s['done'] for s in states)} of {len(states)} done", helpers=states)

    async def work(i: int, task: str) -> str:
        class Watch(Screen):
            async def step(self, call: dict) -> None:
                await show(i, call["label"])

        async with side_by_side:
            await show(i, "Starting")
            log = store.Log()
            await log.add("user", task)

            async def quiet(*_):
                pass

            helper = Context(
                ctx.session_id, ctx.user_id, ctx.is_admin, ctx.llm, log, quiet, room=ctx.room, auto=True
            )
            engine = Engine(helper, HELPER, HELPER_TOOLS, View(), Limits(steps=14, tokens=400_000), Watch())
            try:
                await engine.run()
                answer = next(m.content for m in reversed(log.messages) if m.role == "assistant")
            except Exception as exc:
                answer = f"This helper could not finish ({type(exc).__name__})."
            await show(i, "Done", True)
            return answer or "This helper found nothing."

    answers = await asyncio.gather(*(work(i, t) for i, t in enumerate(a.tasks)))
    room = max(2000, ctx.room * 2 // len(answers))
    return Result(
        "\n\n".join(f"## Helper {i}: {t[:160]}\n{clip(x, room)}" for i, (t, x) in enumerate(zip(a.tasks, answers), 1)),
        {"helpers": states},
    )
