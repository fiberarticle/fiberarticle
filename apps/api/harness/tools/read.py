"""Reading papers in full, and what the user's own runs produced."""

import asyncio
import re
from typing import Literal

from pydantic import BaseModel, Field

from db import execute, fetch_all, fetch_one
from harness import store
from harness.tools.base import Context, Result, ToolError, clip, outside, tool
from harness.tools.find import download, paper_line
from ingest.service import ingest_text, insert_paper, parse_pdf_bytes
from sources import unpaywall

_CHUNKS_A_PAGE = 2


class ReadPaper(BaseModel):
    source: int | None = Field(default=None, ge=1, description="Its number, 3 for [3].")
    paper_id: str | None = Field(default=None, description="Its id, when it is one of the user's papers.")
    page: int = Field(default=1, ge=1, description="Long papers come in pages.")


async def find_paper(ctx: Context, source: int | None, paper_id: str | None) -> tuple[dict | None, dict | None]:
    """(the user's stored paper, the numbered source). At least one is there."""
    noted = None
    if source is not None:
        noted = next((s for s in await store.sources(ctx.session_id) if s["n"] == source), None)
        if noted is None:
            raise ToolError(f"There is no source [{source}] in this conversation.")
        paper_id = noted.get("paper_id") or paper_id
    if paper_id:
        row = await fetch_one(
            "SELECT * FROM papers WHERE id::text = %s AND user_id = %s", paper_id, ctx.user_id
        )
        if row is None and noted is None:
            raise ToolError("The user has no paper with that id. Use list_my_work to see their papers.")
        return row, noted
    if noted is None:
        raise ToolError("Say which paper: give source or paper_id.")
    return None, noted


async def _bring_in(ctx: Context, noted: dict) -> dict | None:
    """Download a free full text and keep it among the user's papers."""
    urls = [noted.get("pdf")]
    arxiv = re.search(r"arxiv\.org/abs/([\w.\-/]+)", noted.get("url") or "")
    if arxiv:
        urls.append(f"https://arxiv.org/pdf/{arxiv.group(1)}")
    if noted.get("doi"):
        urls.append(await unpaywall.find_oa_pdf(noted["doi"]))
    for url in dict.fromkeys(filter(None, urls)):
        try:
            data, _ = await download(url)
            if data[:5] != b"%PDF-":
                continue
            text = await asyncio.to_thread(parse_pdf_bytes, data)
        except Exception:
            continue
        if len(text.split()) < 200:
            continue
        row = await insert_paper(
            ctx.user_id,
            {
                "source": "agent", "title": noted["title"], "authors": noted.get("authors") or [],
                "year": noted.get("year"), "venue": noted.get("venue"), "doi": noted.get("doi"),
                "url": noted.get("url"), "abstract": noted.get("quote"), "is_open_access": True,
                "oa_pdf_url": url, "cited_by_count": noted.get("cited_by") or 0,
            },
        )
        try:
            await ingest_text(str(row["id"]), ctx.user_id, text)
        except BaseException:
            # Half a paper would look like the whole of it later.
            await execute("DELETE FROM papers WHERE id = %s", row["id"])
            raise
        return row
    return None


