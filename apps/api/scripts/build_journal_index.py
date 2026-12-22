"""Builds the index behind the free journal finder.

    python scripts/build_journal_index.py --out data/journals --work /tmp/journal-build

Downloads the official lists (Scopus, SCImago, DOAJ, ICORE) and learns what
each venue publishes from a sample of the OpenAlex snapshot, then writes one
new index folder under --out and makes it live. Takes about 25 minutes on 4
cores with 16 GB of memory and needs about 6 GB of disk in --work.

The lists are not ours to republish: the output folder is git-ignored and
must never be committed. Only the API reads it.

Everything in --work can be reused: run it again after a failure and it
continues where it stopped. Needs scripts/journal-index-requirements.txt on
top of the API's own requirements.
"""

import argparse
import json
import multiprocessing
import re
import shutil
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from journals import learn  # noqa: E402
from journals.index import live_folder, make_live, write_index  # noqa: E402
from journals.venues import build_venues  # noqa: E402

SCOPUS_PAGE = "https://www.elsevier.com/products/scopus/content"
SJR_FILE = (
    "https://raw.githubusercontent.com/ikashnitsky/sjrdata/master/data-raw/sjr-journal/sjr_journals-{year}.parquet"
)
DOAJ_FILE = "https://doaj.org/csv"
CORE_FILE = "https://portal.core.edu.au/conf-ranks/?search=&by=all&source=ICORE2026&sort=atitle&page=1&do=Export"
ECB_RATES = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
AGENT = {"User-Agent": "Mozilla/5.0 (compatible; journal-index-build/1.0)"}

# How much text to learn from. More than this did not improve the score.
SAMPLE = 0.4
HELD_OUT_FILES = 40
TITLES_PER_VENUE = 500
SHOWN_PER_VENUE = 150
MIN_VENUES_WITH_TERM = 20
SCANNED_SOURCES = "scanned-sources.json"
# Pulls venues with very few papers towards the average.
SHRINK = 10.0


