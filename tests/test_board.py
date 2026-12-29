import subprocess
import sys
import time

import pytest

from tossup import board, workers
from tossup.board import Board
from tossup.core import Refused
from tossup.projects import git


def test_flow(project):
    p, root = project
    b = Board(p.c)
    i = b.add("lab", "Test", "a", "demo")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    assert not b.take(settings)
    b.change(i, "Ready")
    with p.c.transaction() as db:
        db.execute(
            "INSERT INTO usage_windows VALUES('local','daily',95,?,0)",
            (time.time() + 60,),
        )
    assert not b.take(settings)
    with p.c.transaction() as db:
        db.execute("DELETE FROM usage_windows")
    task = b.take(settings)
    tree = b.prepare(task)
    assert b.ask(task["run"], {"example": 1}, 0)[0] == "deny"
    b.report(task["run"], "Needs you", "question")
    b.end(task["run"])
    b.change(i, "Resume", "yes")
    task = b.take(settings)
    assert tree == b.prepare(task)
    (tree / "change").write_text("ok")
    git(tree, "add", ".")
    git(tree, "commit", "-m", "edit")
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    elsewhere = root.parent / "independent"
    elsewhere.mkdir()
    assert p.c.acquire("independent", elsewhere, {"device": ""}) == "owned"
    b.merge(i)
    assert len(p.c.status()) == 1
    p.c.release("independent")
    assert b.tasks()[0]["stage"] == "Done"
    assert (root / "change").read_text() == "ok"
    j = b.add("lab", "Again", model="demo")
    b.change(j, "Ready")
    next_task = b.take(settings)
    assert b.prepare(next_task) == tree
    b.end(next_task["run"], "failed")
    b.discard(j)
    assert not tree.exists()


def finished(b, p, root, name="Built"):
    """A task whose worktree holds committed work, claimed assets and build output."""
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    i = b.add("lab", name, model="demo")
    b.change(i, "Ready")
    task = b.take(settings)
    tree = b.prepare(task)
    p.assets(tree, "claim", ["one.bin"])
    (tree / ".gitignore").write_text("Intermediate/\n")
    (tree / "one.bin").write_bytes(b"one")
    (tree / "Intermediate").mkdir()
    (tree / "Intermediate/cache").write_text("output")
    git(tree, "add", ".")
    git(tree, "commit", "-m", "edit")
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    return i, tree


