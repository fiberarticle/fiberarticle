"""Reading what the user attached."""

from pydantic import BaseModel, Field

from db import execute, fetch_all, fetch_one
from harness.files import about
from harness.tools.base import Context, Result, ToolError, outside, tool
from ingest.service import ingest_text, insert_paper


async def own_file(ctx: Context, file_id: str) -> dict:
    row = await fetch_one("SELECT * FROM agent_files WHERE id::text = %s AND user_id = %s", file_id, ctx.user_id)
    if row is None:
        raise ToolError("There is no file with that id. Use list_files.")
    if row["status"] != "ready":
        raise ToolError(f"This file could not be read: {row['error'] or 'it is still being read'}")
    return row


class ReadFile(BaseModel):
    file_id: str
    page: int = Field(default=1, ge=1, description="Long files come in pages.")
    find: str | None = Field(default=None, max_length=200, description="Only the places with these words.")


@tool(
    "read_file",
    "Read a file the user attached, a page at a time, or find words in it. Recordings are read as what was said, with times.",
    ReadFile,
    lambda a: f"Looking for \"{a.find}\" in the file" if a.find else "Reading the file" + (f", page {a.page}" if a.page > 1 else ""),
    helpers=True,
)
async def read_file(ctx: Context, a: ReadFile) -> Result:
    row = await own_file(ctx, a.file_id)
    text = row["text"] or ""
    if not text:
        raise ToolError("This file has no text. If it is a picture, you see it in the user's message when your model can.")
    show = {"file_id": a.file_id, "name": row["name"], "kind": row["kind"]}
    if a.find:
        low, words, spots, at = text.lower(), a.find.lower(), [], -1
        while len(spots) < 12 and (at := low.find(words, at + 1)) >= 0:
            if not spots or at > spots[-1] + 600:
                spots.append(at)
        if not spots:
            return Result(f"\"{a.find}\" is not in {row['name']}.", show)
        found = "\n...\n".join(text[max(0, s - 300) : s + 500] for s in spots)
        return Result(f"{len(spots)} place(s) in {row['name']}\n" + outside(found[: ctx.room * 2], row["name"]), show)
    pages = -(-len(text) // ctx.room)
    if a.page > pages:
        raise ToolError(f"This file has only {pages} pages.")
    piece = text[(a.page - 1) * ctx.room : a.page * ctx.room]
    return Result(f"{row['name']}, page {a.page} of {pages}\n" + outside(piece, row["name"]), {**show, "page": a.page, "pages": pages})


class NoArguments(BaseModel):
    pass


@tool("list_files", "List the files attached in this conversation, with their ids.", NoArguments, lambda a: "Looking at your files", repeats=True)
async def list_files(ctx: Context, a: NoArguments) -> Result:
    rows = await fetch_all("SELECT * FROM agent_files WHERE session_id = %s ORDER BY created_at", ctx.session_id)
    if not rows:
        return Result("No files are attached here.")
    return Result("\n".join(f"- {r['name']} ({about(r)}) file_id: {r['id']}" for r in rows))


class FileToPapers(BaseModel):
    file_id: str
    title: str = Field(min_length=3, max_length=400, description="The paper's own title, as it stands in the file.")
    authors: list[str] = Field(default_factory=list, max_length=60)
    year: int | None = Field(default=None, ge=1500, le=2100)


@tool(
    "add_file_as_paper",
    """Put an attached paper among the user's papers. It gets a source number, can be cited, used in tables and
    required in a research run (must_use). Read its first page for the title, authors and year.""",
    FileToPapers,
    lambda a: f"Adding to your papers: {a.title[:80]}",
    changes=True,
    resumes=True,
    seconds=300,
)
async def add_file_as_paper(ctx: Context, a: FileToPapers) -> Result:
    row = await own_file(ctx, a.file_id)
    if row["kind"] != "document" or not row["text"]:
        raise ToolError("Only a document with text can become a paper.")
    paper = await fetch_one("SELECT * FROM papers WHERE id = %s AND user_id = %s", row["paper_id"], ctx.user_id) if row["paper_id"] else None
    if paper is None:
        paper = await insert_paper(
            ctx.user_id, {"source": "upload", "title": a.title, "authors": a.authors, "year": a.year, "is_open_access": False}
        )
        try:
            await ingest_text(str(paper["id"]), ctx.user_id, row["text"])
        except BaseException:
            await execute("DELETE FROM papers WHERE id = %s", paper["id"])
            raise
        await execute("UPDATE agent_files SET paper_id = %s WHERE id = %s", paper["id"], row["id"])
    n = await ctx.source(paper, str(paper["id"]), row["text"][:400])
    return Result(f"Added as source [{n}], paper_id {paper['id']}.", {"sources": [n], "title": a.title})
