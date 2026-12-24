"""A model on the user's own computer, reached through their browser.

Our server cannot call "localhost" on somebody's laptop, but the Fiberarticle
tab that is open there can. So a request for such a model is handed to that
tab, the tab asks the model, and the answer comes back piece by piece. To the
rest of the API it looks like any other HTTP call (BrowserTransport).

The tab only ever calls the address its own user saved, and only on that
computer (apps/web/components/model-bridge.tsx).
"""

import asyncio
import uuid
from collections import defaultdict
from urllib.parse import urlsplit

import httpx

NO_TAB = (
    "Your model runs on your own computer, and no Fiberarticle tab is open there. Open Fiberarticle on that "
    "computer and this goes on by itself."
)
_WAIT_FOR_TAB = 40
# A tab says at once that it has a request, and "still" while the model reads,
# which can take minutes on a laptop. Browsers slow the clocks of tabs in the
# background down to once a minute, so "still" may come late.
_HEARD = 12
_SILENCE = 150


class NoTab(httpx.ConnectError):
    def __init__(self) -> None:
        super().__init__(NO_TAB)


class Unreached(Exception):
    """The user's own model could not be asked. The text is for the user."""


class Tab(asyncio.Queue):
    def __init__(self, browser: str = "") -> None:
        super().__init__()
        self.browser = browser


class _Asked:
    def __init__(self, user_id: str, tab: Tab) -> None:
        self.user_id = user_id
        self.tab = tab
        self.news: asyncio.Queue = asyncio.Queue()

    async def next(self, seconds: float) -> tuple[str, object]:
        """What the tab sends next. One that went silent is taken for gone:
        the laptop sleeps, or its connection broke."""
        while True:
            try:
                kind, value = await asyncio.wait_for(self.news.get(), seconds)
            except TimeoutError:
                leave(self.user_id, self.tab)
                raise NoTab() from None
            seconds = _SILENCE
            if kind != "still":
                return kind, value


# The tabs of each user, the newest last, and the requests they are working on.
_tabs: dict[str, list[Tab]] = defaultdict(list)
_asked: dict[str, _Asked] = {}
_arrivals: dict[str, asyncio.Event] = defaultdict(asyncio.Event)
# What a tab said last when the model on its computer did not answer.
_problems: dict[str, str] = {}


def on_this_computer(url: str | None) -> bool:
    """Whether an address means "the computer I sit at"."""
    try:
        host = (urlsplit((url or "").strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "::1") or host.endswith(".localhost") or host.startswith("127.")


def is_open(user_id: str) -> bool:
    return bool(_tabs.get(user_id))


def problem(user_id: str) -> str | None:
    return _problems.get(user_id) if is_open(user_id) else NO_TAB


def join(user_id: str, browser: str = "") -> Tab:
    tab = Tab(browser)
    for old in list(_tabs[user_id]):
        # One browser has one tab at work. An older one is dead, even if its
        # connection does not know it yet.
        if browser and old.browser == browser:
            leave(user_id, old)
    _tabs[user_id].append(tab)
    _arrivals[user_id].set()
    return tab


def leave(user_id: str, tab: Tab) -> None:
    if tab in _tabs.get(user_id, []):
        _tabs[user_id].remove(tab)
    if not _tabs.get(user_id):
        _tabs.pop(user_id, None)
        _arrivals.pop(user_id, None)
        _problems.pop(user_id, None)
    for asked in _asked.values():
        if asked.tab is tab:
            asked.news.put_nowait(("error", NO_TAB))


def deliver(user_id: str, request_id: str, kind: str, value) -> bool:
    """What a tab sends back. False when nobody waits for it any more."""
    asked = _asked.get(request_id)
    if asked is None or asked.user_id != user_id:
        return False
    if kind == "error":
        _problems[user_id] = str(value)
    elif kind == "head":
        _problems.pop(user_id, None)
    asked.news.put_nowait((kind, value))
    return True


class _Answer(httpx.AsyncByteStream):
    def __init__(self, request_id: str, asked: _Asked) -> None:
        self._id, self._asked, self._over = request_id, asked, False

    async def __aiter__(self):
        while True:
            kind, value = await self._asked.next(_SILENCE)
            if kind == "data":
                yield value
            elif kind == "end":
                self._over = True
                return
            else:
                self._over = True
                raise NoTab() if value == NO_TAB else httpx.ReadError(str(value))

    async def aclose(self) -> None:
        if _asked.pop(self._id, None) is not None and not self._over:
            # Stopped here, so the laptop should stop computing too.
            self._asked.tab.put_nowait({"id": self._id, "cancel": True})


class BrowserTransport(httpx.AsyncBaseTransport):
    def __init__(self, user_id: str, wait: float = _WAIT_FOR_TAB) -> None:
        self._user_id, self._wait = user_id, wait

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = (await request.aread()).decode()
        if not is_open(self._user_id):
            arrival = _arrivals[self._user_id]
            arrival.clear()
            try:
                await asyncio.wait_for(arrival.wait(), self._wait)
            except TimeoutError:
                raise NoTab() from None
        tab = _tabs[self._user_id][-1]
        request_id, asked = uuid.uuid4().hex, _Asked(self._user_id, tab)
        _asked[request_id] = asked
        answer = _Answer(request_id, asked)
        tab.put_nowait({"id": request_id, "method": request.method, "url": str(request.url), "body": body})
        try:
            kind, value = await asked.next(_HEARD)
        except BaseException:
            await answer.aclose()
            raise
        if kind != "head":
            _asked.pop(request_id, None)
            raise NoTab() if value == NO_TAB else httpx.ConnectError(str(value))
        return httpx.Response(
            value["status"], headers={"content-type": value.get("type") or "application/json"}, stream=answer,
            request=request,
        )


def browser_client(user_id: str, wait: float = _WAIT_FOR_TAB) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=BrowserTransport(user_id, wait), timeout=None)
