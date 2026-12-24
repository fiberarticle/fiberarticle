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


@in_box
@in_world
async def test_the_box_has_maps_with_the_right_borders(world):
    await world.chat("x")
    look = (
        "import json; d=json.load(open('/maps/india-states.geojson'))['features']; print(len(d));"
        "flat=lambda c: [c] if isinstance(c[0], (int, float)) else [p for x in c for p in flat(x)];"
        "print(round(max(p[1] for f in d for p in flat(f['geometry']['coordinates'])), 1));"
        "north=[p for f in d if f['properties']['name']=='Ladakh' for p in flat(f['geometry']['coordinates'])];"
        "print(round(min(p[0] for p in north), 1), round(max(p[0] for p in north), 1))"
    )
    done = await sandbox.run(world.session, f'python3 -c "{look}"; grep -c geopandas /maps/README.txt', 30)
    # Up to 37 degrees north, and Ladakh from Gilgit to Aksai Chin.
    assert done.output.split() == ["36", "37.1", "72.5", "80.3", "1"], done.output
    await sandbox.discard(world.session)


def _picture(draw=lambda pen: None) -> bytes:
    import io

    from PIL import Image, ImageDraw

    page = Image.new("RGB", (900, 600), "white")
    draw(ImageDraw.Draw(page))
    out = io.BytesIO()
    page.save(out, "PNG")
    return out.getvalue()


@in_world
async def test_a_blank_picture_is_never_shown(world):
    ctx = await context(world)
    home = sandbox.workspace(world.session)
    home.mkdir(parents=True, exist_ok=True)
    (home / "blank.png").write_bytes(_picture())
    for step in (work.show_result(ctx, work.ShowResult(path="blank.png", title="Map")), work.look_at_picture(ctx, work.LookAt(path="blank.png"))):
        assert "is blank" in await refused(step)
    (home / "line.png").write_bytes(_picture(lambda pen: pen.line((300, 100, 600, 500), "red", 3)))
    seen = await work.look_at_picture(ctx, work.LookAt(path="line.png"))
    assert "from 33% to 67% of the width" in seen.text and "cut off" not in seen.text
    (home / "cut.png").write_bytes(_picture(lambda pen: pen.rectangle((500, 100, 950, 500), "blue")))
    assert "touching the right edge" in (await work.look_at_picture(ctx, work.LookAt(path="cut.png"))).text
    assert (await work.show_result(ctx, work.ShowResult(path="cut.png", title="Box"))).show["as"] == "picture"
    await sandbox.discard(world.session)


@in_box
@in_world
async def test_a_forgotten_figure_is_saved(world):
    await world.chat("x")
    draw = "import matplotlib.pyplot as p; p.plot([1, 2]); "
    for end, files in (("", ["figure-1.png"]), ("p.show()", ["figure-1.png"]), ("p.savefig('mine.png')", ["mine.png"])):
        done = await sandbox.run(world.session, f'cd /workspace && rm -f *.png && python3 -c "{draw}{end}"', 40)
        assert done.code == 0 and [f for f in done.changed if f.endswith("png")] == files, done.output
    # After a crash, or with nothing in it, there is no picture to be taken for a result.
    for wrong in ("import matplotlib.pyplot as p; p.plot([1, 2]); 1/0", "import matplotlib.pyplot as p; p.subplots(); p.savefig('a.png')"):
        done = await sandbox.run(world.session, f'rm -f *.png; python3 -c "{wrong}"', 40)
        assert done.code == 1 and not [f for f in done.changed if f.endswith("png")], done.output
    fine = "import matplotlib.pyplot as p; f, a = p.subplots(); a.text(.5, .5, 'hi'); f.savefig('b.png')"
    assert (await sandbox.run(world.session, f'python3 -c "{fine}"', 40)).code == 0
    await sandbox.discard(world.session)


@in_box
@in_world
async def test_small_slips_do_not_stop_the_work(world):
    ctx = await context(world)
    done = await work.run_command(ctx, work.RunCommand(command="echo fine", purpose="Draw " + "a very long label " * 20))
    assert "fine" in done.text and len(work.RunCommand(command="x", purpose="y" * 300).purpose) == 100
    broken = await work.run_command(ctx, work.RunCommand(command='python3 -c "print(\'a\')', purpose="Broken quotes"))
    assert broken.error and "write_file" in broken.text
    await sandbox.discard(world.session)
