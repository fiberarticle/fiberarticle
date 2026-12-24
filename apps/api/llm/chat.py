"""One model turn with tools, for any model.

A model that knows tool calling gets the tools through its own API. One that
does not is told about them in words and answers with a small block we read. The
engine sees the same Reply either way and never knows the difference.
"""

import asyncio
import json
import logging
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import litellm

import telemetry
from llm import bridge
from llm.client import (
    _RETRY_ATTEMPTS,
    _RETRY_DELAYS,
    ResolvedLlm,
    _apply_style_rules,
    _is_transient,
    _refuses_classic_params,
)

logger = logging.getLogger("fiberarticle.llm")

# A laptop reads a long prompt slowly before it writes the first word.
_FIRST_WORD_SECONDS = {"local": 900.0}
_FIRST_WORD_DEFAULT = 240.0
_NEXT_WORD_SECONDS = 120.0


class ContextTooLong(Exception):
    """The conversation no longer fits this model."""


class CannotSee(Exception):
    """This model takes no pictures. llm.sees now says so."""


@dataclass
class ToolCall:
    id: str
    name: str
    # As the model wrote it. It may not be valid JSON.
    arguments: str
    # What some providers need back with the call (Gemini's thought signature).
    extra: dict = field(default_factory=dict)


@dataclass
class Reply:
    text: str
    calls: list[ToolCall]
    # What the model thought before it answered, when its provider shows it.
    thoughts: str = ""
    # The same in the sealed form Claude wants back with the next question.
    sealed: list[dict] = field(default_factory=list)
    finish: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0


OnText = Callable[[str], Awaitable[None]]


# ----------------------------------------------------------- calls in words

_BLOCK = re.compile(r"```(?:tool|tool_call|json)\s*\n(.*?)(?:```|\Z)", re.DOTALL)
_TAG = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|\Z)", re.DOTALL | re.IGNORECASE)
_XML_NAME = re.compile(r"<function(?:_name)?[=>]\s*([\w.-]+)", re.IGNORECASE)
_XML_ARGS = re.compile(r"<arguments>\s*(\{.*\})\s*</arguments>", re.DOTALL | re.IGNORECASE)
_XML_PARAM = re.compile(
    r"<parameter[= ](?:name=)?\"?([\w-]+)\"?>\s*(.*?)\s*</parameter>", re.DOTALL | re.IGNORECASE
)
# Where a call written in words begins, so it is never shown as an answer.
_CALL_STARTS = ("```tool", "<tool_call", "<function")


def _call_from(body: str, known: set[str]) -> ToolCall | None:
    body = body.strip()
    name, arguments = None, None
    try:
        data = json.loads(body)
        if isinstance(data, dict):
            name = data.get("name") or data.get("tool") or data.get("function")
            arguments = data.get("arguments", data.get("parameters", data.get("input", {})))
    except ValueError:
        found = _XML_NAME.search(body)
        if found:
            name = found.group(1)
            args = _XML_ARGS.search(body)
            arguments = args.group(1) if args else dict(_XML_PARAM.findall(body))
    if not isinstance(name, str) or (known and name not in known):
        return None
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments or {}, ensure_ascii=False)
    return ToolCall(f"call_{uuid.uuid4().hex[:16]}", name, arguments)


def calls_in_words(text: str, known: set[str]) -> tuple[str, list[ToolCall]]:
    """The answer without its tool blocks, and the calls those held."""
    calls: list[ToolCall] = []

    def take(match: re.Match) -> str:
        call = _call_from(match.group(1), known)
        if call is None:
            # A JSON block that is no call is part of the answer.
            return match.group(0) if match.group(0).startswith("```json") else ""
        calls.append(call)
        return ""

    text = _TAG.sub(take, _BLOCK.sub(take, text))
    return text.strip(), calls


