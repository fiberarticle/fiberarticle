"""Where the agent's code runs: a locked box for each chat.

The box is made fresh for every command with bubblewrap. Inside there is a
small Linux with Python and Node, and one folder that stays: the chat's
workspace, /work. It cannot see this server's files, its other programs, its
settings or its network. The only way out is a door in the box that lets
package managers reach the public registries of Python and Node, nothing else.

If the box cannot be made on this machine, no code runs at all. There is no
way to run it outside.
"""

import asyncio
import logging
import os
import re
import shutil
import signal
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from config import get_settings
from util.memory import spare, used
from util.safe_http import is_public_ip, public_ips

logger = logging.getLogger("fiberarticle.sandbox")

MB = 1024 * 1024
# At most, and never more than the machine has free (util/memory.py).
MEMORY = 2 * 1024 * MB
_LEAST_MEMORY = 150 * MB
SPACE = 1024 * MB
_ONE_FILE = 500 * MB
_PROGRAMS = 200
_AT_ONCE = 2
_KEPT_OUTPUT = 200_000

# Only where packages come from.
_DOORS = {
    "pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "registry.yarnpkg.com",
}

_turns = asyncio.Semaphore(_AT_ONCE)
_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
_works: bool | None = None


class Outside(Exception):
    """A path that leaves the workspace."""


@dataclass
class Done:
    code: int | None
    output: str
    # Why it was stopped, in plain words, or None.
    stopped: str | None = None
    changed: list[str] = field(default_factory=list)


# --------------------------------------------------------------- the workspace


def workspace(session_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f-]{36}", session_id):
        raise Outside(session_id)
    home = Path(get_settings().files_dir)
    home = home if home.is_absolute() else Path(__file__).resolve().parent.parent / home
    return home / "work" / session_id


def inside(session_id: str, path: str) -> Path:
    """The real place of a path in the workspace. Code in the box can leave
    links there that point at this server, so no link is ever followed."""
    home = workspace(session_id)
    # Models like to say /workspace/ for it.
    rest = re.sub(r"^/work(space)?(/|$)", "", path.strip().replace("\\", "/"))
    parts = [p for p in rest.split("/") if p not in ("", ".")]
    if rest.startswith("/") or ".." in parts or "\x00" in path:
        raise Outside(path)
    place = home
    for part in parts:
        place = place / part
        if place.is_symlink():
            raise Outside(path)
    return place


