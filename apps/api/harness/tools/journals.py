"""Matching a paper with journals and conferences, on the yearly plan's terms."""

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

import billing
from harness.tools.base import Context, Result, ToolError, tool
from journals.service import MAX_TEXT, Filters, MatchRequest


class FindJournals(BaseModel):
    about: str = Field(min_length=30, max_length=MAX_TEXT, description="The paper's title and abstract, or what it studied and how, in English.")
    kind: Literal["journal", "conference"] = "journal"
    quartiles: list[Literal["Q1", "Q2", "Q3", "Q4"]] = Field(default_factory=list)
    ranks: list[Literal["A*", "A", "B", "C"]] = Field(default_factory=list, description="For conferences.")
    in_scopus: bool = False
    open_access: bool = False
    no_fee: bool = False
    max_fee: int | None = Field(default=None, ge=1, le=100_000, description="Highest author fee in US dollars.")
    max_weeks: int | None = Field(default=None, ge=1, le=200, description="Longest usual wait until publication.")
    sort: Literal["fit", "quartile", "fastest", "cheapest"] = "fit"


def _line(place: int, v: dict) -> str:
    facts = [v["publisher"], v["country"]]
    if v["kind"] == "journal":
        facts.append(f"{v['quartile']} in {v['quartile_in']}" if v["quartile"] else "no quartile")
    else:
        facts.append(f"rank {v['core']['rank']}" if v["core"] else "not ranked")
    facts.append("in Scopus" if v["scopus"] else "not in Scopus")
    if v["open_access"]:
        facts.append({"none": "no author fee", "yes": f"fee {v['fee_amount'] or 'yes'}"}.get(v["fee"], "fee not stated"))
        if v["review_weeks"]:
            facts.append(f"about {v['review_weeks']} weeks to publication")
    why = f"Often covers {', '.join(v['topics'])}." if v.get("topics") else ""
    return f"{place}. {v['name']} ({'; '.join(f for f in facts if f)}). Fit: {v['fit_label']}. {why} {v['url']}"


@tool(
    "find_journals",
    """Match a paper with real journals or conferences from the official lists, with quartile, Scopus status,
    author fee and usual wait. Never name a journal from memory: use this.""",
    FindJournals,
    lambda a: f"Matching {a.kind}s",
)
async def find_journals(ctx: Context, a: FindJournals) -> Result:
    from routers.journals import _answer, finder

    if not ctx.is_admin and await billing.finder_standing(ctx.user_id) != "open":
        raise ToolError(
            "The Journal Finder comes with the yearly plan, which this user does not have. Tell them so in one "
            "sentence. Do not suggest journals from memory instead."
        )
    try:
        ready = finder()
    except HTTPException as exc:
        raise ToolError(
            "The Journal Finder is not available right now. Tell the user so, do not call it again in this turn, and "
            "do not suggest journals from memory."
        ) from exc
    found = await _answer(
        ready.match,
        MatchRequest(
            text=a.about, kind=a.kind, sort=a.sort,
            filters=Filters(
                quartiles=a.quartiles if a.kind == "journal" else [], ranks=a.ranks if a.kind == "conference" else [],
                scopus=a.in_scopus, open_access=a.open_access, no_fee=a.no_fee, max_fee=a.max_fee, max_weeks=a.max_weeks,
            ),
        ),
    )
    venues = found["results"][:12]
    if not venues:
        return Result(
            f"None pass these filters. Without them {found['in_field']} are in this field. Loosen one and say which.",
            {"found": 0},
        )
    dates = found["sources"]
    return Result(
        f"{found['total']} match, the best {len(venues)}:\n"
        + "\n".join(_line(i, v) for i, v in enumerate(venues, 1))
        + f"\nFrom Scopus ({dates['scopus']}), SCImago {dates['scimago']}, DOAJ ({dates['doaj']}). Ask the user to check "
        "the journal's own page before sending.",
        {
            "found": found["total"],
            "venues": [
                {k: v[k] for k in ("name", "kind", "publisher", "country", "quartile", "quartile_in", "core", "scopus",
                                   "open_access", "fee", "fee_amount", "review_weeks", "url", "fit_label")}
                for v in venues
            ],
        },
    )
