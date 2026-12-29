import sys

import pytest
from starlette.testclient import TestClient

from tossup import cli
from tossup.desktop import Board, Factory, web


def test_board(project):
    p, root = project
    b = Board(p.c)
    with TestClient(web(Factory(b, {}), "test")) as client:
        assert client.get("/api").status_code == 403
        client.headers["x-tossup"] = "test"
        assert client.post(
            "/api", json=dict(op="Add", project="lab", title="Task")
        ).is_success
        # Without a project, as from an old shortcut, it only says which there are.
        assert client.get("/api").json() == {"projects": [{"name": "lab", "archived": 0}]}
        shown = lambda: client.get("/api?project=lab").json()
        assert shown()["tasks"][0]["title"] == "Task"
        assert client.post("/api", json=dict(op="Ready", task=1)).is_success
        assert shown()["tasks"][0]["stage"] == "Ready"
        with p.c.transaction() as db:
            b.log(db, 1, "operator", "original")
            for i in range(501):
                b.log(db, 2, "operator", str(i))
            b.log(db, 1, "operator", "new")
        assert "history" not in shown()
        assert "Add note" not in client.get("/").text
        # The tray does the rest. The board's key does not reach it, or any other change.
        for op in ("Note", "Top", "Pause", "Cancel", "Release", "Recover", "Reserve", "Close", "Archive", "Register", ""):
            answer = client.post("/api", json={"op": op, "task": 1})
            assert (answer.status_code, answer.json()) == (400, f"Unknown action: {op}")
        history = client.post("/api", json=dict(op="History", task=1)).json()
        assert [h["body"] for h in history[:2]] == ["new", "original"]
        assert all(h["task"] == 1 for h in history)


def test_stop_passes_on_the_worker_it_was_meant_for(project, monkeypatch):
    factory, asked = Factory(Board(project[0].c), {}), []
    monkeypatch.setattr(factory, "stop", lambda *args: asked.append(args))
    with TestClient(web(factory, "test"), headers={"x-tossup": "test"}) as client:
        assert client.post("/api", json={"op": "Stop", "task": 1, "run": "one"}).is_success
        assert client.post("/api", json={"op": "Stop", "task": 1}).is_success
    assert asked == [(1, "one"), (1, None)]


def test_project_scope_and_scheduling(project):
    from tossup.projects import git

    p, root = project
    other = root.parent / "other"
    git(root, "clone", str(root), str(other))
    p.register("Other", other)
    board = Board(p.c)
    first = board.add("lab", "First")
    second = board.add("Other", "Elsewhere")
    last = board.add("lab", "Last", model="existing")
    with TestClient(
        web(Factory(board, {}), "test"), headers={"x-tossup": "test"}
    ) as client:
        for task in (first, second, last):
            assert client.post("/api", json={"op": "Ready", "task": task}).is_success
        data = client.get("/api?project=lab").json()
        assert [t["id"] for t in data["tasks"]] == [first, last]
        assert "queue" not in data
        assert client.get("/api?project=unknown").status_code == 400
        assert client.post(
            "/api", json={"op": "Place", "task": last, "project_index": 0}
        ).is_success
        assert [t["id"] for t in board.tasks()] == [last, first, second]
        move = {
            "op": "Backlog",
            "task": last,
            "title": "Updated",
            "brief": "Edited",
            "expected_stage": "Ready",
        }
        assert client.post("/api", json=move).is_success
        assert client.post("/api", json=move).status_code == 400
        stale = {"op": "Discard", "task": last, "expected_stage": "Review"}
        assert client.post("/api", json=stale).status_code == 400
        task = next(t for t in board.tasks() if t["id"] == last)
        assert (task["stage"], task["title"], task["brief"], task["model"]) == (
            "Backlog",
            "Updated",
            "Edited",
            "existing",
        )


def test_default_profile(tmp_path, monkeypatch, capsys):
    """Opening the app needs no arguments or environment."""
    opened = []
    monkeypatch.setattr(cli, "launch", opened.append)
    monkeypatch.setattr(cli.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("TOSSUP_HOME", raising=False)
    monkeypatch.setattr(sys, "argv", ["tossup"])
    with pytest.raises(SystemExit):
        cli.main()
    assert "setup.ps1" in capsys.readouterr().err
    for folder in (".tossup", "other"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "settings.json").write_text("{}")
    cli.main()
    monkeypatch.setenv("TOSSUP_HOME", str(tmp_path / "other"))
    cli.main()
    assert opened == [tmp_path / ".tossup", tmp_path / "other"]
    assert cli.profile(tmp_path / ".tossup") == tmp_path / ".tossup"
