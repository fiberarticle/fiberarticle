"""The services the user connected (harness/connectors.py).

Such a service can bring dozens of tools with long descriptions, more than a
small model can hold. So the model sees their names, and reads how one works
when it needs it.
"""

import json
from typing import Any

from pydantic import BaseModel, Field

from harness import connectors
from harness.tools.base import Context, Result, ToolError, clip, outside, tool


async def _tool(ctx: Context, service: str, name: str) -> tuple[str, dict]:
    ready = {r["name"]: r for r in await connectors.ready(ctx.user_id)}
    key = service.strip().lower()
    if key not in ready:
        raise ToolError(f"{service} is not connected. Connected: {', '.join(ready) or 'nothing'}.")
    found = next((t for t in ready[key]["tools"] if t["name"] == name), None)
    if found is None:
        raise ToolError(f"{service} has no tool {name}. It has: {', '.join(t['name'] for t in ready[key]['tools'])}.")
    return key, found


def _guide(found: dict) -> str:
    return f"{found['about']}\nArguments (JSON schema): {json.dumps(found['schema'], ensure_ascii=False)}"


class HowTo(BaseModel):
    service: str = Field(description="For example notion.")
    tool: str


@tool(
    "connector_guide", "How one tool of a connected service works and what it takes. Read it before the first use.",
    HowTo, lambda a: f"Looking up how {a.service.title()} works",
)
async def connector_guide(ctx: Context, a: HowTo) -> Result:
    service, found = await _tool(ctx, a.service, a.tool)
    return Result(outside(clip(_guide(found), ctx.room), f"{service}"), {"service": service})


class UseConnector(BaseModel):
    service: str = Field(description="For example notion.")
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict, description="As its guide says.")
    purpose: str = Field(min_length=3, max_length=100, description="What this does, for the user, such as: Search your notes on nursing.")


async def _writes(ctx: Context, a: UseConnector) -> dict | None:
    """Everything that is not only reading is shown to the user first, every
    time, whatever permission they chose."""
    service, found = await _tool(ctx, a.service, a.tool)
    if found["reads"]:
        return None
    title = connectors.CATALOG[service].title
    said = "\n".join(
        f"{key.replace('_', ' ')}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}"
        for key, value in a.arguments.items()
    )
    return {
        "title": f"Allow this in {title}?", "detail": a.purpose, "service": service,
        "note": f"{found['title']} can change something in your {title}.", "exact": said[:6000], "yes": "Allow",
    }


@tool(
    "use_connector",
    """Use a tool of a service the user connected. Reading runs at once; the user is asked before anything is
    created, changed, sent or deleted there. Cite what you find with a Markdown link, not with a number.""",
    UseConnector, lambda a: a.purpose, changes=True, repeats=True, asks=_writes, seconds=150,
)
async def use_connector(ctx: Context, a: UseConnector) -> Result:
    service, found = await _tool(ctx, a.service, a.tool)
    missing = [k for k in found["schema"].get("required") or [] if k not in a.arguments]
    if missing:
        raise ToolError(f"Missing: {', '.join(missing)}. {clip(_guide(found), 6000)}")
    try:
        text, failed = await connectors.use(ctx.user_id, service, a.tool, a.arguments)
    except connectors.ConnectorError as exc:
        raise ToolError(str(exc)) from exc
    title = connectors.CATALOG[service].title
    if failed:
        text = f"It did not work. How it is used: {clip(_guide(found), 4000)}\n{text}"
    return Result(
        outside(clip(text, ctx.room) or "It returned nothing.", title),
        {"service": service, "title": title, "answer": text[:4000]}, error=failed,
    )


async def section(user_id: str) -> str:
    """What the model is told about them, or nothing."""
    ready = await connectors.ready(user_id)
    if not ready:
        return ""
    lines = []
    for r in ready:
        lines.append(f"\n{connectors.CATALOG[r['name']].title} (service: {r['name']})")
        lines += [f"- {t['name']}: {clip(t['about'].split('. ')[0], 110)}" for t in r["tools"]]
    return "\n\n# Services the user connected\nUse them with use_connector when they fit the request." + "\n".join(lines)
