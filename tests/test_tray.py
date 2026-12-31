import json

import pytest

from tossup.board import Board
from tossup.core import Refused
from tossup.projects import git
from tossup.tray import AMBER, GREEN, RED, Operator, board_icon, reserve, resume, summary
from tossup.workers import Factory


def test_queue_and_independent_release(project, monkeypatch):
    projects, root = project
    c = projects.c
    c.servers.update(aux="other")
    other = root.parent / "other"
    other.mkdir()
    f = Factory(Board(c), {})
    op = Operator(f)
    monkeypatch.setattr(op, "background", lambda fn, key: fn())
    c.acquire("agent", root, {"device": ""})
    c.begin("agent", "app", "work", root)
    assert reserve(c, root, {"device": ""}) == "queued"
    op.open("other", other, "")
    assert c.acquire("late", root, {"device": ""}) == "queued"
    op.pump()
    with pytest.raises(Refused):
        c.release("agent")
    c.finish("agent", "app", "work")
    c.release("agent")
    op.pump()
    assert [r["phase"] for r in c.status()] == ["owned", "owned", "queued"]
    c.release("operator:device")
    assert c.acquire("late", root, {"device": ""}) == "owned"
    assert c.status()[0]["session"] == "operator:other"


def test_cancel_before_or_after_promotion(project):
    p, root = project
    c = p.c
    c.acquire("other", root, {"device": ""})
    reserve(c, root, {"device": ""})
    old = c.status(tickets=True)[1]
    c.cancel(old["session"], old["ticket"])
    c.release("other")
    with pytest.raises(Refused):
        resume(c, old)
    assert not c.status()
    reserve(c, root, {"device": ""})
    with pytest.raises(Refused):
        c.cancel(old["session"], old["ticket"])
    with pytest.raises(Refused):
        c.release(old["session"], expected=old["ticket"])
    current = c.status(tickets=True)[0]
    with pytest.raises(Refused):
        c.cancel(current["session"], current["ticket"])
    assert c.status()[0]["phase"] == "owned"


def test_atomic_temporary_companion(project):
    p, root = project
    c = p.c
    c.servers["cpu"] = "cpu"
    c.acquire("operator:device", root, {"device": ""})
    c.acquire("builder", root, {"cpu": ""})
    with pytest.raises(Refused):
        with c.operation("operator:device", "device", temporary=["cpu"]):
            pytest.fail("must not start")
    c.release("builder")
    with c.operation("operator:device", "device", temporary=["cpu"]):
        assert c.acquire("late", root, {"cpu": ""}) == "queued"
    assert c.acquire("late", root, {"cpu": ""}) == "owned"


def test_cancel_racing_preparation_and_failed_release(project):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    p, root = project
    c = p.c
    entered, finish = Event(), Event()

    class Device:
        def prepare(self, *args):
            entered.set()
            assert finish.wait(5)

        def release(self, *args):
            raise RuntimeError("unsaved edits")

    c.acquire("first", root, {"device": ""})
    reserve(c, root, {"device": ""})
    row = c.status(tickets=True)[1]
    c.release("first")
    c.apps["device"] = Device()
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(resume, c, row)
        assert entered.wait(5)
        with pytest.raises(Refused):
            c.cancel(row["session"], row["ticket"])
        finish.set()
        assert pending.result() == "owned"
    with pytest.raises(RuntimeError, match="unsaved"):
        c.release(row["session"])
    assert c.status()[0]["phase"] == "recovery"
    assert c.acquire("next", root, {"device": ""}) == "queued"


def test_factory_menu(project, monkeypatch):
    p, root = project
    cfg = dict(models={"example": dict(label="Example", agent="local", enabled=False)})
    path = root.parent / "settings.json"
    path.write_text(json.dumps(cfg))
    f = Factory(Board(p.c), cfg)
    op = Operator(f)
    monkeypatch.setattr(op, "background", lambda fn, key: fn())
    items = {item.text: item for item in op.items(None, None)}
    assert items["lab"].default
    items["Resume factory"](None)
    assert not f.paused
    f.active.add("run")
    assert "Pause factory · 1 working" in [item.text for item in op.items(None, None)]
    _, models, _ = items["More"].submenu
    [model] = models.submenu
    model(None)
    assert model.checked and json.loads(path.read_text()) == cfg
    assert not cfg["models"]["example"]["enabled"]