def log(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


def fetch(url: str, target: Path, smallest: int) -> Path:
    import requests

    if target.exists():
        return target
    for attempt in range(4):
        try:
            with requests.get(url, headers=AGENT, timeout=180, stream=True) as reply:
                reply.raise_for_status()
                partial = target.with_suffix(".part")
                with open(partial, "wb") as out:
                    shutil.copyfileobj(reply.raw if not reply.headers.get("content-encoding") else _Body(reply), out)
            if partial.stat().st_size < smallest:
                raise ValueError(f"only {partial.stat().st_size} bytes")
            partial.rename(target)
            if target.stat().st_size > 10_000_000:
                log(f"downloaded {target.name}, {target.stat().st_size / 1e6:.0f} MB")
            return target
        except Exception as error:
            if attempt == 3:
                raise SystemExit(f"Could not download {url}: {error}") from error
            time.sleep(3 * 2**attempt)
    raise AssertionError


class _Body:
    """File-like view of a compressed reply, so it is stored unpacked."""

    def __init__(self, reply) -> None:
        self._chunks = reply.iter_content(1 << 20)

    def read(self, _size: int = -1) -> bytes:
        return next(self._chunks, b"")


def scopus_link(override: str | None) -> str:
    """The list's address changes every month, so read it off the page that
    offers it."""
    import requests

    if override:
        return override
    page = requests.get(SCOPUS_PAGE, headers={**AGENT, "Accept": "text/html"}, timeout=60).text
    found = re.findall(r"(?:https:)?//downloads\.ctfassets\.net/[^\"'\s\\]+ext_list[^\"'\s\\]*\.xlsx", page)
    if not found:
        raise SystemExit(
            f"No Scopus list link on {SCOPUS_PAGE}. Open that page, copy the link of the "
            "source title list (xlsx) and pass it with --scopus-url."
        )
    return found[0] if found[0].startswith("http") else f"https:{found[0]}"


def dollar_rates(path: Path) -> dict[str, float]:
    """Units of each currency per US dollar, from the European Central Bank."""
    per_euro = {c: float(r) for c, r in re.findall(r"currency='([A-Z]{3})' rate='([\d.]+)'", path.read_text())}
    if "USD" not in per_euro:
        raise SystemExit("The exchange rate file has no US dollar rate.")
    rates = {currency: rate / per_euro["USD"] for currency, rate in per_euro.items()}
    return {**rates, "EUR": 1 / per_euro["USD"], "USD": 1.0}


def download_lists(work: Path, scopus_url: str | None) -> dict[str, Path]:
    this_year = date.today().year

    def sjr() -> Path:
        import requests

        for year in (this_year + 1, this_year, this_year - 1):
            target = work / f"sjr-{year}.parquet"
            url = SJR_FILE.format(year=year)
            if target.exists() or requests.head(url, headers=AGENT, timeout=30).status_code == 200:
                return fetch(url, target, 10_000_000)
        raise SystemExit("No recent SCImago file found.")

    with ThreadPoolExecutor(5) as pool:
        jobs = {
            "scopus": pool.submit(
                lambda: (
                    work / "scopus.xlsx"
                    if (work / "scopus.xlsx").exists()
                    else fetch(scopus_link(scopus_url), work / "scopus.xlsx", 10_000_000)
                )
            ),
            "sjr": pool.submit(sjr),
            "doaj": pool.submit(fetch, DOAJ_FILE, work / "doaj.csv", 10_000_000),
            "core": pool.submit(fetch, CORE_FILE, work / "core.csv", 30_000),
            "rates": pool.submit(fetch, ECB_RATES, work / "rates.xml", 500),
        }
        return {name: job.result() for name, job in jobs.items()}


def read_sources(work: Path) -> list[dict]:
    import pyarrow.parquet as pq

    folder = work / "sources"
    folder.mkdir(exist_ok=True)
    files = learn.manifest("sources")
    with ThreadPoolExecutor(8) as pool:
        paths = list(pool.map(lambda j: fetch(j[1]["url"], folder / f"{j[0]:04d}.parquet", 100), enumerate(files)))
    columns = [
        "id", "issn_l", "issn", "display_name", "type", "works_count", "homepage_url", "counts_by_year", "topics",
    ]  # fmt: skip
    kept = []
    for path in paths:
        table = pq.read_table(path, columns=columns)
        slim = table.filter(
            [bool(w) and (t == "conference" or i is not None) for w, t, i in zip(
                table["works_count"].to_pylist(), table["type"].to_pylist(), table["issn_l"].to_pylist()
            )]
        )  # fmt: skip
        kept.extend(slim.to_pylist())
    return kept


def scan(work: Path, sources: dict[str, int], sample: float, workers: int) -> list[Path]:
    folder = work / "scan"
    folder.mkdir(exist_ok=True)
    (work / "source-map.json").write_text(json.dumps(sources))
    # Scans refer to sources by their place in this list, so it is written
    # once and stays as it is for as long as the scans are reused.
    source_file = work / SCANNED_SOURCES
    if not source_file.exists():
        source_file.write_text(json.dumps(sorted(sources)))
    files = learn.work_files()
    chosen = files[: min(int(len(files) * sample), len(files) - HELD_OUT_FILES)]
    jobs = [(n, url, str(folder), str(source_file)) for n, url in enumerate(chosen)]
    log(f"reading {len(jobs)} of {len(files)} snapshot files")
    failed = []
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=12) as pool:
        for done, (number, _, error) in enumerate(pool.map(learn.scan_file, jobs), 1):
            if error:
                failed.append(number)
                log(f"file {number}: {error}")
            if done % 50 == 0:
                log(f"{done} of {len(jobs)} files read")
    if len(failed) > len(jobs) * 0.05:
        raise SystemExit(f"{len(failed)} snapshot files could not be read. Run again to continue.")
    return [folder / f"{n:05d}.npz" for n in range(len(jobs)) if n not in set(failed)]


def read_titles(job: tuple[list[str], str]) -> dict[int, list[tuple[int, str, str]]]:
    """The newest titles of each venue in these scan files."""
    import pyarrow.parquet as pq

    paths, owner_file = job
    owners = json.loads(Path(owner_file).read_text())
    by_source, by_name = owners["source"], owners["name"]
    found: dict[int, list] = defaultdict(list)
    for path in paths:
        if not Path(path).exists():
            continue
        t = pq.read_table(path).to_pydict()
        for source, name, title, year, kind, doi in zip(
            t["source"], t["raw_name"], t["title"], t["publication_year"], t["type"], t["doi"]
        ):
            owner = by_source.get(source)
            if owner is None:
                owner = by_name.get(name)
            if owner is None or year > date.today().year or not learn.is_paper(title, kind):
                continue
            found[owner].append((year, title, (doi or "").removeprefix("https://doi.org/")))
    return {o: sorted(p, reverse=True)[: TITLES_PER_VENUE * 2] for o, p in found.items()}


