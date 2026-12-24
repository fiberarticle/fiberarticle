"""What a tool is, and what it is given to work with."""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, Field

from harness import store
from harness.words import clip, outside  # noqa: F401, for the tools
from llm.client import ResolvedLlm


class ToolError(Exception):
    """Something the model should hear about and can act on, in plain words."""


class NeedsUser(Exception):
    """Nothing can go on until the user answers."""

    def __init__(self, kind: str, body: dict) -> None:
        super().__init__(kind)
        self.kind, self.body = kind, body


@dataclass
class Result:
    # What the model reads.
    text: str
    # What the screen shows for this step.
    show: dict[str, Any] = field(default_factory=dict)
    error: bool = False


@dataclass
class Context:
    """One session as its tools see it. Helper agents share it."""

    session_id: str
    user_id: str
    is_admin: bool
    llm: ResolvedLlm
    log: store.Log
    # Tells the screen how a long step is going: (call id, line, facts).
    say: Callable[[str, str, dict], Awaitable[None]]
    call_id: str = ""
    # How much of one result fits this model comfortably.
    room: int = 14_000
    # The user chose not to be asked before a research task is spent. It never
    # covers anything outside Fiberarticle.
    auto: bool = False

    async def progress(self) -> dict:
        return await store.get_progress(self.session_id, self.call_id)

    async def keep(self, **data: Any) -> None:
        """Remember how far this step got, in case it is picked up again."""
        await store.set_progress(
            self.session_id, self.call_id, {**await self.progress(), **data}
        )

    async def tell(self, line: str, **facts: Any) -> None:
        await self.say(self.call_id, line, facts)

    async def user_waits(self) -> bool:
        """The user wrote something while this step was running."""
        before = self.log.messages[-1].id if self.log.messages else 0
        await self.log.refresh()
        return any(m.role == "user" and m.id > before for m in self.log.messages)

    async def source(self, paper: dict, paper_id: str | None = None, quote: str = "") -> int:
        """The [n] of a paper or page in this session."""
        doi, url = paper.get("doi"), paper.get("url")
        title = " ".join((paper.get("title") or "Untitled").split())
        plain = re.sub(r"\W+", " ", title.lower()).strip()
        key = f"doi:{doi.lower()}" if doi else f"title:{plain}" if len(plain) > 12 else f"url:{url or plain}"
        return await store.add_source(
            self.session_id,
            key[:400],
            {
                "title": title[:500],
                "authors": (paper.get("authors") or [])[:12],
                "year": paper.get("year"),
                "venue": paper.get("venue"),
                "doi": doi,
                "url": url or (f"https://doi.org/{doi}" if doi else None),
                "pdf": paper.get("oa_pdf_url"),
                "paper_id": paper_id,
                "quote": " ".join((quote or paper.get("abstract") or "").split())[:400],
                "cited_by": paper.get("cited_by_count"),
            },
        )


def _cut(value: Any) -> Any:
    return value[:100].rstrip() if isinstance(value, str) else value


# A line for the screen. A few letters too many are cut off, never a reason to
# refuse the work itself.
Label = Annotated[str, BeforeValidator(_cut), Field(min_length=1, max_length=100)]

Run = Callable[[Context, Any], Awaitable["Result | str"]]


@dataclass
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    run: Run
    # The line on the screen while it works.
    label: Callable[[Any], str]
    # Changes something, so it runs alone and in the order asked for.
    changes: bool = False
    # Handles being started a second time after a restart by itself.
    resumes: bool = False
    # The same call again can give something new (checking on a run).
    repeats: bool = False
    # What to ask the user before running, or None when no question is needed.
    asks: Callable[[Context, Any], Awaitable[dict | None]] | None = None
    seconds: float = 90
    # Also for helper agents, which may only look things up.
    helpers: bool = False

    def spec(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": _schema(self.args),
            },
        }


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, args: type[BaseModel], label, **options) -> Callable[[Run], Run]:
    def add(run: Run) -> Run:
        REGISTRY[name] = Tool(name, " ".join(description.split()), args, run, label, **options)
        return run

    return add


def _schema(model: type[BaseModel]) -> dict:
    """The JSON schema without what models do not need, and with nested parts
    written in place, because some providers do not follow references."""
    full = model.model_json_schema()
    parts = full.pop("$defs", {})

    def tidy(node: Any, names: bool = False) -> Any:
        if isinstance(node, list):
            return [tidy(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return tidy({**parts[node["$ref"].rsplit("/", 1)[-1]], **{k: v for k, v in node.items() if k != "$ref"}})
        # "x or nothing" is just an optional x.
        options = [o for o in node.get("anyOf", []) if o != {"type": "null"}]
        if len(options) == 1 and not names:
            node = {**{k: v for k, v in node.items() if k != "anyOf"}, **options[0]}
        return {
            key: tidy(value, key == "properties")
            for key, value in node.items()
            if names or not (key == "title" or (key == "default" and value is None))
        }

    schema = tidy(full)
    schema.setdefault("properties", {})
    schema.pop("description", None)
    return schema
