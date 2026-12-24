"""Articles: writing, changing, checking and handing them over.

An article numbers its references for itself, in the order of its run's papers.
Those numbers are kept as they are here, since the editor and every export
follow them. The model is told so wherever it could mix them up.
"""

import asyncio
import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field

from citations import catalog
from db import execute, fetch_all, fetch_one, jsonb
from harness.tools.base import Context, Result, ToolError, clip, tool
from harness.tools.read import own_run
from llm.client import _apply_style_rules
from models import DocumentCreate, DocumentTemplate

_KEEP_VERSIONS = 40
_MARK = re.compile(r"\[(\d{1,3}(?:\s*[,-]\s*\d{1,3})*)\]")
_HOLE = re.compile(r"\[[^\]\n]*placeholder[^\]\n]*\]", re.IGNORECASE)


async def own_article(ctx: Context, document_id: str) -> dict:
    row = await fetch_one(
        "SELECT * FROM documents WHERE id::text = %s AND user_id = %s", document_id, ctx.user_id
    )
    if row is None:
        raise ToolError("The user has no article with that id. Use list_my_work to find it.")
    return row


async def references(ctx: Context, article: dict) -> list[dict]:
    if not article["run_id"]:
        return []
    return await fetch_all(
        "SELECT * FROM papers WHERE run_id = %s AND user_id = %s ORDER BY created_at", article["run_id"], ctx.user_id
    )


def cited(text: str) -> set[int]:
    numbers: set[int] = set()
    for group in _MARK.findall(text):
        for part in group.split(","):
            ends = [int(n) for n in re.findall(r"\d+", part)]
            numbers |= set(range(ends[0], ends[-1] + 1)) if ends[-1] - ends[0] < 40 else set(ends)
    return numbers


def _wrong(text: str, papers: list[dict]) -> str | None:
    bad = sorted(n for n in cited(text) if not 1 <= n <= len(papers))
    if not bad:
        return None
    return (
        f"Nothing was changed: {', '.join(f'[{n}]' for n in bad)} is not in this article's reference list, which goes "
        f"from [1] to [{len(papers)}]. The numbers of this conversation are different ones. See read_article."
        if papers
        else "Nothing was changed: this article has no reference list, so it cannot cite by number."
    )


class CreateArticle(BaseModel):
    run_id: str = Field(description="The finished research run it is written from.")
    template: DocumentTemplate = "generic"


@tool(
    "create_article",
    """Write a complete article (abstract to conclusion, with references) from a finished research run. For an
    article on a new topic, run start_research first. Takes a few minutes.""",
    CreateArticle,
    lambda a: "Writing the article",
    changes=True,
    resumes=True,
    seconds=2 * 3600,
)
async def create_article(ctx: Context, a: CreateArticle) -> Result:
    from routers.documents import create_document
    from writer.generate import PLANNED_SECTION_COUNT

    await own_run(ctx, a.run_id)
    kept = await ctx.progress()
    document_id = kept.get("document_id")
    if document_id is None:
        made = await create_document(a.run_id, DocumentCreate(template=a.template), ctx.user_id)
        document_id = made.id
        await ctx.keep(document_id=document_id)
    while True:
        article = await own_article(ctx, document_id)
        done = len(article["sections"] or [])
        if article["status"] == "ready":
            break
        if article["status"] == "failed":
            if "interrupted" in (article["error"] or "") and not kept.get("again"):
                await execute("DELETE FROM documents WHERE id = %s", document_id)
                await ctx.keep(document_id=None, again=True)
                return await create_article(ctx, a)
            raise ToolError(f"The article could not be finished: {article['error']}")
        await ctx.tell(f"{done} of {PLANNED_SECTION_COUNT} sections written", document_id=document_id)
        await asyncio.sleep(2)
    return Result(
        f"The article is written. document_id: {document_id}\n{_outline(article)}\n"
        "Results and figures that need the user's own experiments are marked as placeholders. Tell the user.",
        _card(article),
    )


