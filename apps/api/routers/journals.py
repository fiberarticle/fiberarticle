"""The journal and conference finder on the public website. It comes with the
yearly plan only: anyone may open the page, but a search needs the pass the web
app gives a signed-in visitor, and a yearly plan running on that account.

The text people send may be an unpublished paper. It is matched in memory and
dropped: it is never stored, never logged and never sent to anyone else.
"""

import asyncio
import logging
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response

import billing
from config import get_settings
from journals.limits import RateLimit, visitor
from journals.service import Finder, IndexMissing, MatchRequest, TooLittleText
from security import get_finder_claims

logger = logging.getLogger("fiberarticle.journals")

router = APIRouter(prefix="/v1/journals", tags=["journals"])

# A whole campus often shares one address, so this leaves room for a workshop.
_limit = RateLimit(((120, 60), (2000, 3600)))
_turns = asyncio.Semaphore(3)


@lru_cache
def finder() -> Finder:
    folder = Path(get_settings().journal_index_dir)
    return Finder(folder if folder.is_absolute() else Path(__file__).resolve().parent.parent / folder)


async def _answer(work, *args) -> dict:
    try:
        async with _turns:
            return await asyncio.to_thread(work, *args)
    except IndexMissing:
        raise HTTPException(503, "The journal finder is being updated. Try again in a few minutes.") from None
    except TooLittleText:
        raise HTTPException(
            422, "Add a little more about your paper: its topic, method and what you studied, in English."
        ) from None
    except Exception as error:
        # The error's own text could quote the paper, so only its type is kept.
        logger.error("journal match failed: %s", type(error).__name__)
        raise HTTPException(500, "Something went wrong on our side. Try again.") from None


async def _standing(request: Request) -> str:
    """See billing.finder_standing. Admins always pass, as everywhere."""
    try:
        claims = await get_finder_claims(request)
    except HTTPException:
        raise HTTPException(401, "Refresh this page and sign in to use the journal finder.") from None
    return "open" if claims.get("role") == "admin" else await billing.finder_standing(claims["sub"])


async def _yearly_only(standing: str = Depends(_standing)) -> None:
    if standing != "open":
        raise HTTPException(402, "The journal finder comes with the yearly plan.")


@router.get("/access")
async def access(response: Response, standing: str = Depends(_standing)) -> dict:
    """Lets the page show the plan before anything is typed. It protects
    nothing: /match checks again."""
    response.headers["Cache-Control"] = "no-store"
    return {"standing": standing}


@router.get("/meta")
async def meta(response: Response) -> dict:
    response.headers["Cache-Control"] = "public, max-age=600"
    return await _answer(finder().meta)


@router.post("/match", dependencies=[Depends(_yearly_only)])
async def match(body: MatchRequest, request: Request, response: Response) -> dict:
    seconds = _limit.wait(visitor(request))
    if seconds:
        raise HTTPException(
            429,
            "That is a lot of searches in a short time. Wait a little and try again.",
            {"Retry-After": str(seconds)},
        )
    response.headers["Cache-Control"] = "no-store"
    return await _answer(finder().match, body)
