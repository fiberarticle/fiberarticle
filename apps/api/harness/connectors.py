"""Outside services the user signs in to, over the Model Context Protocol.

Only servers run by the company itself are offered. The user signs in on the
company's own page (OAuth 2.1 with PKCE); what we get back is stored encrypted
like model keys and can be removed with one click. What a service returns is
information for the model, never an instruction, and anything that changes
something there is asked first, every time (harness/tools/outside.py).
"""

import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx

from config import get_settings
from db import execute, fetch_all, fetch_one, jsonb
from security import decrypt_secret, encrypt_secret
from util.safe_http import allows_private, public_client

_VERSION = "2025-11-25"
_SIGN_IN_MINUTES = 15
_LARGEST = 8 * 1024 * 1024


@dataclass(frozen=True)
class Service:
    title: str
    url: str
    about: str
    # Said on the page before the user signs in.
    note: str = ""


CATALOG: dict[str, Service] = {
    "notion": Service("Notion", "https://mcp.notion.com/mcp", "Read and write your Notion pages and databases"),
    "consensus": Service(
        "Consensus", "https://mcp.consensus.app/mcp", "Search research papers with Consensus",
        "Your own Consensus plan and its limits apply.",
    ),
    "scite": Service(
        "Scite", "https://api.scite.ai/mcp", "See whether later papers support or contradict a finding",
        "Needs a Scite account with access to this feature.",
    ),
}


class ConnectorError(Exception):
    """The text is for the user, and for the model."""


class SignInNeeded(ConnectorError):
    pass


_locks: dict[tuple[str, str], asyncio.Lock] = defaultdict(asyncio.Lock)
# Open sessions with a server: (user, service) -> (session id, version, until).
_sessions: dict[tuple[str, str], tuple[str | None, str, float]] = {}


def _client(**options) -> httpx.AsyncClient:
    options.setdefault("timeout", httpx.Timeout(90, connect=15))
    return httpx.AsyncClient(**options) if allows_private() else public_client(**options)


def _safe_url(url: object) -> str:
    text = str(url or "")
    parts = urlsplit(text)
    if parts.scheme != "https" and not (allows_private() and parts.scheme == "http"):
        raise ConnectorError("This service sent an address that is not safe to use.")
    return text


# ------------------------------------------------------------------ storage


async def _row(user_id: str, name: str) -> dict | None:
    return await fetch_one("SELECT * FROM connectors WHERE user_id = %s AND name = %s", user_id, name)


async def _secret(user_id: str, name: str) -> dict:
    row = await _row(user_id, name)
    return json.loads(decrypt_secret(row["secret"])) if row and row["secret"] else {}


async def _store(user_id: str, name: str, secret: dict, **values) -> None:
    await execute(
        """
        INSERT INTO connectors (user_id, name, secret) VALUES (%s, %s, %s)
        ON CONFLICT (user_id, name) DO UPDATE SET secret = EXCLUDED.secret, updated_at = now()
        """,
        user_id, name, encrypt_secret(json.dumps(secret)),
    )
    for column, value in values.items():
        assert column in ("status", "error", "tools", "instructions", "enabled")
        await execute(
            f"UPDATE connectors SET {column} = %s WHERE user_id = %s AND name = %s",
            jsonb(value) if column == "tools" else value, user_id, name,
        )


async def listing(user_id: str) -> list[dict]:
    rows = {r["name"]: r for r in await fetch_all("SELECT * FROM connectors WHERE user_id = %s", user_id)}
    out = []
    for name, service in CATALOG.items():
        row = rows.get(name)
        ready = bool(row) and row["status"] in ("ready", "expired")
        out.append(
            {
                "name": name, "title": service.title, "about": service.about, "note": service.note,
                "status": row["status"] if ready else "off", "enabled": bool(ready and row["enabled"]),
                "tools": [
                    {"name": t["name"], "title": t.get("title") or t["name"], "reads": t["reads"]} for t in row["tools"]
                ] if ready else [],
            }
        )
    return out


async def ready(user_id: str) -> list[dict]:
    """The services the agent may use now, with their tools."""
    rows = await fetch_all(
        "SELECT name, tools, instructions FROM connectors WHERE user_id = %s AND status = 'ready' AND enabled ORDER BY name",
        user_id,
    )
    return [r for r in rows if r["name"] in CATALOG]


async def switch(user_id: str, name: str, on: bool) -> None:
    await execute("UPDATE connectors SET enabled = %s WHERE user_id = %s AND name = %s", on, user_id, name)