def _card(article: dict) -> dict:
    return {
        "document_id": str(article["id"]), "title": article["title"], "sections": len(article["sections"] or []),
        "words": sum(len((s.get("content") or "").split()) for s in article["sections"] or []),
    }


def _outline(article: dict) -> str:
    lines = [f"Title: {article['title']}"]
    for i, s in enumerate(article["sections"] or [], 1):
        lines.append(f"{i}. {s.get('heading') or 'Untitled'} ({len((s.get('content') or '').split())} words)")
    return "\n".join(lines)


class ReadArticle(BaseModel):
    document_id: str
    section: int | None = Field(default=None, ge=1, description="Its place, 1 for the first. Leave out for the outline.")


@tool(
    "read_article",
    "Read one of the user's articles: its outline and reference list, or the full text of one section.",
    ReadArticle,
    lambda a: f"Reading {'section ' + str(a.section) if a.section else 'the outline'} of your article",
    repeats=True,
)
async def read_article(ctx: Context, a: ReadArticle) -> Result:
    article = await own_article(ctx, a.document_id)
    sections = article["sections"] or []
    if a.section is None:
        papers = await references(ctx, article)
        listed = "\n".join(f"[{i}] {p['title'][:140]} ({p['year'] or 'no year'})" for i, p in enumerate(papers, 1))
        return Result(
            f"{_outline(article)}\nTemplate: {article['template']}\n\n"
            f"This article's own reference numbers (use these inside it, not the numbers of this conversation):\n"
            f"{clip(listed, ctx.room) or 'none'}",
            _card(article),
        )
    section = _section(sections, a.section)
    return Result(f"## {section.get('heading')}\n{clip(section.get('content') or '', ctx.room * 3)}", _card(article))


def _section(sections: list[dict], place: int) -> dict:
    if not 1 <= place <= len(sections):
        raise ToolError(f"The article has sections 1 to {len(sections)}.")
    return sections[place - 1]


class EditArticle(BaseModel):
    document_id: str
    action: Literal["replace_text", "rewrite_section", "add_section", "delete_section", "rename_section", "set_title"]
    section: int | None = Field(
        default=None, ge=0, description="Its place, 1 for the first. For add_section: the one it comes after, 0 for the start."
    )
    find: str | None = Field(default=None, description="replace_text: the exact words to replace, as they stand there.")
    text: str | None = Field(default=None, description="The new words. For a section: its full text in Markdown, without its heading.")
    heading: str | None = Field(default=None, max_length=200, description="add_section, rename_section: the heading, without a number.")


