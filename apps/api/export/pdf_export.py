"""Render a Fiberarticle document straight to PDF with MuPDF.

Same layout families as the .docx renderer (generic / ieee / apa): sizes,
spacing, heading treatment, placeholders and references mirror the Word
export, so the PDF matches what the editor page shows. IEEE and ACM flow in
two columns under a title that spans the page.

The Liberation fonts in export/fonts have the measures of Times, Arial and
Courier and are embedded. A letter they do not have (Hindi, Arabic, Chinese,
Japanese, Korean, a rare sign in a name) comes from the fonts inside MuPDF,
which also joins and turns the letters as those scripts need.

MuPDF must not be used by two threads at once, and the server reads PDFs with
it as well. So export_pdf() runs this file as a program of its own.
"""

import asyncio
import html
import io
import json
import re
import sys
from pathlib import Path

from export.md import (
    Block,
    Segment,
    decode_data_image,
    parse_blocks,
    parse_inline,
    span_props,
)

_FONTS = Path(__file__).parent / "fonts"
_PAGE = (595.276, 841.89)  # A4 in points
_TOP = _BOTTOM = 72.0
_GAP = 18.0  # between the columns
_SECONDS = 180
# The server is small: two exports at a time, the others wait their turn.
_turns = asyncio.Semaphore(2)

# Editor font families mapped to the embedded ones (closest measures).
_FACE = {
    "times new roman": "Serif",
    "georgia": "Serif",
    "garamond": "Serif",
    "cambria": "Serif",
    "calibri": "Sans",
    "arial": "Sans",
    "helvetica": "Sans",
    "courier new": "Mono",
    "consolas": "Mono",
}

_CITE_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
_RTL_RE = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
_LETTER_RE = re.compile(r"[^\W\d_]")
# What a PDF or XML text cannot hold.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

_LAYOUT_FOR_TEMPLATE = {
    "generic": "generic",
    "ieee": "ieee",
    "apa": "apa",
    "acm": "ieee",
    "elsevier": "generic",
    "springer": "generic",
    "neurips": "generic",
}

_STYLES: dict[str, dict] = {
    "generic": {
        "font": "Sans",
        "body_pt": 11,
        "title_pt": 18,
        "heading_pt": 13,
        "line": 1.35,
        "indent_pt": 0.0,
        "space_after_pt": 8,
        "margin_pt": 72.0,
        "columns": 1,
        "numbered": True,
        "upper": False,
    },
    "ieee": {
        "font": "Serif",
        "body_pt": 10,
        "title_pt": 24,
        "heading_pt": 10,
        "line": 1.2,
        "indent_pt": 0.17 * 72,
        "space_after_pt": 4,
        "margin_pt": 54.0,
        "columns": 2,
        "numbered": True,
        "upper": True,
    },
    "apa": {
        "font": "Serif",
        "body_pt": 12,
        "title_pt": 12,
        "heading_pt": 12,
        "line": 2.0,
        "indent_pt": 0.5 * 72,
        "space_after_pt": 0,
        "margin_pt": 72.0,
        "columns": 1,
        "numbered": False,
        "upper": False,
    },
}

_ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]

# From this many columns on, a table takes the whole width of the page.
_WIDE_TABLE = 5


# The commonest words of the languages that divide words at the end of a line.
_COMMON = {
    "en_US": "the of and in to is that for with was",
    "es": "el la de que los en las una por con",
    "fr": "le la les des et est dans une pour que",
    "de_DE": "der die das und ist mit den von eine nicht",
    "pt_BR": "o de que os em uma para com não dos",
    "it_IT": "il di che per una sono della con nel gli",
    "nl_NL": "de het een van en is met voor dat niet",
    "ru_RU": "и в на что с по для не как из",
}
_LONG_WORD_RE = re.compile(r"(?<![\w-])[^\W\d_]{7,}(?![\w-])")