def in_words(messages: list[dict], tools: list[dict]) -> list[dict]:
    """The same conversation for a model without tool calling."""
    lines = []
    for tool in tools:
        spec = tool["function"]
        lines.append(
            f"### {spec['name']}\n{spec['description']}\n"
            f"Arguments (JSON schema): {json.dumps(spec['parameters'], ensure_ascii=False)}"
        )
    guide = (
        "\n\n# Tools\nTo use a tool, end your message with a block like this and "
        "nothing after it:\n```tool\n{\"name\": \"tool_name\", \"arguments\": {\"key\": \"value\"}}\n```\n"
        "You then get its result in the next message. You may write several "
        "blocks to use several tools. When you need no tool, answer normally "
        "without any block.\n\n" + "\n\n".join(lines)
    )
    out: list[dict] = []
    for message in messages:
        role, content = message["role"], message.get("content") or ""
        if isinstance(content, list):
            if any(part["type"] != "text" for part in content):
                out.append({"role": role, "content": content})
                continue
            content = "\n\n".join(part["text"] for part in content)
        if role == "system":
            content += guide if tools and not out else ""
        elif role == "tool":
            role = "user"
            content = f"Result of {message.get('name') or 'the tool'}:\n{content}"
        elif message.get("tool_calls"):
            blocks = [
                "```tool\n{\"name\": "
                + json.dumps(call["function"]["name"])
                + ", \"arguments\": "
                + (call["function"]["arguments"] or "{}")
                + "}\n```"
                for call in message["tool_calls"]
            ]
            content = "\n".join([content, *blocks]).strip()
        if out and out[-1]["role"] == role and role != "system" and isinstance(out[-1]["content"], str):
            out[-1]["content"] += "\n\n" + content
        else:
            out.append({"role": role, "content": content})
    return out


# ------------------------------------------------------------------ streaming


class _Shown:
    """Sends the visible text on as it arrives, with the house style applied,
    and holds back anything that may turn out to be a tool block."""

    def __init__(self, on_text: OnText | None) -> None:
        self._on_text, self._raw, self._sent = on_text, "", 0

    async def add(self, piece: str, last: bool = False) -> None:
        self._raw += piece
        if self._on_text is None:
            return
        text = self._raw
        for start in _CALL_STARTS:
            at = text.find(start)
            if at >= 0:
                text, last = text[:at], True
        if not last:
            # A dash with its spaces, or the start of a block, may be split
            # between two pieces.
            text = text[: max(0, len(text) - 12)]
        text = _apply_style_rules(text)
        if len(text) > self._sent:
            await self._on_text(text[self._sent :])
            self._sent = len(text)


_TOO_LONG = re.compile(
    r"context.{0,20}(length|window|size)|maximum.{0,20}tokens|too many tokens|"
    r"prompt is too long|exceeds?.{0,30}(context|token)",
    re.IGNORECASE,
)


def _too_long(exc: Exception) -> bool:
    if type(exc).__name__ == "ContextWindowExceededError":
        return True
    return getattr(exc, "status_code", None) in (400, 413) and bool(_TOO_LONG.search(str(exc)))


def _refuses_tools(exc: Exception) -> bool:
    """Ollama: "x does not support tools". Others say it in their own words."""
    if getattr(exc, "status_code", None) not in (400, 404, 422, 500, 501):
        return False
    return bool(
        re.search(
            r"(not|n't) support.{0,40}(tool|function)|(tool|function).{0,60}(not|un)\s?supported|"
            r"no endpoints found that support tool|tool.choice.{0,40}(requires|not)",
            str(exc),
            re.IGNORECASE,
        )
    )


def _refuses_pictures(exc: Exception) -> bool:
    if getattr(exc, "status_code", None) not in (400, 404, 415, 422, 500, 501):
        return False
    return bool(re.search(r"image|vision|multimodal|multi-modal|modalit", str(exc), re.IGNORECASE))


def has_pictures(messages: list[dict]) -> bool:
    return any(
        isinstance(m.get("content"), list) and any(p["type"] == "image_url" for p in m["content"]) for m in messages
    )


async def _stream(llm: ResolvedLlm, messages, tools, limits, shown: _Shown, on_thought: OnText | None):
    request = {"tools": tools} if tools else {}
    if llm.model.startswith("anthropic/"):
        # Claude charges far less for a beginning it has read before, but
        # only when told where it may be kept.
        request["cache_control_injection_points"] = [
            {"location": "message", "role": "system"},
            {"location": "message", "index": -1},
        ]
    if llm.effort:
        request["reasoning_effort"] = llm.effort
        # LiteLLM drops it for models it has not heard of, but the levels
        # shown to the user are only ones the model has.
        request["allowed_openai_params"] = ["reasoning_effort"]
    if llm.usage_in_stream:
        request["stream_options"] = {"include_usage": True}
    first = _FIRST_WORD_SECONDS.get(llm.mode, _FIRST_WORD_DEFAULT)
    chunks = []
    async with asyncio.timeout(first) as patience:
        stream = await litellm.acompletion(
            model=llm.model,
            messages=messages,
            api_key=llm.api_key,
            api_base=llm.api_base,
            extra_headers=llm.extra_headers or {},
            timeout=first,
            drop_params=True,
            stream=True,
            client=llm._client(),
            max_retries=0,
            **request,
            **limits,
        )
        async for chunk in stream:
            patience.reschedule(asyncio.get_running_loop().time() + _NEXT_WORD_SECONDS)
            chunks.append(chunk)
            if chunk.choices:
                delta = chunk.choices[0].delta
                if delta.content:
                    await shown.add(delta.content)
                thought = getattr(delta, "reasoning_content", None)
                if thought and on_thought is not None:
                    await on_thought(thought)
    if not chunks:
        raise litellm.APIConnectionError("The model sent nothing", llm.mode, llm.model)
    return litellm.stream_chunk_builder(chunks, messages=messages)


