"""Learning what each venue publishes, from the papers it has printed.

Reads the free OpenAlex snapshot (CC0) straight from its public bucket: the
title of every recent paper in a random sample of files, and the abstract for
a part of them. What is kept per venue is only how often each term occurs,
plus a few recent titles to show as proof. Used only while building.
"""

import json
import os
import random
import re
import zlib
from pathlib import Path

import numpy as np

from journals.text import terms

BUCKET = "https://openalex.s3.amazonaws.com/"
# Terms are counted in this many slots. Far more slots than terms worth
# keeping, so two useful terms almost never share one.
SLOTS = 1 << 24
FIRST_YEAR = 2019
PAPER_TYPES = {"article", "review", "letter", "other", "preprint", "book-chapter"}
_NOT_A_PAPER = re.compile(
    r"^(?:correction|corrigendum|erratum|retract|editorial board|table of contents|front matter|"
    r"back matter|issue information|cover |contents|index|author index|masthead|preface\b)",
    re.I,
)


def slots(text: str) -> np.ndarray:
    """The distinct terms of a text, as slot numbers."""
    unique = {zlib.crc32(t.encode()) % SLOTS for t in terms(text)}
    return np.fromiter(unique, np.int32, len(unique))


def manifest(entity: str) -> list[dict]:
    import requests

    reply = requests.get(f"{BUCKET}data/parquet/{entity}/manifest.json", timeout=60)
    reply.raise_for_status()
    return [
        {
            "url": f["url"].replace("s3://openalex/", BUCKET),
            "rows": f["meta"]["record_count"],
        }
        for f in reply.json()["files"]
    ]


def work_files(seed: int = 7) -> list[str]:
    """Snapshot files in a fixed random order, so a build can be repeated and
    the last files can be kept aside for scoring."""
    files = sorted(f["url"] for f in manifest("works") if f["rows"] > 1000)
    random.Random(seed).shuffle(files)
    return files


def abstract_text(value: object) -> str:
    """OpenAlex stores an abstract as word -> positions."""
    if not value:
        return ""
    index = json.loads(value) if isinstance(value, str) else dict(value)
    spots = {at: word for word, places in index.items() if places for at in places}
    return " ".join(spots[at] for at in sorted(spots))


# OpenAlex source id -> its number in the scans' own list of sources. Venue
# numbers would not do: they shift whenever a list changes.
_sources: dict[str, int] | None = None


def scan_file(job: tuple[int, str, str, str]) -> tuple[int, int, str]:
    """One snapshot file -> its papers' titles, and term slots for the
    abstracts of its first row group. Safe to run again: a finished file is
    skipped."""
    import fsspec
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    global _sources
    number, url, out_dir, source_file = job
    out = Path(out_dir) / f"{number:05d}"
    if out.with_suffix(".npz").exists():
        return number, 0, ""
    if _sources is None:
        _sources = {source: n for n, source in enumerate(json.loads(Path(source_file).read_text()))}

    base = [
        "doi",
        "title",
        "publication_year",
        "type",
        "language",
        "is_retracted",
        "primary_location.source.id",
        "primary_location.source.type",
        "primary_location.raw_type",
        "primary_location.raw_source_name",
    ]
    try:
        files = fsspec.filesystem("https", client_kwargs={"trust_env": True})
        book = pq.ParquetFile(files.open(url, block_size=2**22), pre_buffer=False)
        kept: list[pa.Table] = []
        owners: list[int] = []
        raw_names: list[str] = []
        term_lists: list[np.ndarray] = []
        for group in range(book.metadata.num_row_groups):
            columns = base + (["abstract_inverted_index"] if group == 0 else [])
            for batch in book.iter_batches(batch_size=8192, row_groups=[group], columns=columns):
                table = pa.Table.from_batches([batch])
                place = table["primary_location"].combine_chunks()
                source = place.field("source")
                table = table.drop(["primary_location"])
                table = table.append_column("source", source.field("id"))
                table = table.append_column("source_type", source.field("type"))
                table = table.append_column("raw_type", place.field("raw_type"))
                table = table.append_column("raw_name", place.field("raw_source_name"))
                good = pc.and_kleene(
                    pc.greater_equal(table["publication_year"], FIRST_YEAR),
                    pc.and_kleene(
                        pc.is_valid(table["title"]),
                        pc.or_kleene(
                            pc.is_in(table["source_type"], pa.array(["journal", "conference"])),
                            pc.equal(table["raw_type"], "proceedings-article"),
                        ),
                    ),
                )
                good = pc.and_kleene(good, pc.invert(pc.fill_null(table["is_retracted"], False)))
                table = table.filter(pc.fill_null(good, False))
                if not table.num_rows:
                    continue
                if group == 0:
                    for source_id, raw_name, raw_type, source_type, title, language, packed in zip(
                        table["source"].to_pylist(),
                        table["raw_name"].to_pylist(),
                        table["raw_type"].to_pylist(),
                        table["source_type"].to_pylist(),
                        table["title"].to_pylist(),
                        table["language"].to_pylist(),
                        table["abstract_inverted_index"].to_pylist(),
                    ):
                        from_source = _sources.get(source_id, -1)
                        meeting = raw_type == "proceedings-article" or source_type == "conference"
                        if not packed or language != "en" or (from_source < 0 and not meeting):
                            continue
                        text = abstract_text(packed)
                        if not 300 < len(text) < 6000:
                            continue
                        owners.append(from_source)
                        raw_names.append((raw_name or "") if from_source < 0 else "")
                        term_lists.append(slots(f"{title}. {text}"))
                    table = table.drop(["abstract_inverted_index"])
                kept.append(table.drop(["is_retracted", "language"]))
        if kept:
            pq.write_table(pa.concat_tables(kept), out.with_suffix(".parquet"), compression="zstd")
        partial = out.with_suffix(".part.npz")
        np.savez_compressed(
            partial,
            source=np.array(owners, np.int32),
            name=np.array(raw_names, dtype=np.str_) if raw_names else np.array([""], dtype="U1")[:0],
            size=np.array([len(t) for t in term_lists], np.int32),
            terms=np.concatenate(term_lists) if term_lists else np.zeros(0, np.int32),
        )
        os.replace(partial, out.with_suffix(".npz"))
        return number, len(owners), ""
    except Exception as error:  # one bad file must not sink an hour's build
        return number, 0, f"{type(error).__name__}: {str(error)[:160]}"


def is_paper(title: str, kind: str) -> bool:
    return kind in PAPER_TYPES and 20 < len(title) < 400 and not _NOT_A_PAPER.match(title)