def test_discard_built_task(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    assert b.discard(i) == b.discard(i, ["Saved/"]) == ["Intermediate/"]
    assert tree.exists() and b.tasks()
    (tree / "stray").write_text("unsaved")
    with pytest.raises(Refused, match="uncommitted edits"):
        b.discard(i, ["Intermediate/"])
    (tree / "stray").unlink()
    branch = b.tasks()[0]["branch"]
    b.discard(i, ["Intermediate/"])
    assert not tree.exists() and not b.tasks() and not p.c.status()
    assert git(root, "show", branch + ":one.bin") == "one"
    assert p.assets(root, "claim", ["one.bin"])


def test_discard_keeps_its_task_from_resuming(project, monkeypatch):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    run, tried = board.git, []

    def git_during_discard(folder, *args):
        if args[:2] == ("worktree", "remove"):
            with pytest.raises(Refused, match="discarded"):
                b.change(i, "Resume")
            tried.append(1)
        return run(folder, *args)

    monkeypatch.setattr(board, "git", git_during_discard)
    b.discard(i, b.discard(i))
    assert tried and not tree.exists() and not b.tasks()


@pytest.mark.parametrize("stopped", [True, False])
def test_worker_with_an_open_call(project, monkeypatch, stopped):
    """Stopping a client does not stop the application. Finishing proves its calls returned."""
    p, _ = project
    b = Board(p.c)
    settings = dict(
        servers=p.c.servers,
        models={"demo": dict(agent="claude", enabled=True)},
        running=1,
    )
    b.change(b.add("lab", "Work", model="demo"), "Ready")
    popen = subprocess.Popen
    code = "import json,sys,time; sys.stdin.read(); time.sleep(%d)" % (30 * stopped)
    code += "; print(json.dumps(dict(type='result',subtype='success')))"

    def client(args, **options):
        if args[0] != "claude":
            return popen(args, **options)
        env = options["env"]
        session, tree = env["TOSSUP_SESSION"], env["TOSSUP_ROOT"]
        p.c.acquire(session, tree, {"device": ""})
        p.c.begin(session, "app", "edit", tree)
        return popen([sys.executable, "-c", code], **options)

    monkeypatch.setattr(workers.subprocess, "Popen", client)
    f = workers.Factory(b, settings)
    f.paused = False
    f.pump()
    until = time.monotonic() + 20
    while f.active and time.monotonic() < until:
        if stopped and f.running:
            f.stop(b.tasks()[0]["id"])
        time.sleep(0.05)
    assert not f.active
    assert [r["active"] for r in p.c.status()] == [1] * stopped
    other = p.c.acquire("other", project[1], {"device": ""})
    assert other == ("queued" if stopped else "owned")


def test_merge_beside_untracked_files(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    (root / "notes.txt").write_text("mine")
    (root / "one.bin").write_bytes(b"mine")
    with pytest.raises(Refused, match="one.bin"):
        b.merge(i)
    assert (root / "one.bin").read_bytes() == b"mine"
    (root / "one.bin").unlink()
    b.merge(i)
    assert (root / "one.bin").read_bytes() == b"one"
    assert (root / "notes.txt").read_text() == "mine"
    assert b.discard(i) == ["Intermediate/"]
    b.discard(i, ["Intermediate/"])
    assert not tree.exists()


def test_merge_start_is_reported(project):
    from starlette.testclient import TestClient

    from tossup.desktop import Factory, web

    p, root = project
    b = Board(p.c)
    i, _ = finished(b, p, root)
    began = time.time()
    (root / "one.bin").write_bytes(b"mine")
    with pytest.raises(Refused):
        b.merge(i)
    with TestClient(
        web(Factory(b, {}), "test"), headers={"x-tossup": "test"}
    ) as client:
        (task,) = client.get("/api?project=lab").json()["tasks"]
    assert task["stage"] == "Review"
    assert began <= task["merging"] <= time.time()
    assert task["outcome"] != "Merging"


def test_order_and_edit(project):
    p, root = project
    b = Board(p.c)
    ids = [b.add("lab", str(n)) for n in range(4)]
    b.change(ids[3], "Place", index=1)
    assert [t["title"] for t in b.tasks()] == ["0", "3", "1", "2"]
    b.change(ids[2], "Ready")
    b.change(ids[3], "Ready", index=0)
    b.change(ids[1], "Edit", title="updated", project="lab")
    assert [t["title"] for t in b.tasks() if t["stage"] == "Ready"] == ["3", "2"]
    assert [t["title"] for t in b.tasks() if t["stage"] == "Backlog"] == [
        "0",
        "updated",
    ]


def test_sections(project, tmp_path):
    p, root = project
    # A database from before sections gains them without losing its tasks.
    b = Board(p.c)
    kept = b.add("lab", "Kept")
    with p.c.transaction() as db:
        db.execute("ALTER TABLE tasks DROP COLUMN section")
        db.execute("DROP TABLE sections")
    b = Board(p.c)
    (tmp_path / "other").mkdir()
    with p.c.transaction() as db:
        db.execute(
            "INSERT INTO projects(name,root) VALUES('other',?)",
            (str(tmp_path / "other"),),
        )

    def shown(project="lab"):
        return [
            (t["title"], t["section"])
            for t in sorted(b.tasks(), key=lambda t: t["section"] or 0)
            if t["project"] == project and t["stage"] == "Backlog"
        ]

    elsewhere = b.add("other", "Elsewhere")
    one, two, three = [b.add("lab", title) for title in ("One", "Two", "Three")]
    early, late = b.add_section("lab", " Early "), b.add_section("lab", "Late")
    foreign = b.add_section("other", "Foreign")
    for task, section, index in ((one, late, 0), (three, late, 0), (two, early, 0)):
        b.change(task, "Place", project_index=index, section=section)
    assert shown() == [("Kept", None), ("Two", early), ("Three", late), ("One", late)]
    b.change(kept, "Place", project_index=1, section=late)
    assert shown()[1:] == [("Three", late), ("Kept", late), ("One", late)]

    # Through the queue and back, a task keeps its section.
    b.change(kept, "Ready", project_index=0)
    b.change(kept, "Backlog")
    assert ("Kept", late) in shown()
    b.change(kept, "Place", project_index=0, section=None)
    assert shown()[0] == ("Kept", None)

    for section in (foreign, 999):
        with pytest.raises(Refused):
            b.change(one, "Place", project_index=0, section=section)
    for name in ("  ", "x" * 81):
        with pytest.raises(Refused):
            b.add_section("lab", name)
    b.remove_section(late)
    assert shown() == [("Kept", None), ("Two", early), ("Three", early), ("One", early)]
    b.remove_section(early)
    assert [title for title, _ in shown()] == ["Kept", "Two", "Three", "One"]
    assert shown("other") == [("Elsewhere", None)]
    with pytest.raises(Refused):
        b.rename_section(early, "Gone")


def test_permissions(project):
    from concurrent.futures import ThreadPoolExecutor

    p, root = project
    b = Board(p.c)
    i = b.add("lab", "Approval", model="demo")
    b.change(i, "Ready")
    t = b.take(dict(models={"demo": dict(enabled=True, agent="local")}, running=1))
    run = t["run"]
    with ThreadPoolExecutor() as pool:
        for n, fn, args, decision in [
            (1, b.ask, {"tool": "test", "id": 1}, "deny"),
            (2, b.insist, "needed", "allow"),
        ]:
            pending = pool.submit(fn, run, args)
            for _ in range(100):
                with p.c.transaction() as db:
                    if db.execute(
                        "SELECT 1 FROM permissions WHERE id=?", (n,)
                    ).fetchone():
                        break
                time.sleep(0.01)
            b.answer(n, decision)
            assert pending.result(3)[0] == decision
    assert b.ask(run, {"tool": "test", "id": 5}, 0)[0] == "allow"
    assert b.ask(run, {"tool": "test", "id": 5}, 0)[0] == "deny"
    (root / "sample.txt").write_text("evidence")
    b.attach(i, root, "sample.txt")
    assert len(list((root.parent / "attachments").iterdir())) == 1


def test_interrupted_merge(project):
    p, root = project
    board = Board(p.c)
    task = board.add("lab", "Interrupted merge")
    with p.c.transaction() as db:
        db.execute("UPDATE tasks SET stage='Merging' WHERE id=?", (task,))
        db.execute(
            "INSERT INTO requests(session,root,targets,phase,reason,ticket) VALUES(?,?,'{}','merging',?,'t')",
            ("barrier", str(root), str(task)),
        )
    assert p.c.acquire("agent", root, {"device": ""}) == "queued"
    with pytest.raises(Refused):
        p.c.release("barrier")
    board.recover("barrier", "t")
    assert board.tasks()[0]["stage"] == "Review"
    assert p.c.acquire("agent", root, {"device": ""}) == "owned"


def test_edit_keeps_another_editors_changes(project):
    p, root = project
    b = Board(p.c)
    i = b.add("lab", "Title", "Brief")
    seen = dict(title="Title", brief="Brief")
    b.change(i, "Edit", title="Title", brief="Theirs", expected=seen)
    for action in ("Edit", "Ready"):
        with pytest.raises(Refused, match="edited elsewhere"):
            b.change(i, action, title="Mine", brief="Brief", expected=seen)
    (task,) = b.tasks()
    assert (task["title"], task["brief"]) == ("Title", "Theirs")
    assert task["stage"] == "Backlog"
    b.change(i, "Ready", title="Mine", expected=dict(seen, brief="Theirs"))
    assert b.tasks()[0]["title"] == "Mine"


def test_archived_project_schedules_nothing(project):
    p, root = project
    b = Board(p.c)
    i = b.add("lab", "Later")
    p.archive("lab", True)
    with pytest.raises(Refused, match="Restore"):
        b.change(i, "Ready", title="Edited")
    assert b.tasks()[0]["title"] == "Later"
    b.change(i, "Edit", title="Edited")
    p.archive("lab", False)
    b.change(i, "Ready")
