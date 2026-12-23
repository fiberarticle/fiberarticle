"""The journal finder, on a tiny made-up index.

pip install pytest && python -m pytest tests
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jwt
import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from journals import index, learn, venues
from journals.index import Index, Query, live_folder, make_live, readable, slot, write_index
from journals.limits import RateLimit
from journals.public import MAX_BODY, PublicFinder
from journals.service import Filters, Finder, MatchRequest, TooLittleText
from journals.text import fold, norm_issn, spellings, terms, words
import billing
import security
from routers import billing as billing_routes
from routers import journals as routes

CONCRETE = "compressive strength of fly ash concrete with recycled aggregate under curing"
CANCER = "deep learning for breast cancer detection in mammography images"


def _doaj(fee="none", usd=None, weeks=None, apc=""):
    return {
        "url": "https://doaj.org/toc/x", "fee": fee, "apc": apc, "usd": usd, "fee_url": "", "waiver": False,
        "weeks": weeks, "review": "", "license": "CC BY", "languages": "English", "guide": "", "scope": "",
    }  # fmt: skip


def _venue(key, name, kind="journal", quartile=None, **more):
    venue = {
        "key": key, "kind": kind, "name": name, "issn": ["12345678"], "publisher": "Press A", "country": "India",
        "url": "", "scopus": key, "subjects": [22], "years": {"2024": 10},
        "sjr": quartile
        and {"id": "1", "value": 1.2, "quartile": quartile, "h": 5, "categories": [["Building", quartile]]},
    }  # fmt: skip
    return {**venue, **more}


VENUES = [
    _venue("s1", "Concrete Letters", quartile="Q1", doaj=_doaj("yes", 1200, 8, "1,200 USD")),
    _venue("s2", "Free Concrete Journal", quartile="Q3", doaj=_doaj("none", weeks=20)),
    _venue("s3", "Unranked Concrete Notes", scopus=None, publisher="Press B", doaj=_doaj("unknown")),
    _venue("s4", "Cancer Imaging", quartile="Q2", subjects=[27]),
    _venue("c5", "Concrete Conference", kind="conference", scopus=None, core={"rank": "A", "acronym": "CC"}),
]
TEXTS = [CONCRETE, CONCRETE, CONCRETE, CANCER, CONCRETE]
STRENGTH = [200, 180, 160, 200, 200]


@pytest.fixture()
def home(tmp_path):
    postings: dict[int, list[tuple[int, int]]] = {}
    for owner, (text, weight) in enumerate(zip(TEXTS, STRENGTH)):
        for number in {slot(t) for t in terms(text)}:
            postings.setdefault(number, []).append((owner, weight))
    vocab = np.array(sorted(postings))
    owners = [p for v in vocab for p in sorted(postings[v])]
    start = np.concatenate([[0], np.cumsum([len(postings[v]) for v in vocab])])
    papers = {
        0: [("Compressive strength of recycled aggregate concrete", 2025, "10.1/a")],
        1: [("Fly ash concrete curing and compressive strength", 2021, "10.1/b"), ("Wood beams", 2025, "10.1/c")],
    }
    meta = {"built": "2026-12-01T00:00:00+00:00", "sources": {"scopus": "Nov 2026"}, "counts": {}}
    write_index(
        tmp_path / "one", VENUES, papers, vocab, start,
        np.array([o for o, _ in owners]), np.array([w for _, w in owners]), np.full(len(vocab), 4.0), meta,
    )  # fmt: skip
    make_live(tmp_path, "one")
    return tmp_path


def ask(home, text=CONCRETE, **filters):
    kind = filters.pop("kind", "journal")
    sort = filters.pop("sort", "fit")
    return Finder(home).match(MatchRequest(text=text, kind=kind, sort=sort, filters=Filters(**filters)))


def names(answer):
    return [r["name"] for r in answer["results"]]


def test_best_match_first_and_other_fields_left_out(home):
    answer = ask(home)
    assert names(answer) == ["Concrete Letters", "Free Concrete Journal", "Unranked Concrete Notes"]
    assert answer["total"] == 3
    assert answer["results"][0]["fit"] == 1.0
    assert answer["grades"] == {"all": 3, "Q1": 1, "Q2": 0, "Q3": 1, "Q4": 0}
    assert names(ask(home, CANCER)) == ["Cancer Imaging"]


def test_filters(home):
    assert names(ask(home, quartiles=["Q1"])) == ["Concrete Letters"]
    assert names(ask(home, quartiles=["Q1", "Q3"])) == ["Concrete Letters", "Free Concrete Journal"]
    assert names(ask(home, no_fee=True)) == ["Free Concrete Journal"]
    # A free journal passes any fee limit, an unknown fee never does.
    assert names(ask(home, max_fee=500)) == ["Free Concrete Journal"]
    assert names(ask(home, max_fee=1500)) == ["Concrete Letters", "Free Concrete Journal"]
    assert names(ask(home, max_weeks=10)) == ["Concrete Letters"]
    assert names(ask(home, scopus=True)) == ["Concrete Letters", "Free Concrete Journal"]
    assert names(ask(home, publisher="Press B")) == ["Unranked Concrete Notes"]
    assert names(ask(home, subject=27)) == []
    assert names(ask(home, since=2024)) == ["Concrete Letters"]


def test_grade_counts_ignore_the_grade_filter_itself(home):
    assert ask(home, quartiles=["Q1"])["grades"]["all"] == 3
    assert ask(home, no_fee=True)["grades"] == {"all": 1, "Q1": 0, "Q2": 0, "Q3": 1, "Q4": 0}


def test_sorting(home):
    assert names(ask(home, sort="cheapest"))[0] == "Free Concrete Journal"
    assert names(ask(home, sort="fastest"))[:2] == ["Concrete Letters", "Free Concrete Journal"]
    assert names(ask(home, sort="quartile"))[-1] == "Unranked Concrete Notes"


def test_conferences_are_separate_and_have_no_quartile(home):
    answer = ask(home, kind="conference")
    assert names(answer) == ["Concrete Conference"]
    assert answer["results"][0]["quartile"] == ""
    assert answer["results"][0]["core"]["rank"] == "A"
    assert answer["grades"]["A"] == 1


def test_facts_are_the_lists_facts(home):
    first, _, third = ask(home)["results"]
    assert (first["quartile"], first["quartile_in"], first["fee_amount"]) == ("Q1", "Building", "1,200 USD")
    assert first["issn"] == ["1234-5678"]
    assert first["links"]["scopus"].endswith("/s1")
    assert (third["scopus"], third["quartile"], third["fee"]) == (False, "", "unknown")
    assert third["links"]["scopus"] == third["links"]["scimago"] == ""


def test_example_papers_are_close_ones(home):
    results = ask(home)["results"]
    assert [p["title"] for p in results[1]["papers"]] == ["Fly ash concrete curing and compressive strength"]
    assert results[2]["papers"] == []


def test_similar_papers_are_found_in_any_spelling():
    for title in (
        "Studies of Processes, Buses and Mammographies",
        "Étude des matrices",
        "Fly-ash concretes (COVID-19)",
    ):
        plain = {w for w in words(title) if w}
        written = set(index._PIECE.findall(fold(title)))
        assert all(written & set(spellings(word)) for word in plain)


def test_too_little_text(home):
    for text in ("", "hello", "the of and", "zzz qqq www vvv"):
        with pytest.raises(TooLittleText):
            ask(home, text)


def test_a_new_index_goes_live_without_a_restart(home):
    finder = Finder(home)
    assert finder.index().folder.name == "one"
    (home / "one").rename(home / "two")
    make_live(home, "two")
    finder._checked = -1e9
    assert finder.index().folder.name == "two"


def test_a_bad_pointer_cannot_leave_the_folder(home):
    for name in ("../one", "/etc", ".", "missing"):
        make_live(home, name)
        assert live_folder(home) is None


def test_reasons_use_the_users_words(home):
    query = Query("", "Recycled aggregates in concretes")
    assert Index(home / "one").reasons(query, [0])[0][0] == "recycled aggregate"
    assert readable("recycled aggregate", fold("Recycled aggregates in concretes")) == "recycled aggregates"


# ------------------------------------------------------------------- the API


@pytest.fixture()
def client(home, monkeypatch):
    app = FastAPI()
    app.add_middleware(PublicFinder, origins=["https://fiberarticle.com"])
    app.include_router(routes.router)
    app.include_router(billing_routes.router)
    app.dependency_overrides[routes._standing] = lambda: "open"

    @app.get("/v1/me")
    def me():
        return {}

    monkeypatch.setattr(routes, "finder", lambda f=Finder(home): f)
    monkeypatch.setattr(routes, "_limit", RateLimit(((5, 60),)))
    return TestClient(app)


@pytest.fixture()
def locked(client, monkeypatch):
    """The same client with the lock on, and a way to make a signed token."""
    client.app.dependency_overrides.clear()
    key = Ed25519PrivateKey.generate()
    public = json.loads(jwt.algorithms.OKPAlgorithm.to_jwk(key.public_key()))

    async def keys():
        return [{**public, "kid": "k"}]

    async def standing(user_id):
        return user_id  # the test names the account after its plan

    monkeypatch.setattr(security, "_get_jwks", keys)
    monkeypatch.setattr(billing, "finder_standing", standing)
    web = security.get_settings().web_url

    def sign(sub, audience=security.FINDER_AUDIENCE, **more):
        claims = {"sub": sub, "aud": audience, "iss": web, "exp": time.time() + 60, **more}
        return {"Authorization": "Bearer " + jwt.encode(claims, key, "EdDSA", {"kid": "k"})}

    return client, sign


def test_only_a_running_yearly_plan_may_search(locked):
    client, sign = locked

    def go(headers):
        return client.post("/v1/journals/match", json={"text": CONCRETE}, headers=headers).status_code

    assert go({}) == 401
    assert go({"Authorization": "Bearer nonsense"}) == 401
    assert go(sign("open", exp=time.time() - 1)) == 401
    assert [go(sign(plan)) for plan in ("none", "monthly", "other")] == [402] * 3
    assert go(sign("none", role="user")) == 402
    assert go(sign("none", role="admin")) == 200
    assert go(sign("open")) == 200


def test_the_page_can_ask_what_the_account_is(locked):
    client, sign = locked
    reply = client.get("/v1/journals/access", headers=sign("monthly"))
    assert reply.json() == {"standing": "monthly"} and reply.headers["cache-control"] == "no-store"
    assert client.get("/v1/journals/access").status_code == 401


def test_the_pass_and_the_app_token_do_not_open_each_others_doors(locked):
    client, sign = locked
    web = security.get_settings().web_url
    assert client.post("/v1/journals/match", json={"text": CONCRETE}, headers=sign("open", web)).status_code == 401
    for path in ("/v1/billing", f"/v1/billing?audience={security.FINDER_AUDIENCE}"):
        assert client.get(path, headers=sign("open")).status_code == 401


def test_match_over_http(client):
    reply = client.post("/v1/journals/match", json={"text": CONCRETE}, headers={"Origin": "https://fiberarticle.com"})
    assert reply.status_code == 200
    assert reply.headers["access-control-allow-origin"] == "https://fiberarticle.com"
    assert reply.headers["cache-control"] == "no-store"
    assert "strength of fly" not in json.dumps(reply.json()["sources"])


def test_only_the_website_and_only_the_finder_are_opened(client):
    ask_first = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}
    ours = {"Origin": "https://fiberarticle.com", **ask_first}
    assert client.options("/v1/journals/match", headers=ours).status_code == 200
    assert client.options("/v1/journals/match", headers={**ours, "Origin": "https://evil.example"}).status_code == 400
    assert "access-control-allow-origin" not in client.get("/v1/me", headers=ours).headers


def test_refusals_say_what_to_do(client):
    assert client.post("/v1/journals/match", json={"text": "hello"}).status_code == 422
    assert client.post("/v1/journals/match", json={"text": "x " * MAX_BODY}).status_code == 413
    assert client.post("/v1/journals/match", json={"text": CONCRETE, "filters": {"subject": 99}}).status_code == 422


def test_a_missing_index_is_a_calm_503(client, monkeypatch, tmp_path):
    monkeypatch.setattr(routes, "finder", lambda f=Finder(tmp_path / "nothing"): f)
    reply = client.get("/v1/journals/meta")
    assert reply.status_code == 503 and "updated" in reply.json()["detail"]


def test_rate_limit_counts_the_real_visitor(client):
    def go(address):
        return client.post("/v1/journals/match", json={"text": CONCRETE}, headers={"X-Forwarded-For": address})

    # The part a client can fake changes; the part Caddy adds does not.
    codes = [go(f"10.0.0.{i}, 203.0.113.9").status_code for i in range(6)]
    assert codes == [200] * 5 + [429]
    assert go("203.0.113.10").status_code == 200


def test_rate_limit_recovers():
    limit = RateLimit(((2, 60), (3, 3600)))
    assert [limit.wait("a", t) for t in (0, 1)] == [0, 0]
    assert 55 <= limit.wait("a", 2) <= 61
    assert limit.wait("a", 62) == 0
    assert limit.wait("a", 200) > 3000


# ------------------------------------------------------------- reading lists


def test_issn_and_terms():
    assert norm_issn("1234-567x") == "1234567X"
    assert norm_issn("378-5955".replace("-", "")) == "03785955"
    assert "deep learning" in terms("Deep Learning, explained")
    assert "study" not in terms("This study")


def test_conference_names():
    known = venues.ConferenceNames()
    known.add(0, "IEEE International Conference on Robotics and Automation", "ICRA")
    known.add(1, "International Conference on Machine Learning", "ICML")
    known.add(2, "Asian Conference on Machine Learning", "ACML")
    assert known.find("2023 IEEE International Conference on Robotics and Automation (ICRA)") == 0
    assert known.find("Proceedings of the 40th International Conference on Machine Learning") == 1
    assert known.find("Asian Conference on Machine Learning") == 2
    assert known.find("2024 International Conference on Robotics and Mechatronics (ICRM)") == -1
    # A name asked for before it was added is not remembered as unknown.
    assert known.find("Symposium on Quantum Botany") == -1
    known.add(3, "Symposium on Quantum Botany", "SQB")
    assert known.find("Symposium on Quantum Botany") == 3


def test_one_journal_printed_with_two_issns():
    sources = [
        {"issn": ["0141-1187", "1879-1549"], "issn_l": "0141-1187"},
        {"issn": ["1111-1111", "2222-2222"], "issn_l": None},
    ]
    twins = venues.Twins(sources)
    twins.add(
        0,
        {
            "name": "Applied Ocean Research",
            "issn": ["01411187"],
            "publisher": "Elsevier B.V.",
            "country": "United Kingdom",
        },
    )
    twins.add(
        1, {"name": "Aleph", "issn": ["15651525"], "publisher": "Indiana University Press", "country": "United States"}
    )
    twins.add(
        2, {"name": "Diacritica", "issn": ["11111111"], "publisher": "Universidade do Minho", "country": "Portugal"}
    )

    def find(name, issn, publisher, country):
        return twins.find({"name": name, "issn": [issn], "publisher": publisher, "country": country})

    assert find("Applied Ocean Research", "18791549", "Elsevier", "Netherlands") == 0
    # The same name alone, or an ISSN family that mixes two journals, is not enough.
    assert find("Aleph", "18076211", "Universidade Federal Fluminense", "Brazil") is None
    twins.add(
        3,
        {
            "name": "Movimento",
            "issn": ["0104754X"],
            "publisher": "Universidade Federal do Rio Grande",
            "country": "Brazil",
        },
    )
    assert find("Movimento", "23593296", "Universidade Federal Fluminense", "Brazil") is None
    assert find("Diacritica", "22222222", "Diacritica Edizioni", "Italy") is None


def test_ranks_go_to_the_right_series():
    series = [
        "Proceedings of the ACM SIGCOMM Internet Measurement Conference, IMC",
        "Proceedings - Symposium on Logic in Computer Science",
        "Proceedings - IEEE INFOCOM",
        "Proceedings - International Conference on Image Processing, ICIP",
        "Proceedings of the International Conference on Sensing Technology, ICST",
        "Advances in Neural Information Processing Systems",
        "IEEE International Conference on Data Mining Workshops, ICDMW",
    ]
    found = venues.ConferenceNames()
    capitals: dict[str, list[int]] = {}
    for number, name in enumerate(series):
        found.add(number, name, venues.printed_acronym(name))
        for word in venues.loud_acronyms(name):
            capitals.setdefault(word, []).append(number)
    rows = [
        ("ACM Conference on Applications, Technologies, Architectures, and Protocols", "SIGCOMM", "A*"),
        ("Internet Measurement Conference", "IMC", "A"),
        ("Annual Conference on Computer Science Logic", "CSL", "B"),
        ("IEEE Symposium on Logic in Computer Science", "LICS", "A*"),
        ("IEEE International Conference on Computer Communications", "INFOCOM", "A*"),
        ("IEEE International Conference on Image Processing", "ICIP", "B"),
        ("International Conference on Software Testing, Verification and Validation", "ICST", "A"),
        ("Advances in Neural Information Processing Systems (was NIPS)", "NeurIPS", "A*"),
        ("IEEE International Conference on Data Mining", "ICDM", "A*"),
    ]
    taken: dict[int, str] = {}
    for number, _, acronym, _ in venues.place_ranks(rows, [{"name": n} for n in series], found, capitals):
        if number >= 0:
            taken.setdefault(number, acronym)
    assert taken == {0: "IMC", 1: "LICS", 2: "INFOCOM", 3: "ICIP", 5: "NeurIPS"}


def test_topics_are_whole_phrases():
    text = "Neural resource machine translation between Indian languages"
    query = Query("", text)
    gain = {"neural resource": 6.0, "resource machine": 7.0, "machine translation": 9.0, "translation": 5.0}
    assert index._whole("machine translation", gain, query.phrases) == "neural resource machine translation"
    assert index._whole("indian language", {"indian language": 4.0}, query.phrases) == "indian language"
    assert readable("resource machine", fold("A low-resource machine translation system")) == "low-resource machine"
    assert (
        readable("adr reporting", fold("Drug reactions (ADRs) reporting, and why ADR reporting is low"))
        == "adr reporting"
    )
    assert readable("memory", fold("Partition memories in Urdu")) == "memories"


def test_fees():
    rates = {"USD": 1.0, "EUR": 0.8}
    assert venues._money("1000 EUR", rates) == ("1,000 EUR", 1250.0)
    assert venues._money("900 EUR; 1000 USD", rates) == ("1,000 USD", 1000.0)
    assert venues._money("5000 XYZ", rates) == ("5,000 XYZ", None)
    assert venues._money("", rates) == ("", None)


def test_abstract_text():
    assert learn.abstract_text('{"b": [1], "a": [0, 2]}') == "a b a"
    assert learn.abstract_text(None) == ""


def test_topics_stop_at_punctuation(home):
    text = "Clean fly ash (compressive strength, concrete) with recycled aggregate. Curing"
    topics = ask(home, text)["results"][0]["topics"]
    assert "fly ash" in topics
    assert "strength concrete" not in Query("", text).phrases
    assert not any(set("(),.") & set(t) for t in topics)


def test_plain_research_words_are_not_topics(home):
    answer = ask(home, "We compared compressive strength of fly ash concrete with recycled aggregate under curing")
    assert all("compared" not in r["topics"] for r in answer["results"])
    assert "fly ash" in " ".join(answer["results"][0]["topics"])


def test_searches_at_the_same_moment_do_not_mix(home):
    """One database connection serves every worker thread."""
    index = Finder(home).index()
    turns = [n % len(VENUES) for n in range(20000)]
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(lambda n: index.venue(n)["name"], turns))
    assert found == [VENUES[n]["name"] for n in turns]