@tool(
    "edit_article",
    """Change an article. Prefer replace_text for a small change. Read the section first, keep every fact and [n]
    marker you were not asked to change, and cite only numbers of the article's own reference list. Every change
    can be undone.""",
    EditArticle,
    lambda a: {
        "replace_text": "Changing a passage", "rewrite_section": "Rewriting a section", "add_section": "Adding a section",
        "delete_section": "Removing a section", "rename_section": "Renaming a section", "set_title": "Changing the title",
    }[a.action]
    + (f": {a.heading}" if a.heading else ""),
    changes=True,
)
async def edit_article(ctx: Context, a: EditArticle) -> Result:
    article = await own_article(ctx, a.document_id)
    if article["status"] == "generating":
        raise ToolError("The article is still being written. Wait until it is finished.")
    sections = [dict(s) for s in article["sections"] or []]
    title = article["title"]
    text = _apply_style_rules(a.text) if a.text is not None else None
    heading = re.sub(r"^(?:\d+|[IVXLCM]+)[.)]\s+", "", _apply_style_rules(a.heading or "")).strip()
    if text and a.action != "set_title":
        problem = _wrong(text, await references(ctx, article))
        if problem:
            raise ToolError(problem)
    place = a.section or 0
    before = ""
    if a.action == "set_title":
        if not (text or heading):
            raise ToolError("Give the new title in text.")
        title = " ".join((text or heading).split())[:500]
    elif a.action == "add_section":
        if not heading or not text:
            raise ToolError("Give both heading and text.")
        place = len(sections) if a.section is None else min(a.section, len(sections))
        sections.insert(place, {"id": str(uuid.uuid4()), "heading": heading, "content": text})
        place += 1
    else:
        section = _section(sections, place)
        before = section.get("content") or ""
        if a.action == "delete_section":
            if len(sections) == 1:
                raise ToolError("This is the only section, so it stays.")
            sections.pop(place - 1)
        elif a.action == "rename_section":
            if not heading:
                raise ToolError("Give the new heading.")
            section["heading"] = heading
        elif a.action == "rewrite_section":
            if not text:
                raise ToolError("Give the new text.")
            section["content"] = text
            section["heading"] = heading or section.get("heading")
        else:
            if not a.find or text is None:
                raise ToolError("Give both find and text.")
            found = before.count(a.find)
            if found != 1:
                raise ToolError(
                    "Those exact words are not in this section. Read it again and copy them exactly."
                    if not found
                    else f"Those words appear {found} times. Give a longer passage that appears once."
                )
            section["content"] = before.replace(a.find, text)
    await _save(ctx, article, title, sections, a.action.replace("_", " "))
    lost = sorted(cited(before) - cited(text or "")) if a.action == "rewrite_section" else []
    note = f" These citations are no longer in the section: {', '.join(f'[{n}]' for n in lost)}." if lost else ""
    changed = {**article, "title": title, "sections": sections}
    return Result(
        f"Done and saved.{note}\n{_outline(changed)}",
        {**_card(changed), "action": a.action, "section": place, "heading": heading or None},
    )


async def _save(ctx: Context, article: dict, title: str, sections: list[dict], reason: str) -> None:
    await execute(
        "INSERT INTO document_versions (document_id, user_id, title, sections, reason) VALUES (%s, %s, %s, %s, %s)",
        article["id"], ctx.user_id, article["title"], jsonb(article["sections"] or []), reason,
    )
    await execute(
        "UPDATE documents SET title = %s, sections = %s, updated_at = now() WHERE id = %s",
        title, jsonb(sections), article["id"],
    )
    await execute(
        """
        DELETE FROM document_versions WHERE document_id = %s AND id NOT IN (
            SELECT id FROM document_versions WHERE document_id = %s ORDER BY id DESC LIMIT %s)
        """,
        article["id"], article["id"], _KEEP_VERSIONS,
    )


class OnlyArticle(BaseModel):
    document_id: str


async def undo(document_id: str, user_id: str) -> str | None:
    """Put back the article as it was before the last change. Returns what was
    undone, or None when there is nothing."""
    version = await fetch_one(
        "SELECT * FROM document_versions WHERE document_id::text = %s AND user_id = %s ORDER BY id DESC LIMIT 1",
        document_id, user_id,
    )
    if version is None:
        return None
    await execute(
        "UPDATE documents SET title = %s, sections = %s, updated_at = now() WHERE id = %s AND user_id = %s",
        version["title"], jsonb(version["sections"]), version["document_id"], user_id,
    )
    await execute("DELETE FROM document_versions WHERE id = %s", version["id"])
    return version["reason"]


@tool(
    "undo_article_change",
    "Undo your last change to an article. Call it again to go back further.",
    OnlyArticle,
    lambda a: "Undoing the last change",
    changes=True,
    repeats=True,
)
async def undo_article_change(ctx: Context, a: OnlyArticle) -> Result:
    await own_article(ctx, a.document_id)
    reason = await undo(a.document_id, ctx.user_id)
    if reason is None:
        raise ToolError("There is no change of yours left to undo.")
    article = await own_article(ctx, a.document_id)
    return Result(f"Undone: {reason}.\n{_outline(article)}", _card(article))


class StyleArticle(BaseModel):
    document_id: str
    template: DocumentTemplate | None = None
    citation_style: str | None = Field(default=None, max_length=80, description="A name such as APA, IEEE, Vancouver or Nature.")