def count_titles(job: list[tuple[int, list[str]]]) -> list[tuple[int, np.ndarray, np.ndarray]]:
    out = []
    for owner, titles in job:
        every = np.concatenate([learn.slots(t) for t in titles])
        slot, times = np.unique(every, return_counts=True)
        out.append((owner, slot.astype(np.int32), times.astype(np.float32)))
    return out


def owner_names(scans: list[Path], names) -> dict[str, int]:
    """Which conference every printed proceedings name in the sample means."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    seen: set[str] = set()
    for path in scans:
        parquet = path.with_suffix(".parquet")
        if not parquet.exists():
            continue
        t = pq.read_table(parquet, columns=["raw_name", "raw_type", "source_type"])
        meeting = pc.or_kleene(pc.equal(t["raw_type"], "proceedings-article"), pc.equal(t["source_type"], "conference"))
        seen.update(pc.unique(t.filter(pc.fill_null(meeting, False))["raw_name"]).to_pylist())
    found = {}
    for name in seen:
        if name:
            owner = names.find(name)
            if owner >= 0:
                found[name] = owner
    log(f"{len(found)} of {len(seen)} proceedings names belong to a known conference")
    return found


def learn_weights(work: Path, scans: list[Path], venues: list[dict], sources: dict[str, int], names, workers: int):
    import scipy.sparse as sp

    size = len(venues)
    by_name = owner_names(scans, names)
    owner_file = work / "owners.json"
    owner_file.write_text(json.dumps({"source": sources, "name": by_name}))

    papers: dict[int, list] = defaultdict(list)
    groups = [[str(p.with_suffix(".parquet")) for p in scans[i::24]] for i in range(24)]
    context = multiprocessing.get_context("spawn")
    with context.Pool(max(1, workers - 2)) as pool:
        for part in pool.imap_unordered(read_titles, [(g, str(owner_file)) for g in groups if g]):
            for owner, found in part.items():
                papers[owner] = sorted(papers[owner] + found, reverse=True)[: TITLES_PER_VENUE * 2]
        unique: dict[int, list] = {}
        for owner in list(papers):
            by_title = {}
            for year, title, doi in papers.pop(owner):
                by_title.setdefault(title.lower(), (year, title, doi))
            unique[owner] = list(by_title.values())[:TITLES_PER_VENUE]
        log(f"{sum(map(len, unique.values()))} titles from {len(unique)} venues")
        items = [(o, [p[1] for p in found]) for o, found in unique.items()]
        rows, cols, data = [], [], []
        for part in pool.imap_unordered(count_titles, [items[i::200] for i in range(200) if items[i::200]]):
            for owner, slot, times in part:
                rows.append(np.full(len(slot), owner, np.int32))
                cols.append(slot)
                data.append(times)
    shape = (size, learn.SLOTS)
    title_counts = sp.csr_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))), shape=shape)
    del rows, cols, data
    title_totals = np.zeros(size, np.float32)
    for owner, found in unique.items():
        title_totals[owner] = len(found)

    scanned = json.loads((work / SCANNED_SOURCES).read_text())
    # One extra place at the end: number -1, no known source, no venue.
    venue_of = np.array([sources.get(source, -1) for source in scanned] + [-1], np.int32)
    abstract_counts = sp.csr_matrix(shape, dtype=np.float32)
    abstract_totals = np.zeros(size, np.float32)
    for begin in range(0, len(scans), 60):
        rows, cols = [], []
        for path in scans[begin : begin + 60]:
            with np.load(path) as z:
                # Each z[...] unpacks the file again, so read the names once.
                from_source, printed = z["source"], z["name"]
                owner = venue_of[from_source]
                for i in np.nonzero(from_source < 0)[0]:
                    owner[i] = by_name.get(str(printed[i]), -1)
                each = np.repeat(owner, z["size"])
                known = each >= 0
                rows.append(each[known])
                cols.append(z["terms"][known])
                abstract_totals += np.bincount(owner[owner >= 0], minlength=size)
        rows, cols = np.concatenate(rows), np.concatenate(cols)
        part = sp.csr_matrix((np.ones(len(rows), np.float32), (rows, cols)), shape=shape)
        part.sum_duplicates()
        abstract_counts = abstract_counts + part
    log(f"{int(abstract_totals.sum())} abstracts from {int((abstract_totals > 0).sum())} venues")

    spread = np.bincount(title_counts.indices, minlength=learn.SLOTS) + np.bincount(
        abstract_counts.indices, minlength=learn.SLOTS
    )
    vocab = np.nonzero(spread >= MIN_VENUES_WITH_TERM)[0]
    combined = None
    title_spread = None
    for counts, totals in ((title_counts, title_totals), (abstract_counts, abstract_totals)):
        everywhere = np.asarray(counts.sum(0)).ravel()[vocab] / max(1.0, totals.sum())
        counts = counts[:, vocab].tocsr()
        if title_spread is None:
            title_spread = np.bincount(counts.indices, minlength=len(vocab))
        venue = np.repeat(np.arange(size), np.diff(counts.indptr))
        # How much more often this venue uses the term than all venues do.
        counts.data = np.log1p(counts.data / (totals[venue] + SHRINK) / everywhere[counts.indices]).astype(np.float32)
        combined = counts if combined is None else combined + counts
    del title_counts, abstract_counts
    # Very common words still separate fields a little, so they stay, but
    # idf (used to pick example papers) sees them for what they are.
    idf = np.log((size + 1) / (title_spread + 1)).astype(np.float32)
    postings = combined.tocsc()
    postings.sort_indices()
    top = float(np.quantile(postings.data[:: max(1, postings.nnz // 2_000_000)], 0.9995))
    weight = np.clip(np.rint(postings.data / top * 255), 0, 255)
    log(f"{len(vocab)} terms, {postings.nnz / 1e6:.0f} million weights")

    shown = {
        owner: [(title, year, doi) for year, title, doi in found if year >= date.today().year - 5 and doi][
            :SHOWN_PER_VENUE
        ]
        for owner, found in unique.items()
    }
    known = title_totals + abstract_totals
    return vocab, postings.indptr, postings.indices, weight, idf, shown, known


def main() -> None:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--out", type=Path, required=True)
    options.add_argument("--work", type=Path, required=True)
    options.add_argument("--scopus-url", help="use this list instead of looking it up")
    options.add_argument("--sample", type=float, default=SAMPLE, help="part of the snapshot to read, 0 to 1")
    options.add_argument("--workers", type=int, default=5)
    args = options.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)

    log("downloading the official lists")
    lists = download_lists(args.work, args.scopus_url)
    log("reading OpenAlex sources")
    sources = read_sources(args.work)
    venues, source_map, names, meta = build_venues(
        lists["scopus"], lists["sjr"], lists["doaj"], lists["core"], sources, dollar_rates(lists["rates"])
    )
    del sources
    log(f"{len(venues)} venues: {meta['counts']}")
    if meta["counts"]["scopus_journals"] < 20_000 or meta["counts"]["ranked_journals"] < 20_000:
        raise SystemExit("Far fewer journals than expected. A list changed its layout; nothing was published.")

    scans = scan(args.work, source_map, args.sample, args.workers)
    vocab, start, owner, weight, idf, shown, known = learn_weights(
        args.work, scans, venues, source_map, names, args.workers
    )
    fetched = datetime.fromtimestamp(lists["doaj"].stat().st_mtime, timezone.utc)
    meta["sources"]["doaj"] = f"{fetched.day} {fetched:%b %Y}"
    meta["built"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta["counts"]["matchable"] = int((known > 0).sum())

    name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    partial = args.out / f"{name}.part"
    write_index(partial, venues, shown, vocab, start, owner, weight, idf, meta)
    partial.rename(args.out / name)
    make_live(args.out, name)
    folder = live_folder(args.out)
    log(f"live: {folder}, {sum(f.stat().st_size for f in folder.iterdir()) / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
