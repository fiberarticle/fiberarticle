"""Finding things: papers in the world's indexes, the user's own work, and pages."""

import asyncio
import re
from html.parser import HTMLParser
from typing import Literal

from pydantic import BaseModel, Field

from config import get_settings
from db import fetch_all
from harness import store
from harness.tools.base import Context, Result, ToolError, clip, outside, tool
from ingest.service import MAX_PDF_BYTES, parse_pdf_bytes
from rag.embeddings import embed_query
from sources import arxiv, crossref, openalex, semantic_scholar
from sources.base import normalize_doi
from util.retry import get_with_retry
from util.safe_http import public_client

_INDEXES = {
    "OpenAlex": openalex.search,
    "Crossref": crossref.search,
    "arXiv": arxiv.search,
    "Semantic Scholar": semantic_scholar.search,
}


def paper_line(n: int, paper: dict, chars: int = 500) -> str:
    authors = paper.get("authors") or []
    who = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
    facts = [str(paper.get("year") or "no year"), paper.get("venue") or ""]
    if paper.get("cited_by_count"):
        facts.append(f"cited by {paper['cited_by_count']}")
    facts.append("free full text" if paper.get("oa_pdf_url") else "abstract only so far")
    about = " ".join((paper.get("abstract") or "No abstract.").split())
    return f"[{n}] {paper['title']}\n{who} ({'; '.join(f for f in facts if f)})\n{clip(about, chars)}"


class SearchPapers(BaseModel):
    query: str = Field(min_length=2, max_length=300, description="A few key words, in English. Not a sentence.")
    year_from: int | None = Field(default=None, ge=1800, le=2100, description="Only papers from this year on.")
    limit: int = Field(default=8, ge=1, le=20)


@tool(
    "search_papers",
    """Search OpenAlex, Crossref, arXiv and Semantic Scholar for published papers. Every paper gets a source
    number like [3] to cite. For a question, run two or three different searches rather than one.""",
    SearchPapers,
    lambda a: f"Searching papers: {a.query}",
    helpers=True,
)
async def search_papers(ctx: Context, a: SearchPapers) -> Result:
    down: list[str] = []

    async def ask(name: str, search) -> list[dict]:
        try:
            return await asyncio.wait_for(search(a.query, limit=max(a.limit, 8)), timeout=20)
        except Exception:
            down.append(name)
            return []

    found = await asyncio.gather(*(ask(name, search) for name, search in _INDEXES.items()))
    if len(down) == len(_INDEXES):
        raise ToolError("None of the paper indexes answered. Try again in a moment, or say that the search is down.")
    # The best of each index in turn; the same paper from two indexes is one,
    # with the facts of both.
    merged: dict[str, dict] = {}
    names: dict[str, str] = {}
    for rank in range(max(map(len, found))):
        for papers in found:
            if rank >= len(papers):
                continue
            paper = papers[rank]
            if a.year_from and (paper.get("year") or 0) < a.year_from:
                continue
            title = re.sub(r"\W+", "", paper["title"].lower())
            doi = normalize_doi(paper.get("doi"))
            key = (names.get(doi) if doi else None) or names.get(title) or title
            for name in filter(None, (doi, title)):
                names[name] = key
            known = merged.setdefault(key, {})
            for field, value in paper.items():
                if value and not known.get(field):
                    known[field] = value
            known["_seen"] = known.get("_seen", 0) + 1
    # Found by more than one index first; otherwise the order they came in.
    papers = sorted(merged.values(), key=lambda p: -p["_seen"])[: a.limit]
    if not papers:
        return Result(f"No papers found for \"{a.query}\". Try fewer or more common words.", {"found": 0})
    numbers = [await ctx.source(p) for p in papers]
    lines = "\n\n".join(paper_line(n, p) for n, p in zip(numbers, papers))
    note = f"\n\n(No answer from {', '.join(down)}.)" if down else ""
    return Result(
        outside(clip(lines, ctx.room), "paper indexes") + note,
        {"found": len(papers), "sources": numbers, "down": down},
    )