@tool(
    "style_article",
    "Set the journal template and the citation style of an article.",
    StyleArticle,
    lambda a: "Setting the style",
    changes=True,
)
async def style_article(ctx: Context, a: StyleArticle) -> Result:
    article = await own_article(ctx, a.document_id)
    style, name = article.get("citation_style"), None
    if a.citation_style:
        found = [catalog.entry(a.citation_style.lower())] if catalog.entry(a.citation_style.lower()) else catalog.search(a.citation_style, limit=6)
        if not found:
            raise ToolError(f"No citation style is called \"{a.citation_style}\".")
        style, name = found[0]["id"], found[0].get("title") or found[0]["id"]
    await execute(
        "UPDATE documents SET template = %s, citation_style = %s, updated_at = now() WHERE id = %s",
        a.template or article["template"], style, article["id"],
    )
    return Result(
        f"Set. Template: {a.template or article['template']}. Citation style: {name or style or 'the default'}.", _card(article)
    )


@tool(
    "check_article",
    """Check an article before the user gets it: citations that point nowhere, references never cited, empty or
    very short sections, and placeholders left to fill.""",
    OnlyArticle,
    lambda a: "Checking the article",
    repeats=True,
)
async def check_article(ctx: Context, a: OnlyArticle) -> Result:
    article = await own_article(ctx, a.document_id)
    papers, sections = await references(ctx, article), article["sections"] or []
    used: set[int] = set()
    problems = []
    for i, s in enumerate(sections, 1):
        text = s.get("content") or ""
        numbers = cited(text)
        used |= numbers
        name = f"Section {i} ({s.get('heading')})"
        bad = sorted(n for n in numbers if not 1 <= n <= len(papers))
        if bad:
            problems.append(f"{name} cites {', '.join(f'[{n}]' for n in bad)}, which is not in the reference list.")
        if len(text.split()) < 40:
            problems.append(f"{name} has only {len(text.split())} words.")
        holes = _HOLE.findall(text)
        if holes:
            problems.append(f"{name} has {len(holes)} placeholder(s) only the user can fill: {'; '.join(holes[:4])}")
    unused = [n for n in range(1, len(papers) + 1) if n not in used]
    note = f"\nIn the list but never cited: {', '.join(f'[{n}]' for n in unused[:40])}." if unused else ""
    return Result(
        (("Found:\n- " + "\n- ".join(problems)) if problems else "No problems found.") + note,
        {**_card(article), "problems": len(problems)},
    )


class GiveFile(BaseModel):
    kind: Literal["article", "review_table", "table"]
    id: str = Field(description="The document_id, run_id or table_id.")
    format: Literal["docx", "pdf", "latex", "html", "csv"] = "docx"


@tool(
    "give_download",
    "Show the user a download button. Articles: docx, pdf, latex or html. Review tables (by run_id) and tables: csv.",
    GiveFile,
    lambda a: f"Preparing the {a.format.upper()} file",
)
async def give_download(ctx: Context, a: GiveFile) -> Result:
    if (a.kind == "article") == (a.format == "csv"):
        raise ToolError("Articles come as docx, pdf, latex or html. Tables come as csv.")
    if a.kind == "article":
        row = await own_article(ctx, a.id)
        path = {"docx": "export", "pdf": "export-pdf", "latex": "export-latex", "html": "export-html"}[a.format]
        path, title = f"/v1/documents/{row['id']}/{path}", row["title"]
    elif a.kind == "review_table":
        row = await own_run(ctx, a.id)
        if not row.get("review"):
            raise ToolError("Only a literature review has a table.")
        path, title = f"/v1/runs/{row['id']}/review.csv", row["title"] or row["topic"][:100]
    else:
        row = await fetch_one("SELECT * FROM extractions WHERE id::text = %s AND user_id = %s", a.id, ctx.user_id)
        if row is None:
            raise ToolError("The user has no table with that id.")
        path, title = f"/v1/extractions/{row['id']}/export", row["name"]
    return Result("The download button is on the user's screen.", {"download": path, "format": a.format, "title": title})
