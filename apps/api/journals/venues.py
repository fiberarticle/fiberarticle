"""The journals and conferences the finder may recommend, read from the
official lists. Used only while building the index (never by the live API).

A venue gets in only when one of these lists carries it today:

- the Scopus source list (active journals, and conference series with recent
  coverage). Titles Scopus has discontinued are dropped, even when another
  list still has them.
- DOAJ, the directory of open access journals.
- ICORE, the ranked list of computer science conferences.

SCImago adds the quartiles. OpenAlex adds home pages and papers per year.
"""

import csv
import html
import re
from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path

from journals.text import fold, norm_issn, norm_name

# The 27 subject areas of the Scopus classification: a code's first two digits.
SUBJECTS = {
    10: "Multidisciplinary",
    11: "Agricultural and Biological Sciences",
    12: "Arts and Humanities",
    13: "Biochemistry, Genetics and Molecular Biology",
    14: "Business, Management and Accounting",
    15: "Chemical Engineering",
    16: "Chemistry",
    17: "Computer Science",
    18: "Decision Sciences",
    19: "Earth and Planetary Sciences",
    20: "Economics, Econometrics and Finance",
    21: "Energy",
    22: "Engineering",
    23: "Environmental Science",
    24: "Immunology and Microbiology",
    25: "Materials Science",
    26: "Mathematics",
    27: "Medicine",
    28: "Neuroscience",
    29: "Nursing",
    30: "Pharmacology, Toxicology and Pharmaceutics",
    31: "Physics and Astronomy",
    32: "Psychology",
    33: "Social Sciences",
    34: "Veterinary",
    35: "Dentistry",
    36: "Health Professions",
}

CORE_RANKS = ("A*", "A", "B", "C")

# A proceedings series prints papers from many conferences. Nobody submits to
# it directly, so the page has to say so.
_SERIES = re.compile(
    r"conference proceedings$|conference series|^procedia|lecture notes|proceedings in\b|"
    r"^advances in|^studies in|^communications in computer|^springer|workshop proceedings",
    re.I,
)

# Ranked conferences whose Scopus name no rule gets right. Empty: it has none,
# though another conference's looks the same.
RANKED_SERIES = {
    "AAAI": "Proceedings of the AAAI Conference on Artificial Intelligence",
    "ACC": "",
    "EDBT": "Advances in Database Technology - EDBT",
    "NeurIPS": "Advances in Neural Information Processing Systems",
}

_GENERIC = frozenset(
    """a an the of on in and for to with proceedings proceeding proc conference conferences international
    annual symposium symposia workshop workshops congress meeting record records digest technical papers
    paper ieee acm ifip usenix aaai siam iet eai spie joint world biennial edition series was previously
    formerly merged changed duplicate conf int l intl""".split()
)


def clean(text: object) -> str:
    return re.sub(r"\s+", " ", html.unescape(str(text or ""))).strip()


def show_issn(issn: str) -> str:
    return f"{issn[:4]}-{issn[4:]}"


def last_year(coverage: object) -> int:
    years = [int(y) for y in re.findall(r"(?:19|20)\d\d", str(coverage or ""))]
    return max(years, default=0)


