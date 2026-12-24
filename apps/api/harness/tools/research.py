"""The research and literature review runs, as steps the agent can take.

The runs themselves are the app's own tested pipeline (agent/graph.py). The
agent starts one, waits for it and reads the result; it does not change how a
run works.
"""

import asyncio
from typing import Literal

from pydantic import BaseModel, Field

from db import fetch_one
from harness import store
from harness.tools.base import Context, Result, ToolError, clip, outside, tool
from harness.tools.read import find_paper, own_run, renumber, run_sources
from models import ExtractionColumn, ExtractionCreateIn, RunCreate, RunFilters
from subscriptions import run_allowance

_LOOK_EVERY = 3.0
_STAGES = {
    "plan": "Planning the research", "generate_queries": "Choosing search words", "search": "Searching the indexes",
    "dedupe_rank": "Ranking the papers", "screen": "Picking the papers that fit", "fetch_oa_pdfs": "Fetching full texts",
    "parse": "Reading the papers", "chunk_embed": "Indexing the papers", "extract": "Taking out the findings",
    "coverage_check": "Checking what is missing", "review_matrix": "Filling the evidence table",
    "review_synthesis": "Finding trends and gaps", "synthesize": "Writing the report", "report": "Finishing the report",
}


class StartResearch(BaseModel):
    topic: str = Field(min_length=10, max_length=2000, description="The topic or question, with the user's own limits.")
    kind: Literal["research", "literature_review"] = Field(
        default="research",
        description="research: a cited report. literature_review: also a table of every paper, trends, gaps, future work.",
    )
    criteria: str | None = Field(default=None, max_length=2000, description="What to include or leave out.")
    year_from: int | None = Field(default=None, ge=1800, le=2100)
    year_to: int | None = Field(default=None, ge=1800, le=2100)
    quartiles: list[Literal["Q1", "Q2", "Q3", "Q4"]] | None = None
    max_papers: int | None = Field(default=None, ge=5, le=60)
    must_use: list[int] | None = Field(
        default=None, max_length=20, description="Source numbers of papers that must be part of it."
    )


async def _spends_a_task(ctx: Context, a: StartResearch) -> dict | None:
    allowance = await run_allowance(ctx.user_id)
    if allowance is None or ctx.auto:
        return None
    left = allowance["limit"] - allowance["used"]
    if left <= 0:
        # Starting it gives the exact message about when the next ones open.
        return None
    return {
        "title": "Start a literature review?" if a.kind == "literature_review" else "Start a research task?",
        "detail": a.topic,
        "note": f"Uses 1 of the {left} research tasks you have left this month. It usually takes 15 to 40 minutes.",
        "yes": "Start",
    }


@tool(
    "start_research",
    """Start a deep research run: it searches four indexes, screens the papers, reads the free ones in full and
    writes a cited report. It takes 15 to 40 minutes, so use it for a report, a review or an article, never for a
    quick question. It returns a run_id at once; then use wait_for_research.""",
    StartResearch,
    lambda a: f"Starting {'a literature review' if a.kind == 'literature_review' else 'research'}: {a.topic[:90]}",
    changes=True,
    resumes=True,
    asks=_spends_a_task,
)
async def start_research(ctx: Context, a: StartResearch) -> Result:
    from routers.runs import create_run

    run_id = (await ctx.progress()).get("run_id")
    if run_id is None:
        seeds = []
        for n in a.must_use or []:
            row, noted = await find_paper(ctx, n, None)
            if row is None:
                raise ToolError(f"Read source [{n}] with read_paper first. Without its full text it cannot be required.")
            seeds.append(str(row["id"]))
        filters = RunFilters(
            year_from=a.year_from, year_to=a.year_to, quartiles=a.quartiles, max_papers=a.max_papers
        )
        run = await create_run(
            RunCreate(
                topic=a.topic, mode=a.kind, criteria=a.criteria, seed_paper_ids=seeds or None,
                filters=filters if filters.model_dump(exclude_none=True, exclude_defaults=True) else None,
            ),
            ctx.user_id,
        )
        run_id = run.id
        await ctx.keep(run_id=run_id)
    return Result(
        f"Started. run_id: {run_id}. Use wait_for_research to wait for it.", {"run_id": run_id, "mode": a.kind}
    )


class WaitFor(BaseModel):
    run_id: str


