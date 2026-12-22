"""What the finder answers: the best venues for a text, after the filters,
with every fact carrying its source. No names are ever made up: each venue
comes from the index, which only holds venues on the official lists."""

import hashlib
import logging
import threading
import time
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from journals.index import CORE_RANKS, FEES, QUARTILES, Index, Query, live_folder, readable
from journals.text import fold, words
from journals.venues import SUBJECTS, show_issn

logger = logging.getLogger("fiberarticle.journals")

MAX_TEXT = 12_000
SHOWN = 30
# A venue is a match when it scores at least this share of the best venue's
# score. Below it the topics stop being the same ones.
# There are far fewer conferences, and each covers more ground.
MATCH_SHARE = {"journal": 0.55, "conference": 0.42}
CLOSE, GOOD = 0.86, 0.72
YEAR_POOL = 150
_STALE_AFTER = 20.0


class IndexMissing(Exception):
    """No index on this server yet."""


class TooLittleText(Exception):
    """The text has too few words the index knows."""


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quartiles: list[Literal["Q1", "Q2", "Q3", "Q4"]] = Field(default_factory=list, max_length=4)
    ranks: list[Literal["A*", "A", "B", "C"]] = Field(default_factory=list, max_length=4)
    scopus: bool = False
    open_access: bool = False
    no_fee: bool = False
    max_fee: int | None = Field(default=None, ge=1, le=100_000)
    max_weeks: int | None = Field(default=None, ge=1, le=200)
    subject: int | None = None
    publisher: str = Field(default="", max_length=200)
    since: int | None = Field(default=None, ge=2000, le=2100)

    @field_validator("subject")
    @classmethod
    def _known_subject(cls, value: int | None) -> int | None:
        if value is not None and value not in SUBJECTS:
            raise ValueError("Unknown subject")
        return value


class MatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=600)
    text: str = Field(default="", max_length=MAX_TEXT)
    kind: Literal["journal", "conference"] = "journal"
    sort: Literal["fit", "quartile", "fastest", "cheapest"] = "fit"
    filters: Filters = Field(default_factory=Filters)


