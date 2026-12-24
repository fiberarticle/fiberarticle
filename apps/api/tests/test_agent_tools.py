"""The tools, on a real database, with the outside world replaced."""

import asyncio
import json

import db
from harness import store
from harness.tools import find, read, write
from harness.tools.base import Context, ToolError
from harness.tools.find import OpenPage, SearchPapers
from harness.tools.read import ReadPaper, ReadRun
from harness.tools.write import CreateArticle, EditArticle, OnlyArticle, ReadArticle, StyleArticle
from tests.agent_kit import in_world, says

VECTOR = str([0.1] * 384)


async def context(world, text="hello") -> Context:
    await world.chat(text)
    log = store.DbLog(world.session, world.user)
    await log.refresh()

    async def say(*_):
        pass

    return Context(world.session, world.user, False, world.llm, log, say, call_id="c1")


async def refused(work) -> str:
    try:
        await work
    except ToolError as exc:
        return str(exc)
    raise AssertionError("this should have been refused")


async def a_run(world, papers=3, **more) -> str:
    run = await db.fetch_one(
        "INSERT INTO runs (user_id, topic, status, report, review, mode) VALUES (%s, 'Eyes', 'completed', %s, %s, 'literature_review') RETURNING id",
        world.user, more.get("report", "Found in [1] and [2, 3]."), db.jsonb(more.get("review")) if more.get("review") else None,
    )
    for i in range(papers):
        await db.execute(
            "INSERT INTO papers (user_id, run_id, source, title, abstract, year, created_at) VALUES (%s, %s, 'x', %s, 'About eyes', 2020, now() + %s * interval '1 second')",
            world.user, run["id"], f"Paper {i + 1} on the human retina", i,
        )
    return str(run["id"])


async def an_article(world, run_id) -> str:
    sections = [
        {"id": "a", "heading": "Abstract", "content": "Short text."},
        {"id": "b", "heading": "Introduction", "content": "Eyes matter [1]. They see [2]. " + "word " * 50},
    ]
    row = await db.fetch_one(
        "INSERT INTO documents (user_id, run_id, title, status, sections) VALUES (%s, %s, 'On eyes', 'ready', %s) RETURNING id",
        world.user, run_id, db.jsonb(sections),
    )
    return str(row["id"])


async def sections(document_id):
    return (await db.fetch_one("SELECT * FROM documents WHERE id = %s", document_id))["sections"]


@in_world
async def test_the_same_paper_from_two_indexes_is_one(world):
    ctx = await context(world)

    async def one(query, limit):
        return [{"title": "Deep Learning for Eyes", "doi": "10.1/A", "year": 2021, "authors": ["A"], "abstract": None},
                {"title": "Old paper", "year": 1990, "authors": []}]

    async def two(query, limit):
        return [{"title": "Deep learning for eyes.", "doi": "https://doi.org/10.1/a", "abstract": "Text", "oa_pdf_url": "http://x/y.pdf", "year": 2021, "authors": []}]

    async def down(query, limit):
        raise RuntimeError

    world.monkeypatch.setattr(find, "_INDEXES", {"One": one, "Two": two, "Three": down})
    found = await find.search_papers(ctx, SearchPapers(query="eyes", year_from=2000))
    assert found.show["found"] == 1 and "Text" in found.text and "No answer from Three" in found.text
    (source,) = await store.sources(world.session)
    assert source["doi"] and source["pdf"] == "http://x/y.pdf"
    world.monkeypatch.setattr(find, "_INDEXES", {"Three": down})
    assert "None of the paper indexes" in await refused(find.search_papers(ctx, SearchPapers(query="eyes")))


@in_world
async def test_only_known_addresses_are_opened(world):
    ctx = await context(world, "please read https://good.example/page?id=1 for me")
    opened = []

    async def download(url, limit=0):
        opened.append(url)
        return b"<html><head><title>Good</title><script>bad()</script></head><body><p>Hello</p><p>there</p></body></html>", "text/html"

    world.monkeypatch.setattr(find, "download", download)
    page = await find.open_page(ctx, OpenPage(url="https://good.example/page?id=1"))
    assert "Hello\n" in page.text and "bad()" not in page.text and page.text.startswith("[1] Good")
    for url in ("https://evil.example/?words=secret", "https://good.example/page?id=1&leak=secret", "https://good.example/page?id=12"):
        assert "not given by the user" in await refused(find.open_page(ctx, OpenPage(url=url)))
    assert "full address" in await refused(find.open_page(ctx, OpenPage(url="file:///etc/passwd")))
    assert opened == ["https://good.example/page?id=1"]


