"""The article writer: full length, planned for the topic, and hard to stop."""

import asyncio
import json

import pytest

from writer import generate

PAPERS = [{"id": str(i), "title": f"Paper {i}", "year": 2020 + i, "abstract": f"Finding {i}."} for i in range(4)]
PLAN = {
    "related_work": ["Deep learning", "Cameras", "Field studies", "Reference grades"],
    "results": ["The studies", "Accuracy", "Cost"],
    "discussion": ["Strength", "Limits", "Practice"],
}


class Model:
    def __init__(self, plan: str = json.dumps(PLAN), fails: tuple[int, ...] = ()) -> None:
        self.plan, self.fails, self.parts, self.at = plan, fails, [], 0

    async def complete(self, messages, max_tokens=0, temperature=0.0) -> str:
        system, user = messages[0]["content"], messages[1]["content"]
        if "paper title" in system:
            return "A Title"
        if "You plan" in system:
            return self.plan
        self.at += 1
        if self.at in self.fails:
            raise RuntimeError("busy")
        part = next(line for line in user.splitlines() if line.startswith("Part to write: ")).removeprefix("Part to write: ")
        self.parts.append((part, system, user))
        return f"Text of {part} [1]."


@pytest.fixture
def world(monkeypatch):
    saved: dict = {}

    async def execute(sql, *values):
        if "sections = " in sql:
            saved["sections"] = values[0].obj if hasattr(values[0], "obj") else values[0]
        elif "'ready'" in sql:
            saved["status"] = "ready"
        elif "'failed'" in sql:
            saved["status"], saved["error"] = "failed", values[0]

    async def fetch_one(*_):
        return {"topic": "eye screening {with AI}"}

    async def fetch_all(sql, *_):
        return PAPERS if "FROM papers" in sql else []

    async def none(*_, **__):
        return ""

    async def broken(*_):
        raise RuntimeError

    for name, stand_in in {"execute": execute, "fetch_one": fetch_one, "fetch_all": fetch_all, "language_instruction": none, "embed_query": broken}.items():
        monkeypatch.setattr(generate, name, stand_in)
    monkeypatch.setattr(generate, "_WAIT", 0)

    def write(model: Model) -> dict:
        async def resolve(_):
            return model

        monkeypatch.setattr(generate, "resolve_llm", resolve)
        saved.clear()
        asyncio.run(generate.generate_document("d", "r", "u"))
        return saved

    return write


def test_an_article_is_written_part_by_part_in_order(world):
    model = Model()
    saved = world(model)
    assert saved["status"] == "ready"
    headings = [s["heading"] for s in saved["sections"]]
    assert headings == ["Abstract", "Introduction", "Related Work", "Methodology", "Results", "Discussion", "Conclusion"]
    assert len(headings) == generate.PLANNED_SECTION_COUNT
    related = saved["sections"][2]["content"]
    assert [line for line in related.splitlines() if line.startswith("### ")] == [f"### {t}" for t in PLAN["related_work"]]
    assert "###" not in saved["sections"][0]["content"] + saved["sections"][1]["content"]


def test_it_asks_for_enough_words_for_fifteen_pages():
    parts = [p for _, parts in generate._section_plan(generate._THEMES) for p in parts]
    long = [p for p in parts if "600 to 750 words" in p.instructions]
    # A page of the editor holds about 650 words, and the shorter parts and
    # the references take more than one page.
    assert len(long) >= 14


def test_every_part_knows_the_outline_and_its_own_place(world):
    model = Model()
    world(model)
    for part, system, user in model.parts:
        assert "- Results: The studies; Accuracy; Cost" in user
        assert "Write only this part" in system
    assert sum("Markdown table" in system for _, system, _ in model.parts) == 1
    assert "eye screening {with AI}" in model.parts[0][2]


@pytest.mark.parametrize("plan", ["no JSON at all", "{}", '{"related_work": "one", "results": [1, 2, 3], "discussion": ["", "", ""]}'])
def test_a_plan_that_makes_no_sense_is_replaced(world, plan):
    saved = world(Model(plan))
    assert saved["status"] == "ready"
    assert "### Early approaches" in saved["sections"][2]["content"]


def test_one_failed_call_does_not_cost_the_article(world):
    assert world(Model(fails=(3,)))["status"] == "ready"


def test_a_model_that_keeps_failing_is_said_so(world):
    saved = world(Model(fails=tuple(range(1, 200))))
    assert saved["status"] == "failed" and "busy" in saved["error"]


def test_the_edit_knows_how_to_set_a_look(monkeypatch):
    seen = []

    class Editor:
        async def complete(self, messages, **_):
            seen.append(messages[0]["content"])
            return "ok"

    async def resolve(_):
        return Editor()

    async def none(*_):
        return ""

    monkeypatch.setattr(generate, "resolve_llm", resolve)
    monkeypatch.setattr(generate, "language_instruction", none)
    asyncio.run(generate.run_edit_command("u", "custom", "Abstract", "All of it.", instruction="Italic, size 11", selected_text="All"))
    assert '<span style="font-size: 11pt">' in seen[0] and "*italic*" in seen[0]
