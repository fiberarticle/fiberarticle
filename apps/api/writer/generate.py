"""Full research article generation from a completed run.

Produces a complete journal-style manuscript section by section. Every section
is grounded in the run's retrieved evidence chunks and cites papers with
bracketed numeric markers [n] that map to the run's paper list. Figures and
experimental results, which Fiberarticle cannot produce, are emitted as clearly
marked placeholders.
"""

import asyncio
import json
import logging
import re
import uuid
from dataclasses import dataclass

from db import execute, fetch_all, fetch_one, jsonb
from llm.client import ResolvedLlm, resolve_llm
from prefs import language_instruction
from rag.embeddings import embed_query
import telemetry

logger = logging.getLogger("fiberarticle.writer")



@dataclass(frozen=True)
class Part:
    """One piece of a section, written by one call to the model. A full paper
    is far longer than what a model writes well in one go."""

    title: str | None
    query: str
    instructions: str


_LONG = "Write 600 to 750 words in 4 to 6 paragraphs. "

# What the parts of these sections are about differs from topic to topic, so
# the model plans them first. These stand in when the plan cannot be used.
_THEMES: dict[str, list[str]] = {
    "related_work": ["Early approaches", "Current methods", "Studies in practice", "Points of disagreement"],
    "results": ["Overview of the studies", "Main findings", "Differences between settings"],
    "discussion": ["What the evidence supports", "Limitations of current approaches", "Implications for practice"],
}


def _section_plan(themes: dict[str, list[str]]) -> list[tuple[str, list[Part]]]:
    """Every section of the article with its parts, in the order of the page."""
    return [
        (
            "Abstract",
            [Part(None, "{topic}", "Write a single-paragraph abstract of 150 to 250 words: motivation, gap, what this "
                  "article covers, and the main takeaways from the cited literature. No citations in the abstract.")],
        ),
        (
            "Introduction",
            [
                Part(None, "background and importance of {topic}", _LONG + "Open the Introduction: motivate the problem, "
                     "define key terms and show why it matters. Cite evidence with [n] markers."),
                Part(None, "open problems and gaps in {topic}", "Write 300 to 450 words. Finish the Introduction: state the "
                     "gap in the literature, the questions this article answers, and how the rest of it is organized. "
                     "Cite evidence with [n] markers."),
            ],
        ),
        (
            "Related Work",
            [
                Part(t, t + " in {topic}", _LONG + "This is one theme of the Related Work. Synthesize the cited papers "
                     "critically, compare approaches and name disagreements. Cite heavily with [n] markers.")
                for t in themes["related_work"]
            ],
        ),
        (
            "Methodology",
            [
                Part("Study design", "study design for {topic}", _LONG + "Describe a sound study design for this topic, "
                     "grounded in designs that appear in the cited literature. Cite methods with [n]."),
                Part("Data and materials", "datasets, participants and data collection for {topic}", _LONG + "Describe the "
                     "data, the participants or the materials. What only the author can know is a placeholder on its own "
                     "line, exactly like: [Dataset details to be finalized - placeholder]. Cite with [n]."),
                Part("Measures and analysis", "outcome measures and statistical analysis for {topic}", _LONG + "Describe the "
                     "measures and the analysis, as the cited literature uses them. Where a drawing is needed, put a "
                     "placeholder on its own line exactly like: [Figure 1: study workflow - placeholder]. Cite with [n]."),
            ],
        ),
        (
            "Results",
            [
                Part(t, t + ", reported results for {topic}", _LONG + "Report what the cited studies found on this point. "
                     "Give a number only when it stands in the evidence excerpts, exactly as it stands there, and say "
                     "which study it is from with [n]. "
                     + ("Include one Markdown table that compares the studies, with a column for the reference [n], and "
                        "introduce it in the text. Leave a cell out rather than guess. " if n == 0 else "")
                     + ("End with one placeholder on its own line for the author's own data, exactly like: [Table: results "
                        "of the author's own experiments - placeholder]." if n == len(themes["results"]) - 1 else ""))
                for n, t in enumerate(themes["results"])
            ],
        ),
        (
            "Discussion",
            [
                Part(t, t + " in {topic}", _LONG + "This is one part of the Discussion. Interpret what the literature "
                     "implies and weigh the strength of the evidence. Cite with [n] markers.")
                for t in themes["discussion"]
            ],
        ),
        (
            "Conclusion",
            [Part(None, "summary and future directions for {topic}", "Write 300 to 400 words: the contributions of the "
                  "synthesis, what follows for practice, and concrete future directions. Citations optional.")],
        ),
    ]