@in_world
async def test_a_paper_is_fetched_once_and_read_in_pages(world):
    ctx = await context(world)
    n = await ctx.source({"title": "A long paper about the retina", "doi": "10.1/z", "oa_pdf_url": "https://x/z.pdf", "abstract": "Short"})
    fetched = []

    async def download(url, limit=0):
        fetched.append(url)
        return b"%PDF-1.7", "application/pdf"

    async def embed(texts):
        return [[0.1] * 384 for _ in texts]

    world.monkeypatch.setattr(read, "download", download)
    world.monkeypatch.setattr(read, "parse_pdf_bytes", lambda data: " ".join(f"w{i}" for i in range(3000)))
    world.monkeypatch.setattr("ingest.service.embed_texts", embed)
    first = await read.read_paper(ctx, ReadPaper(source=n))
    assert f"[{n}]" in first.text and "page 1 of 3" in first.text and "w0 w1" in first.text
    last = await read.read_paper(ctx, ReadPaper(source=n, page=3))
    assert "w2999" in last.text and fetched == ["https://x/z.pdf"]
    assert "only 3 pages" in await refused(read.read_paper(ctx, ReadPaper(source=n, page=4)))
    assert "no source [9]" in await refused(read.read_paper(ctx, ReadPaper(source=9)))
    (source,) = await store.sources(world.session)
    assert source["paper_id"]


@in_world
async def test_without_a_free_text_the_abstract_is_named_as_such(world):
    ctx = await context(world)
    n = await ctx.source({"title": "A closed paper about the retina", "abstract": "Only this."})
    page = await read.read_paper(ctx, ReadPaper(source=n))
    assert "only this abstract" in page.text and "Only this." in page.text


@in_world
async def test_a_report_gets_the_numbers_of_this_chat(world):
    ctx = await context(world)
    await ctx.source({"title": "Something found before that", "doi": "10.1/before"})
    review = {
        "matrix": [{"n": 2, "title": "Paper 2 on the human retina", "year": 2020, "results": "91 percent"}],
        "synthesis": {"gaps": ["No trials [1]"], "methodologies": [{"name": "CNN", "papers": [3], "note": "common"}]},
    }
    run_id = await a_run(world, review=review)
    report = await read.read_research(ctx, ReadRun(run_id=run_id))
    assert "Found in [2] and [3][4]." in report.text
    table = await read.read_research(ctx, ReadRun(run_id=run_id, part="table"))
    assert "[3] Paper 2" in table.text and "results: 91 percent" in table.text
    findings = await read.read_research(ctx, ReadRun(run_id=run_id, part="findings"))
    assert "No trials [2]" in findings.text and "CNN: common [4]" in findings.text


@in_world
async def test_changing_an_article_and_going_back(world):
    ctx = await context(world)
    doc = await an_article(world, await a_run(world))

    def edit(**a):
        return write.edit_article(ctx, EditArticle(document_id=doc, **a))

    before = await sections(doc)
    outline = await write.read_article(ctx, ReadArticle(document_id=doc))
    assert "[3] Paper 3" in outline.text and "2. Introduction" in outline.text
    await edit(action="replace_text", section=2, find="They see [2].", text="They see well [3] \u2014 always.")
    assert "They see well [3], always." in (await sections(doc))[1]["content"]
    assert "[4] is not in this article" in await refused(edit(action="rewrite_section", section=2, text="New [4]"))
    assert "not in this section" in await refused(edit(action="replace_text", section=2, find="no such words", text="x"))
    assert "appear" in await refused(edit(action="replace_text", section=2, find="word", text="x"))
    assert "sections 1 to 2" in await refused(edit(action="delete_section", section=7))
    told = await edit(action="rewrite_section", section=2, text="All new.")
    assert "[1], [3]" in told.text
    await edit(action="add_section", section=1, heading="2. Aims", text="We aim.")
    assert [s["heading"] for s in await sections(doc)] == ["Abstract", "Aims", "Introduction"]
    await edit(action="delete_section", section=1)
    await edit(action="set_title", text="On better eyes")
    for _ in range(5):
        await write.undo_article_change(ctx, OnlyArticle(document_id=doc))
    assert await sections(doc) == before
    assert (await db.fetch_one("SELECT title FROM documents WHERE id = %s", doc))["title"] == "On eyes"
    assert "no change" in await refused(write.undo_article_change(ctx, OnlyArticle(document_id=doc)))


