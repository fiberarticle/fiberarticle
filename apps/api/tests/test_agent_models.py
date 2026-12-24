"""Talking to any model: tools through the API or in words, streams that break,
and what models refuse."""

import asyncio
import json
from types import SimpleNamespace as N

import litellm
import pytest

from harness.engine import _read_arguments
from harness.tools import TOOLS
from llm import chat as layer
from llm.client import ResolvedLlm

LOOK = [{"type": "function", "function": {"name": "look", "description": "Look.", "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}}]


def model(**more):
    return ResolvedLlm(model="openai/test", api_key="k", api_base=None, mode="byok", **more)


def provider(monkeypatch, *turns):
    """Each turn is a list of pieces, or an exception. Returns the requests."""
    requests, turns = [], list(turns)

    async def complete(**request):
        requests.append(json.loads(json.dumps(request["messages"])) and request)
        turn = turns.pop(0)
        if isinstance(turn, Exception):
            raise turn

        async def stream():
            for piece in turn:
                if isinstance(piece, Exception):
                    raise piece
                yield litellm.ModelResponseStream(
                    id="x", model="test", choices=[{"index": 0, "delta": piece, "finish_reason": piece.pop("finish", None)}]
                )

        return stream()

    monkeypatch.setattr(litellm, "acompletion", complete)
    monkeypatch.setattr(layer, "_RETRY_DELAYS", (0, 0, 0))
    monkeypatch.setattr(layer.random, "uniform", lambda *_: 0)
    return requests


def ask(llm, tools=LOOK, **more):
    seen = {"text": "", "thought": "", "restarts": 0}

    async def text(piece):
        seen["text"] += piece

    async def thought(piece):
        seen["thought"] += piece

    async def restart():
        seen.update(text="", thought="", restarts=seen["restarts"] + 1)

    messages = more.pop("messages", [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}])
    reply = asyncio.run(layer.chat(llm, messages, tools, text, restart, thought))
    return reply, N(**seen)


def error(status, message, kind=litellm.BadRequestError):
    exc = kind(message=message, model="test", llm_provider="openai")
    exc.status_code = status
    return exc


def test_words_thoughts_and_a_call_in_pieces(monkeypatch):
    provider(monkeypatch, [
        {"reasoning_content": "Let me "}, {"reasoning_content": "look."},
        {"content": "I will"}, {"content": " look \u2014"}, {"content": " now."},
        {"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {"name": "look", "arguments": '{"q": '}}]},
        {"tool_calls": [{"index": 0, "function": {"arguments": '"eyes"}'}}]},
        {"finish": "tool_calls"},
    ])
    reply, seen = ask(model())
    assert reply.text == seen.text == "I will look, now."
    assert reply.thoughts == seen.thought == "Let me look."
    (call,) = reply.calls
    assert (call.id, call.name, json.loads(call.arguments)) == ("c1", "look", {"q": "eyes"})


def test_a_model_without_tool_calling_is_asked_in_words(monkeypatch):
    llm = model()
    requests = provider(
        monkeypatch,
        error(400, "registry.ollama.ai/library/old does not support tools"),
        [{"content": "Looking.\n```to"}, {"content": 'ol\n{"name": "look", "arguments": {"q": "eyes"}}\n```'}],
    )
    history = [
        {"role": "system", "content": "S"}, {"role": "user", "content": "U"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "type": "function", "function": {"name": "look", "arguments": '{"q": "1"}'}}]},
        {"role": "tool", "tool_call_id": "a", "name": "look", "content": "R"},
    ]
    reply, seen = ask(llm, messages=history)
    assert llm.native_tools is False
    sent = requests[1]
    assert "tools" not in sent and "### look" in sent["messages"][0]["content"]
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "user"]
    assert "Result of look:\nR" in sent["messages"][3]["content"]
    assert reply.calls[0].name == "look" and json.loads(reply.calls[0].arguments) == {"q": "eyes"}
    assert reply.text == "Looking." and "```" not in seen.text


