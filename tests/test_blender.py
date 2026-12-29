"""The Blender integration against a stand-in that answers as Blender's MCP add-on does."""

import json
import os
import socket
from pathlib import Path

import psutil
import pytest

from tossup.cli import load
from tossup.core import Refused

FAKE = '''
import json, socket, sys, time, types
port, scene = int(sys.argv[1]), sys.argv[2]
app = types.SimpleNamespace(
    handlers=types.SimpleNamespace(load_pre=[], load_post=[], save_post=[], persistent=lambda f: f))
data = types.SimpleNamespace(is_dirty=False, images=[])
def read(path):
    data.text = open(path, encoding="utf8").read()
    data.filepath, data.is_dirty = path, False
def call(name, path):
    for handler in getattr(app.handlers, name):
        handler(path, None)
def save(filepath=None):
    open(filepath or data.filepath, "w").write(data.text)
    data.is_dirty = data.is_dirty and bool(filepath)
    call("save_post", filepath or data.filepath)
    return {"FINISHED"}
def load(filepath):
    call("load_pre", filepath)
    read(filepath)
    call("load_post", filepath)
wm = types.SimpleNamespace(
    save_mainfile=save, save_copy=save, open_mainfile=load, revert_mainfile=lambda: load(data.filepath))
due = []
app.timers = types.SimpleNamespace(
    register=lambda fn, first_interval: due.append((time.monotonic() + first_interval, fn)))
sys.modules["bpy"] = types.SimpleNamespace(data=data, ops=types.SimpleNamespace(wm=wm), app=app)
read(scene)
server = socket.create_server(("127.0.0.1", port))
server.settimeout(0.05)
edit = ""  # Runs just before the next timer.
while True:
    for timer in [t for t in due if t[0] <= time.monotonic()]:
        due.remove(timer)
        exec(edit)
        edit = ""
        try:
            timer[1]()
        except Exception as error:
            print(error)  # Blender keeps running too.
    try:
        client, _ = server.accept()
    except TimeoutError:
        continue
    client.settimeout(None)
    request = b""
    while not request.endswith(b"\\0"):
        request += client.recv(65536)
    names = {}
    try:
        exec(json.loads(request[:-1])["code"], names)
        reply = dict(status="ok", result=names["result"])
    except Exception as error:
        reply = dict(status="error", message=repr(error))
    edit = names.get("before_timer", edit)
    try:
        client.sendall(json.dumps(reply).encode() + b"\\0")
    except OSError:
        pass  # Tossup stopped waiting.
    client.close()
'''