async def chat(
    llm: ResolvedLlm,
    messages: list[dict],
    tools: list[dict],
    on_text: OnText | None = None,
    on_restart: Callable[[], Awaitable[None]] | None = None,
    on_thought: OnText | None = None,
    max_tokens: int = 8000,
    temperature: float = 0.3,
) -> Reply:
    """One reply. on_text gets the visible words as they come; on_restart says
    the words sent so far are void, because the connection broke and the
    question is asked again."""
    known = {tool["function"]["name"] for tool in tools}
    attempt = 0
    while True:
        native = llm.native_tools
        sent = messages if native or not tools else in_words(messages, tools)
        limits = (
            {"max_completion_tokens": max_tokens}
            if llm.reasoning_params
            else {"max_tokens": max_tokens, "temperature": temperature}
        )
        if llm.effort:
            # Models that think set their own temperature.
            limits.pop("temperature", None)
        shown = _Shown(on_text)
        started = time.monotonic()
        try:
            response = await _stream(llm, sent, tools if native else [], limits, shown, on_thought)
        except Exception as exc:
            telemetry.ai_generation(llm, sent, limits, started, error=exc)
            if on_restart is not None:
                await on_restart()
            if _too_long(exc):
                raise ContextTooLong(str(exc)) from exc
            # Learning what this model does not take is not a failed attempt.
            if not llm.reasoning_params and _refuses_classic_params(exc):
                llm.reasoning_params = True
                continue
            if llm.sees is not False and has_pictures(sent) and _refuses_pictures(exc):
                llm.sees = False
                raise CannotSee from exc
            if native and tools and _refuses_tools(exc):
                llm.native_tools = False
                continue
            if llm.effort and re.search(r"reasoning|effort|thinking", str(exc), re.IGNORECASE) and getattr(exc, "status_code", None) in (400, 422):
                llm.effort = None
                continue
            if llm.usage_in_stream and "stream_options" in str(exc):
                llm.usage_in_stream = False
                continue
            if llm.on_laptop and (why := bridge.problem(llm.user_id or "")):
                raise bridge.Unreached(why) from exc
            late = isinstance(exc, TimeoutError)
            if attempt >= _RETRY_ATTEMPTS - 1 or not (late or _is_transient(exc)):
                raise
            await asyncio.sleep(_RETRY_DELAYS[attempt] + random.uniform(0, 1.5))
            attempt += 1
            continue
        telemetry.ai_generation(llm, sent, limits, started, response=response)
        choice = response.choices[0]
        text = choice.message.content or ""
        calls = [
            ToolCall(
                call.id or f"call_{uuid.uuid4().hex[:16]}",
                call.function.name or "",
                call.function.arguments or "{}",
                getattr(call, "provider_specific_fields", None) or {},
            )
            for call in choice.message.tool_calls or []
        ]
        # Some models know tool calling and still write the call as text.
        if tools and not calls:
            text, calls = calls_in_words(text, known)
        await shown.add("", last=True)
        usage = getattr(response, "usage", None)
        return Reply(
            text=_apply_style_rules(text).strip(),
            calls=calls,
            thoughts=(getattr(choice.message, "reasoning_content", None) or "").strip(),
            sealed=list(getattr(choice.message, "thinking_blocks", None) or []),
            finish=choice.finish_reason,
            tokens_in=getattr(usage, "prompt_tokens", 0) or 0,
            tokens_out=getattr(usage, "completion_tokens", 0) or 0,
        )


def can_see(llm: ResolvedLlm) -> bool:
    """Unknown models are tried once: they answer or say that they cannot."""
    if llm.sees is not None:
        return llm.sees
    try:
        if "supports_vision" in litellm.get_model_info(llm.model):
            llm.sees = bool(litellm.supports_vision(llm.model))
            return llm.sees
    except Exception:
        pass
    return True


def window_of(llm: ResolvedLlm) -> int:
    """How many tokens the model can hold. A guess on the small side when
    nobody says, since a wrong guess is put right by ContextTooLong."""
    if llm.window:
        return llm.window
    try:
        info = litellm.get_model_info(llm.model)
        window = info.get("max_input_tokens") or info.get("max_tokens")
        if window:
            return int(window)
    except Exception:
        pass
    return 32_000 if llm.mode == "local" else 128_000