# Exposed so the API can report real "n of m sections" progress.
PLANNED_SECTION_COUNT = len(_section_plan(_THEMES))

_active_tasks: dict[str, asyncio.Task] = {}


async def _retrieve_evidence(
    run_id: str, user_id: str, query: str, limit: int = 6
) -> list[dict]:
    try:
        vector = await embed_query(query)
    except Exception:
        # Embeddings unavailable: callers fall back to abstracts.
        logger.warning("embed_query failed; writing from abstracts")
        return []
    return await fetch_all(
        """
        SELECT paper_id, content
        FROM chunks
        WHERE run_id = %s AND user_id = %s
        ORDER BY embedding <=> %s::vector
        LIMIT %s
        """,
        run_id,
        user_id,
        str(vector),
        limit,
    )


def _reference_key(papers: list[dict]) -> str:
    return "\n".join(
        f"[{i + 1}] {p['title']} ({p.get('year') or 'n.d.'})"
        for i, p in enumerate(papers)
    )


def _outline(plan: list[tuple[str, list[Part]]]) -> str:
    return "\n".join(
        f"- {heading}" + (": " + "; ".join(p.title for p in parts if p.title) if parts[0].title else "")
        for heading, parts in plan
    )


async def _plan_themes(llm: ResolvedLlm, topic: str, papers: list[dict], language: str) -> dict[str, list[str]]:
    """What the parts of the article are about, chosen for these papers."""
    try:
        text = await llm.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "You plan a full-length academic article. Choose the subsections that fit the topic and the "
                        "papers. Respond with ONLY a JSON object with three lists of short subsection titles (2 to 7 "
                        'words, no numbers): {"related_work": [4 titles], "results": [3 titles], "discussion": '
                        "[3 titles]}. The titles must not overlap. The first title of results is an overview of the "
                        "studies." + language
                    ),
                },
                {"role": "user", "content": f"Article topic: {topic}\n\nPapers:\n{_reference_key(papers)}"},
            ],
            max_tokens=400,
            temperature=0.3,
        )
        planned = _parse_json_object(text) or {}
    except Exception:
        logger.warning("the article plan failed; using the standard one")
        planned = {}
    themes = {}
    for key, standard in _THEMES.items():
        given = planned.get(key)
        titles = [re.sub(r"[#*\n]+", " ", t).strip()[:90] for t in given if isinstance(t, str)] if isinstance(given, list) else []
        titles = [t for t in titles if t][: len(standard)]
        themes[key] = titles if len(titles) == len(standard) else standard
    return themes