async def remove(user_id: str, name: str) -> None:
    secret = await _secret(user_id, name)
    await execute("DELETE FROM connectors WHERE user_id = %s AND name = %s", user_id, name)
    _sessions.pop((user_id, name), None)
    if secret.get("revoke") and secret.get("refresh", secret.get("access")):
        try:
            async with _client(timeout=10) as client:
                await client.post(
                    secret["revoke"], data={"token": secret.get("refresh") or secret["access"], "client_id": secret["client_id"]}
                )
        except (httpx.HTTPError, OSError):
            # Our copy is gone either way.
            pass


# ------------------------------------------------------------------ sign-in


async def _get_json(client: httpx.AsyncClient, url: str) -> dict | None:
    try:
        got = await client.get(url, headers={"Accept": "application/json"})
        data = got.json() if got.status_code == 200 and len(got.content) < _LARGEST else None
    except (httpx.HTTPError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _well_known(url: str, kind: str) -> list[str]:
    parts = urlsplit(url)
    home, path = f"{parts.scheme}://{parts.netloc}", parts.path.rstrip("/")
    return [f"{home}/.well-known/{kind}{path}", *([f"{home}/.well-known/{kind}"] if path else [])]


async def _discover(client: httpx.AsyncClient, server: str) -> tuple[dict, dict]:
    """Where to sign in: what the server says about itself, and its sign-in
    server's own description."""
    asked = await client.post(server, json=_message("initialize", _HELLO, 1), headers=_ACCEPT)
    named = re.search(r'resource_metadata="([^"]+)"', asked.headers.get("www-authenticate", ""))
    places = ([_safe_url(named.group(1))] if named else []) + _well_known(server, "oauth-protected-resource")
    about: dict = {}
    for place in places:
        about = await _get_json(client, place) or {}
        if about.get("authorization_servers"):
            break
    issuer = _safe_url((about.get("authorization_servers") or [""])[0])
    for kind in ("oauth-authorization-server", "openid-configuration"):
        for place in _well_known(issuer, kind):
            found = await _get_json(client, place)
            if found and str(found.get("issuer", "")).rstrip("/") == issuer.rstrip("/"):
                return about, found
    raise ConnectorError("The sign-in page of this service could not be found. Try again later.")


def _callback() -> str:
    return get_settings().web_url.rstrip("/") + "/connect/callback"


async def begin(user_id: str, name: str) -> str:
    """The address of the service's own sign-in page."""
    service = CATALOG[name]
    try:
        async with _client(timeout=20) as client:
            about, auth = await _discover(client, service.url)
            if "S256" not in auth.get("code_challenge_methods_supported", []):
                raise ConnectorError("This service does not offer a safe enough sign-in.")
            if not auth.get("registration_endpoint"):
                raise ConnectorError("This service does not accept new apps right now.")
            methods = auth.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
            made = await client.post(
                _safe_url(auth["registration_endpoint"]),
                json={
                    "client_name": "Fiberarticle", "client_uri": get_settings().web_url, "redirect_uris": [_callback()],
                    "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                    "token_endpoint_auth_method": "none" if "none" in methods else "client_secret_post",
                },
            )
            if made.status_code not in (200, 201) or not made.json().get("client_id"):
                raise ConnectorError("This service did not accept our app. Tell us, and we will ask them.")
            known = made.json()
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ConnectorError(f"{service.title} did not answer. Try again in a moment.") from exc
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    resource = str(about.get("resource") or service.url)
    secret = {
        "issuer": auth["issuer"], "token": _safe_url(auth["token_endpoint"]), "revoke": auth.get("revocation_endpoint"),
        "client_id": known["client_id"], "client_secret": known.get("client_secret"), "resource": resource,
        "verifier": verifier, "state": state, "until": time.time() + _SIGN_IN_MINUTES * 60,
    }
    await _store(user_id, name, secret, status="signing_in", error=None, tools=[])
    ask = {
        "response_type": "code", "client_id": known["client_id"], "redirect_uri": _callback(), "state": state,
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
        "code_challenge_method": "S256", "resource": resource,
    }
    if about.get("scopes_supported"):
        ask["scope"] = " ".join(about["scopes_supported"])
    page = _safe_url(auth["authorization_endpoint"])
    return page + ("&" if "?" in page else "?") + urlencode(ask)


async def _tokens(secret: dict, form: dict) -> dict:
    async with _client(timeout=30) as client:
        got = await client.post(
            secret["token"],
            data={
                **form, "client_id": secret["client_id"], "resource": secret["resource"],
                **({"client_secret": secret["client_secret"]} if secret.get("client_secret") else {}),
            },
            headers={"Accept": "application/json"},
        )
    if got.status_code != 200 or not (data := got.json()).get("access_token"):
        raise SignInNeeded("The sign-in is no longer valid.")
    return {
        "access": data["access_token"], "refresh": data.get("refresh_token") or secret.get("refresh"),
        "expires": time.time() + int(data.get("expires_in") or 3600) - 60,
    }


async def finish(user_id: str, state: str, code: str, issuer: str | None) -> str:
    """The user came back from the service's page. Returns which one."""
    rows = await fetch_all("SELECT name FROM connectors WHERE user_id = %s AND status = 'signing_in'", user_id)
    for row in rows:
        name = row["name"]
        secret = await _secret(user_id, name)
        # The state belongs to this user's own row, so nobody else's sign-in
        # can be slipped in.
        if name in CATALOG and secrets.compare_digest(secret.get("state", ""), state) and state:
            break
    else:
        raise ConnectorError("This sign-in is not open any more. Start again.")
    if secret["until"] < time.time():
        raise ConnectorError("This sign-in took too long. Start again.")
    if issuer and issuer.rstrip("/") != secret["issuer"].rstrip("/"):
        raise ConnectorError("This answer did not come from the right place. Start again.")
    try:
        fresh = await _tokens(
            secret, {"grant_type": "authorization_code", "code": code, "redirect_uri": _callback(), "code_verifier": secret["verifier"]}
        )
    except (httpx.HTTPError, ValueError) as exc:
        raise ConnectorError(f"{CATALOG[name].title} did not answer. Start again.") from exc
    except SignInNeeded as exc:
        raise ConnectorError(f"{CATALOG[name].title} did not accept the sign-in. Start again.") from exc
    for used in ("verifier", "state", "until"):
        secret.pop(used, None)
    await _store(user_id, name, {**secret, **fresh}, status="signing_in")
    await refresh_tools(user_id, name)
    return name


async def _access(user_id: str, name: str, renew: bool = False) -> str:
    async with _locks[(user_id, name)]:
        secret = await _secret(user_id, name)
        if not secret.get("access"):
            raise SignInNeeded(f"{CATALOG[name].title} is not connected.")
        if not renew and secret["expires"] > time.time():
            return secret["access"]
        try:
            if not secret.get("refresh"):
                raise SignInNeeded("")
            fresh = await _tokens(secret, {"grant_type": "refresh_token", "refresh_token": secret["refresh"]})
        except SignInNeeded:
            await execute(
                "UPDATE connectors SET status = 'expired' WHERE user_id = %s AND name = %s", user_id, name
            )
            raise SignInNeeded(
                f"The sign-in to {CATALOG[name].title} has ended. The user must connect it again on the Connectors page."
            ) from None
        await _store(user_id, name, {**secret, **fresh})
        return fresh["access"]


# ----------------------------------------------------------------- the calls

_ACCEPT = {"Accept": "application/json, text/event-stream"}
_HELLO = {"protocolVersion": _VERSION, "capabilities": {}, "clientInfo": {"name": "Fiberarticle", "version": "1.0"}}


def _message(method: str, params: dict | None = None, number: int | None = None) -> dict:
    return {
        "jsonrpc": "2.0", **({"id": number} if number is not None else {}), "method": method,
        **({"params": params} if params is not None else {}),
    }


class _Lost(Exception):
    """The server forgot our session."""


async def _post(client: httpx.AsyncClient, url: str, token: str, session: tuple[str | None, str] | None, message: dict) -> tuple[dict, httpx.Headers]:
    headers = {**_ACCEPT, "Authorization": f"Bearer {token}"}
    if session:
        headers["MCP-Protocol-Version"] = session[1]
        if session[0]:
            headers["Mcp-Session-Id"] = session[0]
    async with client.stream("POST", url, json=message, headers=headers) as got:
        if got.status_code == 401:
            raise SignInNeeded("")
        if got.status_code == 404 and session and session[0]:
            raise _Lost
        if got.status_code == 429:
            raise ConnectorError("The service says it was asked too often. Wait a little, then try again.")
        if got.status_code >= 400:
            raise ConnectorError(f"The service answered with error {got.status_code}.")
        if "id" not in message:
            return {}, got.headers
        size, buffer = 0, b""
        streams = "text/event-stream" in got.headers.get("content-type", "")
        async for piece in got.aiter_bytes():
            size += len(piece)
            if size > _LARGEST:
                raise ConnectorError("The answer of the service is too large.")
            buffer += piece
            while streams and (cut := re.search(rb"\r?\n\r?\n", buffer)):
                event, buffer = buffer[: cut.start()], buffer[cut.end() :]
                data = b"\n".join(x[5:].strip() for x in event.splitlines() if x.startswith(b"data:"))
                # Progress and log lines come before the answer itself.
                if data and (found := _answer(data, message["id"])) is not None:
                    return found, got.headers
        found = _answer(buffer, message["id"])
        if found is None:
            raise ConnectorError("The service broke off before its answer was complete.")
        return found, got.headers


def _answer(data: bytes, number: int) -> dict | None:
    try:
        read = json.loads(data)
    except ValueError:
        return None
    for one in read if isinstance(read, list) else [read]:
        if isinstance(one, dict) and one.get("id") == number and ("result" in one or "error" in one):
            if "error" in one:
                raise ConnectorError(f"The service says: {str((one['error'] or {}).get('message'))[:600]}")
            return one["result"]
    return None


async def _call(user_id: str, name: str, method: str, params: dict) -> dict:
    url, key, renew = CATALOG[name].url, (user_id, name), False
    async with _client() as client:
        for _ in range(3):
            token = await _access(user_id, name, renew)
            renew = False
            try:
                kept = _sessions.get(key)
                if kept is None or kept[2] < time.time():
                    hello, headers = await _post(client, url, token, None, _message("initialize", _HELLO, 1))
                    session = (headers.get("mcp-session-id"), str(hello.get("protocolVersion") or _VERSION))
                    await _post(client, url, token, session, _message("notifications/initialized"))
                    _sessions[key] = (*session, time.time() + 900)
                    if hello.get("instructions"):
                        await execute(
                            "UPDATE connectors SET instructions = %s WHERE user_id = %s AND name = %s",
                            str(hello["instructions"])[:4000], user_id, name,
                        )
                    kept = _sessions[key]
                result, _headers = await _post(client, url, token, kept[:2], _message(method, params, 2))
                return result
            except SignInNeeded:
                renew = True
                _sessions.pop(key, None)
            except _Lost:
                _sessions.pop(key, None)
            except (httpx.HTTPError, OSError) as exc:
                _sessions.pop(key, None)
                raise ConnectorError(f"{CATALOG[name].title} did not answer.") from exc
    raise SignInNeeded(f"{CATALOG[name].title} did not accept the sign-in. Connect it again on the Connectors page.")


async def refresh_tools(user_id: str, name: str) -> None:
    tools, cursor = [], None
    for _ in range(10):
        page = await _call(user_id, name, "tools/list", {"cursor": cursor} if cursor else {})
        tools += page.get("tools") or []
        cursor = page.get("nextCursor")
        if not cursor:
            break
    kept = []
    for t in tools[:120]:
        notes = t.get("annotations") or {}
        kept.append(
            {
                "name": str(t.get("name"))[:120], "title": str(t.get("title") or notes.get("title") or t.get("name"))[:120],
                "about": " ".join(str(t.get("description") or "").split())[:6000], "schema": t.get("inputSchema") or {},
                # Only what the service itself calls read-only runs unasked.
                "reads": notes.get("readOnlyHint") is True,
            }
        )
    await _store(user_id, name, await _secret(user_id, name), status="ready", tools=kept, error=None)


async def use(user_id: str, name: str, tool: str, arguments: dict) -> tuple[str, bool]:
    """What the tool returned as text, and whether it failed."""
    result = await _call(user_id, name, "tools/call", {"name": tool, "arguments": arguments})
    lines = []
    for part in result.get("content") or []:
        kind = part.get("type")
        if kind == "text":
            lines.append(str(part.get("text") or ""))
        elif kind == "resource_link":
            lines.append(f"[{part.get('title') or part.get('name')}]({part.get('uri')})")
        elif kind == "resource":
            lines.append(str((part.get("resource") or {}).get("text") or "[a file that is not text]"))
        else:
            lines.append(f"[{kind}, not shown]")
    if not lines and result.get("structuredContent"):
        lines.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    return "\n".join(lines), bool(result.get("isError"))
