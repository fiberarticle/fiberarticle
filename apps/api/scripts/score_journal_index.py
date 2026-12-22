"""Scores the live journal index on papers it has never seen.

    python scripts/score_journal_index.py --index data/journals --work /tmp/journal-build

Takes papers from snapshot files the build always leaves out, hides where
each one was published, asks the index, and checks how high the real journal
comes out of about 44,000. One paper per journal, so big journals do not
decide the score. Needs the --work folder of the same build.

The real journal is not the only right answer: a paper that suits ten
journals is still printed in one. So the share of the first 10 that belong to
the real journal's subject is reported too.
"""

import argparse
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from journals import learn  # noqa: E402
from journals.index import Index, Query, live_folder  # noqa: E402

BANDS = (1, 5, 10, 20, 30, 50)


def read_papers(url: str, sources: dict[str, int]) -> list[tuple[int, str, str]]:
    import fsspec
    import pyarrow.parquet as pq

    book = pq.ParquetFile(fsspec.filesystem("https", client_kwargs={"trust_env": True}).open(url, block_size=2**22))
    columns = [
        "title", "publication_year", "type", "language", "is_retracted",
        "primary_location.source.id", "abstract_inverted_index",
    ]  # fmt: skip
    found = []
    for batch in book.iter_batches(batch_size=4096, row_groups=[0], columns=columns):
        rows = batch.to_pydict()
        for title, year, kind, language, retracted, place, packed in zip(*(rows[c.split(".")[0]] for c in columns)):
            owner = sources.get(((place or {}).get("source") or {}).get("id"), -1)
            if owner < 0 or not packed or language != "en" or retracted or not title:
                continue
            if year < learn.FIRST_YEAR or not learn.is_paper(title, kind):
                continue
            text = learn.abstract_text(packed)
            if 300 < len(text) < 6000:
                found.append((owner, title, text))
    return found


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--index", type=Path, required=True)
    options.add_argument("--work", type=Path, required=True)
    options.add_argument("--papers", type=int, default=2000)
    options.add_argument("--files", type=int, default=8, help="how many of the 40 files to draw from")
    options.add_argument(
        "--at-least", type=float, default=0.0, help="fail when fewer real journals than this are in the first 10"
    )
    args = options.parse_args()

    folder = live_folder(args.index)
    if folder is None:
        raise SystemExit(f"No live index in {args.index}.")
    index = Index(folder)
    sources = json.loads((args.work / "source-map.json").read_text())
    # The build never reads these: it stops 40 files before the end.
    files = learn.work_files()[-args.files :]
    with ThreadPoolExecutor(4) as pool:
        papers = [p for part in pool.map(lambda url: read_papers(url, sources), files) for p in part]
    random.Random(1).shuffle(papers)
    one_each = {}
    for owner, title, text in papers:
        if index.facts["kind"][owner] == 0:
            one_each.setdefault(owner, (title, text))
    chosen = list(one_each.items())[: args.papers]
    if len(chosen) < 200:
        raise SystemExit(f"Only {len(chosen)} papers found, too few for a score.")

    journals = np.nonzero(index.facts["kind"] == 0)[0]
    subjects = index.facts["subjects"]
    for label, make in (("title and abstract", lambda t, a: Query(t, a)), ("title only", lambda t, a: Query(t, ""))):
        ranks, related, took = [], [], []
        for owner, (title, text) in chosen:
            begin = time.perf_counter()
            scores = index.score(make(title, text))
            took.append(time.perf_counter() - begin)
            ranks.append(1 + int((scores[journals] > scores[owner]).sum()))
            if subjects[owner]:
                first = journals[np.argpartition(-scores[journals], 10)[:10]]
                related.append(float(((subjects[first] & subjects[owner]) > 0).mean()))
        ranks = np.array(ranks)
        found = ", ".join(f"first {n}: {(ranks <= n).mean():.1%}" for n in BANDS)
        print(f"{label}, {len(chosen)} papers, {len(journals)} journals")
        print(f"  real journal in the {found}; middle rank {int(np.median(ranks))}")
        print(f"  first 10 in the same subject: {np.mean(related):.1%}")
        if label != "title only" and (ranks <= 10).mean() < args.at_least:
            raise SystemExit(f"  below the {args.at_least:.0%} needed: do not publish this index")
        print(f"  time to score: middle {np.median(took) * 1000:.0f} ms, slowest {max(took) * 1000:.0f} ms")


if __name__ == "__main__":
    main()