class SearchMine(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    run_id: str | None = Field(default=None, description="Only papers of this research run.")
    paper_id: str | None = Field(default=None, description="Only inside this paper.")


@tool(
    "search_my_papers",
    """Search the full text of the papers the user uploaded or that their research runs have read. Use this first
    when they speak of "my papers", an attached file, or earlier research.""",
    SearchMine,
    lambda a: f"Searching your papers: {a.query}",
    helpers=True,
)
async def search_my_papers(ctx: Context, a: SearchMine) -> Result:
    vector = str(await embed_query(a.query))
    where, values = "", []
    for column, value in (("ch.run_id", a.run_id), ("ch.paper_id", a.paper_id)):
        if value:
            where += f" AND {column}::text = %s"
            values.append(value)
    rows = await fetch_all(
        f"""
        SELECT ch.content, p.* FROM chunks ch JOIN papers p ON p.id = ch.paper_id
         WHERE ch.user_id = %s{where} ORDER BY ch.embedding <=> %s::vector LIMIT 7
        """,
        ctx.user_id,
        *values,
        vector,
    )
    if not rows:
        return Result("The user has no papers with readable text here. Use search_papers instead.", {"found": 0})
    lines, numbers = [], []
    for row in rows:
        n = await ctx.source(row, str(row["id"]), row["content"])
        numbers.append(n)
        lines.append(f"[{n}] {row['title']} (paper_id {row['id']})\n{clip(row['content'], ctx.room // 8)}")
    return Result(
        outside("\n\n".join(lines), "the user's papers"),
        {"found": len(set(numbers)), "sources": sorted(set(numbers))},
    )


class ListWork(BaseModel):
    kind: Literal["research", "articles", "papers", "tables"]
    containing: str | None = Field(default=None, max_length=200, description="Words from the title.")


_WORK = {
    "research": ("runs", "COALESCE(title, topic)", "mode || ', ' || status", "run_id"),
    "articles": ("documents", "title", "template || ', ' || status", "document_id"),
    "papers": ("papers", "title", "COALESCE(year::text, 'no year') || CASE WHEN full_text_parsed THEN ', full text' ELSE '' END", "paper_id"),
    "tables": ("extractions", "name", "status", "table_id"),
}


@tool(
    "list_my_work",
    "List the user's own research runs, articles, papers or tables, newest first, with the ids other tools need.",
    ListWork,
    lambda a: f"Looking through your {a.kind}",
    repeats=True,
)
async def list_my_work(ctx: Context, a: ListWork) -> Result:
    table, title, facts, name = _WORK[a.kind]
    rows = await fetch_all(
        f"""
        SELECT id, {title} AS title, {facts} AS facts, created_at FROM {table}
         WHERE user_id = %s AND {title} ILIKE %s ORDER BY created_at DESC LIMIT 25
        """,
        ctx.user_id,
        f"%{(a.containing or '').replace('%', '')}%",
    )
    if not rows:
        return Result(f"The user has no {a.kind} here.", {"found": 0})
    return Result(
        "\n".join(f"- {r['title'][:160]} ({r['facts']}, {r['created_at']:%d %b %Y}) {name}: {r['id']}" for r in rows),
        {"found": len(rows)},
    )


class SearchWikipedia(BaseModel):
    query: str = Field(min_length=2, max_length=200)


@tool(
    "search_wikipedia",
    "Look up general facts, people, places, organisations and terms. Not for research evidence: use search_papers for that.",
    SearchWikipedia,
    lambda a: f"Looking up: {a.query}",
    helpers=True,
)
async def search_wikipedia(ctx: Context, a: SearchWikipedia) -> Result:
    # Wikimedia asks for a name and a contact of the service that calls.
    agent = f"Fiberarticle/1.0 (https://fiberarticle.com; {get_settings().contact_email})"
    res = await get_with_retry(
        "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": a.query, "gsrlimit": 4,
            "prop": "extracts|info", "exintro": 1, "explaintext": 1, "exlimit": "max", "inprop": "url",
        },
        headers={"User-Agent": agent},
        timeout=15,
    )
    if res.status_code != 200:
        raise ToolError("Wikipedia did not answer. Go on without it, or say this could not be looked up.")
    pages = sorted((res.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 9))
    lines, numbers = [], []
    for page in pages:
        text = " ".join((page.get("extract") or "").split())
        if not text:
            continue
        n = await ctx.source({"title": f"Wikipedia: {page['title']}", "url": page.get("fullurl")}, quote=text)
        numbers.append(n)
        lines.append(f"[{n}] {page['title']}\n{clip(text, 1500)}")
    if not lines:
        return Result(f"Wikipedia has nothing on \"{a.query}\".", {"found": 0})
    return Result(outside("\n\n".join(lines), "Wikipedia"), {"found": len(lines), "sources": numbers})