async def _write_part(
    llm: ResolvedLlm,
    run_id: str,
    user_id: str,
    topic: str,
    heading: str,
    part: Part,
    outline: str,
    papers: list[dict],
    paper_index: dict[str, int],
    language: str = "",
) -> str:
    # str.replace, not format: a planned title may hold a curly bracket.
    query = part.query.replace("{topic}", topic)
    rows = await _retrieve_evidence(run_id, user_id, query, limit=10)
    evidence = "\n\n".join(
        f"[{paper_index.get(str(r['paper_id']), '?')}] {r['content'][:900]}"
        for r in rows
    )
    if not evidence:
        evidence = "\n".join(
            f"[{i + 1}] {p.get('abstract') or p['title']}"
            for i, p in enumerate(papers[:12])
        )
    messages = [
        {
            "role": "system",
            "content": (
                "You write one part of a full-length academic research article in a "
                "measured scholarly tone. Use ONLY the provided evidence "
                "excerpts for factual claims and cite them with bracketed "
                "numbers like [3] that match the reference key. Do not "
                "invent citations. Do not include a heading in "
                "your output. Plain paragraphs, no markdown headings. Write only "
                "this part: the other parts of the outline are written "
                "separately, so do not repeat what belongs to them. "
                + part.instructions
                + language
            ),
        },
        {
            "role": "user",
            "content": (
                f"Article topic: {topic}\n\n"
                f"Outline of the article:\n{outline}\n\n"
                f"Part to write: {heading}{': ' + part.title if part.title else ''}\n\n"
                f"Reference key:\n{_reference_key(papers)}\n\n"
                f"Evidence excerpts:\n{evidence}"
            ),
        },
    ]
    try:
        text = await llm.complete(messages, max_tokens=1700, temperature=0.4)
    except Exception:
        # There are many calls now, and one that fails (a busy provider, as a
        # rule) must not cost the user the whole article.
        logger.warning("a part of an article failed; trying once more")
        await asyncio.sleep(_WAIT)
        text = await llm.complete(messages, max_tokens=1700, temperature=0.4)
    text = text.strip()
    return f"### {part.title}\n\n{text}" if part.title else text


# Seconds before a part that failed is tried again.
_WAIT = 8


async def _generate_title(llm: ResolvedLlm, topic: str) -> str:
    try:
        text = await llm.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "Produce one concise academic paper title (max 16 words) "
                        "for the given topic. Respond with ONLY the title, no "
                        "quotes, no period."
                    ),
                },
                {"role": "user", "content": topic},
            ],
            max_tokens=60,
            temperature=0.4,
        )
        title = text.strip().strip('"').strip()
        return title or topic
    except Exception:
        return topic


async def generate_document(document_id: str, run_id: str, user_id: str) -> None:
    telemetry.bind(user_id, "article generation", trace_id=document_id)
    try:
        run = await fetch_one(
            "SELECT * FROM runs WHERE id = %s AND user_id = %s", run_id, user_id
        )
        if run is None:
            raise ValueError("Run not found")
        topic = run["topic"]
        papers = await fetch_all(
            "SELECT * FROM papers WHERE run_id = %s AND user_id = %s ORDER BY created_at",
            run_id,
            user_id,
        )
        if not papers:
            raise ValueError("This run has no papers to cite")
        paper_index = {str(p["id"]): i + 1 for i, p in enumerate(papers)}

        llm = await resolve_llm(user_id)
        language = await language_instruction(user_id)

        title = await _generate_title(llm, topic)
        await execute(
            "UPDATE documents SET title = %s, updated_at = now() WHERE id = %s",
            title,
            document_id,
        )

        plan = _section_plan(await _plan_themes(llm, topic, papers, language))
        outline = _outline(plan)

        # Parts only depend on retrieval and the paper list, never on each
        # other, so write them concurrently. The semaphore keeps concurrency
        # polite toward free-tier providers; the lock serializes persistence
        # so the editor can stream sections in as each one lands.
        slots: list[dict | None] = [None] * len(plan)
        semaphore = asyncio.Semaphore(4)
        persist_lock = asyncio.Lock()

        async def write_one(heading: str, part: Part) -> str:
            async with semaphore:
                return await _write_part(
                    llm, run_id, user_id, topic, heading, part, outline, papers, paper_index, language
                )

        async def write_section(index: int, heading: str, parts: list[Part]) -> None:
            texts = await asyncio.gather(*(write_one(heading, part) for part in parts))
            slots[index] = {
                "id": str(uuid.uuid4()),
                "heading": heading,
                "content": "\n\n".join(t for t in texts if t),
            }
            async with persist_lock:
                done = [slot for slot in slots if slot is not None]
                await execute(
                    "UPDATE documents SET sections = %s, updated_at = now() WHERE id = %s",
                    jsonb(done),
                    document_id,
                )

        await asyncio.gather(
            *(write_section(i, heading, parts) for i, (heading, parts) in enumerate(plan))
        )

        await execute(
            "UPDATE documents SET status = 'ready', updated_at = now() WHERE id = %s",
            document_id,
        )
    except asyncio.CancelledError:
        # User pressed Stop: keep whatever sections landed and leave the
        # document editable instead of destroying the work.
        await execute(
            "UPDATE documents SET status = 'ready', updated_at = now() WHERE id = %s AND status = 'generating'",
            document_id,
        )
    except Exception as exc:
        logger.exception("document %s generation failed", document_id)
        await execute(
            "UPDATE documents SET status = 'failed', error = %s, updated_at = now() WHERE id = %s",
            str(exc),
            document_id,
        )
    finally:
        _active_tasks.pop(document_id, None)


