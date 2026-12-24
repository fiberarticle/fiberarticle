"""Making things: files, programs, apps, web pages, figures and tables.

Everything lives in the chat's workspace. Commands run in a locked box
(harness/sandbox.py); when that is not there, files can still be written and
web pages shown, but nothing runs.
"""

import asyncio
import difflib
import mimetypes
import re
from pathlib import PurePosixPath

from pydantic import BaseModel, Field

from db import fetch_all
from harness import sandbox
from harness.files import folder, picture_facts
from harness.tools.base import Context, Label, Result, ToolError, clip, outside, tool

_PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_READABLE = 2 * 1024 * 1024
_COPY_UP_TO = 300 * 1024 * 1024


def _path(ctx: Context, path: str) -> str:
    try:
        place = sandbox.inside(ctx.session_id, path)
    except sandbox.Outside:
        raise ToolError("Paths start at the workspace, for example app/index.html. Nothing outside it can be used.") from None
    name = str(place.relative_to(sandbox.workspace(ctx.session_id)))
    if name == ".":
        raise ToolError("Name a file.")
    return name


def is_picture(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in _PICTURES


async def _missing(ctx: Context, path: str) -> ToolError:
    found = [p for p in await asyncio.to_thread(sandbox.listing, ctx.session_id)]
    here = f"The files are: {', '.join(found[:30])}." if found else "The workspace is empty."
    return ToolError(f"There is no file {path}. {here}")


async def _text(ctx: Context, path: str) -> str:
    try:
        data = await asyncio.to_thread(sandbox.read_bytes, ctx.session_id, path, _READABLE)
    except (OSError, sandbox.Outside):
        raise await _missing(ctx, path) from None
    if b"\x00" in data[:4000]:
        raise ToolError("This is not a text file. Open it with a program in run_command, or look_at_picture for a picture.")
    return data.decode("utf-8", errors="replace")


class WriteFile(BaseModel):
    path: str = Field(min_length=1, max_length=300, description="Where, for example app/index.html.")
    content: str = Field(description="The whole file, never shortened or with parts left out.")


@tool(
    "write_file",
    """Create a file in the workspace, or replace it whole. For a small change to an existing file use change_file.""",
    WriteFile,
    lambda a: f"Writing {a.path}",
    changes=True,
    resumes=True,
    repeats=True,
)
async def write_file(ctx: Context, a: WriteFile) -> Result:
    path = _path(ctx, a.path)
    async with sandbox.lock(ctx.session_id):
        try:
            await asyncio.to_thread(sandbox.write_text, ctx.session_id, path, a.content)
        except (OSError, sandbox.Outside) as exc:
            raise ToolError(f"{path} could not be written ({type(exc).__name__}). Is a folder in the way?") from exc
    lines = a.content.count("\n") + 1
    return Result(f"Saved {path}, {lines} lines.", {"path": path, "lines": lines, "made": True})


class ChangeFile(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    find: str = Field(min_length=1, description="The exact text to replace, with its spaces, long enough to appear once.")
    text: str = Field(description="What stands there instead.")
    everywhere: bool = Field(default=False, description="Replace every place it appears.")


@tool(
    "change_file",
    "Replace an exact piece of a file in the workspace. View the file first.",
    ChangeFile,
    lambda a: f"Changing {a.path}",
    changes=True,
)
async def change_file(ctx: Context, a: ChangeFile) -> Result:
    path = _path(ctx, a.path)
    async with sandbox.lock(ctx.session_id):
        before = await _text(ctx, path)
        found = before.count(a.find)
        if not found:
            near = difflib.get_close_matches(a.find.strip().split("\n")[0], [x.strip() for x in before.split("\n")], 1, 0.6)
            hint = f" The closest line is: {near[0]}" if near else ""
            raise ToolError(f"That text is not in {path}. View it and copy the text exactly.{hint}")
        if found > 1 and not a.everywhere:
            raise ToolError(f"That text appears {found} times. Give a longer piece, or set everywhere.")
        after = before.replace(a.find, a.text)
        await asyncio.to_thread(sandbox.write_text, ctx.session_id, path, after)
    diff = [x for x in difflib.unified_diff(before.split("\n"), after.split("\n"), lineterm="", n=2)][2:]
    return Result(
        f"Changed {path}.\n" + clip("\n".join(diff), 3000),
        {
            "path": path, "diff": "\n".join(diff)[:8000],
            "added": sum(x.startswith("+") for x in diff), "removed": sum(x.startswith("-") for x in diff),
        },
    )


class ViewFile(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    from_line: int = Field(default=1, ge=1)
    lines: int = Field(default=400, ge=1, le=2000)


@tool("view_file", "Read a text file in the workspace, with line numbers.", ViewFile, lambda a: f"Reading {a.path}", repeats=True)
async def view_file(ctx: Context, a: ViewFile) -> Result:
    path = _path(ctx, a.path)
    lines = (await _text(ctx, path)).split("\n")
    shown = lines[a.from_line - 1 : a.from_line - 1 + a.lines]
    if not shown:
        raise ToolError(f"{path} has only {len(lines)} lines.")
    text = "\n".join(f"{i:>5}  {line}" for i, line in enumerate(shown, a.from_line))
    return Result(f"{path}, {len(lines)} lines\n" + outside(clip(text, ctx.room * 2), path), {"path": path})


class ListWorkspace(BaseModel):
    folder: str = Field(default="", max_length=300, description="Only this folder.")


@tool("list_workspace", "List the files in the workspace.", ListWorkspace, lambda a: "Looking at the workspace", repeats=True)
async def list_workspace(ctx: Context, a: ListWorkspace) -> Result:
    found = await asyncio.to_thread(sandbox.listing, ctx.session_id)
    names = [f"{p} ({size:,} bytes)" for p, (size, _) in found.items() if p.startswith(a.folder.strip("/").removeprefix("work/"))]
    if not names:
        return Result("The workspace is empty." if not found else "There is nothing in that folder.")
    return Result(clip("\n".join(names), ctx.room), {"files": len(names)})


class RunCommand(BaseModel):
    command: str = Field(min_length=1, max_length=20_000, description="A bash command. Several lines are fine.")
    purpose: Label = Field(description="What it does, for the user, such as: Draw the accuracy chart.")
    seconds: int = Field(default=120, ge=1, le=900, description="Stop it after this long.")


async def _bring_files(ctx: Context) -> list[str]:
    """Attached files are copied into files/ so that programs can open them."""
    rows = await fetch_all("SELECT id, name, size FROM agent_files WHERE session_id = %s AND status <> 'uploading'", ctx.session_id)
    here = await asyncio.to_thread(sandbox.listing, ctx.session_id)
    new = []

    def copy(source, name: str) -> None:
        place = sandbox.inside(ctx.session_id, name)
        place.parent.mkdir(parents=True, exist_ok=True)
        sandbox.inside(ctx.session_id, name)
        with open(source, "rb") as a, open(place, "xb") as b:
            while piece := a.read(1024 * 1024):
                b.write(piece)

    for row in rows:
        name = "files/" + "".join(c if c.isalnum() or c in "._- ()" else "_" for c in row["name"]).lstrip(".")
        if name in here or row["size"] > _COPY_UP_TO:
            continue
        try:
            async with sandbox.lock(ctx.session_id):
                await asyncio.to_thread(copy, folder(str(row["id"])) / "original", name)
            new.append(name)
        except (OSError, sandbox.Outside):
            continue
    return new


@tool(
    "run_command",
    """Run a command in the workspace, a Linux box with Python (numpy, pandas, geopandas, matplotlib, seaborn, scipy,
    scikit-learn, statsmodels, sympy, networkx, Pillow, openpyxl, python-docx) and Node. pip and npm install work, no
    other network does. The user's files are in files/. Maps: geopandas with /maps/india-states.geojson (name, kind)
    or /maps/world.geojson (name, iso3, continent), example in /maps/README.txt. Save figures as PNG. Write programs
    longer than a line with write_file and run the file: quotation marks inside python -c break. A program that waits
    for input or never ends is stopped.""",
    RunCommand,
    lambda a: a.purpose,
    changes=True,
    repeats=True,
    seconds=1000,
)
async def run_command(ctx: Context, a: RunCommand) -> Result:
    brought = await _bring_files(ctx)

    async def tell(line: str) -> None:
        await ctx.tell(line)

    done = await sandbox.run(ctx.session_id, a.command, a.seconds, tell)
    output = done.output.strip()
    if len(output) > ctx.room:
        output = output[: ctx.room // 3] + "\n[...]\n" + output[-ctx.room * 2 // 3 :]
    changed = [p for p in done.changed if p not in brought]
    pictures = [p for p in changed if is_picture(p)]
    lines = [done.stopped or ("Finished." if done.code == 0 else f"Ended with error code {done.code}.")]
    if brought:
        lines.append(f"Attached files copied in: {', '.join(brought)}")
    if output:
        lines.append(outside(output, "the command"))
    if done.code and re.search(r"unexpected EOF while looking for matching|syntax error near unexpected token", done.output):
        lines.append(
            "The quotation marks inside the command broke it. Save the program with write_file, for example as draw.py, "
            "then run: python3 draw.py"
        )
    if "/maps/" in done.output and "No such file" in done.output:
        lines.append("In /maps there are only india-states.geojson, world.geojson and README.txt. Use those and run it again.")
    if changed:
        lines.append("New or changed files: " + clip(", ".join(changed[:60]), 2000))
    for picture in pictures[:6]:
        try:
            lines.append(f"{picture}: {await _facts(ctx, picture)}.")
        except ToolError as exc:
            lines.append(str(exc))
    if pictures:
        lines.append("The user sees none of these yet. Check a figure with look_at_picture, then use show_result.")
    return Result(
        "\n".join(lines),
        {
            "command": a.command[:4000], "output": done.output.strip()[-6000:], "code": done.code, "stopped": done.stopped,
            "files": changed[:60], "pictures": pictures[:12],
        },
        error=done.code != 0 or bool(done.stopped),
    )


async def _facts(ctx: Context, path: str) -> str:
    """What the picture is like. ToolError when there is nothing on it."""
    try:
        data = await asyncio.to_thread(sandbox.read_bytes, ctx.session_id, path, 40 * 1024 * 1024)
        blank, said = await asyncio.to_thread(picture_facts, data)
    except (OSError, sandbox.Outside):
        raise await _missing(ctx, path) from None
    except ValueError:
        raise ToolError("This picture file is damaged. Make it again.") from None
    if blank:
        raise ToolError(
            f"{path} is blank ({said}). Do not show it. Find out why nothing was drawn, repair the program and run it again."
        )
    return said


class LookAt(BaseModel):
    path: str = Field(min_length=1, max_length=300)


@tool(
    "look_at_picture",
    """See a picture file from the workspace yourself, to check that a figure is right: labels readable, nothing cut
    off or overlapping, the data what it should be. Works only if your model can see.""",
    LookAt,
    lambda a: f"Checking {a.path}",
    repeats=True,
)
async def look_at_picture(ctx: Context, a: LookAt) -> Result:
    path = _path(ctx, a.path)
    if not is_picture(path):
        raise ToolError("This is not a picture file.")
    said = await _facts(ctx, path)
    return Result(f"The picture {path} follows. In words: {said}.", {"path": path, "look": path, "pictures": [path]})


class ShowResult(BaseModel):
    path: str = Field(min_length=1, max_length=300, description="A file, or a folder to give as a ZIP.")
    title: Label


@tool(
    "show_result",
    """Put a finished file in front of the user: a web page or app opens as a live preview, a figure as a picture,
    a table as a table, anything else as a download. A folder is given as a ZIP. Use it for what they asked for, not
    for every step.""",
    ShowResult,
    lambda a: f"Showing {a.title}",
    repeats=True,
)
async def show_result(ctx: Context, a: ShowResult) -> Result:
    path = _path(ctx, a.path)
    place = sandbox.workspace(ctx.session_id) / path
    if place.is_dir() and not place.is_symlink():
        inner = [p for p in await asyncio.to_thread(sandbox.listing, ctx.session_id) if p.startswith(path + "/")]
        if not inner:
            raise ToolError("That folder is empty.")
        return Result(f"The user can now download {path} as a ZIP.", {"result": path, "title": a.title, "as": "folder", "files": len(inner)})
    try:
        head = await asyncio.to_thread(sandbox.read_bytes, ctx.session_id, path, 64)
    except (OSError, sandbox.Outside):
        raise await _missing(ctx, path) from None
    if not head:
        raise ToolError(f"{path} is empty.")
    if is_picture(path):
        await _facts(ctx, path)
    end = PurePosixPath(path).suffix.lower()
    kind = (
        "page" if end in (".html", ".htm", ".svg")
        else "picture" if end in _PICTURES
        else "table" if end in (".csv", ".tsv")
        else "pdf" if end == ".pdf"
        else "text" if end in (".md", ".txt", ".tex", ".bib", ".json", ".py", ".js", ".ts", ".tsx", ".jsx", ".css", ".r", ".sql", ".sh", ".c", ".cpp", ".java", ".go", ".rs", ".yaml", ".yml", ".xml")
        else "file"
    )
    return Result(f"The user now sees {path}.", {"result": path, "title": a.title, "as": kind})


def content_type(path: str) -> str:
    return mimetypes.guess_type(path)[0] or "application/octet-stream"
