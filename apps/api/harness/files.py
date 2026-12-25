"""Files people attach: kept with the chat, and turned into something a model
can use.

    documents   text, with page marks. A scanned PDF becomes pictures.
    pictures    made small enough to send, for models that can see
    recordings  speech written down with times, on this server
    videos      the speech, and a few still pictures

Reading happens once, right after the upload, and is saved. It runs in a
process of its own with a limit on memory, so a huge or hostile file can only
spoil itself and never the API.
"""

import asyncio
import base64
import csv
import io
import json
import logging
import re
import os
import shutil
import sys
import threading
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from config import get_settings
from db import execute, fetch_all, fetch_one, jsonb
from harness.words import clip, outside
from util.memory import end_me_first, spare, watch

logger = logging.getLogger("fiberarticle.files")

MB = 1024 * 1024
LIMIT = 1024 * MB
AT_ONCE = 30
# Uploads stop while this much of the disk is still free: the database and the
# app need it.
_KEEP_FREE = 5 * 1024 * MB
PIECE = 4 * MB
# More text than any model holds.
_MOST_TEXT = 12 * MB
_READING_MEMORY, _READING_SECONDS = 5 * 1024 * MB, 6 * 3600
# A recording is listened to in parts of this many seconds.
_PART = 600
_PICTURE_SIDE, _STILLS, _SCANNED_PAGES = 1568, 8, 12

