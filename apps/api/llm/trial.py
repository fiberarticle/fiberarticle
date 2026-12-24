"""Does this model really work with us? Asked when somebody saves one, so that
"any model" stays honest."""

from pydantic import BaseModel

from llm.abilities import learn, levels
from llm.chat import can_see, chat, window_of
from llm.client import ResolvedLlm

_TOOL = {
    "type": "function",
    "function": {
        "name": "look_up_year",
        "description": "Look up the year in which a journal was founded.",
        "parameters": {
            "type": "object", "properties": {"journal": {"type": "string"}}, "required": ["journal"],
        },
    },
}


class Trial(BaseModel):
    # full: uses tools the normal way. words: tools described in the text.
    # weak: it answers, but does not use tools properly.
    result: str
    note: str
    window: int
    sees: bool
    levels: list[str]


async def _nothing(_: str) -> None:
    return None


async def try_out(llm: ResolvedLlm) -> Trial:
    await learn(llm)
    if "none" in levels(llm):
        # The task needs no long thinking, and a laptop takes minutes for it.
        llm.effort = "none"
    ask = [
        {"role": "system", "content": "Use your tools when they help. Answer in one short sentence."},
        {"role": "user", "content": "In which year was the journal Nature founded? Look it up."},
    ]
    first = await chat(llm, ask, [_TOOL], max_tokens=3000, on_text=_nothing, on_thought=_nothing)
    good = bool(first.calls) and first.calls[0].name == "look_up_year" and "nature" in first.calls[0].arguments.lower()
    if good:
        ask += [
            {
                "role": "assistant", "content": first.text,
                "tool_calls": [{
                    "id": first.calls[0].id, "type": "function",
                    "function": {"name": "look_up_year", "arguments": first.calls[0].arguments},
                }],
            },
            {"role": "tool", "tool_call_id": first.calls[0].id, "name": "look_up_year", "content": "Founded in 1871 (test entry)."},
        ]
        # The number is wrong on purpose: only a model that reads what its
        # tool says will repeat it.
        second = await chat(llm, ask, [_TOOL], max_tokens=3000, on_text=_nothing, on_thought=_nothing)
        good = "1871" in second.text
    window = window_of(llm)
    result = ("full" if llm.native_tools else "words") if good else "weak"
    note = {
        "full": "It works. The model uses tools and reads what they return.",
        "words": "It works. This model has no tool calling of its own, so we describe the tools to it in words. That is slower and less sure.",
        "weak": "It answers, but it did not use a tool correctly. Chatting will work, long work will often fail. A larger model is better here.",
    }[result]
    if window < 32_000:
        note += f" It holds only {window:,} tokens. For real work set at least 32,000, better 64,000."
    return Trial(result=result, note=note, window=window, sees=can_see(llm), levels=levels(llm))
