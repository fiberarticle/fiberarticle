"""Keeping an endpoint the public website calls usable: a cap per visitor and nothing that
identifies them kept longer than an hour."""

import hashlib
import secrets
import time
from collections import OrderedDict, deque

from fastapi import Request

_SALT = secrets.token_bytes(16)


def visitor(request: Request) -> str:
    """Caddy sits in front and adds the real address last; anything before it
    was sent by the client and proves nothing. Only a salted hash is kept."""
    forwarded = request.headers.get("x-forwarded-for", "")
    address = forwarded.rsplit(",", 1)[-1].strip() or (request.client.host if request.client else "")
    if ":" in address:  # one IPv6 customer owns a whole /64
        address = ":".join(address.split(":")[:4])
    return hashlib.sha256(_SALT + address.encode()).hexdigest()[:24]


class RateLimit:
    def __init__(self, rules: tuple[tuple[int, float], ...], remember: int = 20_000) -> None:
        self.rules = rules
        self.longest = max(seconds for _, seconds in rules)
        self.remember = remember
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def wait(self, who: str, now: float | None = None) -> int:
        """0 when the request may go on, else the seconds to wait."""
        now = time.monotonic() if now is None else now
        hits = self._hits.setdefault(who, deque())
        self._hits.move_to_end(who)
        while hits and now - hits[0] >= self.longest:
            hits.popleft()
        for most, seconds in self.rules:
            recent = [t for t in hits if now - t < seconds]
            if len(recent) >= most:
                return max(1, int(seconds - (now - recent[0])) + 1)
        hits.append(now)
        while len(self._hits) > self.remember:
            self._hits.popitem(last=False)
        return 0