def subject_codes(asjc: object) -> list[int]:
    found = {int(code) // 100 for code in re.findall(r"\d{4}", str(asjc or ""))}
    return sorted(code for code in found if code in SUBJECTS)


# ---------------------------------------------------------------- conferences


def conference_tokens(name: str) -> frozenset[str]:
    """What a conference is about: its name without years, counts, sponsors
    and the words every conference shares."""
    plain = re.sub(r"\([^)]*\)", " ", fold(clean(name)))
    tokens = re.findall(r"[a-z][a-z0-9]*", re.sub(r"\b\d+(?:st|nd|rd|th)\b", " ", plain))
    return frozenset(t for t in tokens if t not in _GENERIC and len(t) > 1)


def conference_acronyms(name: str) -> set[str]:
    found = set()
    for inside in re.findall(r"\(([^)]{2,40})\)", clean(name)):
        for piece in re.split(r"[/,&]", inside):
            piece = re.sub(r"[^a-z0-9]", "", fold(re.sub(r"'?\b(?:19|20)?\d\d\b", " ", piece)))
            if 2 <= len(piece) <= 14:
                found.add(piece)
    return found


def printed_acronym(name: str) -> str:
    """The acronym a proceedings name ends with: "..., ICIP", "... - APEC" or
    "... (MEMS)"."""
    found = re.search(r"(?:[,:-]\s*|\()([A-Z][A-Za-z0-9&]{1,13})\)?\s*$", clean(name))
    return found[1] if found and sum(c.isupper() for c in found[1]) >= 2 else ""


def alike(a: str, b: str) -> float:
    return SequenceMatcher(None, norm_name(a), norm_name(b)).ratio()


def is_workshop(name: str) -> bool:
    return "workshop" in name.lower()


class ConferenceNames:
    """Finds which known conference a printed proceedings name belongs to."""

    def __init__(self) -> None:
        self.names: list[tuple[int, frozenset[str], str]] = []
        self.workshops: set[int] = set()
        self.by_token: dict[str, list[int]] = defaultdict(list)
        self.exact: dict[frozenset[str], list[tuple[int, str]]] = defaultdict(list)
        self._seen: dict[str, int] = {}

    def add(self, venue: int, name: str, acronym: str = "") -> None:
        tokens = conference_tokens(name)
        acronym = re.sub(r"[^a-z0-9]", "", fold(acronym))
        if not tokens:
            return
        self._seen.clear()
        entry = len(self.names)
        self.names.append((venue, tokens, acronym))
        if is_workshop(name):
            self.workshops.add(entry)
        for token in tokens:
            self.by_token[token].append(entry)
        if len(tokens) > 1 and not is_workshop(name):
            self.exact[tokens].append((venue, f"{name} {acronym}"))

    def find(self, name: str) -> int:
        """The venue number, or -1. Prefers saying nothing to a wrong match."""
        if name in self._seen:
            return self._seen[name]
        self._seen[name] = result = self._find(name)
        return result

    def _find(self, name: str) -> int:
        tokens = conference_tokens(name)
        if not tokens:
            return -1
        if tokens in self.exact and not is_workshop(name):
            # "Logic in Computer Science" and "Computer Science Logic" are two.
            return max(self.exact[tokens], key=lambda known: alike(known[1], name))[0]
        spoken = conference_acronyms(name) | tokens
        workshop = is_workshop(name)
        counts: dict[int, int] = defaultdict(int)
        for token in tokens:
            for entry in self.by_token.get(token, ()):
                counts[entry] += 1
        best, best_score = -1, (0.0, False)
        for entry, shared in sorted(counts.items()):
            venue, known, acronym = self.names[entry]
            # The workshops of a conference are not the conference.
            same_acronym = bool(acronym) and acronym in spoken
            if workshop != (entry in self.workshops) and not same_acronym:
                continue
            bare = tokens - {acronym}
            union = len(bare | (known - {acronym}))
            share = shared / union if union else 0.0
            needed = 0.5 if same_acronym else 0.8
            if len(known) < 2 and share < 1:
                continue
            # On a tie the shared acronym decides, then the order of the lists.
            if share >= needed and (share, same_acronym) > best_score:
                best, best_score = venue, (share, same_acronym)
        return best


def loud_acronyms(name: str) -> list[str]:
    """Long words in capitals ("ACM SIGMOD International ..."). They name one
    conference only, even when the rest of the name is put differently."""
    own = printed_acronym(name).lower()
    if is_workshop(name):
        return []
    return [w.lower() for w in re.findall(r"\b[A-Z]{6,}\b", name) if own in ("", w.lower())]


def place_ranks(
    rows: list[tuple[str, str, str]], venues: list[dict], names: ConferenceNames, capitals: dict[str, list[int]]
) -> list[tuple[int, str, str, str]]:
    """Finds the Scopus series of each ranked conference: (venue or -1, name,
    acronym, rank). Two ranked conferences can look like the same series, so
    the closest names come first and the first one to ask gets it."""
    found = []
    for name, acronym, grade in rows:
        known = names.find(f"{name} ({acronym})")
        close = alike(name, venues[known]["name"]) if known >= 0 else 0.0
        if known < 0:
            for number in capitals.get(acronym.lower(), ()):
                theirs = conference_tokens(venues[number]["name"])
                near = alike(name, venues[number]["name"])
                if near > close and (theirs == {acronym.lower()} or conference_tokens(name) & theirs):
                    close, known = near, number
        if acronym in RANKED_SERIES:
            known = next((n for n, v in enumerate(venues) if v["name"] == RANKED_SERIES[acronym]), -1)
            if known >= 0:
                close, venues[known]["series"] = 1.0, False
        found.append((close, known, name, acronym, grade))
    found.sort(key=lambda f: -f[0])
    return [f[1:] for f in found]


# --------------------------------------------------------------------- lists


def _money(amount: str, rates: dict[str, float]) -> tuple[str, float | None]:
    """DOAJ writes "1200 USD", or several joined by "; ". Keeps dollars when
    offered, else the first one."""
    options = re.findall(r"([\d.,]+)\s*([A-Z]{3})", amount or "")
    if not options:
        return "", None
    options.sort(key=lambda o: (o[1] != "USD", o[1] not in rates))
    number, currency = options[0]
    try:
        value = float(number.replace(",", ""))
    except ValueError:
        return "", None
    rate = rates.get(currency)
    return f"{value:,.0f} {currency}", round(value / rate, 2) if rate else None


def _web(url: object) -> str:
    url = clean(url)
    return url if re.match(r"https?://[^\s\"'<>]+$", url) else ""


def load_doaj(path: Path, rates: dict[str, float]) -> list[dict]:
    csv.field_size_limit(10**9)
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            issns = [
                i
                for i in (
                    norm_issn(row["Journal ISSN (print version)"]),
                    norm_issn(row["Journal EISSN (online version)"]),
                )
                if i
            ]
            if not issns:
                continue
            apc = row["APC"].strip()
            other = row["Has other fees"].strip()
            amount, usd = _money(row["APC amount"], rates)
            if apc == "Yes":
                fee = "yes"
            elif apc == "No" and other == "Yes":
                fee = "other"
            elif apc == "No":
                fee = "none"
            else:
                fee = "unknown"
            weeks = row["Average number of weeks between article submission and publication"].strip()
            rows.append(
                {
                    "name": clean(row["Journal title"]),
                    "issn": issns,
                    "publisher": clean(row["Publisher"]),
                    "country": clean(row["Country of publisher"]),
                    "url": _web(row["Journal URL"]),
                    "keywords": clean(row["Keywords"]),
                    "doaj": {
                        "url": _web(row["URL in DOAJ"]),
                        "fee": fee,
                        "apc": amount if fee == "yes" else "",
                        "usd": usd if fee == "yes" else None,
                        "fee_url": _web(row["APC information URL"]),
                        "waiver": row["Journal waiver policy (for developing country authors etc)"].strip() == "Yes",
                        "weeks": int(weeks) if weeks.isdigit() and 0 < int(weeks) <= 200 else None,
                        "review": clean(row["Review process"]),
                        "license": clean(row["Journal license"]),
                        "languages": clean(row["Languages in which the journal accepts manuscripts"]),
                        "guide": _web(row["URL for journal's instructions for authors"]),
                        "scope": _web(row["URL for journal's aims & scope"]),
                    },
                }
            )
    return rows


def _categories(text: str) -> list[list[str]]:
    found = []
    for part in (text or "").split(";"):
        match = re.match(r"\s*(.+?)\s*(?:\((Q[1-4])\))?\s*$", part)
        if match and match[1]:
            found.append([clean(match[1]), match[2] or ""])
    # Best quartile first, so the first one is the one behind the badge.
    return sorted(found, key=lambda c: c[1] or "Q9")


def _sheet(book, starts: str):
    for name in book.sheetnames:
        if name.lower().startswith(starts):
            return book[name].iter_rows(values_only=True)
    raise SystemExit(f"The Scopus list has no sheet starting with {starts!r}. Its layout changed.")


def _columns(header, wanted: dict[str, str]) -> dict[str, int]:
    """Finds columns by heading, so a moved column cannot silently put the
    wrong fact on a journal."""
    names = [clean(h).lower() for h in header]
    found = {}
    for key, start in wanted.items():
        at = [i for i, n in enumerate(names) if n.startswith(start)]
        if not at:
            raise SystemExit(f"The Scopus list has no column starting with {start!r}.")
        found[key] = at[0]
    return found


_PUBLISHER_WORDS = frozenset(
    """academic academy agama and association b center centre co company de del della der di do e editorial
    faculty federal for gmbh group inc institut institute instituto international islam journal journals la
    limited llc ltd national negeri of open press publisher publishers publishing research s school science
    sciences society state sunan the universidad universidade universita universitas universitat universite
    university v y""".split()
)


class Twins:
    """Scopus may print only the paper ISSN of a journal and DOAJ only the
    online one. Many different journals also share a name, so the name alone
    never joins two. Out of ISSN family, publisher and country, two must agree
    (and never the country with nothing but the name)."""

    def __init__(self, sources: list[dict]) -> None:
        self.family: dict[str, set[str]] = {}
        for source in sources:
            issns = {norm_issn(i) for i in [*(source["issn"] or []), source["issn_l"]] if i}
            for issn in issns:
                self.family.setdefault(issn, set()).update(issns)
        self.named: dict[str, list[tuple[int, dict]]] = defaultdict(list)

    def add(self, number: int, venue: dict) -> None:
        self.named[norm_name(venue["name"])].append((number, venue))

    def find(self, item: dict) -> int | None:
        family = set().union(*(self.family.get(i, ()) for i in item["issn"]))
        for number, venue in self.named.get(norm_name(item["name"]), ()):
            ours, theirs = ({*norm_name(v["publisher"]).split()} - _PUBLISHER_WORDS for v in (item, venue))
            publisher = len(ours & theirs) > 0.5 * min(len(ours), len(theirs))
            country = item["country"] == venue.get("country", item["country"])
            if (publisher and country) or (family & set(venue["issn"]) and (publisher or country)):
                return number
        return None


def build_venues(
    scopus: Path,
    sjr: Path,
    doaj: Path,
    core: Path,
    sources: list[dict],
    rates: dict[str, float],
) -> tuple[list[dict], dict[str, int], ConferenceNames, dict]:
    """Every venue, plus how to recognise a paper's venue: by OpenAlex source
    id, or for conferences by the printed proceedings name."""
    import openpyxl
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    today = date.today().year
    book = openpyxl.load_workbook(scopus, read_only=True)
    sheet = book.sheetnames[0]
    month = re.search(r"([A-Z][a-z]{2})[a-z]*\.?\s+(20\d\d)", sheet)
    if not month:
        raise SystemExit(f"Cannot read the month of the Scopus list from {sheet!r}.")

    venues: list[dict] = []
    by_issn: dict[str, int] = {}
    dropped: set[str] = set()
    twins, dropped_twins = Twins(sources), Twins(sources)

    def add(venue: dict) -> int:
        number = len(venues)
        venues.append(venue)
        for issn in venue["issn"]:
            by_issn.setdefault(issn, number)
        return number

    # Scopus journals.
    rows = _sheet(book, "scopus sources")
    col = _columns(
        next(rows),
        {
            "id": "sourcerecord id",
            "name": "source title",
            "issn": "issn",
            "eissn": "eissn",
            "active": "active or inactive",
            "coverage": "coverage",
            "gone": "titles discontinued",
            "type": "source type",
            "publisher": "publisher",
            "asjc": "all science journal",
        },
    )
    for row in rows:
        issns = [i for i in (norm_issn(row[col["issn"]]), norm_issn(row[col["eissn"]])) if i]
        if row[col["gone"]]:
            dropped.update(issns)
            dropped_twins.add(0, {"name": clean(row[col["name"]]), "issn": issns, "publisher": ""})
            continue
        if row[col["active"]] != "Active" or row[col["type"]] != "Journal":
            continue
        add(
            {
                "kind": "journal",
                "name": clean(row[col["name"]]),
                "issn": issns,
                "publisher": clean(row[col["publisher"]]),
                "scopus": str(row[col["id"]]),
                "subjects": subject_codes(row[col["asjc"]]),
            }
        )
    counts = {"scopus_journals": len(venues)}
    # The newest year of SCImago. It is also the only list that says which
    # country a Scopus journal is from.
    sjr_year = pc.max(pq.read_table(sjr, columns=["year"])["year"]).as_py()
    sjr_rows = pq.read_table(sjr, filters=[("year", "=", sjr_year)]).to_pylist()
    for row in sjr_rows:
        row["sourceid"] = str(int(row["sourceid"]))  # kept as 28773.0
    countries = {row["sourceid"]: clean(row["country"]) for row in sjr_rows}
    for number, venue in enumerate(venues):
        country = countries.get(venue["scopus"])
        twins.add(number, {**venue, "country": country} if country else venue)

    # DOAJ, joined on ISSN. The rest stand on their own.
    doaj_total = 0
    for item in load_doaj(doaj, rates):
        if any(i in dropped for i in item["issn"]) or dropped_twins.find(item) is not None:
            continue
        doaj_total += 1
        at = next((by_issn[i] for i in item["issn"] if i in by_issn), None)
        if at is None:
            at = twins.find(item)
        if at is None:
            add({"kind": "journal", "scopus": None, "subjects": [], **item})
            continue
        venue = venues[at]
        for issn in item["issn"]:
            if issn not in venue["issn"]:
                venue["issn"].append(issn)
                by_issn.setdefault(issn, at)
        for key in ("doaj", "country", "url", "keywords"):
            venue.setdefault(key, item[key])
    counts["doaj_journals"] = doaj_total

    # SCImago quartiles, only on journals Scopus lists today.
    ranked = 0
    by_scopus = {venue["scopus"]: number for number, venue in enumerate(venues) if venue["scopus"]}
    for row in sjr_rows:
        # SCImago numbers journals the way Scopus does.
        issns = [norm_issn(i) for i in str(row["issn"] or "").split(",")]
        at = by_scopus.get(row["sourceid"])
        if at is None:
            at = next((by_issn[i] for i in issns if i in by_issn), None)
        if at is None or row["type"] != "journal" or not venues[at]["scopus"] or venues[at].get("sjr"):
            continue
        quartile = row["sjr_best_quartile"]
        venues[at]["sjr"] = {
            "id": row["sourceid"],
            "value": row["sjr"],
            "quartile": quartile if quartile in ("Q1", "Q2", "Q3", "Q4") else "",
            "h": row["h_index"],
            "categories": _categories(row["categories"]),
        }
        if row["country"]:
            venues[at].setdefault("country", clean(row["country"]))
        ranked += 1
    counts["ranked_journals"] = ranked

    # Conferences: the Scopus series first, then ICORE joined by name.
    names = ConferenceNames()
    capitals: dict[str, list[int]] = defaultdict(list)
    rows = _sheet(book, "serial conf")
    col = _columns(
        next(rows),
        {
            "id": "sourcerecord id",
            "name": "source title",
            "issn": "issn",
            "eissn": "eissn",
            "gone": "titles discontinued",
            "coverage": "coverage",
            "asjc": "all science journal",
        },
    )
    for row in rows:
        if row[col["gone"]] or last_year(row[col["coverage"]]) < today - 2:
            continue
        name = clean(row[col["name"]])
        number = add(
            {
                "kind": "conference",
                "name": name,
                "issn": [i for i in (norm_issn(row[col["issn"]]), norm_issn(row[col["eissn"]])) if i],
                "publisher": "",
                "scopus": str(row[col["id"]]),
                "series": bool(_SERIES.search(name)),
                "subjects": subject_codes(row[col["asjc"]]),
            }
        )
        names.add(number, name, printed_acronym(name))
        for word in loud_acronyms(name):
            capitals[word].append(number)

    # Which conferences had proceedings in Scopus lately, by printed name.
    recent: dict[frozenset[str], int] = {}
    recent_acronyms: dict[str, list[frozenset[str]]] = defaultdict(list)
    rows = _sheet(book, "all conf")
    col = _columns(next(rows), {"name": "source title", "title": "proceed", "year": "year"})
    for row in rows:
        year = last_year(row[col["year"]])
        if year < today - 3:
            continue
        for printed in {clean(row[col["name"]]), clean(row[col["title"]])}:
            tokens = conference_tokens(printed)
            if len(tokens) > 1:
                recent[tokens] = max(year, recent.get(tokens, 0))
                for token in tokens:
                    recent_acronyms[token].append(tokens)

    def in_scopus(name: str, acronym: str) -> int:
        tokens = conference_tokens(name)
        if tokens in recent:
            return recent[tokens]
        short = re.sub(r"[^a-z0-9]", "", fold(acronym))
        best = 0
        for other in recent_acronyms.get(short, ()):
            bare = other - {short}
            if bare and tokens and len(bare & tokens) / len(bare | (tokens - {short})) >= 0.5:
                best = max(best, recent[other])
        return best

    with open(core, encoding="utf-8", newline="") as handle:
        rows = [(clean(r[1]), clean(r[2]).replace("_", " "), r[4].strip()) for r in csv.reader(handle) if len(r) > 6]
    ranked = place_ranks([r for r in rows if r[2] in CORE_RANKS], venues, names, capitals)
    core_total = len(ranked)
    for known, name, acronym, grade in ranked:
        rank = {"rank": grade, "acronym": acronym}
        if known >= 0 and "core" not in venues[known] and not venues[known]["series"]:
            venues[known]["core"] = rank
            names.add(known, name, acronym)
            continue
        number = add(
            {
                "kind": "conference",
                # The list keeps old names in brackets; they only confuse.
                "name": re.sub(r"\s*\((?:was|previously|formerly|merged|now|has)[^)]*\)?", "", name).strip(),
                "issn": [],
                "publisher": "",
                "scopus": None,
                "scopus_year": in_scopus(name, acronym) or None,
                "series": False,
                "subjects": [17],
                "core": rank,
            }
        )
        names.add(number, name, acronym)
    counts["core_conferences"] = core_total
    counts["conferences"] = sum(v["kind"] == "conference" for v in venues)

    # OpenAlex: how papers name each venue, home pages, papers per year.
    best_source: dict[int, dict] = {}
    source_to_venue: dict[str, int] = {}
    for source in sources:
        # Two listed journals can share one source, an old and a new title most
        # often. Scopus goes first, then the closer name, then the list order.
        issns = {norm_issn(i) for i in [*(source["issn"] or []), source["issn_l"]] if i}
        at = min(
            {by_issn[i] for i in issns if i in by_issn},
            key=lambda n: (not venues[n]["scopus"], -alike(venues[n]["name"], source["display_name"] or ""), n),
            default=None,
        )
        if at is None and source["type"] == "conference":
            found = names.find(clean(source["display_name"]))
            at = found if found >= 0 else None
        if at is None:
            continue
        source_to_venue[source["id"]] = at
        if at not in best_source or (source["works_count"] or 0) > (best_source[at]["works_count"] or 0):
            best_source[at] = source
    for number, source in best_source.items():
        venue = venues[number]
        if not venue.get("url"):
            venue["url"] = _web(source["homepage_url"])
        venue["years"] = {
            str(entry["year"]): entry["works_count"]
            for entry in (source["counts_by_year"] or [])
            if today - 6 <= entry["year"] <= today and entry["works_count"]
        }
        if not venue["subjects"]:
            weights: dict[int, int] = defaultdict(int)
            for topic in source["topics"] or []:
                field = re.search(r"(\d+)$", ((topic.get("field") or {}).get("id")) or "")
                if field and int(field[1]) in SUBJECTS:
                    weights[int(field[1])] += topic["count"] or 0
            total = sum(weights.values())
            venue["subjects"] = sorted(c for c, w in weights.items() if total and w / total >= 0.25)

    for venue in venues:
        venue.setdefault("url", "")
        venue.setdefault("country", "")
        venue.setdefault("years", {})
        venue["key"] = _key(venue)
    if len({v["key"] for v in venues}) != len(venues):
        raise SystemExit("Two venues share one key.")

    dates = {"scopus": f"{month[1]} {month[2]}", "scimago": str(int(sjr_year)), "core": "ICORE2026"}
    return venues, source_to_venue, names, {"counts": counts, "sources": dates}


def _key(venue: dict) -> str:
    """A short stable name for a venue, for links and saved lists."""
    if venue["scopus"]:
        return f"s{venue['scopus']}"
    if venue["issn"]:
        return f"i{venue['issn'][0].lower()}"
    return "c" + re.sub(r"\s+", "-", norm_name(venue["core"]["acronym"] + " " + venue["name"]))[:60].strip("-")