def test_project_boards_and_session_controls(project, monkeypatch):
    import ctypes

    p, root = project
    path = root.parent / "second"
    git(root, "clone", str(root), str(path))
    p.register("Second & one", path)
    c = p.c
    op = Operator(Factory(Board(c), {}))
    monkeypatch.setattr(op, "background", lambda fn: fn())
    opened = []
    assert c.acquire("owner", root, {"device": ""}) == "owned"
    assert c.acquire("waiting", root, {"device": ""}) == "queued"
    items = {i.text: i for i in op.items(opened.append, None)}
    items["Second && one"](None)  # Windows shows one &.
    items["lab"](None)
    assert opened == ["Second & one", "lab"]
    owner, waiting = items["device: in use by main"], items["device: waiting, main"]
    cancel, _ = waiting.submenu
    cancel(None)
    assert c.acquire("waiting", root, {"device": ""}) == "queued"
    with pytest.raises(Refused):
        cancel(None)
    _, recover = owner.submenu
    asked = []
    monkeypatch.setattr(
        ctypes.windll.user32, "MessageBoxW", lambda _, text, *rest: asked.append(text) or 7
    )
    recover(None)
    assert asked[0].startswith("Recover device?\nReserved by main\n")
    assert len(c.status()) == 2
    monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda *args: 6)
    recover(None)
    assert [r["session"] for r in c.status()] == ["waiting"]
    assert c.acquire("waiting", root, {"device": ""}) == "owned"
    c.release("waiting")
    c.acquire("owner", root, {"device": ""})
    with pytest.raises(Refused):
        recover(None)
    assert c.status()[0]["session"] == "owner"


def test_menu_projects(project, monkeypatch):
    p, root = project
    b = Board(p.c)
    op = Operator(Factory(b, {}))
    monkeypatch.setattr(op, "background", lambda fn, key=None: fn())
    opened = []
    menu = lambda: {i.text: i for i in op.items(opened.append, None)}
    bold = lambda: [i.text for i in menu().values() if i.default]
    path = root.parent / "second"
    git(root, "clone", str(root), str(path))
    p.register("second", path)
    names = [r["name"] for r in p.list()]
    assert bold() == [names[0]]
    op.last = names[1]
    assert bold() == [names[1]]
    # The same tasks as the board's Needs you row.
    tasks = [b.add("lab", str(i)) for i in range(5)]
    with p.c.transaction() as db:
        for task, stage in zip(tasks, ("Needs you", "Review", "Stuck", "Working")):
            db.execute("UPDATE tasks SET stage=? WHERE id=?", (stage, task))
    assert "lab · 3 need you" in menu()
    with p.c.transaction() as db:
        for _ in range(2):
            db.execute("INSERT INTO permissions(run,task,request) VALUES('r',?,'{}')", (tasks[3],))
    assert "lab · 4 need you" in menu()
    # An archived project moves under More, where its board still opens.
    more = lambda: {i.text: i for i in menu()["More"].submenu.items[-1].submenu}
    more()["Archive second"](None)
    assert "second" not in menu()
    more()["Open second"](None)
    assert opened == ["second"]
    op.last = "second"
    assert bold() == [""]
    more()["Restore second"](None)
    assert "second" in menu()


def test_menu_without_projects(tmp_path):
    from tossup.core import Coordinator

    op = Operator(Factory(Board(Coordinator(tmp_path / "db", {})), {}))
    first, *rest = op.items(None, None)
    assert first.text == "Register a project…" and first.default
    assert "Reserve an app…" not in [i.text for i in rest]


def test_menu_reservations(project):
    p, root = project
    c = p.c
    c.servers.update(aux="other")
    task = Board(c).add("lab", "Fix & <a>\nlight")
    with c.transaction() as db:
        db.execute("UPDATE tasks SET run='worker' WHERE id=?", (task,))
    op = Operator(Factory(Board(c), {}))
    shown = lambda: [i.text for i in op.items(None, None) if ": " in i.text]
    c.acquire("worker", root, {"device": ""})
    reserve(c, root, {"device": ""})
    reserve(c, root, {"other": ""})
    assert shown() == [
        "device: in use by Fix && <a> light",
        "device: waiting, you",
        "other: ready for you",
    ]
    with pytest.raises(RuntimeError):
        with c.operation("operator:other", "other"):
            raise RuntimeError("lost")
    assert shown()[0] == "other: needs recovery"
    with c.transaction() as db:
        db.execute("INSERT INTO requests VALUES('merge-5',?,'{}','merging','5','t')", (str(root),))
    assert shown()[-1] == "Merging: main"


def test_icon_dot(project):
    p, root = project
    c, want = p.c, {"device": ""}
    b = Board(c)
    f = Factory(b, {})
    op = Operator(f)
    assert op.dot() is None
    c.acquire("agent", root, want)
    assert op.dot() == GREEN
    c.acquire("next", root, want)
    c.release("agent")
    assert op.dot() is None  # Only a request is left.
    c.release("next")
    f.active.add("run")
    assert op.dot() == GREEN
    f.active.clear()
    task = b.add("lab", "Build")
    assert op.dot() is None
    with c.transaction() as db:
        db.execute("INSERT INTO permissions(run,task,request) VALUES('r',?,'{}')", (task,))
    assert op.dot() == AMBER
    with c.transaction() as db:
        db.execute("DELETE FROM permissions")
        db.execute("UPDATE tasks SET stage='Review' WHERE id=?", (task,))
    assert op.dot() == AMBER
    c.acquire("next", root, want)
    assert op.dot() == AMBER
    with pytest.raises(RuntimeError):
        with c.operation("next", "device"):
            raise RuntimeError("lost")
    assert op.dot() == RED