@pytest.fixture
def blender(tmp_path, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    (tmp_path / "fake.py").write_text(FAKE)
    exe = psutil.Process().exe()  # In a venv, sys.executable is only a launcher.
    options = dict(
        exe=exe, port=port, arguments=[str(tmp_path / "fake.py"), str(port)]
    )
    module = Path(__file__).parents[1] / "integrations/blender.py"
    app = {"module": str(module), "class": "Blender", "options": options}
    settings = dict(servers={"blender-mcp": "blender"}, apps={"blender": app})
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    root = tmp_path / "Acme"
    root.mkdir()
    for name in ("one.blend", "two.blend"):
        (root / name).write_text("first")

    def fresh():
        """Each step loads its own copy, as separate hooks and clients do."""
        c = load(tmp_path)
        # A Blender open on this computer has nothing to do with the test.
        monkeypatch.setattr(c.apps["blender"], "external", lambda *_, **__: False)
        return c

    yield fresh, root, port
    if p := fresh().apps["blender"].process():
        p.kill()
        p.wait(10)


def edit(c, code):
    """What an agent or the operator does inside Blender."""
    return c().apps["blender"].run(code + "\nresult=True")


def text(c):
    return c().apps["blender"].run("result=bpy.data.text")


def test_scene_is_opened_saved_and_handed_over(blender):
    c, root, _ = blender
    assert c().acquire("a", root, {"blender": "one.blend"}) == "owned"
    first = c().apps["blender"].process()
    c().begin("a", "blender-mcp", "1", root)
    edit(c, "bpy.data.text+=' edited'")
    with pytest.raises(Refused):
        c().release("a")
    c().finish("a", "blender-mcp", "1")
    assert c().acquire("b", root, {"blender": "two.blend"}) == "queued"
    c().release("a")
    assert (root / "one.blend").read_text() == "first edited"
    # The same Blender switches to the next scene.
    assert c().acquire("b", root, {"blender": "two.blend"}) == "owned"
    app = c().apps["blender"]
    assert app.process() == first
    assert app.run("result=bpy.data.filepath") == str(root / "two.blend")
    assert app.conflicts(root) == f"Blender has {root / 'two.blend'} open"
    assert not app.conflicts(root / "elsewhere")


def test_unsaved_work_is_never_replaced(blender):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    c().release("a")
    edit(c, "bpy.data.is_dirty=True")
    with pytest.raises(Refused, match="unsaved"):
        c().acquire("b", root, {"blender": "two.blend"})
    assert not c().status()


PAINT = "import types; bpy.data.images.append(types.SimpleNamespace(name='Bark',is_dirty=True,users={},source='FILE'))"


@pytest.mark.parametrize("users", (0, 1))
def test_painted_images_are_never_dropped(blender, users):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    edit(c, PAINT.format(users))
    with pytest.raises(Refused, match="images first: Bark"):
        c().release("a")
    assert c().status()[0]["phase"] == "owned"
    edit(c, "bpy.data.images[0].is_dirty=False")
    c().release("a")


@pytest.mark.parametrize(
    "change", ("bpy.data.is_dirty=True", PAINT.format(1), PAINT.format(0))
)
def test_edit_during_a_switch_is_kept(blender, change):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    c().release("a")
    edit(c, f"before_timer={change.replace('bpy.', '')!r}")
    with pytest.raises(Refused, match="unsaved work|images first"):
        c().acquire("b", root, {"blender": "two.blend"})
    assert c().apps["blender"].run("result=bpy.data.filepath") == str(
        root / "one.blend"
    )
    assert not c().status()


def test_scene_that_cannot_be_opened(blender):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    c().release("a")
    (root / "two.blend").write_bytes(b"\xff")
    with pytest.raises(Refused, match="could not open"):
        c().acquire("b", root, {"blender": "two.blend"})
    assert text(c) == "first" and not c().status()


def test_unknown_blender_blocks_only_a_new_reservation(blender):
    c, root, _ = blender

    def beside():
        fresh = c()
        fresh.apps["blender"].external = lambda *_, unknown=True: unknown
        return fresh

    with pytest.raises(Refused, match="another Blender"):
        beside().acquire("a", root, {"blender": "one.blend"})
    c().acquire("a", root, {"blender": "one.blend"})
    beside().begin("a", "blender-mcp", "1", root)
    beside().finish("a", "blender-mcp", "1")
    beside().release("a")


def test_blender_with_no_known_file_says_so(blender, monkeypatch):
    from types import SimpleNamespace

    import psutil

    c, root, _ = blender
    app = c().apps["blender"]
    monkeypatch.undo()
    # No window belongs to this process, so only its command line can name a file.
    other = SimpleNamespace(pid=-1, info={"name": "blender.exe"})
    args = ["blender.exe"]
    monkeypatch.setattr(psutil, "process_iter", lambda *_: [other])
    monkeypatch.setattr(
        psutil, "Process", lambda _: SimpleNamespace(cmdline=lambda: args)
    )
    assert "cannot tell which file" in app.conflicts(root)
    args.append(str(root / "one.blend"))
    assert app.conflicts(root) == f"Blender has {root / 'one.blend'} open"
    assert not app.conflicts(root / "elsewhere")


def test_file_changed_between_owners_is_loaded(blender):
    c, root, _ = blender
    one = root / "one.blend"
    c().acquire("a", root, {"blender": "one.blend"})
    c().release("a")
    one.write_text("newer")
    edit(c, "bpy.data.is_dirty=True")
    with pytest.raises(Refused, match="one.blend has changed on disk"):
        c().acquire("b", root, {"blender": "one.blend"})
    assert not c().status() and text(c) == "first"
    edit(c, "bpy.data.is_dirty=False")
    c().acquire("b", root, {"blender": "one.blend"})
    assert text(c) == "newer"
    c().release("b")
    assert one.read_text() == "newer"


@pytest.mark.parametrize("keep", ("save_mainfile", "revert_mainfile"))
def test_release_never_overwrites_a_newer_file(blender, keep):
    c, root, _ = blender
    one = root / "one.blend"
    c().acquire("a", root, {"blender": "one.blend"})
    edit(c, "bpy.data.text='mine'; bpy.ops.wm.save_mainfile()")
    c().release("a")  # The owner's own save is not an outside change.
    c().acquire("a", root, {"blender": "one.blend"})
    edit(c, "bpy.data.text='mine too'")
    one.write_text("theirs")
    # A saved copy says nothing about the scene itself.
    edit(c, f"bpy.ops.wm.save_copy({str(root / 'copy.blend')!r})")
    c().begin("a", "blender-mcp", "1", root)
    c().finish("a", "blender-mcp", "1")
    with pytest.raises(Refused, match="one.blend has changed on disk"):
        c().release("a")
    assert one.read_text() == "theirs" and c().status()[0]["phase"] == "owned"
    edit(c, f"bpy.ops.wm.{keep}()")
    c().release("a")
    assert one.read_text() == ("mine too" if keep == "save_mainfile" else "theirs")


def forget(c):
    """Leave Blender as an earlier Tossup did, with nothing recorded."""
    edit(
        c,
        "import sys; sys.modules.pop('tossup_scene',None); [h.clear() for h in (bpy.app.handlers.load_pre,bpy.app.handlers.load_post,bpy.app.handlers.save_post)]",
    )


def test_blender_without_a_record(blender):
    c, root, _ = blender
    one = root / "one.blend"
    c().acquire("a", root, {"blender": "one.blend"})
    c().release("a")
    one.write_text("newer")
    forget(c)
    c().acquire("a", root, {"blender": "one.blend"})
    assert text(c) == "newer"
    # Reserved before the update and released after it.
    one.write_text("newest")
    forget(c)
    with pytest.raises(Refused, match="one.blend may have changed on disk"):
        c().release("a")
    edit(c, "bpy.ops.wm.save_mainfile()")
    c().release("a")
    assert one.read_text() == "newer"


def test_adopting_asks_when_the_file_may_have_changed(blender):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    c().release("a")
    app = c().apps["blender"]
    pid = app.process().pid
    kept = app.state.read_text()
    forget(c)
    app.state.unlink()
    try:
        adopt = dict(targets={"blender": "one.blend"}, adopt_pid=pid)
        # Unchanged since Blender started, so Blender holds what is on disk.
        os.utime(root / "one.blend", (1, 1))
        assert c().acquire("operator", root, **adopt) == "owned"
        c().release("operator")
        forget(c)
        app.state.unlink()
        with pytest.raises(Refused, match="may have changed on disk"):
            c().acquire("operator", root, **adopt)
        assert not app.state.exists() and not c().status()
    finally:
        app.state.write_text(kept)
    edit(c, "bpy.ops.wm.save_mainfile()")
    app.state.unlink()
    assert c().acquire("operator", root, **adopt) == "owned"


def test_busy_blender_refuses_a_call_in_time(blender, monkeypatch):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    busy = c().apps["blender"]
    monkeypatch.setattr(type(busy), "read", 0.5)
    with pytest.raises(Refused, match="busy"):
        busy.run("import time; time.sleep(2)\nresult=True")
    with pytest.raises(Refused, match="busy"):
        busy.verify(root, "one.blend")
    # The save waits for it.
    busy.release(root, "one.blend")


def test_a_record_of_a_closed_blender(blender):
    """Windows can give its process ID to another program."""
    app = blender[0]().apps["blender"]
    app.state.write_text(json.dumps([os.getpid(), 1.0]))
    assert app.process() is None


def test_wrong_scene_or_process_is_refused(blender):
    c, root, port = blender
    for target in ("missing.blend", "../fake.py", "../outside.blend"):
        with pytest.raises(Refused, match="existing .blend"):
            c().acquire("a", root, {"blender": target})
    with socket.create_server(("127.0.0.1", port)):
        with pytest.raises(Refused, match="Another program"):
            c().acquire("a", root, {"blender": "one.blend"})
    c().acquire("a", root, {"blender": "one.blend"})
    edit(c, "bpy.data.filepath='elsewhere'")
    with pytest.raises(Refused, match="does not have this scene"):
        c().begin("a", "blender-mcp", "1", root)
