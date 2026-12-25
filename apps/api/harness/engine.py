"""The loop: ask the model, run the tools it asks for, repeat until it answers.

Where a turn stands is read from the log every time around, never remembered
here. So a turn picked up after a restart goes on exactly where it was.
"""

import asyncio
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, replace

from fastapi import HTTPException
from pydantic import ValidationError

from harness import files, sandbox, store
from harness.context import View, fit, holds, size
from harness.store import Message
from harness.tools.base import Context, NeedsUser, Result, Tool, ToolError
from llm.abilities import longest_answer
from llm.chat import CannotSee, ContextTooLong, Reply, can_see, chat, window_of

logger = logging.getLogger("fiberarticle.agent")

_SIDE_BY_SIDE = 5
_SAME_CALL = 2
_ERRORS_IN_A_ROW = 8


@dataclass
class Limits:
    steps: int = 60
    # Tokens of one turn, sent and received. None: no limit.
    tokens: int | None = None


class Screen:
    """Where live news goes. Does nothing by itself; the runner has a real one."""

    async def text(self, piece: str) -> None: ...

    async def thought(self, piece: str) -> None: ...

    async def restart(self) -> None: ...

    async def step(self, call: dict) -> None: ...


class Engine:
    def __init__(
        self,
        context: Context,
        system: str,
        tools: dict[str, Tool],
        view: View,
        limits: Limits,
        screen: Screen | None = None,
        plan=None,
    ) -> None:
        self.context, self.system, self.tools = context, system, tools
        self.view, self.limits, self.screen = view, limits, screen or Screen()
        self.log = context.log
        self.specs = [tool.spec() for tool in tools.values()]
        # Returns the steps still open on the to-do list.
        self.open_steps = plan
        self.words = longest_answer(context.llm, context.llm.effort, window_of(context.llm))

    async def run(self) -> str:
        """"done", or "waiting" when only the user can take it further."""
        while True:
            await self.log.refresh()
            turn = self._turn()
            last = turn[-1]
            asked = next((m for m in reversed(self.log.messages) if m.calls), None)
            if asked is not None and self._unanswered(asked):
                if not await self._settle(asked, turn):
                    return "waiting"
                continue
            if last.role == "assistant":
                nudge = await self._unfinished(last, turn)
                if nudge is None:
                    return "done"
                await self.log.add("user", nudge[1], {"nudge": nudge[0]})
                continue
            stop = self._limit(turn)
            reply = await self._ask(stop)
            await self.log.add(
                "assistant",
                reply.text,
                {
                    "calls": [self._written(call) for call in reply.calls],
                    "finish": reply.finish,
                    # Only the model that made these can use them again.
                    "model": self.context.llm.model,
                    **({"sealed": reply.sealed} if reply.sealed else {}),
                    **({"thoughts": reply.thoughts[:20_000]} if reply.thoughts else {}),
                    "tokens": [reply.tokens_in, reply.tokens_out],
                    **({"limit": stop} if stop else {}),
                },
            )

    # ---------------------------------------------------------------- the turn

    def _turn(self) -> list[Message]:
        """The messages since the user last spoke, theirs first."""
        start = 0
        for i, m in enumerate(self.log.messages):
            if m.role == "user" and not m.data.get("nudge"):
                # Words sent while a tool runs steer this turn; they do not
                # begin a new one.
                if not m.data.get("steer"):
                    start = i
        return self.log.messages[start:]

    def _unanswered(self, message: Message) -> list[dict]:
        done = {m.data.get("call_id") for m in self.log.messages if m.role == "tool"}
        return [call for call in message.calls if call["id"] not in done]

    def _limit(self, turn: list[Message]) -> str | None:
        """Why this turn must end now, in words for the model."""
        steps = [m for m in turn if m.role == "assistant"]
        if len(steps) >= self.limits.steps:
            return "the limit of steps for one message"
        used = sum(sum(m.data.get("tokens") or [0]) for m in steps)
        if self.limits.tokens and used >= self.limits.tokens:
            return "the limit of model use for one message"
        results = [m for m in turn if m.role == "tool"]
        if len(results) >= _ERRORS_IN_A_ROW and all(m.data.get("error") for m in results[-_ERRORS_IN_A_ROW:]):
            return "too many failed steps in a row"
        same = Counter(m.data.get("same") for m in results if m.data.get("same"))
        if same and same.most_common(1)[0][1] >= _SAME_CALL + 3:
            return "the same step repeated without anything new"
        return None

    async def _unfinished(self, last: Message, turn: list[Message]) -> tuple[str, str] | None:
        """What is missing from this answer, or None when it can stand."""
        told = Counter(m.data.get("nudge") for m in turn if m.data.get("nudge"))
        text = last.content.strip()
        if last.data.get("limit"):
            return None
        if not text:
            if told["plan"]:
                # It had answered already and only put its list in order.
                return None
            before = [m for m in turn if m.role == "assistant" and m.id < last.id][-1:]
            if before and before[0].content.strip() and {c["name"] for c in before[0].calls} <= {"show_result", "give_download"}:
                # It said it all when it showed the result.
                return None
            if told["empty"] < 2:
                return "empty", "[Your last reply was empty. Go on with the work, or give your answer now.]"
            await self.log.mark(last, empty=True)
            return None
        if last.data.get("finish") == "length" and told["length"] < 4:
            return "length", "[Your reply was cut off. Go on exactly where it stopped, without repeating anything.]"
        numbers = {int(n) for n in re.findall(r"\[(\d{1,3})\]", re.sub(r"```.*?```", "", text, flags=re.DOTALL))}
        if numbers and not told["sources"]:
            known = {s["n"] for s in await store.sources(self.context.session_id)}
            wrong = sorted(numbers - known)
            if wrong:
                await self.log.mark(last, replaced=True)
                listed = ", ".join(f"[{n}]" for n in wrong)
                return "sources", (
                    f"[Your answer cited {listed}, but no source has that number in this conversation. "
                    "Write the full answer again. Cite only numbers your tools gave you, and leave out or "
                    "look up any claim that has no source.]"
                )
        if self.open_steps is not None and not told["plan"]:
            left = await self.open_steps()
            if left:
                return "plan", (
                    "[Your to-do list still has open steps: "
                    + "; ".join(left[:8])
                    + ". If they are done, only mark them done and do not repeat your answer. Otherwise finish them "
                    "now. If one cannot be done or is no longer needed, update the list and "
                    "tell the user plainly what was not done and why.]"
                )
        steps = [m for m in turn if m.role == "tool" and m.id < last.id]
        if steps and steps[-1].data.get("error") and not told["failed"]:
            # Not what the user should read when the second way works.
            await self.log.mark(last, replaced=True)
            return "failed", (
                "[Your last step did not work, and you stopped there. Read its message again and try another way. "
                "Give up only when a second way fails too, and then say plainly what is missing.]"
            )
        ending = re.split(r"(?<=[.!?])\s+", text)[-1]
        if (
            len(text) < 500
            and not told["promise"]
            and re.match(r"(now |next,? |first,? )?(i will|i'll|let me|i am going to|i'm going to)\b", ending, re.IGNORECASE)
            and "?" not in ending
        ):
            return "promise", "[You said what you will do next but did not do it. Do it now with your tools, or give the answer.]"
        return None

    # --------------------------------------------------------------- the model

    async def _ask(self, stop: str | None) -> Reply:
        llm, specs = self.context.llm, [] if stop else self.specs
        force = False
        for _ in range(5):
            messages = await fit(
                llm, self.system, self.log, self.view, specs, self.words, force, await self.attached()
            )
            for message in messages:
                if message.pop("model", llm.model) != llm.model:
                    message.pop("thinking_blocks", None)
                    for call in message.get("tool_calls") or []:
                        call.pop("provider_specific_fields", None)
            if stop:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"[You have reached {stop}. Do not use tools any more. Tell the user what you "
                            "finished, give the results you have, and say plainly what is left and how to go on.]"
                        ),
                    }
                )
            try:
                return await chat(
                    llm,
                    messages,
                    specs,
                    self.screen.text,
                    self.screen.restart,
                    self.screen.thought,
                    max_tokens=self.words,
                )
            except CannotSee:
                continue
            except ContextTooLong:
                # The window is smaller than thought. Learn it and shorten.
                llm.window = max(4000, int(min(window_of(llm), size(messages, specs)) * 0.7))
                self.words = min(self.words, llm.window // 4)
                force = True
        raise ToolError(
            "This model cannot hold the conversation. Choose a model with a larger context window, or start a new chat."
        )

    async def attached(self, wait: bool = True) -> dict[int, list[dict]]:
        """What the files of each message add to it, for this model."""
        out = {}
        holding = [m for m in self.log.messages if m.data.get("files") and m.id > self.view.summary_upto]
        sees = can_see(self.context.llm) if holding else False
        # All files together may take a third of what the model holds.
        room = int(holds(self.context.llm) * 3.4 / 3 / max(1, len(holding)))
        for m in holding:
            rows = await files.ready([f["id"] for f in m.data["files"]], self.context.user_id, wait)
            out[m.id] = files.parts(rows, sees, room)
        # Pictures it made and asked to look at. Only the newest few: old ones
        # have done their work and cost much.
        looks = [m for m in self.log.messages if m.role == "tool" and (m.data.get("show") or {}).get("look")]
        for m in looks[-4:]:
            if m.id <= self.view.summary_upto:
                continue
            path = m.data["show"]["look"]
            if not can_see(self.context.llm):
                out[m.id] = [{"type": "text", "text": f"[Your model cannot see pictures, so {path} is unchecked. Check the numbers behind it instead.]"}]
                continue
            try:
                data = await asyncio.to_thread(sandbox.read_bytes, self.context.session_id, path, 40 * 1024 * 1024)
                out[m.id] = [{"type": "text", "text": path}, await asyncio.to_thread(files.picture_part, data)]
            except (OSError, ValueError, sandbox.Outside):
                continue
        return out

    # --------------------------------------------------------------- the tools

    def _written(self, call) -> dict:
        """A call as it is kept: always valid JSON, with its line for the screen."""
        name = self._name(call.name)
        arguments, problem = _read_arguments(call.arguments)
        label = name.replace("_", " ").capitalize()
        tool = self.tools.get(name)
        if tool and problem is None:
            try:
                label = tool.label(tool.args.model_validate(arguments))
            except Exception:
                pass
        return {
            "id": call.id,
            "name": name,
            "arguments": json.dumps(arguments, ensure_ascii=False),
            "label": label[:200],
            **({"extra": call.extra} if call.extra else {}),
            **({"problem": problem} if problem else {}),
        }

    def _name(self, name: str) -> str:
        """Models add prefixes or change the case now and then."""
        plain = re.sub(r"[^a-z0-9]+", "_", name.rsplit(".", 1)[-1].lower()).strip("_")
        return plain if plain in self.tools else name[:80] or "unknown"

    async def _settle(self, asked: Message, turn: list[Message]) -> bool:
        """Run what is still unanswered. False when the user must act first."""
        waiting = self._unanswered(asked)
        while waiting:
            tool = self.tools.get(waiting[0]["name"])
            batch = [waiting[0]]
            if tool and not tool.changes:
                for call in waiting[1:_SIDE_BY_SIDE]:
                    other = self.tools.get(call["name"])
                    if other is None or other.changes:
                        break
                    batch.append(call)
            answered = await asyncio.gather(*(self._one(call, asked, turn) for call in batch))
            if not all(answered):
                return False
            waiting = waiting[len(batch) :]
        return True

    async def _one(self, call: dict, asked: Message, turn: list[Message]) -> bool:
        signature = f"{call['name']}:{call['arguments']}"
        try:
            result = await self._run(call, asked, turn, signature)
        except NeedsUser as need:
            await store.ask(self.context.session_id, call["id"], need.kind, need.body)
            return False
        await self.log.add(
            "tool",
            result.text,
            {
                "call_id": call["id"],
                "name": call["name"],
                "label": call["label"],
                "show": result.show,
                "same": signature[:300],
                **({"error": True} if result.error else {}),
            },
        )
        return True

    async def _run(self, call: dict, asked: Message, turn: list[Message], signature: str) -> Result:
        tool = self.tools.get(call["name"])
        if tool is None:
            return Result(
                f"There is no tool called {call['name']}. Your tools are: {', '.join(self.tools)}.", error=True
            )
        if call.get("problem"):
            return Result(f"The arguments were not valid JSON ({call['problem']}). Send the call again.", error=True)
        try:
            args = tool.args.model_validate_json(call["arguments"])
        except ValidationError as exc:
            return Result(_explain(exc, tool), error=True)
        earlier = sum(1 for m in turn if m.role == "tool" and m.data.get("same") == signature[:300])
        if earlier >= _SAME_CALL and not tool.repeats:
            return Result(
                "You have already made this exact call and have its result above. Use that result, change the "
                "arguments, or take another way.",
                error=True,
            )
        context = replace(self.context, call_id=call["id"])
        try:
            if tool.asks is not None:
                refused = await self._permission(tool, context, args, asked)
                if refused:
                    return refused
            if tool.changes and not tool.resumes:
                if (await context.progress()).get("started"):
                    return Result(
                        "This step was interrupted by a restart, so it may or may not have been done. Check the "
                        "current state first, and repeat it only if it is missing.",
                        error=True,
                    )
                await context.keep(started=True)
            await self.screen.step(call)
            async with asyncio.timeout(tool.seconds):
                result = await tool.run(context, args)
        except NeedsUser:
            raise
        except ToolError as exc:
            return Result(str(exc), error=True)
        except HTTPException as exc:
            return Result(str(exc.detail), error=True)
        except TimeoutError:
            return Result("This took too long and was stopped. Try something smaller, or another way.", error=True)
        except Exception as exc:
            logger.exception("agent tool %s failed", tool.name)
            return Result(
                f"This tool had a problem on our side ({type(exc).__name__}). Try another way.", error=True
            )
        return Result(result) if isinstance(result, str) else result

    async def _permission(self, tool: Tool, context: Context, args, asked: Message) -> Result | None:
        """None when the tool may run. Only the user's own click allows it."""
        request = await store.get_request(context.session_id, context.call_id)
        if request is None:
            body = await tool.asks(context, args)
            if body is None:
                return None
            raise NeedsUser("approval", body)
        answer = request["answer"]
        if answer is None:
            # Writing something else instead of answering means no.
            if not any(m.role == "user" and m.id > asked.id for m in self.log.messages):
                raise NeedsUser("approval", request["body"])
            answer = {"allow": False}
            await store.answer(context.session_id, context.call_id, answer)
        if answer.get("allow"):
            return None
        return Result(
            "The user did not allow this step. Do not try it again unless they ask for it. Go on without it, or "
            "ask what they would like instead.",
            {"refused": True},
        )


def _read_arguments(text: str) -> tuple[dict, str | None]:
    text = (text or "").strip() or "{}"
    problem = None
    for attempt in (text, re.sub(r",\s*([}\]])", r"\1", text), text[text.find("{") : text.rfind("}") + 1]):
        try:
            value = json.loads(attempt, strict=False)
            # Some models put the JSON inside a string.
            if isinstance(value, str):
                value = json.loads(value, strict=False)
            if isinstance(value, dict):
                return value, None
            problem = "expected an object"
        except ValueError as exc:
            problem = problem or str(exc)[:120]
    return {}, problem


def _explain(exc: ValidationError, tool: Tool) -> str:
    wrong = "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}" for e in exc.errors()[:6]
    )
    schema = json.dumps(tool.spec()["function"]["parameters"], ensure_ascii=False)
    return f"The arguments do not fit {tool.name}: {wrong}. They must follow this schema: {schema}"