@in_world
async def test_checking_and_styling_an_article(world):
    ctx = await context(world)
    doc = await an_article(world, await a_run(world, papers=4))
    await db.execute(
        "UPDATE documents SET sections = %s WHERE id = %s",
        db.jsonb([{"id": "a", "heading": "Results", "content": "See [1-3] and [8]. [Table 1: scores - placeholder]"}]), doc,
    )
    found = await write.check_article(ctx, OnlyArticle(document_id=doc))
    assert "[8]" in found.text and "placeholder" in found.text and "never cited: [4]" in found.text
    styled = await write.style_article(ctx, StyleArticle(document_id=doc, citation_style="Vancouver", template="elsevier"))
    assert "ancouver" in styled.text
    assert "No citation style" in await refused(write.style_article(ctx, StyleArticle(document_id=doc, citation_style="zzqqx")))


@in_world
async def test_an_article_is_written_once_even_after_a_restart(world):
    ctx = await context(world)
    run_id = await a_run(world)
    started = []

    def start(document_id, *_):
        started.append(document_id)

    world.monkeypatch.setattr("routers.documents.start_generation", start)

    async def resolve(_):
        return world.llm

    world.monkeypatch.setattr("routers.documents.resolve_llm", resolve)
    task = asyncio.create_task(write.create_article(ctx, CreateArticle(run_id=run_id)))
    await asyncio.sleep(0.4)
    task.cancel()
    await db.execute("UPDATE documents SET status = 'ready', sections = %s WHERE id = %s", db.jsonb([{"id": "a", "heading": "A", "content": "x"}]), started[0])
    done = await write.create_article(ctx, CreateArticle(run_id=run_id))
    assert started == [done.show["document_id"]]


@in_world
async def test_a_run_asks_before_it_uses_the_monthly_limit(world):
    allowance = {"limit": 30, "used": 28, "resets_at": None}

    async def left(user_id, conn=None):
        return allowance

    async def create(body, user_id):
        run = await db.fetch_one("INSERT INTO runs (user_id, topic, status, report) VALUES (%s, %s, 'completed', 'Report [1]') RETURNING id", user_id, body.topic)
        created.append(body)
        return type("Run", (), {"id": str(run["id"])})

    created = []
    world.monkeypatch.setattr("harness.tools.research.run_allowance", left)
    world.monkeypatch.setattr("routers.runs.create_run", create)
    ask = ("start_research", {"topic": "Retinal images and diabetes", "kind": "literature_review", "year_from": 2020})
    script = world.script(says("", ask), lambda m: says("", ("wait_for_research", {"run_id": json.loads(json.dumps(m[-1]["content"])).split("run_id: ")[1].split(".")[0]})), says("Here it is."))
    await world.chat("review please")
    assert (await world.run())["status"] == "waiting" and not created
    (request,) = await store.open_requests(world.session)
    assert "1 of the 2" in request["body"]["note"]
    await store.answer(world.session, request["call_id"], {"allow": True})
    assert (await world.run())["status"] == "idle"
    assert len(created) == 1 and created[0].filters.year_from == 2020
    assert "Finished with 0 papers" in script.seen[-1][-1]["content"]
    # Set to auto, it goes ahead.
    world.script(says("", ask), says("Started."))
    await world.chat("review please", permission="auto")
    assert (await world.run())["status"] == "idle" and len(created) == 2


@in_world
async def test_journals_need_the_yearly_plan(world):
    script = world.script(says("", ("find_journals", {"about": "A study of retinal photographs in people with diabetes"})), says("You need the yearly plan."))
    await world.chat("where to publish")
    await world.run()
    assert "yearly plan" in script.seen[1][-1]["content"]


@in_world
async def test_what_it_remembers_reaches_the_next_chat(world):
    world.script(says("", ("remember", {"note": "Studies nursing at masters level"})), says("Noted."))
    await world.chat("I study nursing")
    await world.run()
    script = world.script(says("Hi."))
    await world.chat("hello")
    await world.run()
    assert "Studies nursing at masters level" in script.seen[0][0]["content"]
