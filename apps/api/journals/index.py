"""The finder's index: written once by the build script, then only read.

An index is a folder of plain numpy arrays (memory mapped, so the API keeps
little in memory) and one SQLite file with the facts and paper titles of each
venue. A folder is never changed after it is written. The file `current` next
to the folders names the live one, so a new index goes live in one step and
the API picks it up without a restart.
"""

import json
import os
import re
import sqlite3
import threading
import zlib
from collections import Counter
from pathlib import Path

import numpy as np

from journals.text import fold, spellings, terms, with_pairs, words

FORMAT = 1
SLOTS = 1 << 24
QUARTILES = ("Q1", "Q2", "Q3", "Q4")
FEES = ("unknown", "none", "yes", "other")
CORE_RANKS = ("A*", "A", "B", "C")
_ARRAYS = ("vocab", "start", "venue", "weight", "idf")
_FACTS = ("kind", "quartile", "scopus", "open", "fee", "usd", "weeks", "subjects", "core", "publisher")


# A lone word in more than about one venue in seven says nothing as a topic.
TOPIC_IDF = 2.0
# How close a title must be to the query to be shown as a similar paper.
SIMILAR = 5.0


def slot(term: str) -> int:
    return zlib.crc32(term.encode()) % SLOTS


def _pack(value: object) -> bytes:
    return zlib.compress(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(), 9)


def _unpack(blob: bytes) -> object:
    return json.loads(zlib.decompress(blob))


def write_index(
    folder: Path,
    venues: list[dict],
    papers: dict[int, list[tuple[str, int, str]]],
    vocab: np.ndarray,
    start: np.ndarray,
    owner: np.ndarray,
    weight: np.ndarray,
    idf: np.ndarray,
    meta: dict,
) -> None:
    """`vocab` holds term slots in rising order; the postings of vocab[i] are
    owner[start[i]:start[i + 1]] with their weights, 0 to 255."""
    if len(venues) > 65535:
        raise ValueError("Venue numbers no longer fit in 16 bits.")
    folder.mkdir(parents=True)
    np.save(folder / "vocab.npy", vocab.astype(np.uint32))
    np.save(folder / "start.npy", start.astype(np.int64))
    np.save(folder / "venue.npy", owner.astype(np.uint16))
    np.save(folder / "weight.npy", weight.astype(np.uint8))
    np.save(folder / "idf.npy", idf.astype(np.float32))

    count = len(venues)
    names: dict[str, int] = {"": 0}
    kind = np.zeros(count, np.uint8)
    quartile = np.zeros(count, np.uint8)
    scopus = np.zeros(count, bool)
    is_open = np.zeros(count, bool)
    fee = np.zeros(count, np.uint8)
    usd = np.full(count, np.nan, np.float32)
    weeks = np.zeros(count, np.uint8)
    subjects = np.zeros(count, np.uint32)
    core = np.zeros(count, np.uint8)
    publisher = np.zeros(count, np.int32)
    for n, v in enumerate(venues):
        doaj, sjr = v.get("doaj"), v.get("sjr")
        kind[n] = v["kind"] == "conference"
        scopus[n] = bool(v["scopus"] or v.get("scopus_year"))
        if sjr and sjr["quartile"]:
            quartile[n] = QUARTILES.index(sjr["quartile"]) + 1
        if doaj:
            is_open[n] = True
            fee[n] = FEES.index(doaj["fee"])
            usd[n] = np.nan if doaj["usd"] is None else doaj["usd"]
            weeks[n] = doaj["weeks"] or 0
        for code in v["subjects"]:
            subjects[n] |= 1 << (code - 10)
        if v.get("core"):
            core[n] = CORE_RANKS.index(v["core"]["rank"]) + 1
        publisher[n] = names.setdefault(v["publisher"], len(names))
    facts = dict(zip(_FACTS, (kind, quartile, scopus, is_open, fee, usd, weeks, subjects, core, publisher)))
    for name, array in facts.items():
        np.save(folder / f"is_{name}.npy", array)

    db = sqlite3.connect(folder / "venues.db")
    db.execute("CREATE TABLE venue (n INTEGER PRIMARY KEY, facts BLOB NOT NULL, papers BLOB NOT NULL)")
    db.execute("CREATE TABLE publisher (n INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    db.executemany(
        "INSERT INTO venue VALUES (?, ?, ?)",
        ((n, _pack(v), _pack(papers.get(n, []))) for n, v in enumerate(venues)),
    )
    db.executemany("INSERT INTO publisher VALUES (?, ?)", ((n, name) for name, n in names.items()))
    db.commit()
    db.close()
    (folder / "meta.json").write_text(json.dumps({**meta, "format": FORMAT, "venues": count}, indent=2))