def start_generation(document_id: str, run_id: str, user_id: str) -> None:
    task = asyncio.create_task(generate_document(document_id, run_id, user_id))
    _active_tasks[document_id] = task


def cancel_generation(document_id: str) -> bool:
    """Cancel the in-process generation task. Returns False when no task is
    live (already finished, or lost to an API restart)."""
    task = _active_tasks.get(document_id)
    if task is None or task.done():
        return False
    task.cancel()
    return True


# ------------------------------------------------------------------ agent
# The AI side panel: a document-level agent that answers questions and can
# rewrite, insert, or delete whole sections in one turn.

_AGENT_MAX_SECTION_CHARS = 4000
_AGENT_HISTORY_LIMIT = 12

_AGENT_SYSTEM = """You are Fiberarticle AI, the editing agent inside an \
academic article editor. You see the full document as a list of sections, \
each with a stable id. The user asks questions or requests edits; you decide \
what (if anything) to change.

Respond with ONLY a JSON object in this exact shape:
{
  "reply": "<short conversational answer describing what you did or answering the question>",
  "edits": [{"id": "<section id>", "heading": "<optional new heading>", "content": "<full replacement Markdown for that section>"}],
  "insert": [{"after_id": "<section id to insert after, or null for the start>", "heading": "<heading>", "content": "<Markdown>"}],
  "delete": ["<section id>"]
}

Rules:
- "reply" is always present. Use empty arrays when nothing changes.
- Content is Markdown. Allowed: paragraphs, **bold**, *italic*, ~~strike~~, \
`code`, <u>underline</u>, <sup>/<sub>, bullet and numbered lists, > quotes, \
### subheadings, GFM tables, [Figure/Table ... - placeholder] lines, and \
"---" on its own line for a manual page break.
- An aligned block appears as one single line like \
<p style="text-align: center">...</p>. Keep such lines as single lines and \
preserve their alignment unless asked to change it.
- An edit replaces the ENTIRE section content, so always return the full \
revised section, not a fragment.
- Preserve [n] citation markers exactly; cite only numbers that exist in the \
reference key. Never invent citations.
- Only include sections you actually change. Do not rewrite sections the \
user did not ask about unless the request is document-wide.
- Headings are plain text without any numbering ("Conclusion", not \
"4. Conclusion"); section numbers are applied automatically.
- Never delete every section."""

# Models sometimes echo list numbering into headings; numbering is applied
# at render time, so strip any "4. " / "IV. " prefix defensively.
_HEADING_NUMBER_RE = re.compile(r"^(?:\d+|[IVXLCM]+)[.)]\s+")