class Finder:
    """Holds the live index and swaps in a newer one when the build script
    points `current` at it."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self._index: Index | None = None
        self._checked = 0.0
        self._lock = threading.Lock()
        # Scores only, keyed by a hash. The text itself is never kept.
        self._scores: OrderedDict[tuple[str, str], np.ndarray] = OrderedDict()

    def index(self) -> Index:
        now = time.monotonic()
        if self._index is not None and now - self._checked < _STALE_AFTER:
            return self._index
        with self._lock:
            if self._index is not None and time.monotonic() - self._checked < _STALE_AFTER:
                return self._index
            folder = live_folder(self.home)
            if folder is not None and (self._index is None or folder != self._index.folder):
                try:
                    # The old one is left for the garbage collector: another
                    # request may still be reading from it.
                    self._index = Index(folder)
                    self._scores.clear()
                    logger.info("journal index %s is live", folder.name)
                except Exception:
                    logger.exception("journal index %s could not be opened", folder.name)
            self._checked = time.monotonic()
            if self._index is None:
                raise IndexMissing
            return self._index

    def _score(self, index: Index, query: Query, request: MatchRequest) -> np.ndarray:
        digest = hashlib.sha256(f"{request.title}\0{request.text}".encode()).hexdigest()
        key = (index.folder.name, digest)
        with self._lock:
            if key in self._scores:
                self._scores.move_to_end(key)
                return self._scores[key]
        scores = index.score(query)
        with self._lock:
            self._scores[key] = scores
            while len(self._scores) > 200:
                self._scores.popitem(last=False)
        return scores

    # -------------------------------------------------------------- answers

    def meta(self) -> dict:
        index = self.index()
        return {
            "built": index.meta["built"],
            "sources": index.meta["sources"],
            "counts": index.meta["counts"],
            "subjects": [{"code": code, "name": name} for code, name in SUBJECTS.items()],
        }

    def match(self, request: MatchRequest) -> dict:
        index = self.index()
        query = Query(request.title, request.text)
        if index.known_terms(query) < 3 or sum(1 for w in words(f"{request.title} {request.text}") if w) < 3:
            raise TooLittleText
        scores = self._score(index, query, request)

        facts = index.facts
        of_kind = facts["kind"] == (request.kind == "conference")
        best = float(scores[of_kind].max(initial=0.0))
        if best <= 0:
            raise TooLittleText
        pool = of_kind & (scores >= best * MATCH_SHARE[request.kind])

        wanted = request.filters
        checks = self._checks(index, wanted, request.kind)
        graded = "quartile" if request.kind == "journal" else "core"
        others = pool.copy()
        for name, check in checks.items():
            if name != graded:
                others &= check
        passing = others & checks[graded] if graded in checks else others

        order = self._order(facts, scores, np.nonzero(passing)[0], request.sort)
        papers: dict[int, list[dict]] = {}
        total = len(order)
        capped = False
        if wanted.since:
            kept = []
            for n in order[:YEAR_POOL]:
                near = index.similar_papers(query, n, wanted.since)
                if near:
                    papers[int(n)] = near
                    kept.append(int(n))
            capped = total > YEAR_POOL
            order, total = kept, len(kept)
        chosen = [int(n) for n in order[:SHOWN]]

        reasons = index.reasons(query, chosen) if chosen else {}
        folded = fold(f"{request.title} {request.text}")
        shown = {t: readable(t, folded) for topics in reasons.values() for t in topics}
        results = []
        for n in chosen:
            near = papers.get(n)
            if near is None:
                near = index.similar_papers(query, n)
            share = float(scores[n]) / best
            venue = index.venue(n)
            results.append(
                {
                    **self._show(venue),
                    "fit": round(share, 3),
                    "fit_label": "close" if share >= CLOSE else "good" if share >= GOOD else "possible",
                    "topics": [shown[t] for t in reasons.get(n, [])],
                    "papers": near,
                }
            )
        return {
            "kind": request.kind,
            "total": total,
            "capped": capped,
            "in_field": int(pool.sum()),
            "thin": index.known_terms(query) < 25,
            "grades": self._grades(facts, others, request.kind),
            "publishers": self._publishers(index, pool),
            "summary": self._summary(results),
            "results": results,
            "sources": index.meta["sources"],
        }

    @staticmethod
    def _checks(index: Index, wanted: Filters, kind: str) -> dict[str, np.ndarray]:
        facts = index.facts
        checks: dict[str, np.ndarray] = {}
        if kind == "journal" and wanted.quartiles:
            checks["quartile"] = np.isin(facts["quartile"], [QUARTILES.index(q) + 1 for q in wanted.quartiles])
        if kind == "conference" and wanted.ranks:
            checks["core"] = np.isin(facts["core"], [CORE_RANKS.index(r) + 1 for r in wanted.ranks])
        if wanted.scopus:
            checks["scopus"] = facts["scopus"]
        if wanted.subject:
            checks["subject"] = (facts["subjects"] & np.uint32(1 << (wanted.subject - 10))) > 0
        if wanted.publisher:
            ids = [n for n, name in index.publishers.items() if name == wanted.publisher]
            checks["publisher"] = np.isin(facts["publisher"], ids)
        if kind == "journal":
            free = facts["fee"] == FEES.index("none")
            if wanted.open_access:
                checks["open"] = facts["open"]
            if wanted.no_fee:
                checks["no_fee"] = free
            if wanted.max_fee:
                # An unknown fee, or one in a currency without a rate, never
                # passes: the user asked for journals known to cost less.
                with np.errstate(invalid="ignore"):
                    checks["max_fee"] = free | (facts["usd"] <= wanted.max_fee)
            if wanted.max_weeks:
                checks["weeks"] = (facts["weeks"] > 0) & (facts["weeks"] <= wanted.max_weeks)
        return checks

    @staticmethod
    def _order(facts: dict, scores: np.ndarray, found: np.ndarray, sort: str) -> np.ndarray:
        fit = -scores[found]
        if sort == "quartile":
            grade = np.where(facts["quartile"][found] > 0, facts["quartile"][found], 9)
            core = np.where(facts["core"][found] > 0, facts["core"][found], 9)
            return found[np.lexsort((fit, np.minimum(grade, core)))]
        if sort == "fastest":
            weeks = facts["weeks"][found].astype(np.int32)
            return found[np.lexsort((fit, np.where(weeks > 0, weeks, 9999)))]
        if sort == "cheapest":
            usd = np.nan_to_num(facts["usd"][found], nan=1e9)
            usd = np.where(facts["fee"][found] == FEES.index("none"), 0, usd)
            return found[np.lexsort((fit, usd))]
        return found[np.argsort(fit, kind="stable")]

    @staticmethod
    def _grades(facts: dict, pool: np.ndarray, kind: str) -> dict[str, int]:
        """How many matches each grade button would show."""
        column, labels = ("quartile", QUARTILES) if kind == "journal" else ("core", CORE_RANKS)
        counts = np.bincount(facts[column][pool], minlength=len(labels) + 1)
        return {"all": int(counts.sum()), **{label: int(counts[i + 1]) for i, label in enumerate(labels)}}

    @staticmethod
    def _publishers(index: Index, pool: np.ndarray) -> list[dict]:
        ids, counts = np.unique(index.facts["publisher"][pool], return_counts=True)
        named = [(int(c), index.publishers[int(i)]) for i, c in zip(ids, counts) if index.publishers[int(i)]]
        named.sort(key=lambda p: (-p[0], p[1].lower()))
        return [{"name": name, "count": count} for count, name in named[:40]]

    @staticmethod
    def _summary(results: list[dict]) -> dict:
        """Numbers for the tiles, only from the venues shown."""
        weeks = sorted(r["review_weeks"] for r in results if r["review_weeks"])
        years: Counter[str] = Counter()
        for r in results:
            years.update(r["papers_by_year"])
        return {
            "weeks": {"median": int(np.median(weeks)) if weeks else None, "from": len(weeks)},
            "papers_by_year": dict(sorted(years.items())),
            "grades": [r["quartile"] or (r["core"] or {}).get("rank", "") for r in results],
        }

    @staticmethod
    def _show(venue: dict) -> dict:
        """One venue as the page needs it, each fact with where to check it."""
        sjr, doaj, core = venue.get("sjr"), venue.get("doaj"), venue.get("core")
        issns = [show_issn(i) for i in venue["issn"]]
        categories = sjr["categories"] if sjr else []
        return {
            "key": venue["key"],
            "kind": venue["kind"],
            "name": venue["name"],
            "publisher": venue["publisher"],
            "country": venue["country"],
            "issn": issns,
            "url": venue["url"],
            "series": venue.get("series", False),
            "subjects": [SUBJECTS[c] for c in venue["subjects"]],
            "scopus": bool(venue["scopus"]),
            "scopus_year": venue.get("scopus_year"),
            "quartile": sjr["quartile"] if sjr else "",
            "quartile_in": categories[0][0] if sjr and sjr["quartile"] and categories else "",
            "categories": [{"name": name, "quartile": q} for name, q in categories],
            "sjr": sjr["value"] if sjr else None,
            "core": core,
            "open_access": bool(doaj),
            "fee": doaj["fee"] if doaj else "unknown",
            "fee_amount": doaj["apc"] if doaj else "",
            "fee_waiver": bool(doaj and doaj["waiver"]),
            "review_weeks": doaj["weeks"] if doaj else None,
            "review": doaj["review"] if doaj else "",
            "license": doaj["license"] if doaj else "",
            "languages": doaj["languages"] if doaj else "",
            "papers_by_year": venue["years"],
            "links": {
                "guide": doaj["guide"] if doaj else "",
                "scope": doaj["scope"] if doaj else "",
                "fees": doaj["fee_url"] if doaj else "",
                "doaj": doaj["url"] if doaj else "",
                "scopus": f"https://www.scopus.com/sourceid/{venue['scopus']}" if venue["scopus"] else "",
                "scimago": f"https://www.scimagojr.com/journalsearch.php?q={sjr['id']}&tip=sid&clean=0" if sjr else "",
                "wos": f"https://mjl.clarivate.com/search-results?issn={issns[0]}&hide_exact_match_fl=true"
                if issns
                else "",
                "core": "https://portal.core.edu.au/conf-ranks/" if core else "",
            },
        }
