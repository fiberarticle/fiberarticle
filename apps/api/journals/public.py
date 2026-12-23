"""The website (fiberarticle.com) calls the finder from the browser, but must
not get any nearer to the rest of the API, which trusts only the web app. So
this opens CORS for the finder's own paths and nothing else."""

from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

PREFIX = "/v1/journals/"
# The longest text allowed is 12,000 characters, four bytes each at worst.
MAX_BODY = 64_000


class PublicFinder:
    def __init__(self, app: ASGIApp, origins: list[str]) -> None:
        self.app = app
        self.open = CORSMiddleware(
            self._sized,
            allow_origins=origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Authorization"],
            expose_headers=["Retry-After"],
            max_age=86_400,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        mine = scope["type"] == "http" and scope["path"].startswith(PREFIX)
        await (self.open if mine else self.app)(scope, receive, send)

    async def _sized(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["method"] == "POST":
            length = dict(scope["headers"]).get(b"content-length", b"")
            if not length.isdigit() or int(length) > MAX_BODY:
                reply = JSONResponse({"detail": "That text is too long. Send the title and abstract only."}, 413)
                await reply(scope, receive, send)
                return
        await self.app(scope, receive, send)
