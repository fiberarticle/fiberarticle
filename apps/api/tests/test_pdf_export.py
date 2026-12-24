"""The PDF export: columns, every script, and articles that try to break it."""

import asyncio
import base64

import pymupdf
import pytest

from citations.engine import render_bibliography
from export.pdf_export import export_pdf, render_pdf

WORDS = "Early detection and treatment of the disease can prevent blindness in most adults of the region. "
SCRIPTS = {
    "Hindi": "मधुमेह संबंधी रेटिनोपैथी अंधेपन का एक प्रमुख कारण है।",
    "Arabic": "اعتلال الشبكية السكري هو أحد الأسباب الرئيسية للعمى.",
    "Chinese": "糖尿病视网膜病变是成人失明的主要原因。",
    "Japanese": "糖尿病網膜症は成人の失明の主な原因です。",
    "Korean": "당뇨병성 망막병증은 성인 실명의 주요 원인입니다.",
    "Russian": "Диабетическая ретинопатия является причиной слепоты.",
    "Turkish": "Şeker hastalığı körlüğün başlıca nedenlerinden biridir.",
    "Names": "Silpa‐archa, Dolz‐Marco, Żółć, Đặng Văn, Ștefan, Łukasz",
    "Signs": "≤ ≥ ± → ∑ √ ∞ α β χ² − “x” … • ₂ µ ° ‰",
}


def article(*sections, template="ieee", **more):
    return {
        "title": "A title that spans the whole page of the article", "authors": ["Meera Nair"], "template": template,
        "sections": [{"heading": h, "content": c} for h, c in sections], **more,
    }


def opened(document, papers=(), **options):
    return pymupdf.open("pdf", render_pdf(document, list(papers), **options))


def starts(page):
    """Where the lines of the page begin, from the left."""
    return [round(line["bbox"][0]) for b in page.get_text("dict")["blocks"] for line in b.get("lines", [])]


def missing(doc) -> list[str]:
    """Letters drawn as an empty box: they have the glyph number 0."""
    return [chr(c[0]) for page in doc for span in page.get_texttrace() for c in span["chars"] if c[1] == 0 and chr(c[0]).strip()]


@pytest.mark.parametrize("template,columns", [("ieee", 2), ("acm", 2), ("generic", 1), ("apa", 1), ("springer", 1)])
def test_the_template_decides_the_columns(template, columns):
    doc = opened(article(("Introduction", (WORDS * 12 + "\n\n") * 6), template=template))
    right = [x for x in starts(doc[0]) if x > 290]
    assert (len(right) > 10) == (columns == 2)
    # The title is not squeezed into a column.
    title = doc[0].search_for("A title that spans the whole page")
    assert title and title[0].x0 < 298 < title[-1].x1 or columns == 1


def test_the_last_columns_are_equally_long():
    doc = opened(article(("Introduction", (WORDS * 5 + "\n\n") * 3)))
    lines = [line["bbox"] for b in doc[0].get_text("dict")["blocks"] for line in b.get("lines", [])]
    left = max(b[3] for b in lines if b[2] < 300)
    right = max(b[3] for b in lines if b[0] > 290)
    assert abs(left - right) < 30


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize("template", ["ieee", "generic"])
def test_no_letter_is_a_box(name, template):
    text = SCRIPTS[name]
    doc = opened(
        article((text[:20], f"{text} **{text}** *{text}* `{text}`\n\n- {text}\n\n| {text} | B |\n|---|---|\n| {text} | 1 |"), template=template),
        references=[text],
    )
    assert missing(doc) == []
    assert "\ufffd" not in "".join(p.get_text() for p in doc)


def test_a_table_that_fits_a_column_is_not_torn():
    rows = "\n".join(f"| Row number {i} | {i} |" for i in range(18))
    for before in range(8, 40, 3):
        doc = opened(article(("Results", (WORDS * 4 + "\n\n") * before + f"| Study | Value |\n|---|---|\n{rows}\n\n" + WORDS)))
        where = {(p.number, r.x0 > 290) for p in doc for r in p.search_for("Row number")}
        assert len(where) == 1, before


