import asyncio
from pathlib import Path

import pytest

from tossup.board import Board
from tossup.cli import server
from tossup.core import Refused
from tossup.projects import git


def take(b):
    i = b.add("lab", "work", model="offline")
    b.change(i, "Ready")
    return b.take(dict(models={"offline": dict(enabled=True, agent="test")}, running=1))


def test_discard_keeps_work(project):
    p, root = project
    b = Board(p.c)
    task = take(b)
    tree = b.prepare(task)
    file = tree / "work"
    file.write_text("important")
    git(tree, "add", "work")
    git(tree, "commit", "-m", "local commit")
    tip = git(tree, "rev-parse", "HEAD")
    b.end(task["run"], "stopped")
    file.write_text("uncommitted")
    with pytest.raises(Refused):
        b.discard(task["id"])
    assert file.read_text() == "uncommitted"
    file.write_text("important")
    b.discard(task["id"])
    assert git(root, "rev-parse", task["branch"]) == tip


def test_ignored_collision_on_merge_and_reuse(project):
    p, root = project
    b = Board(p.c)
    (root / ".gitignore").write_text("local.dat\n")
    git(root, "add", ".gitignore")
    git(root, "commit", "-m", "ignore local file")
    task = take(b)
    tree = b.prepare(task)
    (root / "local.dat").write_text("mine")
    (tree / "local.dat").write_text("incoming")
    git(tree, "add", "-f", "local.dat")
    git(tree, "commit", "-m", "track local file")
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    with pytest.raises(Refused):
        b.merge(task["id"])
    assert (root / "local.dat").read_text() == "mine"
    assert b.tasks()[0]["stage"] == "Review"
    (root / "local.dat").unlink()
    b.merge(task["id"])
    (tree / "ignored").write_text("keep")
    (root / ".gitignore").write_text("ignored\n")
    (root / "ignored").write_text("main")
    git(root, "add", "-f", "ignored", ".gitignore")
    git(root, "commit", "-m", "main now tracks ignored")
    (Path(git(root, "rev-parse", "--absolute-git-dir")) / "info/exclude").write_text(
        "ignored\n"
    )
    with pytest.raises(Refused):
        b.prepare(take(b))
    assert (tree / "ignored").read_text() == "keep"
    assert not p.c.status()


@pytest.mark.parametrize("case", ["before", "during", "open_app"])
def test_reuse_respects_ownership(project, case, monkeypatch):
    p, root = project
    b = Board(p.c)
    task = take(b)
    tree = b.prepare(task)
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    b.merge(task["id"])
    next_task = take(b)
    if case == "before":
        assert p.c.acquire("artist", tree, {"device": ""}) == "owned"
    elif case == "during":
        real = b.reusable

        def acquire(*args):
            assert p.c.acquire("artist", tree, {"device": ""}) == "queued"
            return real(*args)

        monkeypatch.setattr(b, "reusable", acquire)
    else:
        from types import SimpleNamespace

        p.c.apps["device"] = SimpleNamespace(conflicts=lambda path: path == tree)
    result = b.prepare(next_task)
    if case == "during":
        assert result == tree
        assert p.c.acquire("artist", tree, {"device": ""}) == "owned"
    else:
        assert result != tree
        assert git(tree, "branch", "--show-current") == task["branch"]
        assert next(t for t in b.tasks() if t["id"] == task["id"])["tree"] == str(tree)


@pytest.mark.parametrize("found", ["Device has work.txt open", True])
def test_open_app_is_named(project, found):
    from types import SimpleNamespace

    p, root = project
    b = Board(p.c)
    task = take(b)
    tree = b.prepare(task)
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    p.c.apps["device"] = SimpleNamespace(conflicts=lambda *trees: found)
    said = "device has files open in" if found is True else found
    with pytest.raises(Refused, match=f"^{said}.*Close it, then merge again$"):
        b.merge(task["id"])
    assert b.tasks()[0]["stage"] == "Review"
    with pytest.raises(Refused, match=f"^{said}.*Close it, then try again$"):
        b.discard(task["id"])
    assert tree.exists()
    p.c.apps.pop("device")
    b.merge(task["id"])


def test_stale_recovery_and_wait(project, monkeypatch):
    p, root = project
    c = p.c
    board = Board(c)
    c.acquire("first", root, {"device": "one"})
    old = c.status(tickets=True)[0]
    c.release("first")
    c.acquire("first", root, {"device": "two"})
    c.begin("first", "app", "in-flight", root)
    with pytest.raises(Refused):
        board.recover("first", old["ticket"])
    assert c.status()[0]["active"] == 1
    api = server(c, "waiting", root)
    c.acquire("waiting", root, {"device": ""})
    status = c.status

    def cancel(*args, **kwargs):
        rows = status(*args, **kwargs)
        c.release("waiting")
        return rows

    monkeypatch.setattr(c, "status", cancel)
    from mcp.server.fastmcp.exceptions import ToolError

    with pytest.raises(ToolError, match="cancelled"):
        asyncio.run(api.call_tool("wait", {"seconds": 0}))
    assert [r["session"] for r in status()] == ["first"]


def test_replaced_checkout_cannot_inherit_asset(project):
    p, root = project
    tree = root.parent / "work"
    git(root, "worktree", "add", "-b", "first", str(tree))
    p.assets(tree, "claim", ["asset.bin"])
    git(root, "worktree", "move", str(tree), str(root.parent / "moved"))
    git(root, "worktree", "add", "-b", "second", str(tree))
    (tree / "asset.bin").write_bytes(b"changed")
    git(tree, "add", "asset.bin")
    for action in ("claim", "merge", "release", "staged"):
        with pytest.raises(Refused, match="owner changed"):
            p.assets(tree, action, ["asset.bin"])