def _divider(text: str):
    """Marks where the words of this article may be divided, or None."""
    words = re.findall(r"[^\W\d_]+", text.lower())[:4000]
    if len(words) < 40:
        return None
    counts = {lang: sum(w in set(common.split()) for w in words) for lang, common in _COMMON.items()}
    lang = max(counts, key=counts.get)
    if counts[lang] < len(words) * 0.08:
        return None
    try:
        import pyphen

        book = pyphen.Pyphen(lang=lang, left=3, right=3)
    except (ImportError, KeyError):
        return None

    def divide(match: re.Match) -> str:
        word = match.group(0)
        return book.inserted(word, "\u00ad") if word[1:].islower() else word

    return lambda text: _LONG_WORD_RE.sub(divide, text)


def _escape(text: str) -> str:
    return html.escape(_CONTROL_RE.sub("", text), quote=True)


def _rtl(text: str) -> bool:
    """Whether most letters belong to a script written from right to left."""
    letters = _LETTER_RE.findall(text)
    return bool(letters) and len(_RTL_RE.findall(text)) * 2 > len(letters)


def _markup(segments: list[Segment]) -> str:
    parts: list[str] = []
    for text, marks in segments:
        if not text:
            continue
        piece = _escape(text)
        family, size = span_props(marks)
        face = "Mono" if "code" in marks else _FACE.get((family or "").lower())
        css = (f"font-family:{face};" if face else "") + (f"font-size:{size:g}pt;" if size else "")
        if css:
            piece = f'<span style="{css}">{piece}</span>'
        for mark, tag in (
            ("subscript", "sub"),
            ("superscript", "sup"),
            ("underline", "u"),
            ("strike", "s"),
            ("italic", "i"),
            ("bold", "b"),
        ):
            if mark in marks:
                piece = f"<{tag}>{piece}</{tag}>"
        parts.append(piece)
    return "".join(parts)


def _tag(name: str, inner: str, plain: str, kind: str = "", css: str = "") -> str:
    way = ' dir="rtl"' if _rtl(plain) else ""
    if way and "text-align" not in css:
        css = f"text-align:{'justify' if name == 'p' and not kind else 'right'};{css}"
    return (
        f"<{name}{way}"
        + (f' class="{kind}"' if kind else "")
        + (f' style="{css}"' if css else "")
        + f">{inner}</{name}>"
    )


def _css(style: dict, numeric: bool) -> str:
    body, after = style["body_pt"], style["space_after_pt"]
    line = style["line"]
    faces = "".join(
        f"@font-face{{font-family:{name};src:url(Liberation{name}-{file}.ttf);{extra}}}"
        for name in ("Serif", "Sans", "Mono")
        for file, extra in (
            ("Regular", ""),
            ("Bold", "font-weight:bold;"),
            ("Italic", "font-style:italic;"),
            ("BoldItalic", "font-weight:bold;font-style:italic;"),
        )
    )
    cell = max(body - (2 if style["columns"] == 2 else 1), 8)
    hang = "" if numeric else "margin-left:36pt;text-indent:-36pt;"
    return faces + f"""
    body {{font-family:{style["font"]};font-size:{body}pt;line-height:{line};margin:0}}
    p {{margin:0 0 {max(after, 2)}pt 0;text-align:justify;text-indent:{style["indent_pt"]}pt}}
    p.first, p.aligned {{text-indent:0}}
    h2.start {{margin-top:0}}
    h1 {{font-size:{style["title_pt"]}pt;line-height:{max(line, 1.2) if line > 1.5 else 1.2};text-align:center;margin:0 0 10pt 0}}
    p.authors {{text-align:center;text-indent:0;margin:0 0 16pt 0}}
    h2, h3 {{font-size:{style["heading_pt"]}pt;margin:10pt 0 4pt 0;text-align:left;page-break-after:avoid}}
    p.middle, h2.middle {{text-align:center;text-indent:0}}
    p.quote {{margin-left:18pt;text-indent:0;text-align:left;color:#404040;margin-bottom:{max(after, 4)}pt}}
    ul, ol {{margin:0 0 {max(after, 4)}pt 0;padding-left:20pt}}
    li {{margin:0 0 2pt 0;text-align:left}}
    table {{border-collapse:collapse;width:100%;margin:2pt 0 {max(after, 6)}pt 0}}
    td, th {{border:0.6pt solid #595959;padding:3pt 5pt;font-size:{cell}pt;line-height:1.2;text-align:left;vertical-align:top}}
    p.picture {{text-align:center;text-indent:0;margin-bottom:6pt}}
    p.reference {{text-align:left;text-indent:0;margin-bottom:4pt;{hang}}}
    """