def read_bytes(session_id: str, path: str, limit: int) -> bytes:
    place = inside(session_id, path)
    handle = os.open(place, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(handle, "rb") as f:
        if not place.is_file():
            raise FileNotFoundError(path)
        return f.read(limit)


def write_text(session_id: str, path: str, text: str) -> None:
    place = inside(session_id, path)
    place.parent.mkdir(parents=True, exist_ok=True)
    inside(session_id, path)
    handle = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
        f.write(text)


_SKIP = {".home", "node_modules", "__pycache__", ".git", ".cache", ".venv", "venv"}


def listing(session_id: str, everything: bool = False) -> dict[str, tuple[int, int]]:
    """Files by path, with size and time of change. Installed packages and
    caches are left out unless asked for."""
    home, found = workspace(session_id), {}
    for folder, folders, names in os.walk(home, followlinks=False):
        if not everything:
            folders[:] = sorted(f for f in folders if f not in _SKIP)
        for name in sorted(names):
            place = Path(folder) / name
            try:
                facts = place.lstat()
            except OSError:
                continue
            if place.is_symlink() or not place.is_file():
                continue
            found[str(place.relative_to(home))] = (facts.st_size, facts.st_mtime_ns)
            if len(found) >= 200_000:
                return found
    return found


def lock(session_id: str) -> asyncio.Lock:
    """The box and our own reading and writing never touch a workspace at the
    same time."""
    return _locks[session_id]


async def copy(source: str, target: str) -> None:
    """Give another chat a workspace with the same files."""
    home = workspace(source)
    if not home.exists():
        return
    async with lock(source):
        try:
            await asyncio.to_thread(shutil.copytree, home, workspace(target), symlinks=True, dirs_exist_ok=True)
        except shutil.Error:
            # Sockets and pipes that programs left behind cannot be copied, and
            # are of no use to anyone. Everything else was.
            pass


def taken(session_id: str) -> int:
    """How much disk a workspace uses."""
    return _space(workspace(session_id))


async def discard(session_id: str) -> None:
    await asyncio.to_thread(shutil.rmtree, workspace(session_id), ignore_errors=True)
    _locks.pop(session_id, None)


# --------------------------------------------------------------------- the door


async def _door(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """A tiny proxy: CONNECT to a package registry, and nothing else."""
    other = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 20)
        asked = re.match(rb"CONNECT ([\w.-]+):443 HTTP/1\.[01]\r\n", head)
        host = asked.group(1).decode().lower() if asked else ""
        if host not in _DOORS:
            writer.write(b"HTTP/1.1 403 Only package registries can be reached from here\r\n\r\n")
            return
        proxy = get_settings().sandbox_proxy
        if proxy:
            there, other = await asyncio.open_connection(*_host_port(proxy))
            other.write(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
            answer = await asyncio.wait_for(there.readuntil(b"\r\n\r\n"), 20)
            if b" 200" not in answer.split(b"\r\n", 1)[0]:
                raise OSError("proxy refused")
        else:
            address = next(ip for ip in await public_ips(host, 443) if is_public_ip(ip))
            there, other = await asyncio.wait_for(asyncio.open_connection(address, 443), 20)
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n")

        async def carry(a: asyncio.StreamReader, b: asyncio.StreamWriter) -> None:
            while data := await a.read(65536):
                b.write(data)
                await b.drain()
            b.close()

        await asyncio.gather(carry(reader, other), carry(there, writer))
    except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
        pass
    finally:
        for end in (writer, other):
            if end is not None:
                end.close()


def _host_port(url: str) -> tuple[str, int]:
    host, _, port = url.split("//", 1)[-1].rstrip("/").rpartition(":")
    return host, int(port)


# Runs inside the box before the command: the programs there know only
# 127.0.0.1:3128, and this carries it to the door.
_INSIDE = r"""
import os, socket, sys, threading
def carry(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d: break
            b.sendall(d)
    except OSError: pass
    for s in (a, b):
        try: s.shutdown(socket.SHUT_RDWR)
        except OSError: pass
def serve(l):
    while True:
        a, _ = l.accept()
        b = socket.socket(socket.AF_UNIX)
        try: b.connect("/door/s")
        except OSError: a.close(); continue
        for x, y in ((a, b), (b, a)): threading.Thread(target=carry, args=(x, y), daemon=True).start()
l = socket.socket(); l.bind(("127.0.0.1", 3128)); l.listen(64)
if os.fork() == 0:
    for fd in (0, 1, 2):
        os.dup2(os.open("/dev/null", os.O_RDWR), fd)
    serve(l)
l.close()
import resource
def cap(what, most):
    resource.setrlimit(what, (most, most))
cap(resource.RLIMIT_NPROC, PROGRAMS); cap(resource.RLIMIT_FSIZE, ONE_FILE); cap(resource.RLIMIT_CORE, 0)
try: open("/proc/self/oom_score_adj", "w").write("1000")
except OSError: pass
os.execv("/bin/bash", ["bash", "-o", "pipefail", "-c", sys.argv[1]])
"""


# ---------------------------------------------------------------------- the box


def _tools() -> tuple[str, str]:
    settings = get_settings()
    return tuple(p if p and Path(p, "bin").is_dir() else "" for p in (settings.sandbox_python, settings.sandbox_node))


def _box(work: Path, door: Path) -> list[str]:
    settings = get_settings()
    args = [
        "bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session",
        "--cap-drop", "ALL", "--uid", "1000", "--gid", "1000", "--hostname", "box", "--clearenv",
        "--proc", "/proc", "--dev", "/dev", "--size", str(512 * MB), "--tmpfs", "/tmp",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/sbin", "/sbin",
    ]
    if Path("/usr/lib64").exists():
        args += ["--symlink", "usr/lib64", "/lib64"]
    for shared in ("/etc/fonts", "/etc/alternatives", "/etc/ld.so.cache", "/etc/ssl/certs", "/etc/mime.types"):
        if Path(shared).exists():
            args += ["--ro-bind", shared, shared]
    path = ["/usr/local/bin", "/usr/bin", "/bin"]
    for tools in filter(None, _tools()):
        args += ["--ro-bind", tools, tools]
        path.insert(0, f"{tools}/bin")
    here = Path(__file__).resolve().parent
    args += ["--ro-bind", str(here / "maps"), "/maps", "--ro-bind", str(here / "box"), "/box"]
    certificates = settings.sandbox_certificates
    if certificates:
        args += ["--ro-bind", certificates, "/certificates.crt"]
    args += [
        "--dir", "/door", "--bind", str(door), "/door/s",
        "--bind", str(work), "/work", "--symlink", "work", "/workspace", "--chdir", "/work",
    ]
    door_url = "http://127.0.0.1:3128"
    for name, value in {
        "PATH": ":".join(["/work/.home/bin", "/work/.home/node/bin", *path]),
        "HOME": "/work/.home", "LANG": "C.UTF-8", "TERM": "dumb", "MPLBACKEND": "module://figures", "MPLCONFIGDIR": "/tmp/mpl",
        "PYTHONPATH": "/box:/work/.home/python", "PIP_TARGET": "/work/.home/python", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_CACHE_DIR": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
        "npm_config_prefix": "/work/.home/node", "npm_config_cache": "/tmp/npm", "npm_config_update_notifier": "false",
        "npm_config_fund": "false", "npm_config_audit": "false",
        "HTTPS_PROXY": door_url, "https_proxy": door_url, "HTTP_PROXY": door_url, "http_proxy": door_url,
        "NO_PROXY": "localhost,127.0.0.1", "OPENBLAS_NUM_THREADS": "2", "OMP_NUM_THREADS": "2",
        **({"SSL_CERT_FILE": "/certificates.crt", "PIP_CERT": "/certificates.crt", "NODE_EXTRA_CA_CERTS": "/certificates.crt"} if certificates else {}),
    }.items():
        args += ["--setenv", name, value]
    return args


def _family(root: int) -> list[int]:
    """The process and everything it started."""
    children = defaultdict(list)
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                with open(f"/proc/{entry}/stat") as f:
                    children[int(f.read().rsplit(")", 1)[1].split()[1])].append(int(entry))
            except (OSError, IndexError, ValueError):
                continue
    found, look = [], [root]
    while look:
        pid = look.pop()
        found.append(pid)
        look += children[pid]
    return found


def _space(work: Path) -> int:
    total = 0
    for folder, _, names in os.walk(work, followlinks=False):
        for name in names:
            try:
                total += os.lstat(os.path.join(folder, name)).st_blocks * 512
            except OSError:
                continue
    return total


async def available() -> bool:
    """Whether boxes can be made here. Asked once."""
    global _works
    if _works is None:
        _works = False
        if shutil.which("bwrap") and os.path.isdir("/proc"):
            with tempfile.TemporaryDirectory() as spare:
                look = "id -u; [ -e /home ] || [ -e /root ] || [ -e /etc/passwd ] || echo closed"
                done = await _run(Path(spare), look, 20)
            _works = done.code == 0 and done.output == "1000\nclosed\n"
            if not _works:
                logger.warning("no code will run, the box could not be made: %s", done.output[-400:])
        else:
            logger.warning("no code will run: bubblewrap is not installed")
    return _works


async def run(session_id: str, command: str, seconds: int, tell=None) -> Done:
    work = workspace(session_id)
    async with lock(session_id):
        (work / ".home").mkdir(parents=True, exist_ok=True)
        before = await asyncio.to_thread(listing, session_id)
        async with _turns:
            done = await _run(work, command, seconds, tell)
        after = await asyncio.to_thread(listing, session_id)
    done.changed = [p for p, facts in after.items() if before.get(p) != facts]
    return done


async def _run(work: Path, command: str, seconds: int, tell=None) -> Done:
    memory = spare(MEMORY)
    if memory < _LEAST_MEMORY:
        return Done(None, "", "The server is too busy to run code right now. Try again in a few minutes.")
    with tempfile.TemporaryDirectory(prefix="door-") as hall:
        door = Path(hall) / "s"
        server = await asyncio.start_unix_server(_door, str(door))
        os.chmod(door, 0o666)
        python = f"{_tools()[0]}/bin/python3" if _tools()[0] else "/usr/bin/python3"
        starter = _INSIDE.replace("PROGRAMS", str(_PROGRAMS)).replace("ONE_FILE", str(_ONE_FILE))
        try:
            process = await asyncio.create_subprocess_exec(
                *_box(work, door), python, "-I", "-c", starter, command,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                start_new_session=True, env={"PATH": "/usr/bin:/bin"},
            )
        except OSError as exc:
            server.close()
            return Done(None, str(exc), "The box could not be started.")
        stopped: str | None = None
        kept = bytearray()

        def kill(why: str) -> None:
            nonlocal stopped
            stopped = stopped or why
            for pid in reversed(_family(process.pid)):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

        async def listen() -> None:
            lines = 0
            while data := await process.stdout.read(65536):
                kept.extend(data)
                if len(kept) > 2 * _KEPT_OUTPUT:
                    # The beginning and the end say the most.
                    del kept[_KEPT_OUTPUT // 2 : -_KEPT_OUTPUT // 2]
                if tell is not None and data.count(b"\n"):
                    lines += data.count(b"\n")
                    last = data.decode("utf-8", "replace").strip().rsplit("\n", 1)[-1]
                    await tell(last[:160])

        async def watch() -> None:
            loop, tick = asyncio.get_running_loop(), 0
            end = loop.time() + seconds
            while process.returncode is None:
                await asyncio.sleep(0.4)
                tick += 1
                pids = await asyncio.to_thread(_family, process.pid)
                if loop.time() > end:
                    kill(f"Stopped after {seconds} seconds.")
                elif await asyncio.to_thread(used, pids) > memory:
                    kill(f"Stopped: it used more than {memory // MB} MB of memory, which is all there is.")
                elif tick % 5 == 0 and await asyncio.to_thread(_space, work) > SPACE:
                    kill("Stopped: the workspace is full (1 GB). Delete what is not needed.")

        guard = asyncio.create_task(watch())
        try:
            await listen()
            await process.wait()
        finally:
            if process.returncode is None:
                kill("Stopped.")
                await process.wait()
            guard.cancel()
            server.close()
        return Done(process.returncode, kept.decode("utf-8", "replace"), stopped)