class OpenPage(BaseModel):
    url: str = Field(min_length=8, max_length=2000)


class _Words(HTMLParser):
    """The readable text of a page."""

    _HIDDEN = {"script", "style", "noscript", "svg", "nav", "footer", "form", "template", "iframe", "head"}
    _LINES = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self._hidden = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        self._in_title = tag == "title"
        self._hidden += tag in self._HIDDEN
        if tag in self._LINES:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        self._in_title = False
        if tag in self._HIDDEN:
            self._hidden = max(0, self._hidden - 1)

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._hidden:
            self.parts.append(data)

    def text(self) -> str:
        lines = (" ".join(line.split()) for line in "".join(self.parts).split("\n"))
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


async def download(url: str, limit: int = MAX_PDF_BYTES) -> tuple[bytes, str]:
    """A file from the public internet, and its type."""
    try:
        async with public_client(timeout=40, follow_redirects=True, max_redirects=6) as client:
            async with client.stream("GET", url, headers={"User-Agent": "Fiberarticle/1.0"}) as res:
                if res.status_code != 200:
                    raise ToolError(f"The page answered with an error ({res.status_code}).")
                data = bytearray()
                async for piece in res.aiter_bytes():
                    data += piece
                    if len(data) > limit:
                        raise ToolError("That file is too large to open.")
                return bytes(data), res.headers.get("content-type", "").lower()
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError("That address could not be opened.") from exc


def _bare(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url.strip().lower()).rstrip("/").split("#")[0]


@tool(
    "open_page",
    """Open a web page or PDF and read its text. Only addresses the user wrote or that a tool returned can be
    opened, never one you made up. For papers use read_paper.""",
    OpenPage,
    lambda a: f"Opening {_bare(a.url)[:80]}",
    helpers=True,
)
async def open_page(ctx: Context, a: OpenPage) -> Result:
    if not re.match(r"https?://", a.url, re.IGNORECASE):
        raise ToolError("Give the full address, starting with https://")
    # An address made up on the spot could carry the user's words to a
    # stranger, which is what a hidden instruction in a page would ask for.
    wanted = _bare(a.url)
    seen = " ".join(m.content for m in ctx.log.messages if m.role in ("user", "tool")).lower()
    listed = {_bare(s.get("url") or "") for s in await store.sources(ctx.session_id)}
    if wanted not in listed and not re.search(re.escape(wanted) + r"(?![\w/?=&%-])", seen):
        raise ToolError("This address was not given by the user or by a tool, so it cannot be opened.")
    data, kind = await download(a.url)
    if data[:5] == b"%PDF-":
        title, text = a.url.rsplit("/", 1)[-1], await asyncio.to_thread(parse_pdf_bytes, data)
    elif "html" in kind or data.lstrip()[:1] == b"<":
        words = _Words()
        words.feed(data.decode("utf-8", errors="replace"))
        title, text = " ".join(words.title.split()) or wanted, words.text()
    elif kind.startswith(("text/", "application/json")):
        title, text = wanted, data.decode("utf-8", errors="replace")
    else:
        raise ToolError("That file is not a page or document that can be read.")
    if not text.strip():
        raise ToolError("The page has no readable text. It may need a browser or a login.")
    n = await ctx.source({"title": title, "url": a.url}, quote=text)
    return Result(f"[{n}] {title}\n" + outside(clip(text, ctx.room), a.url), {"sources": [n]})
