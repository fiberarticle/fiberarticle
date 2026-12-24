"""Tables the agent fills from papers: columns of the user's choice, and for
every cell the words it came from. They are kept in the table "extractions"."""

import asyncio
import json
import logging
import re

from fastapi import HTTPException

from db import execute, fetch_all, fetch_one, jsonb
from llm.client import LlmNotConfigured, resolve_llm
from models import (
    ExtractionColumn,
    ExtractionCreateIn,
    ExtractionOut,
)
import telemetry

logger = logging.getLogger("fiberarticle.extractions")


def shown(row: dict) -> ExtractionOut:
    return ExtractionOut(
        id=str(row["id"]),
        name=row["name"],
        status=row["status"],
        pinned=bool(row.get("pinned")),
        total_papers=len(row["paper_ids"] or []),
        columns=[ExtractionColumn(**c) for c in row["columns"]],
        rows=row["rows"] or [],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def owned(extraction_id: str, user_id: str) -> dict:
    row = await fetch_one(
        "SELECT * FROM extractions WHERE id::text = %s AND user_id = %s",
        extraction_id,
        user_id,
    )
    if row is None:
        raise HTTPException(404, "This table does not exist any more.")
    return row


def _parse_json_object(text: str) -> dict | None:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


async def _extract_for_paper(
    llm, user_id: str, paper: dict, columns: list[dict]
) -> dict:
    chunks = await fetch_all(
        "SELECT content FROM chunks WHERE paper_id = %s AND user_id = %s ORDER BY id LIMIT 8",
        paper["id"],
        user_id,
    )
    material = "\n\n".join(c["content"][:1000] for c in chunks) or (
        paper.get("abstract") or ""
    )
    row: dict = {
        "paper_id": str(paper["id"]),
        "title": paper["title"],
        "year": paper.get("year"),
        "cells": {},
    }
    if not material.strip():
        for col in columns:
            row["cells"][col["name"]] = {
                "value": "No text available",
                "quote": None,
            }
        return row

    spec = "\n".join(f"- {c['name']}: {c['description']}" for c in columns)
    text = await llm.complete(
        [
            {
                "role": "system",
                "content": (
                    "Extract the requested fields from the paper text. Respond "
                    "with ONLY a JSON object mapping each field name to an "
                    "object {\"value\": string, \"quote\": string}. The quote "
                    "must be a short verbatim passage from the text that "
                    "supports the value. If a field is not stated in the text, "
                    "use {\"value\": \"Not reported\", \"quote\": null}."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Fields to extract:\n{spec}\n\n"
                    f"Paper: {paper['title']}\n\nText:\n{material[:9000]}"
                ),
            },
        ],
        max_tokens=1000,
    )
    parsed = _parse_json_object(text) or {}
    for col in columns:
        cell = parsed.get(col["name"])
        if isinstance(cell, dict) and "value" in cell:
            row["cells"][col["name"]] = {
                "value": str(cell.get("value") or "Not reported")[:600],
                "quote": (str(cell["quote"])[:400] if cell.get("quote") else None),
            }
        elif isinstance(cell, str):
            row["cells"][col["name"]] = {"value": cell[:600], "quote": None}
        else:
            row["cells"][col["name"]] = {"value": "Not reported", "quote": None}
    return row


async def _run_extraction(extraction_id: str, user_id: str) -> None:
    telemetry.bind(user_id, "data extraction", trace_id=extraction_id)
    try:
        extraction = await fetch_one(
            "SELECT * FROM extractions WHERE id = %s", extraction_id
        )
        llm = await resolve_llm(user_id)
        columns = extraction["columns"]
        rows: list[dict] = []
        for paper_id in extraction["paper_ids"]:
            paper = await fetch_one(
                "SELECT * FROM papers WHERE id = %s AND user_id = %s",
                paper_id,
                user_id,
            )
            if paper is None:
                continue
            row = await _extract_for_paper(llm, user_id, paper, columns)
            rows.append(row)
            await execute(
                "UPDATE extractions SET rows = %s, updated_at = now() WHERE id = %s",
                jsonb(rows),
                extraction_id,
            )
        await execute(
            "UPDATE extractions SET status = 'ready', updated_at = now() WHERE id = %s",
            extraction_id,
        )
    except Exception as exc:
        logger.exception("extraction %s failed", extraction_id)
        await execute(
            "UPDATE extractions SET status = 'failed', error = %s, updated_at = now() WHERE id = %s",
            str(exc),
            extraction_id,
        )


async def create_extraction(
    body: ExtractionCreateIn, user_id: str
) -> ExtractionOut:
    try:
        await resolve_llm(user_id)
    except LlmNotConfigured as exc:
        raise HTTPException(409, str(exc))

    names = [c.name.strip() for c in body.columns]
    if len(set(n.lower() for n in names)) != len(names):
        raise HTTPException(422, "Column names must be unique.")

    owned = await fetch_all(
        "SELECT id FROM papers WHERE user_id = %s AND id = ANY(%s::uuid[])",
        user_id,
        body.paper_ids,
    )
    owned_ids = [str(r["id"]) for r in owned]
    if not owned_ids:
        raise HTTPException(422, "None of those papers belong to your account.")

    name = body.name.strip()
    row = await fetch_one(
        """
        INSERT INTO extractions (user_id, name, columns, paper_ids)
        VALUES (%s, %s, %s, %s)
        RETURNING *
        """,
        user_id,
        name or "New extraction",
        jsonb([c.model_dump() for c in body.columns]),
        jsonb(owned_ids),
    )
    asyncio.create_task(_run_extraction(str(row["id"]), user_id))
    return shown(row)


def as_rows(row: dict) -> list[list[str]]:
    """The table for a spreadsheet, the source quotes at its end."""
    columns = [c["name"] for c in row["columns"]]
    out = [["Paper", "Year", *columns, *(f"{c} (source quote)" for c in columns)]]
    for r in row["rows"] or []:
        cells = r.get("cells", {})
        out.append(
            [
                r.get("title"), r.get("year"),
                *[(cells.get(c) or {}).get("value", "") for c in columns],
                *[(cells.get(c) or {}).get("quote", "") or "" for c in columns],
            ]
        )
    return out