@pytest.mark.parametrize("written", [
    '<tool_call>{"name": "look", "arguments": {"q": "eyes"}}</tool_call>',
    '<tool_call>\n<function=look>\n<parameter=q>\neyes\n</parameter>\n</function>\n</tool_call>',
    '<tool_call><function_name>look</function_name><arguments>{"q": "eyes"}</arguments></tool_call>',
    '```tool\n{"tool": "look", "input": {"q": "eyes"}}',
    '```json\n{"name": "look", "parameters": {"q": "eyes"}}\n```',
])
def test_calls_written_as_text_are_understood_and_never_shown(monkeypatch, written):
    provider(monkeypatch, [{"content": "Ok. "}, *({"content": c} for c in written), {"finish": "stop"}])
    reply, seen = ask(model())
    assert [json.loads(c.arguments) for c in reply.calls] == [{"q": "eyes"}] and reply.text == "Ok."
    if not written.startswith("```json"):
        assert "look" not in seen.text


def test_json_in_an_answer_is_not_a_call(monkeypatch):
    provider(monkeypatch, [{"content": 'Use this:\n```json\n{"name": "Asha", "age": 3}\n```'}])
    reply, _ = ask(model())
    assert not reply.calls and '"Asha"' in reply.text


def test_a_stream_that_breaks_is_asked_again(monkeypatch):
    broken = litellm.APIConnectionError(message="reset", llm_provider="openai", model="test")
    provider(monkeypatch, [{"content": "Half an answer that is long enough"}, broken], [{"content": "Whole."}])
    reply, seen = ask(model())
    assert reply.text == seen.text == "Whole." and seen.restarts == 1


def test_what_models_refuse_is_learned(monkeypatch):
    llm = model()
    requests = provider(
        monkeypatch,
        error(400, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."),
        error(400, "unknown field stream_options"),
        [{"content": "Fine."}],
    )
    reply, _ = ask(llm)
    assert reply.text == "Fine."
    assert "max_completion_tokens" in requests[2] and "temperature" not in requests[2] and "stream_options" not in requests[2]


def test_pictures_and_long_texts_are_reported(monkeypatch):
    picture = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,x"}}, {"type": "text", "text": "?"}]}]
    llm = model()
    provider(monkeypatch, error(400, "this model does not support image input"))
    with pytest.raises(layer.CannotSee):
        ask(llm, messages=picture)
    assert llm.sees is False
    for words in ("maximum context length is 8192 tokens", "prompt is too long: 9 tokens", "input exceeds the context window"):
        provider(monkeypatch, error(400, words))
        with pytest.raises(layer.ContextTooLong):
            ask(model())


def test_errors_that_will_not_pass_are_not_repeated(monkeypatch):
    requests = provider(monkeypatch, error(401, "bad key", litellm.AuthenticationError))
    with pytest.raises(litellm.AuthenticationError):
        ask(model())
    assert len(requests) == 1


@pytest.mark.parametrize("text,value", [
    ('{"a": 1}', {"a": 1}), ('{"a": 1,}', {"a": 1}), ('"{\\"a\\": 1}"', {"a": 1}), ("", {}),
    ('{"a": "line\nbreak"}', {"a": "line\nbreak"}), ('Sure: {"a": 1} ok', {"a": 1}),
])
def test_arguments_with_small_mistakes(text, value):
    assert _read_arguments(text) == (value, None)


def test_arguments_that_make_no_sense():
    for text in ("{a: b", "[1]", "nonsense"):
        value, problem = _read_arguments(text)
        assert value == {} and problem


def test_every_tool_is_described_so_that_any_provider_takes_it():
    for tool in TOOLS.values():
        spec = json.dumps(tool.spec())
        assert "$ref" not in spec and "$defs" not in spec, tool.name
        assert 20 < len(tool.description) < 700 and tool.name.isidentifier()
        assert not {"\u2014", "\u2013"} & set(spec)


def test_a_refused_key_is_explained_in_the_providers_words():
    from harness.runner import reason

    class Refused(Exception):
        status_code = 401

    google = Refused('Vertex_ai_betaException - b\'{\\n  "error": {\\n    "code": 400,\\n    "message": "API key not valid. Please pass a valid API key.",')
    assert 'says: "API key not valid. Please pass a valid API key."' in reason(google)
    openai = reason(Refused("AuthenticationError: OpenAIException - Incorrect API key provided: sk-abc123. You can find it"))
    assert "Incorrect API key provided: [key]" in openai and "abc123" not in openai
    assert "No key is saved" in reason(Exception("litellm.APIConnectionError: Missing Gemini API key. Set the"))