class _Paper:
    """Puts pieces of the article on pages, one under the other."""

    def __init__(self, css: str, archive, margin: float, line: float):
        import pymupdf

        self.mu = pymupdf
        self.css, self.archive, self.margin, self.line = css, archive, margin, line
        self.file = io.BytesIO()
        self.writer = pymupdf.DocumentWriter(self.file)
        self.page = self.writer.begin_page(pymupdf.Rect(0, 0, *_PAGE))
        self.y = _TOP

    def new_page(self) -> None:
        self.writer.end_page()
        self.page = self.writer.begin_page(self.mu.Rect(0, 0, *_PAGE))
        self.y = _TOP

    def _rects(self, columns: int, top: float, bottom: float, rtl: bool):
        whole = _PAGE[0] - 2 * self.margin
        width = (whole - _GAP * (columns - 1)) / columns
        places = [self.margin + n * (width + _GAP) for n in range(columns)]
        return [self.mu.Rect(x, top, x + width, bottom) for x in (reversed(places) if rtl else places)]

    def add(self, markup: str, columns: int = 1, rtl: bool = False) -> None:
        if not markup:
            return
        floor = _PAGE[1] - _BOTTOM
        story = self.mu.Story(f"<body>{markup}</body>", user_css=self.css, archive=self.archive)
        done: list = []  # the places filled on the earlier pages

        def place_well(place):
            """Place the next words. A table or a heading that would be torn
            from its rest begins in the next place instead."""
            left, filled = story.place(place)
            tore = False
            for _ in range(4):
                if not left:
                    break
                torn: dict[str, float] = {}
                heading = None
                # MuPDF tells a height past the end of the place for what goes on
                # in the next one.
                floor_here, low_here = place.y1, min(filled[3], place.y1)

                def look(part) -> None:
                    nonlocal heading
                    top, bottom = part.rect[1], part.rect[3]
                    name, _, number = (part.id or "").partition("-")
                    if name == "table" and part.open_close & 1:
                        torn.setdefault(number, top)
                    # Its last cell is here as well: the table is whole.
                    elif name == "last" and bottom <= floor_here:
                        torn.pop(number, None)
                    if part.heading:
                        heading = (top, bottom)

                story.element_positions(look)
                cut = min(torn.values(), default=None)
                if cut is None and heading and heading[1] > low_here - self.line * 1.6:
                    cut = heading[0]
                # What fills the place from its top cannot be moved on.
                if cut is None or cut < place.y0 + self.line * 2:
                    tore = bool(torn)
                    break
                place = self.mu.Rect(place.x0, place.y0, place.x1, cut - 1)
                left, filled = story.place(place)
            return place, bool(left), filled, tore

        def fill(places, page=None, top=None) -> tuple[bool, float, list, bool]:
            """Lay the next words into these places. MuPDF goes on to the next
            words only after a draw, which may be a draw to nowhere."""
            more, low, used, any_tore = True, self.y if top is None else top, [], False
            for place in places:
                if not more:
                    break
                place, more, filled, tore = place_well(place)
                any_tore = any_tore or tore
                story.draw(page)
                low = max(low, min(filled[3], place.y1))
                used.append(place)
            return more, low, used, any_tore

        def replay() -> None:
            story.reset()
            for place in done:
                story.place(place)
                story.draw(None)

        if floor - self.y < 60 and self.y > _TOP:
            self.new_page()
        # Once without drawing, to know on which page it ends.
        pages, top, more = 0, self.y, True
        while more:
            more, _, _, _ = fill(self._rects(columns, top, floor, rtl), top=top)
            pages, top = pages + 1, _TOP
            if pages > 500:
                raise ValueError("This article does not fit on pages.")
        story.reset()
        for _ in range(pages - 1):
            done += fill(self._rects(columns, self.y, floor, rtl), self.page)[2]
            self.new_page()
        bottom = floor
        if columns > 1:
            # The end of this piece: make its columns equally long.
            short = self.y
            while bottom - short > 3:
                middle = (short + bottom) / 2
                replay()
                rest, _, _, tore = fill(self._rects(columns, self.y, middle, rtl))
                if rest or tore:
                    short = middle
                else:
                    bottom = middle
            replay()
        self.y = fill(self._rects(columns, self.y, bottom, rtl), self.page)[1]

    def finish(self, title: str, authors: str) -> bytes:
        self.writer.end_page()
        self.writer.close()
        doc = self.mu.open("pdf", self.file.getvalue())
        doc.set_metadata({"title": title, "author": authors, "producer": "Fiberarticle", "creator": "Fiberarticle"})
        # Only the letters that are used, not whole fonts.
        doc.subset_fonts()
        return doc.tobytes(garbage=3, deflate=True)