def _parse_json_object(text: str) -> dict | None:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _apply_agent_ops(
    sections: list[dict], parsed: dict
) -> tuple[list[dict], bool]:
    """Apply edits/insert/delete from the agent's JSON to the section list."""
    by_id: dict[str, dict] = {s["id"]: dict(s) for s in sections}
    order: list[str] = [s["id"] for s in sections]
    changed = False

    for edit in parsed.get("edits") or []:
        if not isinstance(edit, dict):
            continue
        section_id = edit.get("id")
        if section_id not in by_id:
            continue
        heading = edit.get("heading")
        if isinstance(heading, str) and heading.strip():
            by_id[section_id]["heading"] = _HEADING_NUMBER_RE.sub(
                "", heading.strip()
            )[:200]
            changed = True
        content = edit.get("content")
        if isinstance(content, str):
            by_id[section_id]["content"] = content
            changed = True

    for section_id in parsed.get("delete") or []:
        # Never let the agent empty the document.
        if section_id in by_id and len(order) > 1:
            order.remove(section_id)
            del by_id[section_id]
            changed = True

    for insert in parsed.get("insert") or []:
        if not isinstance(insert, dict):
            continue
        section = {
            "id": str(uuid.uuid4()),
            "heading": _HEADING_NUMBER_RE.sub(
                "", str(insert.get("heading") or "New section").strip()
            )[:200],
            "content": str(insert.get("content") or ""),
        }
        after_id = insert.get("after_id")
        if after_id in order:
            order.insert(order.index(after_id) + 1, section["id"])
        else:
            order.append(section["id"])
        by_id[section["id"]] = section
        changed = True

    return [by_id[section_id] for section_id in order], changed


async def run_document_agent(
    user_id: str,
    document: dict,
    papers: list[dict],
    message: str,
    history: list[dict],
    attachments: list[dict] | None = None,
) -> tuple[str, list[dict] | None]:
    """One side-panel turn. Returns (reply, new_sections or None).

    attachments: [{"title", "text"}] - files the user attached to this turn,
    provided to the model as reference material (not citable sources)."""
    telemetry.bind(user_id, "article agent", session_id=document.get("id"))
    llm = await resolve_llm(user_id)
    language = await language_instruction(user_id)
    sections = document.get("sections") or []

    catalog = "\n\n".join(
        f"[id={s['id']}] {s.get('heading') or 'Section'}\n"
        + (s.get("content") or "")[:_AGENT_MAX_SECTION_CHARS]
        for s in sections
    )
    context = (
        f"Document title: {document.get('title') or 'Untitled'}\n"
        f"Journal template: {document.get('template') or 'generic'}\n\n"
        f"Sections:\n{catalog or '(the document has no sections yet)'}"
    )
    if papers:
        context += f"\n\nReference key:\n{_reference_key(papers)}"
    if attachments:
        attached = "\n\n".join(
            f"--- Attached document: {a['title']} ---\n{a['text']}"
            for a in attachments
        )
        context += (
            "\n\nThe user attached these documents as reference material for "
            "this request. Use them to inform your answer or edits, but do "
            "NOT cite them with [n] markers (they are not in the reference "
            "key):\n" + attached
        )

    messages: list[dict] = [
        {"role": "system", "content": _AGENT_SYSTEM + language},
        *[
            {"role": turn["role"], "content": turn["content"]}
            for turn in history[-_AGENT_HISTORY_LIMIT:]
        ],
        {"role": "user", "content": f"{context}\n\nUser request: {message}"},
    ]

    text = await llm.complete(messages, max_tokens=3000, temperature=0.4)
    parsed = _parse_json_object(text)
    if parsed is None:
        # The model answered in prose; treat it as a reply with no edits.
        return text.strip() or "I could not process that request. Try rephrasing.", None

    reply = str(parsed.get("reply") or "").strip() or "Done."
    new_sections, changed = _apply_agent_ops(sections, parsed)
    return reply, new_sections if changed else None