def test_a_table_with_room_stays_where_it_is():
    table = "| A | B |\n|---|---|\n| first | 1 |\n| second | 2 |"
    for template in ("ieee", "generic"):
        doc = opened(article(("Results", WORDS * 6 + f"\n\n{table}\n\n" + (WORDS * 6 + "\n\n") * 12), template=template))
        assert doc[0].search_for("second") and len(doc[0].get_text()) > 2500


def test_a_wide_table_spans_both_columns_and_a_long_one_goes_on():
    head = "| " + " | ".join("ABCDEF") + " |\n|" + "---|" * 6
    wide = opened(article(("Results", WORDS * 20 + f"\n\n{head}\n| one | two | three | four | five | six |\n\n" + WORDS * 20)))
    assert any(p.search_for("one") and p.search_for("six") and p.search_for("six")[0].x0 > 350 for p in wide)
    long = opened(article(("Results", "| A | B |\n|---|---|\n" + "\n".join(f"| line {i} | x |" for i in range(200)))))
    text = "".join(p.get_text() for p in long)
    assert all(f"line {i}\n" in text for i in range(200))


def test_a_heading_never_ends_a_column():
    for before in range(6, 34, 2):
        doc = opened(article(("One", (WORDS * 3 + "\n\n") * before), ("Second", (WORDS * 3 + "\n\n") * 3)))
        for page in doc:
            for spot in page.search_for("II. SECOND"):
                under = [line["bbox"] for b in page.get_text("dict")["blocks"] for line in b.get("lines", [])
                         if abs(line["bbox"][0] - spot.x0) < 60 and line["bbox"][1] > spot.y1 - 1]
                assert under, before


def test_strange_articles_do_not_stop_it():
    picture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 3000, 5000))
    picture.clear_with(200)
    data = base64.b64encode(picture.tobytes("png")).decode()
    for sections in (
        [],
        [("", "")],
        [("Introduction", "x" * 3000)],
        [("Introduction", "a < b & c > d \x00\x0b \"quoted\" </p><script>")],
        [("Pictures", f"![big](data:image/png;base64,{data})\n\n![broken](data:image/png;base64,AAAA)\n\n{WORDS}")],
        [("Breaks", f"---\n\n---\n\n{WORDS}\n\n---")],
    ):
        for template in ("ieee", "generic"):
            assert len(opened(article(*sections, template=template))) < 12


def test_words_are_divided_only_in_a_known_language():
    text = "The international classification of ophthalmological complications is a recommendation for the organisation. "
    english = opened(article(("Introduction", text * 20)))
    assert "-\n" in english[0].get_text()
    assert "-\n" not in opened(article(("Introduction", "lorem dolor ametconsectetuer adipiscingelit " * 60)))[0].get_text()


def test_it_runs_as_its_own_program():
    made = asyncio.run(export_pdf(article(("Introduction", SCRIPTS["Hindi"])), [], references=["Żółć, A."], numeric=True))
    assert made.startswith(b"%PDF") and len(made) < 300_000


def test_references_keep_their_links_and_names():
    paper = {"title": "A study", "authors": ["Juliana Angélica Estevão de Oliveira", "Ada Lovelace"], "year": 2023,
             "venue": "Acta Diabetologica", "doi": "10.1007/s00592-023-02105-z"}
    ieee, apa = (asyncio.run(render_bibliography([paper], style))[0] for style in ("ieee", "apa"))
    assert "10.1007/s00592-023-02105-z" in ieee and "J. A. E. de Oliveira" in ieee
    assert "Diabetologica. https://doi.org/10.1007/s00592-023-02105-z" in apa and apa.startswith("de Oliveira, J. A. E.")