def make_live(home: Path, name: str) -> None:
    partial = home / "current.new"
    partial.write_text(name)
    os.replace(partial, home / "current")


def live_folder(home: Path) -> Path | None:
    try:
        name = (home / "current").read_text().strip()
    except OSError:
        return None
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name.startswith("."):
        return None
    folder = home / name
    return folder if (folder / "meta.json").is_file() else None


# Real words of a text that name no topic. They still count for the score, but
# "its papers often cover compared" is not a reason.
_NOT_TOPICS = frozenset(
    """achieve achieved add added affect affected affecting applied apply assess assessed associated association
    big broad build carried change changed choose collect collected compare compared compares comparing
    comparison consider considered create created current day demonstrate demonstrated describe described
    designed detail determine determined develop developed developing difference different early enable estimate
    estimated example existing explore explored extract factor field figure find finds focus follow followed
    following form full general give given good great group help identified identify identifying impact
    implement implemented improve improved improvement improving influence influencing interview issue latest
    lead leading learned lesson level long low main measure measured month need number observe observed offer
    open order page part participant people period place point predict predicted problem process produce
    progress question range rate read reduce reduced reducing relate related relationship report reported
    respondent reveal revealed role sample selected set short simple single small solve special specific start
    strong support survey surveyed system take technique term test tested testing time tool total train trained
    turn type understand understanding vary view want way week write written""".split()
)


_PIECE = re.compile(r"[^\W_]+")
_BREAK = re.compile(r"[^\w\s'\u2019/&-]+")


class Query:
    """The user's text, turned into weighted terms the index knows."""

    def __init__(self, title: str, text: str) -> None:
        counts = Counter(terms(text))
        for term in terms(title):
            counts[term] += 2
        self.terms = list(counts)
        # Runs of two to four neighbouring words, to show a topic whole. A
        # comma, bracket or full stop ends a run.
        self.phrases = set()
        for part in _BREAK.split(f"{title}. {text}"):
            tokens = words(part)
            for n in (2, 3, 4):
                runs = (tokens[i : i + n] for i in range(len(tokens) - n + 1))
                self.phrases.update(" ".join(run) for run in runs if all(run))
        self.weights = np.array([1 + np.log(c) for c in counts.values()], np.float32)