_IMAGES = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff", "heic", "heif", "avif"}
_AUDIO = {"mp3", "wav", "m4a", "aac", "ogg", "oga", "opus", "flac", "wma", "amr", "weba"}
_VIDEO = {"mp4", "mov", "mkv", "avi", "m4v", "mpg", "mpeg", "3gp", "wmv", "webm"}
_OLD = {"doc": "docx", "ppt": "pptx", "xls": "xlsx", "odt": "docx", "ods": "xlsx", "odp": "pptx", "rtf": "docx", "pages": "docx", "numbers": "xlsx", "key": "pptx"}
_IN_ZIP = {"tex", "bib", "txt", "md", "csv", "cls", "sty", "bbl", "json", "py", "r", "m", "html"}

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS agent_files (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id TEXT NOT NULL,
        -- Set when the message with it is sent.
        session_id UUID REFERENCES agent_sessions(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        size BIGINT NOT NULL,
        received BIGINT NOT NULL DEFAULT 0,
        -- uploading | reading | ready | failed
        status TEXT NOT NULL DEFAULT 'uploading',
        error TEXT,
        text TEXT,
        facts JSONB NOT NULL DEFAULT '{}',
        paper_id UUID,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS agent_files_user_idx ON agent_files (user_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS agent_files_session_idx ON agent_files (session_id)",
)


class Unreadable(Exception):
    """Said to the user as it is."""


@dataclass
class Read:
    text: str = ""
    facts: dict | None = None


def ending(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def kind_of(name: str, mime: str = "") -> str:
    end = ending(name)
    # A browser records its microphone as webm, which is also a video type.
    if mime.startswith("audio/") or end in _AUDIO:
        return "audio"
    if end in _VIDEO or mime.startswith("video/"):
        return "video"
    if end in _IMAGES or (mime.startswith("image/") and "svg" not in mime):
        return "image"
    return "document"


def folder(file_id: str) -> Path:
    home = Path(get_settings().files_dir)
    home = home if home.is_absolute() else Path(__file__).resolve().parent.parent / home
    return home / file_id[:2] / file_id


# ----------------------------------------------------------------- reading


def _picture(source, target: Path) -> tuple[int, int]:
    from PIL import Image, ImageOps

    # Any size: what does not fit the memory of this process is refused below.
    Image.MAX_IMAGE_PIXELS = None
    try:
        with Image.open(source) as opened:
            opened.draft("RGB", (_PICTURE_SIDE * 2, _PICTURE_SIDE * 2))
            picture = ImageOps.exif_transpose(opened)
            picture.thumbnail((_PICTURE_SIDE, _PICTURE_SIDE))
            if picture.mode != "RGB":
                # Clear parts turn white, as they look on a page.
                picture = picture.convert("RGBA")
                page = Image.new("RGB", picture.size, "white")
                page.paste(picture, mask=picture.getchannel("A"))
                picture = page
            picture.save(target, "JPEG", quality=86)
            return picture.size
    except MemoryError as exc:
        raise Unreadable("This picture has too many pixels to open here. Make it smaller and try again.") from exc
    except Exception as exc:
        raise Unreadable("This picture could not be opened. Save it as JPG or PNG and try again.") from exc


def _pdf(path: Path, home: Path) -> Read:
    import pymupdf
    import pymupdf4llm

    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise Unreadable("This PDF is damaged and could not be opened.") from exc
    with doc:
        if doc.needs_pass:
            raise Unreadable("This PDF is locked with a password. Remove the password and try again.")
        pages = len(doc)
        try:
            parts = pymupdf4llm.to_markdown(doc, page_chunks=True, show_progress=False)
            texts = [p["text"].strip() for p in parts]
        except Exception:
            texts = [page.get_text().strip() for page in doc]
        text = "\n\n".join(f"[Page {i}]\n{t}" for i, t in enumerate(texts, 1) if t)
        facts: dict = {"pages": pages}
        if len(re.findall(r"\w{2,}", " ".join(texts))) < 25 * pages:
            shown = min(pages, _SCANNED_PAGES)
            for i in range(shown):
                scan = doc[i].get_pixmap(dpi=130)
                _picture(io.BytesIO(scan.tobytes("png")), home / f"still-{i + 1}.jpg")
            facts |= {"scanned": True, "stills": shown}
        return Read(text, facts)


def _word(path: Path) -> Read:
    from docx import Document
    from docx.table import Table

    lines = []
    for block in Document(str(path)).iter_inner_content():
        if isinstance(block, Table):
            rows = [[" ".join(c.text.split()) for c in row.cells] for row in block.rows]
            lines.append("\n".join(" | ".join(r) for r in rows))
        elif block.text.strip():
            level = re.match(r"Heading (\d)", block.style.name or "") if block.style else None
            lines.append(("#" * int(level.group(1)) + " " if level else "") + block.text.strip())
    return Read("\n\n".join(lines), {"words": sum(len(x.split()) for x in lines)})


def _slides(path: Path) -> Read:
    from pptx import Presentation

    deck = Presentation(str(path))
    out = []
    for i, slide in enumerate(deck.slides, 1):
        words = []
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                words.append(shape.text_frame.text.strip())
            if getattr(shape, "has_table", False) and shape.has_table:
                words += [" | ".join(c.text.strip() for c in row.cells) for row in shape.table.rows]
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            words.append(f"(Notes: {slide.notes_slide.notes_text_frame.text.strip()})")
        out.append(f"[Slide {i}]\n" + "\n".join(words))
    return Read("\n\n".join(out), {"slides": len(out)})


def _sheets(path: Path) -> Read:
    from openpyxl import load_workbook

    # Given as an open file: by name it would insist on the ending.
    book = load_workbook(path.open("rb"), read_only=True, data_only=True)
    out, rows = [], 0
    for sheet in book.worksheets:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        for row in sheet.iter_rows(values_only=True):
            if any(v is not None for v in row):
                writer.writerow(["" if v is None else v for v in row])
                rows += 1
            if rows > 50_000:
                break
        out.append(f"[Sheet {sheet.title}]\n{buffer.getvalue().strip()}")
    return Read("\n\n".join(out), {"sheets": len(out), "rows": rows})


def _zip(path: Path) -> Read:
    """A LaTeX project, most often. Only its text files are read."""
    out, room, names = [], 4 * MB, []
    with zipfile.ZipFile(path) as box:
        # main.tex and the like first.
        for item in sorted(box.infolist(), key=lambda i: (ending(i.filename) != "tex", i.filename.count("/"), i.filename)):
            if item.is_dir() or "__MACOSX" in item.filename:
                continue
            names.append(item.filename)
            if ending(item.filename) not in _IN_ZIP or item.file_size > room or item.flag_bits & 1:
                continue
            with box.open(item) as f:
                data = f.read(room + 1)
            if len(data) > room:
                continue
            room -= len(data)
            out.append(f"[File {item.filename}]\n{data.decode('utf-8', errors='replace')}")
    if not out:
        raise Unreadable("This ZIP has no text or LaTeX files that can be read.")
    return Read(f"[Files in it: {', '.join(names[:200])}]\n\n" + "\n\n".join(out), {"files": len(names)})


def _plain(path: Path, end: str) -> Read:
    with path.open("rb") as f:
        data = f.read(_MOST_TEXT)
    if end in _OLD:
        raise Unreadable(f"This is an older file type. Save it as .{_OLD[end]} or PDF and attach it again.")
    if data[:3] == b"\xef\xbb\xbf" or data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    strange = sum(1 for c in text[:20_000] if ord(c) < 32 and c not in "\n\r\t\f") + text[:20_000].count("\ufffd")
    if strange > 20 + len(text[:20_000]) // 50:
        raise Unreadable("This kind of file cannot be read. Save it as PDF, Word or text and attach it again.")
    if end == "ipynb":
        try:
            cells = json.loads(text)["cells"]
            text = "\n\n".join(f"[{c['cell_type']}]\n{''.join(c['source'])}" for c in cells)
        except (ValueError, KeyError, TypeError):
            pass
    return Read(text, {"words": len(text.split())})


def _clock(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


_ears = None
_listening = threading.Lock()


def _sound(source):
    """The sound of a recording, in parts of a few minutes, as Whisper wants
    it: one channel, 16,000 numbers a second. (Its own reader breaks with
    newer versions of PyAV, and holds the whole recording in memory.)"""
    import av
    import numpy as np

    rate = 16_000
    kept, length = [], 0
    with av.open(source) as box:
        to = av.AudioResampler(format="s16", layout="mono", rate=rate)
        frames = box.decode(audio=0)
        while True:
            try:
                frame = next(frames)
            except StopIteration:
                frame = None
            except av.error.InvalidDataError:
                # A damaged moment is skipped, not the whole recording.
                continue
            for f in to.resample(frame):
                kept.append(f.to_ndarray().reshape(-1))
                length += len(kept[-1])
            if frame is None or length >= _PART * rate:
                sound = np.concatenate(kept).astype(np.float32) / 32768.0 if kept else np.zeros(0, np.float32)
                if frame is not None:
                    # Cut where it is quietest in the last ten seconds, so no
                    # word is cut in two.
                    tail = np.abs(sound[-10 * rate :][: 10 * rate // 1600 * 1600]).reshape(-1, 1600).mean(1)
                    cut = len(sound) - 10 * rate + (int(tail.argmin()) + 1) * 1600
                    kept, length = [(sound[cut:] * 32768).astype(np.int16)], len(sound) - cut
                    sound = sound[:cut]
                if len(sound):
                    yield sound
                if frame is None:
                    return


def _listen(source) -> tuple[list[tuple[float, str]], dict]:
    """Speech to text on this server. One recording at a time: it takes the
    whole of a small machine."""
    global _ears
    said, language, gone = [], None, 0.0
    with _listening:
        if _ears is None:
            from faster_whisper import WhisperModel

            _ears = WhisperModel(get_settings().speech_model, device="cpu", compute_type="int8", cpu_threads=2)
        for sound in _sound(source):
            parts, info = _ears.transcribe(
                sound, beam_size=2, vad_filter=True, condition_on_previous_text=False, language=language
            )
            found = [(gone + p.start, p.text.strip()) for p in parts if p.text.strip()]
            if found:
                language = language or info.language
            said += found
            gone += len(sound) / 16_000
    if not gone:
        raise ValueError("no sound")
    return said, {"seconds": round(gone, 1), "language": language}


def _recording(path: Path, home: Path, video: bool) -> Read:
    import av

    facts: dict = {}
    try:
        with av.open(str(path)) as box:
            has_sound = bool(box.streams.audio)
            seconds = (box.duration or 0) / av.time_base
            facts["seconds"] = round(seconds, 1)
            if video and box.streams.video:
                stream = box.streams.video[0]
                stream.thread_type = "AUTO"
                times, stills = [], 0
                count = min(_STILLS, max(1, int(seconds // 2) or 1))
                for i in range(count):
                    at = seconds * (i + 0.5) / count
                    box.seek(int(at * av.time_base), backward=True, any_frame=False)
                    frame = next(box.decode(stream), None)
                    if frame is None:
                        continue
                    stills += 1
                    picture = frame.to_image()
                    buffer = io.BytesIO()
                    picture.save(buffer, "PNG")
                    _picture(buffer, home / f"still-{stills}.jpg")
                    times.append(_clock(at))
                facts |= {"stills": stills, "times": times}
    except Unreadable:
        raise
    except Exception as exc:
        raise Unreadable("This recording could not be opened. Save it as MP3 or MP4 and try again.") from exc
    said: list[tuple[float, str]] = []
    if has_sound:
        said, heard = _listen(str(path))
        facts["language"] = heard["language"]
        facts["seconds"] = facts["seconds"] or heard["seconds"]
    return Read("\n".join(f"[{_clock(at)}] {words}" for at, words in said), facts)


def _read(row: dict) -> Read:
    home, end = folder(str(row["id"])), ending(row["name"])
    path = home / "original"
    if row["kind"] == "image":
        width, height = _picture(path, home / "still-1.jpg")
        return Read("", {"width": width, "height": height, "stills": 1})
    if row["kind"] in ("audio", "video"):
        return _recording(path, home, row["kind"] == "video")
    head = path.open("rb").read(8)
    if head[:5] == b"%PDF-":
        found = _pdf(path, home)
    elif end in ("docx", "pptx", "xlsx", "xlsm", "zip"):
        try:
            found = {"docx": _word, "pptx": _slides, "zip": _zip}.get(end, _sheets)(path)
        except Unreadable:
            raise
        except Exception as exc:
            raise Unreadable("This file is damaged or locked and could not be opened.") from exc
    else:
        found = _plain(path, end)
    if not found.text.strip() and not (found.facts or {}).get("stills"):
        raise Unreadable("There is no text in this file.")
    return found


# ------------------------------------------------------- the reading process


def read_one(job: str) -> None:
    """The whole life of the reading process: python -m harness.files JOB"""
    row = json.loads(job)
    end_me_first()
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_DATA, (_READING_MEMORY, _READING_MEMORY))
    except (ImportError, ValueError, OSError):
        pass
    out: dict
    try:
        if row.get("spoken"):
            said, _ = _listen(str(folder(row["id"]) / "original"))
            found = Read(" ".join(words for _, words in said))
        else:
            found = _read(row)
        text = found.text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
        out = {"text": text[:_MOST_TEXT], "facts": found.facts or {}}
    except Unreadable as exc:
        out = {"error": str(exc)}
    except MemoryError:
        out = {"error": "This file is too heavy to read here. Split it, or attach only the part you need."}
    (folder(row["id"]) / "read.json").write_text(json.dumps(out), encoding="utf-8")


async def _read_apart(row: dict, spoken: bool = False) -> dict:
    memory = spare(_READING_MEMORY)
    if memory < 200 * MB:
        return {"error": "Our server is too busy to read this right now. Attach it again in a few minutes."}
    job = json.dumps({"id": str(row["id"]), "name": row["name"], "kind": row["kind"], "spoken": spoken})
    result = folder(str(row["id"])) / "read.json"
    result.unlink(missing_ok=True)
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "harness.files", job,
        cwd=Path(__file__).resolve().parent.parent,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    # The limit in the process itself also counts what is only reserved, so it
    # is a wide one. This looks at what is really used.
    guard = asyncio.create_task(watch(process.pid, memory))
    try:
        async with asyncio.timeout(_READING_SECONDS):
            _, told = await process.communicate()
    except BaseException as exc:
        if process.returncode is None:
            process.kill()
        if isinstance(exc, TimeoutError):
            return {"error": "Reading this file took too long. Split it into smaller parts."}
        raise
    finally:
        guard.cancel()
    if not result.exists():
        # Stopped by the system, most often for its memory.
        logger.error("reading file %s ended with %s: %s", row["id"], process.returncode, told.decode("utf-8", "replace")[-800:])
        if process.returncode == -9:
            return {"error": "Our server is too busy to read this right now: it needs more memory than is free. Try a smaller part, or later."}
        return {"error": "This file could not be read. Split it, or save it as PDF or text and attach it again."}
    out = json.loads(await asyncio.to_thread(result.read_text, encoding="utf-8"))
    result.unlink(missing_ok=True)
    return out


# Side by side only where there is room for two.
_readers = asyncio.Semaphore(2 if spare(4096 * MB) >= 3072 * MB else 1)
_reading: dict[str, asyncio.Task] = {}


async def _work(file_id: str) -> None:
    row = await fetch_one("SELECT * FROM agent_files WHERE id = %s", file_id)
    if row is None:
        return
    try:
        async with _readers:
            found = await _read_apart(row)
        if "error" in found:
            await execute("UPDATE agent_files SET status = 'failed', error = %s WHERE id = %s", found["error"], file_id)
        else:
            await execute(
                "UPDATE agent_files SET status = 'ready', text = %s, facts = %s WHERE id = %s",
                found["text"], jsonb(found["facts"]), file_id,
            )
    except Exception:
        logger.exception("file %s could not be read", file_id)
        await execute(
            "UPDATE agent_files SET status = 'failed', error = %s WHERE id = %s",
            "This file could not be read. Try saving it as PDF or text.", file_id,
        )
    finally:
        _reading.pop(file_id, None)


async def room_on_disk(size: int) -> bool:
    home = folder("00")
    home.mkdir(parents=True, exist_ok=True)
    # What other uploads under way have announced but not sent yet counts too.
    coming = await fetch_one(
        "SELECT COALESCE(sum(size - received), 0) AS n FROM agent_files WHERE status = 'uploading' AND created_at > now() - interval '6 hours'"
    )
    return shutil.disk_usage(home).free - int(coming["n"]) - size > _KEEP_FREE


def start_reading(file_id: str) -> asyncio.Task:
    if file_id not in _reading:
        _reading[file_id] = asyncio.create_task(_work(file_id))
    return _reading[file_id]


async def pick_up() -> None:
    """After a restart: read what was not read yet, and clear away uploads
    that never became part of a message."""
    for row in await fetch_all("SELECT id FROM agent_files WHERE status = 'reading'"):
        start_reading(str(row["id"]))
    old = await fetch_all(
        "DELETE FROM agent_files WHERE session_id IS NULL AND created_at < now() - interval '2 days' RETURNING id"
    )
    await discard([str(r["id"]) for r in old])


async def discard(file_ids: list[str]) -> None:
    for file_id in file_ids:
        await asyncio.to_thread(shutil.rmtree, folder(file_id), ignore_errors=True)


async def copy(file_ids: list[str], user_id: str, session_id: str) -> dict[str, str]:
    """The same files for another chat, so that deleting one chat does not
    take them from the other. Returns the new id of each."""
    new = {}
    for file_id in file_ids:
        row = await fetch_one(
            """
            INSERT INTO agent_files (user_id, session_id, name, kind, size, received, status, error, text, facts, paper_id)
            SELECT user_id, %s, name, kind, size, received, status, error, text, facts, paper_id FROM agent_files
             WHERE id::text = %s AND user_id = %s AND status <> 'uploading' RETURNING id, status
            """,
            session_id, file_id, user_id,
        )
        if row is None:
            continue
        made = str(row["id"])
        if folder(file_id).exists():
            # Stored files are never changed, so both may share the disk space.
            await asyncio.to_thread(shutil.copytree, folder(file_id), folder(made), copy_function=_link, dirs_exist_ok=True)
        if row["status"] == "reading":
            start_reading(made)
        new[file_id] = made
    return new


def _link(source: str, target: str) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


async def write_down(data: bytes) -> str:
    """What someone said into the microphone. Also in a process of its own:
    the ears take more memory than the rest of the API together."""
    here = folder(str(uuid.uuid4()))
    here.mkdir(parents=True)
    try:
        await asyncio.to_thread((here / "original").write_bytes, data)
        found = await _read_apart({"id": here.name, "name": "voice", "kind": "audio"}, spoken=True)
    finally:
        await asyncio.to_thread(shutil.rmtree, here, ignore_errors=True)
    if "error" in found:
        busy = "too busy" in found["error"]
        raise Unreadable(
            "Our server is too busy to listen right now. Try again in a few minutes." if busy
            else "We could not hear anything in that recording. Try again."
        )
    return found["text"]


# ------------------------------------------------------------ for the model


def about(row: dict) -> str:
    facts, bits = row["facts"] or {}, []
    for key, word in (("pages", "pages"), ("slides", "slides"), ("sheets", "sheets"), ("rows", "rows"), ("files", "files")):
        if facts.get(key):
            bits.append(f"{facts[key]} {word}")
    if facts.get("seconds"):
        bits.append(f"{_clock(facts['seconds'])} long")
    return ", ".join([row["kind"], *bits])


async def ready(file_ids: list[str], user_id: str, wait: bool = True) -> list[dict]:
    """The files, once every one of them has been read."""
    for file_id in file_ids if wait else []:
        row = await fetch_one("SELECT status FROM agent_files WHERE id = %s", file_id)
        if row and row["status"] == "reading":
            await asyncio.wait([start_reading(file_id)])
    rows = await fetch_all(
        "SELECT * FROM agent_files WHERE id = ANY(%s::uuid[]) AND user_id = %s", file_ids, user_id
    )
    place = {f: i for i, f in enumerate(file_ids)}
    return sorted(rows, key=lambda r: place[str(r["id"])])


def pictures(row: dict) -> list[str]:
    """Its pictures as addresses a model takes in place."""
    out = []
    for i in range(1, (row["facts"] or {}).get("stills", 0) + 1):
        path = folder(str(row["id"])) / f"still-{i}.jpg"
        if path.exists():
            out.append("data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode())
    return out


def picture_part(data: bytes) -> dict:
    """One picture for a model, made small. ValueError when it is none."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as opened:
            if opened.width * opened.height > 150_000_000:
                raise ValueError("too many pixels")
            picture = opened.convert("RGBA")
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("not a picture") from exc
    picture.thumbnail((_PICTURE_SIDE, _PICTURE_SIDE))
    page = Image.new("RGB", picture.size, "white")
    page.paste(picture, mask=picture.getchannel("A"))
    out = io.BytesIO()
    page.save(out, "JPEG", quality=88)
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()}}


def picture_facts(data: bytes) -> tuple[bool, str]:
    """Whether a picture is blank, and what can be said about it in words, for
    models that cannot see it. ValueError when it is no picture."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as opened:
            width, height = opened.size
            opened.draft("RGB", (800, 800))
            small = opened.convert("RGBA")
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("not a picture") from exc
    small.thumbnail((400, 400))
    page = Image.new("RGB", small.size, "white")
    page.paste(small, mask=small.getchannel("A"))
    w, h = page.size
    # Colours a shade apart count as one.
    colours = sorted(page.quantize(24).convert("RGB").getcolors(w * h), reverse=True)
    ground = colours[0][1]
    pixels, get = page.load(), lambda a, b: max(abs(x - y) for x, y in zip(a, b))
    drawn = [(x, y) for y in range(h) for x in range(w) if get(pixels[x, y], ground) > 14]
    share = len(drawn) / (w * h)
    if share < 0.0004:
        return True, f"{width} x {height} pixels, all of one colour: nothing is drawn on it"
    xs, ys = [x for x, _ in drawn], [y for _, y in drawn]
    sides = [
        name for name, near in (("left", min(xs) == 0), ("right", max(xs) == w - 1), ("top", min(ys) == 0), ("bottom", max(ys) == h - 1)) if near
    ]
    strong = sum(1 for n, c in colours if get(c, ground) > 40 and n > w * h * 0.002)
    return False, (
        f"{width} x {height} pixels, {share:.0%} of it drawn on, from {min(xs) / w:.0%} to {(max(xs) + 1) / w:.0%} of the width "
        f"and {min(ys) / h:.0%} to {(max(ys) + 1) / h:.0%} of the height, about {strong} main colours"
        + (f", touching the {', '.join(sides)} edge, so something may be cut off" if sides else "")
    )


def parts(rows: list[dict], sees: bool, room: int) -> list[dict]:
    """What a message with files adds for the model."""
    out: list[dict] = []
    each = max(1500, room // max(1, sum(bool(r["text"]) for r in rows)))
    for row in rows:
        name = f"\"{row['name']}\" ({about(row)}, file_id {row['id']})"
        if row["status"] != "ready":
            out.append({"type": "text", "text": f"[Attached {name} could not be read: {row['error'] or 'unknown problem'} Tell the user.]"})
            continue
        shown = pictures(row)
        lines = f"[Attached {name}]"
        if row["text"]:
            lines += "\n" + outside(clip(row["text"], each, f"Read on with read_file, file_id {row['id']}."), row["name"])
        elif row["kind"] in ("audio", "video"):
            lines += "\n[No speech was heard in it.]"
        if shown and not sees:
            lines += (
                "\n[It has pictures, but the model in use cannot see pictures. Say so, and suggest a model that can "
                "in Settings. Do not guess what they show.]"
            )
        elif shown and row["kind"] == "video":
            lines += f"\n[Still pictures at {', '.join(row['facts'].get('times') or [])}]"
        out.append({"type": "text", "text": lines})
        if sees:
            out += [{"type": "image_url", "image_url": {"url": url}} for url in shown]
    return out


if __name__ == "__main__":
    read_one(sys.argv[1])