@tool(
    "read_paper",
    """Read a paper's full text, a page at a time. Give the source number from a search, or the paper_id of one of
    the user's papers. When there is no free full text you get the abstract, and must say so if it matters.""",
    ReadPaper,
    lambda a: f"Reading {f'source [{a.source}]' if a.source else 'a paper'}" + (f", page {a.page}" if a.page > 1 else ""),
    seconds=240,
    helpers=True,
)
async def read_paper(ctx: Context, a: ReadPaper) -> Result:
    row, noted = await find_paper(ctx, a.source, a.paper_id)
    if row is None:
        row = await _bring_in(ctx, noted)
    paper = row or noted
    n = noted["n"] if noted else await ctx.source(row, str(row["id"]))
    if row is not None:
        if noted is not None and noted.get("paper_id") != str(row["id"]):
            await store.add_source(ctx.session_id, await _key(ctx, n), {"paper_id": str(row["id"])})
        chunks = await fetch_all(
            "SELECT content FROM chunks WHERE paper_id = %s ORDER BY id LIMIT %s OFFSET %s",
            row["id"],
            _CHUNKS_A_PAGE,
            (a.page - 1) * _CHUNKS_A_PAGE,
        )
        total = (await fetch_one("SELECT count(*) AS n FROM chunks WHERE paper_id = %s", row["id"]))["n"]
        pages = -(-total // _CHUNKS_A_PAGE)
        if chunks:
            text = clip("\n\n".join(c["content"] for c in chunks), ctx.room)
            head = f"[{n}] {paper['title']}, page {a.page} of {pages}. paper_id: {row['id']}"
            return Result(
                head + "\n" + outside(text, paper["title"]),
                {"sources": [n], "title": paper["title"], "page": a.page, "pages": pages, "full_text": True},
            )
        if total:
            raise ToolError(f"This paper has only {pages} pages.")
    about = (row or {}).get("abstract") or (noted or {}).get("quote")
    if not about:
        raise ToolError("There is no free full text and no abstract for this paper.")
    return Result(
        f"[{n}] {paper['title']}: no free full text was found, only this abstract.\n" + outside(about, paper["title"]),
        {"sources": [n], "title": paper["title"], "full_text": False},
    )


async def _key(ctx: Context, n: int) -> str:
    row = await fetch_one(
        "SELECT key FROM agent_sources WHERE session_id = %s AND n = %s", ctx.session_id, n
    )
    return row["key"]


async def own_run(ctx: Context, run_id: str) -> dict:
    row = await fetch_one("SELECT * FROM runs WHERE id::text = %s AND user_id = %s", run_id, ctx.user_id)
    if row is None:
        raise ToolError("The user has no research run with that id. Use list_my_work to find it.")
    return row


async def run_sources(ctx: Context, run_id: str) -> dict[int, int]:
    """A run numbers its papers for itself. This gives each the number it has
    in this conversation: {number in the run: number here}."""
    papers = await fetch_all(
        "SELECT * FROM papers WHERE run_id = %s AND user_id = %s ORDER BY created_at", run_id, ctx.user_id
    )
    return {i: await ctx.source(p, str(p["id"])) for i, p in enumerate(papers, 1)}


def renumber(text: str, numbers: dict[int, int]) -> str:
    def swap(match: re.Match) -> str:
        parts = [int(p) for p in re.findall(r"\d+", match.group(1))]
        return "".join(f"[{numbers[p]}]" for p in parts if p in numbers) or match.group(0)

    return re.sub(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]", swap, text)


class ReadRun(BaseModel):
    run_id: str
    part: Literal["report", "table", "findings", "papers"] = Field(
        default="report",
        description="report: the text. papers: the list. For a literature review also table (one row a paper) and "
        "findings (trends, methods, datasets, gaps, future work).",
    )
    page: int = Field(default=1, ge=1)


_CELLS = ("contribution", "methodology", "models", "dataset", "metrics", "results", "limitations", "unresolved", "opportunities")


@tool(
    "read_research",
    "Read what a research run or literature review produced. The source numbers in it are the ones to cite here.",
    ReadRun,
    lambda a: f"Reading the {'table' if a.part == 'table' else a.part} of your research",
)
async def read_research(ctx: Context, a: ReadRun) -> Result:
    run = await own_run(ctx, a.run_id)
    if run["status"] != "completed" and a.part != "papers":
        raise ToolError(f"This run is not finished: it is {run['status']}. Use wait_for_research.")
    numbers = await run_sources(ctx, a.run_id)
    if a.part == "papers":
        papers = await fetch_all(
            "SELECT * FROM papers WHERE run_id = %s AND user_id = %s ORDER BY created_at", a.run_id, ctx.user_id
        )
        text = "\n\n".join(paper_line(numbers[i], p, 200) for i, p in enumerate(papers, 1))
    elif a.part == "report":
        text = renumber(run["report"] or "", numbers)
    else:
        review = run.get("review")
        if not review:
            raise ToolError("Only a literature review has this. Read the report instead.")
        if a.part == "table":
            text = "\n\n".join(
                f"[{numbers.get(row.get('n'), row.get('n'))}] {row.get('title')} ({row.get('year') or 'no year'})\n"
                + "\n".join(f"- {cell}: {row[cell]}" for cell in _CELLS if row.get(cell))
                for row in review.get("matrix") or []
            )
        else:
            found = review.get("synthesis") or {}
            blocks = []
            for name, items in found.items():
                lines = []
                for item in items or []:
                    if isinstance(item, dict):
                        cited = "".join(f"[{numbers[p]}]" for p in item.get("papers") or [] if p in numbers)
                        words = [item.get("name") or item.get("title"), item.get("note") or item.get("rationale")]
                        lines.append("- " + ": ".join(w for w in words if w) + (f" {cited}" if cited else ""))
                    else:
                        lines.append(f"- {renumber(str(item), numbers)}")
                if lines:
                    blocks.append(name.replace("_", " ").upper() + "\n" + "\n".join(lines))
            text = "\n\n".join(blocks)
    if not text.strip():
        raise ToolError("There is nothing in this part of the run.")
    pages = -(-len(text) // ctx.room)
    if a.page > pages:
        raise ToolError(f"This has only {pages} pages.")
    piece = text[(a.page - 1) * ctx.room : a.page * ctx.room]
    return Result(
        f"{a.part.capitalize()} of \"{run['title'] or run['topic'][:120]}\", page {a.page} of {pages}\n"
        + outside(piece, "the research run"),
        {"run_id": a.run_id, "mode": run["mode"]},
    )
