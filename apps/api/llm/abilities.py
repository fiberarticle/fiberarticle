"""What the chosen model can do: how much it holds, whether it sees pictures,
and which levels of thinking it offers. Known models come from LiteLLM's list;
one on somebody's own machine is asked itself."""

import asyncio
import logging
import time

import httpx
import litellm

from llm import bridge
from llm.client import ResolvedLlm
from util.safe_http import allows_private, public_client

logger = logging.getLogger("fiberarticle.llm")

LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_KEPT_SECONDS = 300
_asked: dict[tuple[str, str, str], tuple[float, dict]] = {}


def levels(llm: ResolvedLlm) -> list[str]:
    """Only the levels this model really has, lowest first."""
    if llm.levels is not None:
        return llm.levels
    try:
        info = litellm.get_model_info(llm.model)
    except Exception:
        return []
    if not info.get("supports_reasoning"):
        return []
    found = [
        level
        for level, usual in zip(LEVELS, (False, False, True, True, True, False, False))
        if (usual if info.get(f"supports_{level}_reasoning_effort") is None else info[f"supports_{level}_reasoning_effort"])
    ]
    return found


async def learn(llm: ResolvedLlm) -> ResolvedLlm:
    """Fill in what is not on any list."""
    if llm.mode != "local" or not llm.api_base:
        return llm
    if llm.on_laptop and not bridge.is_open(llm.user_id or ""):
        # The page that asks may be opening its bridge right now.
        await asyncio.sleep(1.5)
        if not bridge.is_open(llm.user_id or ""):
            return llm
    # Everybody's laptop has the same address.
    key = (llm.user_id or "", llm.api_base, llm.model)
    kept = _asked.get(key)
    if kept is None or time.monotonic() - kept[0] > _KEPT_SECONDS:
        found = await _ask_ollama(llm)
        kept = (time.monotonic(), found)
        if found is not None:
            _asked[key] = kept
        while len(_asked) > 500:
            _asked.pop(next(iter(_asked)))
    for name, value in (kept[1] or {}).items():
        if getattr(llm, name) in (None, True):
            setattr(llm, name, value)
    return llm


async def _ask_ollama(llm: ResolvedLlm) -> dict | None:
    """Ollama tells what a model can do. Other local servers do not, and then
    nothing is claimed. None when it could not be asked."""
    base = llm.api_base.rstrip("/").removesuffix("/v1")
    name = llm.model.split("/", 1)[-1]
    try:
        if llm.on_laptop:
            client = bridge.browser_client(llm.user_id or "", wait=1)
        else:
            client = httpx.AsyncClient(timeout=6) if allows_private() else public_client(timeout=6)
        async with asyncio.timeout(8), client:
            answer = await client.post(f"{base}/api/show", json={"model": name})
            if answer.status_code in (404, 405):
                return {}
            shown = answer.json()
            loaded = (await client.get(f"{base}/api/ps")).json()
        can = shown.get("capabilities")
        if not isinstance(can, list):
            return {}
        holds = next((v for k, v in (shown.get("model_info") or {}).items() if k.endswith(".context_length")), None)
        running = next((m.get("context_length") for m in loaded.get("models") or [] if m.get("name", "").split(":")[0] == name.split(":")[0]), None)
        return {
            "sees": "vision" in can,
            "native_tools": "tools" in can,
            "levels": ["none", "low", "medium", "high"] if "thinking" in can else [],
            # What it was started with counts, not what it could hold.
            "window": running or (min(int(holds), 32_000) if holds else None),
        }
    except Exception:
        return None


def longest_answer(llm: ResolvedLlm, effort: str | None, window: int) -> int:
    """How many tokens one reply may take. Thinking counts as part of it."""
    most = {"none": 8_000, "minimal": 8_000, "low": 12_000, "medium": 20_000, "high": 32_000, "xhigh": 48_000, "max": 64_000}
    words = most.get(effort or "", 16_000 if levels(llm) else 8_000)
    try:
        words = min(words, litellm.get_model_info(llm.model).get("max_output_tokens") or words)
    except Exception:
        pass
    return max(1_000, min(words, window // 4))
