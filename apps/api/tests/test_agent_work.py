"""Making and running things, in a real box where one can be made."""

import asyncio
import os

import pytest

from harness import sandbox
from harness.tools import work
from harness.tools.base import ToolError
from tests.agent_kit import in_world, says
from tests.test_agent_routes import page, quiet, upload
from tests.test_agent_tools import context, refused

HAS_BOX = asyncio.run(sandbox.available())
in_box = pytest.mark.skipif(not HAS_BOX, reason="no bubblewrap here")


@in_world
async def test_files_are_written_changed_and_kept_inside(world):
    ctx = await context(world)
    await work.write_file(ctx, work.WriteFile(path="/work/app/a.txt", content="one\ntwo\ntwo"))
    changed = await work.change_file(ctx, work.ChangeFile(path="app/a.txt", find="one", text="1"))
    assert changed.show["added"] == 1 and "-one" in changed.text
    assert "2 times" in await refused(work.change_file(ctx, work.ChangeFile(path="app/a.txt", find="two", text="x")))
    assert "closest line is: two" in await refused(work.change_file(ctx, work.ChangeFile(path="app/a.txt", find="twoo", text="x")))
    assert "    2  two" in (await work.view_file(ctx, work.ViewFile(path="app/a.txt", from_line=2))).text
    for path in ("../x", "/etc/passwd", "a/../../x", "/work/../x"):
        assert "workspace" in await refused(work.write_file(ctx, work.WriteFile(path=path, content="x")))
    home = sandbox.workspace(world.session)
    os.symlink("/etc", home / "way-out")
    for path in ("way-out/passwd", "way-out"):
        assert "Nothing outside" in await refused(work.view_file(ctx, work.ViewFile(path=path)))
    await sandbox.discard(world.session)


@in_box
@in_world
async def test_code_runs_and_its_picture_is_seen(world):
    world.llm.sees = True
    draw = "import matplotlib.pyplot as p\np.plot([1,2]); p.savefig('c.png'); print(open('files/data.csv').read())"
    script = world.script(
        says("", ("write_file", {"path": "draw.py", "content": draw})),
        says("", ("run_command", {"command": "python3 draw.py", "purpose": "Draw it"})),
        says("", ("look_at_picture", {"path": "c.png"}), ("show_result", {"path": "c.png", "title": "Chart"})),
        says("Here."),
    )
    async with page(world) as client:
        file_id = await upload(client, "data.csv", b"a,b\n1,2 forty two")
        made = (await client.post("/sessions", json={"text": "draw", "file_ids": [file_id]})).json()
        await quiet(made["id"])
        ran = next(m["content"] for m in script.seen[2] if m["role"] == "tool" and "Finished" in m["content"])
        assert "forty two" in ran and "c.png" in ran
        looked = script.seen[3][-1]["content"]
        assert looked[0]["text"].startswith("[The pictures") and looked[2]["type"] == "image_url"
        base = f"/sessions/{made['id']}"
        picture = await client.get(f"{base}/work/c.png")
        assert picture.content[:4] == b"\x89PNG" and picture.headers["content-type"] == "image/png"
        assert {f["path"] for f in (await client.get(f"{base}/work")).json()} == {"draw.py", "c.png", "files/data.csv"}
        assert (await client.get(f"{base}/work.zip")).content[:2] == b"PK"
        for path in ("..%2F..%2Fx", "%2Fetc%2Fpasswd", "nothing.txt"):
            assert (await client.get(f"{base}/work/{path}")).status_code == 404
        await client.delete(base)
        assert not sandbox.workspace(made["id"]).exists()


@in_box
@in_world
async def test_the_box_is_closed(world):
    async def run(command, seconds=20):
        return await sandbox.run(world.session, command, seconds)

    await world.chat("x")
    os.environ["A_SECRET_OF_THE_SERVER"] = "tell-nobody"
    seen = await run("env; cat /proc/*/environ 2>/dev/null | tr '\\0' '\\n'; ls -a / /etc")
    assert "tell-nobody" not in seen.output and "DATABASE_URL" not in seen.output and "home" not in seen.output.split()
    assert "000" in (await run("curl -s -o /dev/null -w '%{http_code}' -m 4 https://example.com")).output
    assert (await run("curl -s -m 3 --noproxy '*' http://127.0.0.1:5432 || echo closed")).output == "closed\n"
    assert "Read-only" in (await run("touch /usr/x")).output
    slow = await run("sleep 20", 1)
    assert slow.stopped == "Stopped after 1 seconds."
    greedy = await run("python3 -c 'x=[bytearray(10**8) for _ in range(60)]'")
    assert greedy.code != 0 or greedy.stopped
    await sandbox.discard(world.session)


def test_without_the_box_nothing_runs(monkeypatch):
    monkeypatch.setattr(sandbox, "_works", None)
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: None)
    assert asyncio.run(sandbox.available()) is False
    monkeypatch.setattr(sandbox, "_works", None)


def test_paths():
    session = "11111111-2222-3333-4444-555555555555"
    for path in ("/work/a/./b", "/workspace/a/b", "a/b", "./a/b"):
        assert sandbox.inside(session, path).parts[-3:] == (session, "a", "b")
    for wrong in ("..", "/etc", "a\x00b", "//etc/passwd"):
        with pytest.raises(sandbox.Outside):
            sandbox.inside(session, wrong)
    with pytest.raises(sandbox.Outside):
        sandbox.workspace("../../etc")
    assert issubclass(ToolError, Exception)


def test_no_more_memory_than_there_is(monkeypatch, tmp_path):
    from util import memory

    free = tmp_path / "meminfo"
    free.write_text("MemTotal: 977000 kB\nMemAvailable: 430000 kB\nSwapFree: 0 kB\n")
    monkeypatch.setattr("builtins.open", lambda path, *a, _open=open, **k: _open(free if path == "/proc/meminfo" else path, *a, **k))
    assert memory.spare(2**31) == 430_000 * 1024 - 120 * memory.MB and memory.spare(1000) == 1000
    free.write_text("MemTotal: 977000 kB\nMemAvailable: 90000 kB\n")
    assert memory.spare(2**31) == 0
    assert "too busy" in asyncio.run(sandbox._run(tmp_path, "true", 5)).stopped
