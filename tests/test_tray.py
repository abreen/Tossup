import json

import pytest
from starlette.testclient import TestClient

from tossup.board import Board
from tossup.core import Refused
from tossup.desktop import web
from tossup.tray import Operator, reserve, resume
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
    with TestClient(web(f, "test"), headers={"x-tossup": "test"}) as client:
        c.acquire("agent", root, {"device": ""})
        c.begin("agent", "app", "work", root)
        assert (
            client.post(
                "/api", json=dict(op="Reserve", root=str(root), targets={"device": ""})
            ).json()
            == "queued"
        )
        op.open("other", other, "")
        assert c.acquire("late", root, {"device": ""}) == "queued"
        op.pump()
        with pytest.raises(Refused):
            c.release("agent")
        c.finish("agent", "app", "work")
        c.release("agent")
        op.pump()
        queue = client.get("/api").json()["queue"]
        assert [r["phase"] for r in queue] == ["owned", "owned", "queued"]
        assert client.post(
            "/api", json=dict(op="Release", session="operator:device")
        ).is_success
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
    items = {item.text: item for item in op.items(lambda: None, lambda: None)}
    assert items["Open board"].default
    toggle, models = items["Factory"].submenu
    toggle(None)
    assert not f.paused
    [model] = models.submenu
    model(None)
    assert model.checked and json.loads(path.read_text()) == cfg
    assert not cfg["models"]["example"]["enabled"]


def test_project_boards_and_session_controls(project, monkeypatch):
    import ctypes

    from tossup.projects import git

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
    items = {i.text: i for i in op.items(opened.append, lambda: None) if i.visible}
    boards = {i.text: i for i in items["Open board"].submenu}
    boards["Second & one"](None)
    boards["lab"](None)
    assert opened == ["Second & one", "lab"]
    owner, waiting, _ = items["Reservations"].submenu
    cancel, _ = waiting.submenu
    cancel(None)
    assert c.acquire("waiting", root, {"device": ""}) == "queued"
    with pytest.raises(Refused):
        cancel(None)
    _, recover = owner.submenu
    monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda *args: 7)
    recover(None)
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