@tool(
    "wait_for_research",
    """Wait until a research run is finished and get the beginning of its report. If the user writes meanwhile, it
    comes back early so you can answer; then call it again.""",
    WaitFor,
    lambda a: "Researching",
    changes=True,
    resumes=True,
    repeats=True,
    seconds=2.5 * 3600,
)
async def wait_for_research(ctx: Context, a: WaitFor) -> Result:
    from routers.runs import resume_failed_run

    await own_run(ctx, a.run_id)
    told = None
    while True:
        run = await fetch_one(
            """
            SELECT r.*, (SELECT count(*) FROM papers p WHERE p.run_id = r.id) AS papers FROM runs r WHERE r.id = %s
            """,
            a.run_id,
        )
        if run is None:
            raise ToolError("The user deleted this run.")
        if run["status"] == "completed":
            numbers = await run_sources(ctx, a.run_id)
            report = renumber(run["report"] or "", numbers)
            more = f"Read the rest with read_research (run_id {a.run_id})."
            return Result(
                f"Finished with {run['papers']} papers. run_id: {a.run_id}\n"
                + outside(clip(report, ctx.room, more), "the research run"),
                {"run_id": a.run_id, "mode": run["mode"], "papers": run["papers"], "title": run["title"] or run["topic"][:120]},
            )
        if run["status"] == "cancelled":
            raise ToolError("The user stopped this run.")
        if run["status"] == "failed":
            tries = (await ctx.progress()).get("tries", 0)
            if tries >= 2 or "interrupted" not in (run["error"] or ""):
                raise ToolError(f"The run failed: {run['error']}")
            # Our own restart broke it off. It goes on from where it was.
            await ctx.keep(tries=tries + 1)
            await resume_failed_run(a.run_id, ctx.user_id)
            continue
        facts = (run["stage"], run["papers"])
        if facts != told:
            told = facts
            await ctx.tell(
                _STAGES.get(run["stage"] or "plan", "Researching"),
                run_id=a.run_id, stage=run["stage"], papers=run["papers"],
            )
        if await ctx.user_waits():
            return Result(
                f"Still working ({_STAGES.get(run['stage'] or 'plan')}), {run['papers']} papers so far. The user has "
                "written something: answer that first, then wait again if they still want this.",
                {"run_id": a.run_id, "early": True},
            )
        await asyncio.sleep(_LOOK_EVERY)


class Column(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    what: str = Field(min_length=1, max_length=400, description="What to look for in each paper.")


class MakeTable(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    sources: list[int] = Field(min_length=1, max_length=50, description="Source numbers of the papers.")
    columns: list[Column] = Field(min_length=1, max_length=20)


@tool(
    "make_table",
    """Take the same facts out of several papers into a table the user can download as CSV, each with a quote from
    the paper. The papers must have been read with read_paper or belong to the user.""",
    MakeTable,
    lambda a: f"Filling a table: {a.title}",
    changes=True,
    resumes=True,
    seconds=3600,
)
async def make_table(ctx: Context, a: MakeTable) -> Result:
    from routers.extractions import create_extraction

    table_id = (await ctx.progress()).get("table_id")
    if table_id is None:
        ids, unread = [], []
        for n in a.sources:
            row, _ = await find_paper(ctx, n, None)
            (ids if row else unread).append(str(row["id"]) if row else f"[{n}]")
        if unread:
            raise ToolError(f"Read {', '.join(unread)} with read_paper first, or leave them out.")
        made = await create_extraction(
            ExtractionCreateIn(
                name=a.title, paper_ids=ids,
                columns=[ExtractionColumn(name=c.name, description=c.what) for c in a.columns],
            ),
            ctx.user_id,
        )
        table_id = made.id
        await ctx.keep(table_id=table_id)
    while True:
        row = await fetch_one("SELECT * FROM extractions WHERE id::text = %s AND user_id = %s", table_id, ctx.user_id)
        if row is None:
            raise ToolError("The user deleted this table.")
        done, total = len(row["rows"] or []), len(row["paper_ids"] or [])
        if row["status"] == "ready":
            break
        if row["status"] == "failed":
            raise ToolError(f"The table could not be finished: {row['error']}")
        await ctx.tell(f"{done} of {total} papers", table_id=table_id)
        await asyncio.sleep(_LOOK_EVERY)
    numbers = {}
    for item in row["rows"]:
        numbers[item["paper_id"]] = await ctx.source({"title": item["title"], "year": item.get("year")}, item["paper_id"])
    lines = [
        f"[{numbers[item['paper_id']]}] {item['title']}\n"
        + "\n".join(f"- {name}: {cell['value']}" for name, cell in item["cells"].items())
        for item in row["rows"]
    ]
    return Result(
        f"The table is ready (table_id {table_id}).\n" + outside(clip("\n\n".join(lines), ctx.room), "the papers"),
        {"table_id": table_id, "title": a.title, "rows": done},
    )