def render_pdf(
    document: dict,
    papers: list[dict],
    references: list[str] | None = None,
    intext: dict[str, str] | None = None,
    numeric: bool = True,
) -> bytes:
    import pymupdf

    layout = _LAYOUT_FOR_TEMPLATE.get(document.get("template") or "generic", "generic")
    style = _STYLES[layout]
    apa, columns = layout == "apa", style["columns"]
    replacements = intext if not numeric else None
    archive = pymupdf.Archive(str(_FONTS))
    column_width = (_PAGE[0] - 2 * style["margin_pt"] - _GAP * (columns - 1)) / columns

    def cited(text: str) -> str:
        if not replacements:
            return text
        return _CITE_RE.sub(lambda m: replacements.get(m.group(0), m.group(0)), text)

    everything = " ".join(s.get("content") or "" for s in document.get("sections") or [])
    divide = _divider(everything) if columns > 1 else None

    def inline(text: str, running: bool = False) -> str:
        segments = parse_inline(cited(text))
        if running and divide:
            segments = [(part if "code" in marks else divide(part), marks) for part, marks in segments]
        return _markup(segments)

    # Pieces of the article: "\f" is a page break, (html,) spans the page.
    pieces: list = [""]
    first = True  # no indent on the paragraph right after a heading
    pictures = tables = 0

    def put(markup: str) -> None:
        if not isinstance(pieces[-1], str) or pieces[-1] == "\f":
            pieces.append("")
        pieces[-1] += markup

    def add_block(block: Block) -> None:
        nonlocal first, pictures, tables
        was_first, first = first, False
        if block.kind == "pagebreak":
            pieces.append("\f")
            first = was_first
        elif block.segments is not None and block.align:
            plain = "".join(text for text, _ in block.segments)
            markup = _markup([(cited(text), marks) for text, marks in block.segments])
            if block.kind == "heading":
                put(_tag("h3", markup, plain, css=f"text-align:{block.align}"))
                first = True
            else:
                put(_tag("p", markup, plain, "aligned", f"text-align:{block.align}"))
        elif block.kind == "image":
            decoded = decode_data_image(block.src)
            if decoded is None:
                first = was_first
                return
            try:
                picture = pymupdf.Pixmap(decoded[1])
                if picture.colorspace is None or picture.colorspace.n > 3:
                    picture = pymupdf.Pixmap(pymupdf.csRGB, picture)
                data = picture.tobytes("png")
            except Exception:
                first = was_first
                return
            pictures += 1
            archive.add(data, f"picture-{pictures}.png")
            # Screen pixels (96 to the inch) to points, no wider than the
            # column and no taller than a page.
            width = min(column_width, picture.width * 0.75, (_PAGE[1] - _TOP - _BOTTOM - 40) * picture.width / picture.height)
            height = width * picture.height / picture.width
            put(f'<p class="picture"><img src="picture-{pictures}.png" style="width:{width:.1f}pt;height:{height:.1f}pt"></p>')
        elif block.kind == "heading":
            put(_tag("h3", inline(block.text), block.text))
            first = True
        elif block.kind == "placeholder":
            put(_tag("p", f"<i>{_escape(block.text)}</i>", block.text, "middle"))
        elif block.kind in ("bullet", "number"):
            name = "ul" if block.kind == "bullet" else "ol"
            way = ' dir="rtl"' if _rtl(" ".join(block.items)) else ""
            put(f"<{name}{way}>" + "".join(f"<li>{inline(item)}</li>" for item in block.items) + f"</{name}>")
        elif block.kind == "quote":
            for line in block.text.split("\n"):
                put(_tag("p", inline(line), line, "quote"))
        elif block.kind == "table":
            count = max(len(row) for row in block.rows)
            lines = []
            for r, row in enumerate(block.rows):
                cell = "th" if r == 0 else "td"
                cells = [row[c] if c < len(row) else "" for c in range(count)]
                inside = [inline(text) or "&nbsp;" for text in cells]
                made = [_tag(cell, i, t) for i, t in zip(inside, cells)]
                if r == len(block.rows) - 1:
                    made[-1] = made[-1].replace(f"<{cell}", f'<{cell} id="last-{tables + 1}"', 1)
                lines.append("<tr>" + "".join(made) + "</tr>")
            tables += 1
            markup = f'<table id="table-{tables}">' + "".join(lines) + "</table>"
            if columns > 1 and count >= _WIDE_TABLE:
                pieces.append((markup,))
            else:
                put(markup)
        else:
            put(_tag("p", inline(block.text, running=True), block.text, "first" if was_first else ""))

    title = document.get("title") or "Untitled"
    authors = ", ".join(document.get("authors") or [])
    head = _tag("h1", _escape(title), title, css="text-align:center")
    if authors:
        head += _tag("p", _escape(authors), authors, "authors", "text-align:center")

    counter = 0
    for section in document.get("sections") or []:
        heading = (section.get("heading") or "Section").strip()
        is_abstract = heading.lower() == "abstract"
        label = heading
        if style["numbered"] and not is_abstract:
            counter += 1
            if style["upper"]:
                label = f"{_ROMAN[min(counter - 1, len(_ROMAN) - 1)]}. {heading.upper()}"
            else:
                label = f"{counter}. {heading}"
        middle = apa and is_abstract
        kind = "middle" if middle else "start" if pieces == [""] else ""
        put(_tag("h2", _escape(label), heading, kind, "text-align:center" if middle else ""))
        first = True
        for block in parse_blocks(section.get("content") or ""):
            add_block(block)

    if references is None:
        references = [
            f"{', '.join((p.get('authors') or [])[:6])} "
            f"({p.get('year') or 'n.d.'}). {p['title']}.".strip()
            for p in papers
        ]
    if references:
        put(f'<h2{" class=middle" if apa else ""}>{"REFERENCES" if layout == "ieee" else "References"}</h2>')
        entries = (
            [f"[{i}] {text}" for i, text in enumerate(references, 1)]
            if numeric
            else sorted(references, key=str.lower)
        )
        for entry in entries:
            put(f'<p class="reference">{_escape(entry)}</p>')

    paper = _Paper(_css(style, numeric), archive, style["margin_pt"], style["body_pt"] * style["line"])
    paper.add(head)
    rtl = _rtl(everything)
    for piece in pieces:
        if piece == "\f":
            paper.new_page()
        elif isinstance(piece, tuple):
            paper.add(piece[0])
        else:
            paper.add(piece, columns, rtl)
    return paper.finish(title, authors)


async def export_pdf(document: dict, papers: list[dict], **options) -> bytes:
    """render_pdf in a process of its own."""
    order = json.dumps({"document": document, "papers": papers, **options}, default=str).encode()
    async with _turns:
        return await _export(order)


async def _export(order: bytes) -> bytes:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "export.pdf_export",
        cwd=Path(__file__).parent.parent,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        data, trouble = await asyncio.wait_for(process.communicate(order), _SECONDS)
    except BaseException:
        if process.returncode is None:
            process.kill()
        raise
    if process.returncode or not data.startswith(b"%PDF"):
        raise RuntimeError(f"The PDF could not be made: {trouble.decode(errors='replace')[-1500:]}")
    return data


if __name__ == "__main__":
    # MuPDF may print remarks; only the PDF belongs in the output.
    out, sys.stdout = sys.stdout, sys.stderr
    made = render_pdf(**json.load(sys.stdin))
    out.buffer.write(made)
    out.flush()
