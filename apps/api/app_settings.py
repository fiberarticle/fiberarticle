"""Settings the owner changes on the Admin page, without a new deploy. What is
not set there comes from the environment (config.py). Keys are never here."""

import time

from pydantic import BaseModel, Field

from config import get_settings
from db import execute, fetch_one, jsonb

_KEPT_SECONDS = 20
_kept: tuple[float, "AppSettings"] | None = None

Efforts = list[str]


class AppSettings(BaseModel):
    # Fiberarticle AI: the model for everyone without a key or model of their own.
    model: str = Field(default="", max_length=200)
    fast_model: str = Field(default="", max_length=200)
    # What it holds, in tokens (0: from LiteLLM's list), sees and offers.
    context: int = Field(default=0, ge=0, le=20_000_000)
    sees: bool | None = None
    efforts: Efforts = Field(default_factory=list, max_length=7)
    # Tokens of Fiberarticle AI one account may use a day in the agent. 0: no limit.
    daily_tokens: int = Field(default=1_000_000, ge=0)
    # The agent is for every paid account. True: only admins see it.
    agent_closed: bool = False


def _from_environment() -> AppSettings:
    s = get_settings()
    return AppSettings(
        model=s.fiberarticle_ai_model, fast_model=s.fiberarticle_ai_fast_model, context=s.fiberarticle_ai_context,
        sees=s.fiberarticle_ai_sees_images,
        efforts=[x.strip() for x in s.fiberarticle_ai_efforts.split(",") if x.strip()],
    )


async def app_settings() -> AppSettings:
    global _kept
    if _kept is None or time.monotonic() - _kept[0] > _KEPT_SECONDS:
        row = await fetch_one("SELECT value FROM app_settings WHERE id = 1")
        saved = {k: v for k, v in (row["value"] if row else {}).items() if k in AppSettings.model_fields}
        _kept = (time.monotonic(), _from_environment().model_copy(update=saved))
    return _kept[1]


async def save(new: AppSettings) -> None:
    global _kept
    await execute(
        """
        INSERT INTO app_settings (id, value) VALUES (1, %s)
        ON CONFLICT (id) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """,
        jsonb(new.model_dump()),
    )
    _kept = None


def forget() -> None:
    """For tests."""
    global _kept
    _kept = None
