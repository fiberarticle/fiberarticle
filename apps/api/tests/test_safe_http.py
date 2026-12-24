"""An address a person types must never let our server reach something private."""

import asyncio
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpcore
import httpx
import pytest

from config import get_settings
from llm.client import ResolvedLlm
from util import safe_http

PRIVATE = [
    "127.0.0.1", "10.0.0.4", "172.16.9.9", "192.168.1.1", "169.254.169.254", "0.0.0.0",
    "100.64.0.1", "224.0.0.1", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1",
    "::ffff:10.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "::", "not an address",
]


@pytest.mark.parametrize("ip", PRIVATE)
def test_private_addresses_are_not_public(ip):
    assert not safe_http.is_public_ip(ip)


@pytest.mark.parametrize("ip", ["8.8.8.8", "140.82.121.4", "2606:4700:4700::1111"])
def test_public_addresses_are_public(ip):
    assert safe_http.is_public_ip(ip)


def _names(monkeypatch, *ips):
    async def lookup(self, host, port, **_):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", lookup)


@pytest.fixture
def inside():
    """A service on this machine that counts who reached it."""
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port, hits
    server.shutdown()


def _get(url):
    async def go():
        async with safe_http.public_client() as client:
            return await client.get(url)

    return asyncio.run(go())


def test_the_client_refuses_this_machine(inside):
    port, hits = inside
    for host in ("127.0.0.1", "localhost", "[::ffff:127.0.0.1]", "2130706433", "0x7f.1"):
        with pytest.raises(httpx.HTTPError):
            _get(f"http://{host}:{port}/")
    assert hits == []


def test_a_public_name_pointing_inside_is_refused(inside, monkeypatch):
    port, hits = inside
    _names(monkeypatch, "127.0.0.1")
    with pytest.raises(httpx.HTTPError):
        _get(f"http://looks-public.example:{port}/")
    _names(monkeypatch, "8.8.8.8", "127.0.0.1")
    with pytest.raises(httpx.HTTPError):
        _get(f"http://mixed.example:{port}/")
    assert hits == []


def test_a_typed_model_address_cannot_reach_inside(inside, monkeypatch):
    port, hits = inside
    llm = ResolvedLlm(
        model="openai/x", api_key="k", api_base=f"http://127.0.0.1:{port}/v1",
        mode="local", typed_address=True,
    )
    monkeypatch.setattr("llm.client._RETRY_DELAYS", (0, 0, 0))
    monkeypatch.setattr("llm.client.random.uniform", lambda *_: 0)
    with pytest.raises(Exception):
        asyncio.run(llm.complete([{"role": "user", "content": "hi"}]))
    assert hits == []


def test_what_people_are_told(monkeypatch):
    def told(url):
        return asyncio.run(safe_http.check_model_address(url))

    _names(monkeypatch, "10.1.2.3")
    assert "own computer" in told("https://inside.example/v1")
    _names(monkeypatch, "8.8.8.8")
    assert told("https://models.example.com/v1") is None
    assert "https://" in told("http://models.example.com/v1")
    assert "own computer" in told("http://localhost:11434/v1")
    assert "key box" in told("https://me:secret@models.example.com/v1")
    for wrong in (None, "", "models", "ftp://x/y", "https://", "http://[::1"):
        assert "full address" in told(wrong)


def test_a_private_copy_may_use_this_computer(monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_private_model_addresses", True)
    assert asyncio.run(safe_http.check_model_address("http://localhost:11434/v1")) is None


def test_lookup_failure_is_not_a_private_address(monkeypatch):
    async def fail(self, *_, **__):
        raise socket.gaierror()

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", fail)
    with pytest.raises(httpcore.ConnectError) as caught:
        asyncio.run(safe_http.public_ips("nowhere.example", 443))
    assert not isinstance(caught.value, safe_http.PrivateAddress)
