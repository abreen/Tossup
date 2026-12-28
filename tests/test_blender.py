"""The Blender integration against a stand-in that answers as Blender's MCP add-on does."""

import json
import socket
from pathlib import Path

import psutil
import pytest

from tossup.cli import load
from tossup.core import Refused

FAKE = '''
import json, socket, sys, types
port, scene = int(sys.argv[1]), sys.argv[2]
data = types.SimpleNamespace(filepath=scene, is_dirty=False, images=[])
def save():
    open(data.filepath, "a").write("saved ")
    data.is_dirty = False
    return {"FINISHED"}
def load(filepath):
    data.filepath = filepath
wm = types.SimpleNamespace(save_mainfile=save, open_mainfile=load)
timers = types.SimpleNamespace(register=lambda fn, first_interval: fn())
sys.modules["bpy"] = types.SimpleNamespace(
    data=data, ops=types.SimpleNamespace(wm=wm), app=types.SimpleNamespace(timers=timers))
server = socket.create_server(("127.0.0.1", port))
while True:
    client, _ = server.accept()
    request = b""
    while not request.endswith(b"\\0"):
        request += client.recv(65536)
    names = {}
    try:
        exec(json.loads(request[:-1])["code"], names)
        reply = dict(status="ok", result=names["result"])
    except Exception as error:
        reply = dict(status="error", message=repr(error))
    client.sendall(json.dumps(reply).encode() + b"\\0")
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
        (root / name).touch()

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


def test_scene_is_opened_saved_and_handed_over(blender):
    c, root, _ = blender
    assert c().acquire("a", root, {"blender": "one.blend"}) == "owned"
    first = c().apps["blender"].process()
    c().begin("a", "blender-mcp", "1", root)
    with pytest.raises(Refused):
        c().release("a")
    c().finish("a", "blender-mcp", "1")
    assert c().acquire("b", root, {"blender": "two.blend"}) == "queued"
    c().release("a")
    assert (root / "one.blend").read_text() == "saved "
    # The same Blender switches to the next scene.
    assert c().acquire("b", root, {"blender": "two.blend"}) == "owned"
    app = c().apps["blender"]
    assert app.process() == first
    assert app.run("result=bpy.data.filepath") == str(root / "two.blend")
    assert app.conflicts(root) and not app.conflicts(root / "elsewhere")


def test_unsaved_work_is_never_replaced(blender):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    c().release("a")
    c().apps["blender"].run("bpy.data.is_dirty=True\nresult=True")
    with pytest.raises(Refused, match="unsaved"):
        c().acquire("b", root, {"blender": "two.blend"})
    assert not c().status()


def test_painted_images_are_never_dropped(blender):
    c, root, _ = blender
    c().acquire("a", root, {"blender": "one.blend"})
    paint = "bpy.data.images.append(types.SimpleNamespace(name='Bark',is_dirty=True,users=1,source='FILE'))"
    c().apps["blender"].run("import types\n" + paint + "\nresult=True")
    with pytest.raises(Refused, match="images first: Bark"):
        c().release("a")
    assert c().status()[0]["phase"] == "owned"
    c().apps["blender"].run("bpy.data.images[0].is_dirty=False\nresult=True")
    c().release("a")


def test_wrong_scene_or_process_is_refused(blender):
    c, root, port = blender
    for target in ("missing.blend", "../fake.py", "../outside.blend"):
        with pytest.raises(Refused, match="existing .blend"):
            c().acquire("a", root, {"blender": target})
    with socket.create_server(("127.0.0.1", port)):
        with pytest.raises(Refused, match="Another program"):
            c().acquire("a", root, {"blender": "one.blend"})
    c().acquire("a", root, {"blender": "one.blend"})
    c().apps["blender"].run("bpy.data.filepath='elsewhere'\nresult=True")
    with pytest.raises(Refused, match="does not have this scene"):
        c().begin("a", "blender-mcp", "1", root)