def test_icon_image():
    from PIL import ImageColor

    plain, dotted = board_icon(), board_icon(RED)
    center, gap = (13, 50), (29, 50)  # The gap crosses the logo's stem.
    assert plain.getpixel(center)[3] == 0 and plain.getpixel(gap)[3] == 255
    assert dotted.getpixel(center) == (*ImageColor.getrgb(RED), 255)
    assert dotted.getpixel(gap)[3] < 10


def test_factory_and_task_notifications(project):
    b = Board(project[0].c)
    f = Factory(b, {})
    op = Operator(f)
    first, second = b.add("lab", "First"), b.add("lab", "Second")
    assert op.changes() == op.changes() == []
    f.paused = False
    assert op.changes() == ["Factory resumed"]
    f.paused = True
    assert op.changes() == ["Factory paused"]

    def move(*stages, task=first):
        for stage in stages:
            with b.c.transaction() as db:
                db.execute("UPDATE tasks SET stage=? WHERE id=?", (stage, task))
        return op.changes()

    assert move("Ready") == move("Backlog") == move("Ready") == []
    assert move("Working") == ["Started: First"]
    assert move("Backlog") == ["Returned to Backlog: First"]
    move("Working")
    assert move("Needs you") == ["Needs you: First"]
    assert move("Stuck") == ["Stuck: First"]
    move("Working")
    with b.c.transaction() as db:
        b.log(db, first, "factory", "Stopped ")
        b.log(db, first, "factory", "Reserved device")
    assert move("Stuck") == ["Stopped: First"]
    move("Working")
    assert move("Review") == ["Ready for review: First"]
    assert move("Merging") == []
    assert move("Review") == ["Not merged: First"]
    assert move("Merging") == []
    assert move("Done") == ["Merged: First"]
    # What needs the operator comes first.
    f.paused = False
    with b.c.transaction() as db:
        db.execute("INSERT INTO permissions(run,task,request) VALUES('r',?,'{}')", (second,))
    assert move("Working", task=second) == [
        "Permission needed: Second",
        "Factory resumed",
        "Started: Second",
    ]
    assert op.changes() == []


def test_reservation_notifications(project):
    p, root = project
    c = p.c
    b = Board(c)
    op = Operator(Factory(b, {}))
    task = b.add("lab", "Build")
    with c.transaction() as db:
        db.execute("UPDATE tasks SET stage='Working',run='worker' WHERE id=?", (task,))
    assert op.changes() == []
    want = {"device": ""}
    c.acquire("agent", root, want)
    assert op.changes() == ["device: in use by main"]
    with c.operation("agent", "device"):
        assert op.changes() == []
    assert op.changes() == []
    c.acquire("worker", root, want)
    assert op.changes() == []
    c.release("agent")
    assert op.changes() == []  # The worker is about to take it.
    c.acquire("worker", root, want)
    reserve(c, root, want)
    assert op.changes() == ["device: in use by Build"]
    c.release("worker")
    resume(c, c.status(tickets=True)[0])
    assert op.changes() == ["device: ready for you"]
    c.release("operator:device")
    assert op.changes() == ["device: free"]
    # The same session again, between two looks.
    c.acquire("agent", root, want)
    op.changes()
    c.release("agent")
    c.acquire("agent", root, want)
    assert op.changes() == ["device: in use by main"]
    c.begin("agent", "app", "call", root, turn="1")
    assert op.changes() == []
    c.interrupted("agent", "", "2")
    assert op.changes() == ["device: needs recovery"]
    c.finish("agent", "app", "call")
    assert op.changes() == []
    with pytest.raises(RuntimeError):
        with c.operation("agent", "device"):
            raise RuntimeError("lost")
    assert op.changes() == ["device: needs recovery"]
    assert op.changes() == []


def test_menu_stays_light_without_the_theme_calls(monkeypatch):
    import ctypes

    from tossup.tray import match_windows

    class Theme:
        def __init__(self, name):
            pass

        def __getitem__(self, ordinal):
            raise AttributeError(ordinal)

    monkeypatch.setattr(ctypes, "WinDLL", Theme)
    monkeypatch.setattr(ctypes.windll.user32, "SetProcessDpiAwarenessContext", lambda _: 1)
    match_windows()


def test_notification_text():
    assert summary(["One"]) == ("One", "")
    assert summary(["One", "Two\nlines\x00", "Three"]) == ("One", "Two lines\nThree")
    first, rest = summary(["x" * 200] * 5)
    assert len(first) == 90 and [len(line) for line in rest.split("\n")] == [45] * 4
    _, rest = summary([f"Line {i}" for i in range(9)])
    assert rest == "Line 1\nLine 2\nLine 3\nand 5 more"
