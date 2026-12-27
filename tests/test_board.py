from tossup.board import Board
from tossup.projects import git
import time


def test_flow(project):
    p, root = project
    b = Board(p.c)
    i = b.add("lab", "Test", "a", "demo")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    assert not b.take(settings)
    b.change(i, "Ready")
    with p.c.transaction() as db:
        db.execute("INSERT INTO usage VALUES('local',95,?)", (time.time() + 60,))
    assert not b.take(settings)
    with p.c.transaction() as db:
        db.execute("DELETE FROM usage")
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
    b.merge(i)
    assert b.tasks()[0]["stage"] == "Done"
    assert (root / "change").read_text() == "ok"
