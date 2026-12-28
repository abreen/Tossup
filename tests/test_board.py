import time

from tossup.board import Board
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
    import pytest

    from tossup.core import Refused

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