EDIT_COMMANDS = {
    "rewrite": "Rewrite this text to improve clarity and flow while preserving every factual claim and every [n] citation marker.",
    "expand": "Expand this text with additional depth and connective reasoning, preserving all [n] citation markers and adding no invented facts.",
    "condense": "Condense this text to roughly two thirds of its length, preserving the key claims and all [n] citation markers.",
    "academic_tone": "Revise this text into a more formal academic register, preserving all facts and [n] citation markers.",
    "improve": "Improve the writing: sharpen clarity, tighten wording, and smooth the flow while preserving the meaning, every factual claim, and every [n] citation marker.",
    "simplify": "Simplify this text so a non-specialist can follow it: shorter sentences, plainer words, same structure of claims, and every [n] citation marker preserved.",
    "humanize": "Rewrite this text so it reads as natural, varied human prose: vary sentence length, remove formulaic constructions and filler, and keep every fact and [n] citation marker.",
}


def _edit_instruction(
    command: str,
    instruction: str | None,
    tone: str | None,
    target_language: str | None,
) -> str:
    if command == "tone":
        return (
            f"Rewrite this text in a {tone} tone, preserving all facts and "
            "every [n] citation marker."
        )
    if command == "translate":
        return (
            f"Translate this text into {target_language}. Keep technical "
            "terms, paper titles, proper nouns, and [n] citation markers "
            "exactly as they are."
        )
    if command == "custom":
        return (
            "Follow this editing instruction from the author. Unless the "
            "instruction says otherwise, preserve all factual claims and "
            f"every [n] citation marker. Instruction: {instruction}"
        )
    return EDIT_COMMANDS[command]


async def run_edit_command(
    user_id: str,
    command: str,
    heading: str,
    content: str,
    *,
    instruction: str | None = None,
    tone: str | None = None,
    target_language: str | None = None,
    selected_text: str | None = None,
    context_before: str = "",
    context_after: str = "",
) -> str:
    """Run one AI edit. With selected_text, revise only that passage and
    return the replacement; otherwise revise and return the whole section."""
    telemetry.bind(user_id, f"article edit: {command}")
    llm = await resolve_llm(user_id)
    # Translation targets a specific language; do not also inject the
    # user's default prose-language preference.
    language = "" if command == "translate" else await language_instruction(user_id)
    task = _edit_instruction(command, instruction, tone, target_language)

    markdown_note = (
        " The text may contain Markdown formatting (bold, italic, lists); "
        "preserve that formatting unless the instruction says otherwise. "
        "When the author asks for a look, set it like this and in no other "
        "way: *italic*, **bold**, <u>underlined</u>, and a font size as "
        '<span style="font-size: 11pt">the text</span>, with the number the '
        "author gives, always in pt. Put such marks around each paragraph, "
        "never across two."
    )

    if selected_text is not None:
        system = (
            "You edit one passage from a section of an academic paper. "
            + task
            + markdown_note
            + " You are given the full section for context, but revise ONLY "
            "the passage. Respond with ONLY the revised passage: no headings, "
            "no preamble, no quotation marks around it, and do not repeat the "
            "surrounding text. The revision replaces the passage exactly "
            "in place, so it must splice seamlessly into the surrounding "
            "sentence: do not add trailing punctuation the original passage "
            "did not have, and match how it starts (capitalized or not)."
            + language
        )
        boundaries = ""
        if context_before:
            boundaries += (
                f"\n\nText immediately BEFORE the passage (do not repeat it):"
                f"\n...{context_before}"
            )
        if context_after:
            boundaries += (
                f"\n\nText immediately AFTER the passage (do not repeat or "
                f"continue into it):\n{context_after}..."
            )
        user = (
            f"Section: {heading}\n\n"
            f"Full section for context:\n{content}\n\n"
            f"Passage to revise:\n{selected_text}"
            f"{boundaries}"
        )
    else:
        system = (
            "You edit one section of an academic paper. "
            + task
            + markdown_note
            + " Respond with ONLY the revised section text, no headings, no preamble."
            + language
        )
        user = f"Section: {heading}\n\n{content}"

    text = await llm.complete(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        max_tokens=1400,
        temperature=0.4,
    )
    return text.strip()