class Index:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.meta = json.loads((folder / "meta.json").read_text())
        if self.meta.get("format") != FORMAT:
            raise ValueError(f"Index {folder.name} has format {self.meta.get('format')}, not {FORMAT}.")
        for name in _ARRAYS:
            setattr(self, f"_{name}", np.load(folder / f"{name}.npy", mmap_mode="r"))
        self.facts = {name: np.load(folder / f"is_{name}.npy") for name in _FACTS}
        self.size = len(self.facts["kind"])
        # One connection for all worker threads. Two reads at once would mix up
        # their rows, so `_read` lets them through one by one.
        self._turn = threading.Lock()
        self._db = sqlite3.connect(
            f"file:{folder / 'venues.db'}?mode=ro&immutable=1", uri=True, check_same_thread=False
        )
        self.publishers = dict(self._db.execute("SELECT n, name FROM publisher"))

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------ matching

    def _find(self, query: Query) -> tuple[np.ndarray, np.ndarray]:
        """Which of the query's terms the index knows, and where."""
        if not query.terms:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        wanted = np.array([slot(t) for t in query.terms], np.uint32)
        at = np.searchsorted(self._vocab, wanted)
        at[at == len(self._vocab)] = 0
        known = np.nonzero(self._vocab[at] == wanted)[0]
        return known, at[known]

    def known_terms(self, query: Query) -> int:
        return len(self._find(query)[0])

    def score(self, query: Query) -> np.ndarray:
        """How well every venue fits, in the index's own units."""
        scores = np.zeros(self.size, np.float32)
        for number, at in zip(*self._find(query)):
            begin, end = self._start[at], self._start[at + 1]
            scores[self._venue[begin:end]] += query.weights[number] * self._weight[begin:end]
        return scores

    def reasons(self, query: Query, venues: list[int], limit: int = 5) -> dict[int, list[str]]:
        """The topics of the query that count most for each venue."""
        gains: dict[int, dict[str, float]] = {v: {} for v in venues}
        order = np.argsort(np.array(venues))
        wanted = np.array(venues, np.uint16)[order]
        common = set()
        for number, at in zip(*self._find(query)):
            term = query.terms[number]
            begin, end = self._start[at], self._start[at + 1]
            owners = self._venue[begin:end]
            if " " not in term and (self._idf[at] < TOPIC_IDF or term in _NOT_TOPICS):
                common.add(term)
            for venue, spot in zip(wanted, np.searchsorted(owners, wanted)):
                if spot < len(owners) and owners[spot] == venue:
                    gains[int(venue)][term] = float(query.weights[number]) * int(self._weight[begin + spot])
        chosen: dict[int, list[str]] = {}
        for venue, gain in gains.items():
            picked: list[str] = []
            # A pair says more than its two words, so pairs go first.
            for term in sorted(gain, key=lambda t: gain[t] * (1.6 if " " in t else 1.0), reverse=True):
                if len(term) < 3 or (term in common and len(gain) > limit):
                    continue
                if " " in term:
                    if term not in query.phrases or _NOT_TOPICS.issuperset(term.split()):
                        continue
                    term = _whole(term, gain, query.phrases)
                parts = set(term.split())
                if not any(parts & set(p.split()) for p in picked):
                    picked.append(term)
                if len(picked) == limit:
                    break
            chosen[venue] = picked
        return chosen

    # --------------------------------------------------------------- facts

    def _read(self, column: str, number: int):
        with self._turn:
            row = self._db.execute(f"SELECT {column} FROM venue WHERE n = ?", (int(number),)).fetchone()
        return _unpack(row[0])

    def venue(self, number: int) -> dict:
        return self._read("facts", number)

    def similar_papers(self, query: Query, number: int, since: int = 0, limit: int = 3) -> list[dict]:
        """This venue's own recent papers closest to the query. Empty when
        none is really close: a weak example is worse than none."""
        idf = self._query_idf(query)
        single = {t for t in idf if " " not in t}
        if len(single) < 2:
            return []
        # Reading a title word by word is slow, so most are ruled out first by
        # looking for the query's words in it, in any spelling.
        spelt = {s for t in single for s in spellings(t)}
        found = []
        for title, year, doi in self._read("papers", number):
            if year < since or len(spelt.intersection(_PIECE.findall(fold(title)))) < 2:
                continue
            tokens = words(title)
            shared = idf.keys() & with_pairs(tokens)
            if len(single & shared) < 2:
                continue
            length = max(4, sum(1 for w in tokens if w))
            closeness = sum(idf[t] for t in shared) / length**0.5
            if closeness >= SIMILAR:
                found.append((closeness, year, title, doi))
        found.sort(reverse=True)
        return [{"title": title, "year": year, "doi": doi} for _, year, title, doi in found[:limit]]

    def _query_idf(self, query: Query) -> dict[str, float]:
        if getattr(query, "idf", None) is None:
            known, at = self._find(query)
            query.idf = {query.terms[n]: float(self._idf[a]) for n, a in zip(known, at)}
        return query.idf


def _whole(pair: str, gain: dict[str, float], phrases: set[str]) -> str:
    """Grows "machine translation" into "low resource machine translation", when the
    text says so and the venue prints the other pairs of it too."""
    best = pair
    tokens = pair.split()
    while len(tokens) < 4:
        longer = [
            (gain[side], phrase)
            for phrase in phrases
            for side in ([f"{phrase.split()[0]} {tokens[0]}"] if phrase.endswith(f" {best}") else [])
            + ([f"{tokens[-1]} {phrase.split()[-1]}"] if phrase.startswith(f"{best} ") else [])
            if len(phrase.split()) == len(tokens) + 1 and gain.get(side, 0) >= 0.5 * gain[pair]
        ]
        if not longer:
            break
        best = max(longer)[1]
        tokens = best.split()
    return best


def readable(term: str, folded: str) -> str:
    """Terms are folded to plain singular words. Show them the way the user
    wrote them, when the folded text has them in the same order."""

    def loose(word: str) -> str:
        if word.endswith("y"):
            return re.escape(word[:-1]) + r"(?:y|ies)"
        return re.escape(word) + r"\w{0,3}"

    # Words such as "low" are too common to match on, but "resource machine
    # translation" reads wrong without it.
    gap = r"[\s'\u2019/&-]+"
    phrase = gap.join(map(loose, term.split()))
    match = re.search(rf"\b(?:(?:low|high|large){gap})?{phrase}\b", folded)
    return re.sub(r"\s+", " ", match.group()) if match else term
