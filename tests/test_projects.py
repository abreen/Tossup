import json
import subprocess
import sys
import time

import pytest

from tossup.cli import load
from tossup.projects import Projects, Refused, git


def test_checkout(project):
    p, root = project
    other = root.parent / "other"
    git(root, "worktree", "add", "-b", "feature", str(other))
    p.assets(other, "claim", ["a.bin"])
    with pytest.raises(Refused):
        p.assets(root, "claim", ["b.bin", "a.bin"])
    assert len(p.assets(root, "list")) == 1
    (other / "a.bin").write_bytes(b"asset")
    git(other, "add", ".")
    p.assets(other, "staged")
    assert p.assets(other, "release", ["a.bin"])
    git(other, "commit", "-m", "binary")
    git(root, "merge", "--ff-only", "feature")
    assert p.assets(root, "list") == {}
    p.archive("lab", True)
    with pytest.raises(Refused):
        p.find(other)
    p.archive("lab", False)
    assert p.find(other)["name"] == "lab"


def test_slow_git_leaves_the_database_free(project, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from tossup import projects

    p, root = project
    entered, resume = Event(), Event()
    real = projects.git

    def slow(tree, *args):
        if "--others" in args:
            entered.set()
            assert resume.wait(10)
        return real(tree, *args)

    monkeypatch.setattr(projects, "git", slow)
    p.c.acquire("agent", root, {"device": ""})
    p.c.begin("agent", "app", "1", root)
    with ThreadPoolExecutor() as pool:
        pending = [pool.submit(p.assets, root, "claim", [f"{n}.bin"]) for n in "ab"]
        assert entered.wait(5)
        started = time.monotonic()
        p.c.finish("agent", "app", "1")
        assert time.monotonic() - started < 2
        resume.set()
        for job in pending:
            job.result(10)
    assert set(p.assets(root, "list")) == {"a.bin", "b.bin"}


def test_deleted_worktree_frees_its_claims(project):
    p, root = project
    tree = root.parent / "work"
    git(root, "worktree", "add", "-b", "work", str(tree))
    p.assets(tree, "claim", ["one.bin"])
    with pytest.raises(Refused, match="held"):
        p.assets(root, "claim", ["one.bin"])
    git(root, "worktree", "remove", str(tree))
    p.assets(root, "claim", ["one.bin"])


def test_moved_worktree_keeps_its_claims(project):
    p, root = project
    tree, moved = root.parent / "work", root.parent / "moved"
    git(root, "worktree", "add", "-b", "work", str(tree))
    p.assets(tree, "claim", ["one.bin"])
    git(root, "worktree", "move", str(tree), str(moved))
    with pytest.raises(Refused, match="held"):
        p.assets(root, "claim", ["one.bin"])
    assert p.assets(moved, "release", ["one.bin"]) == {}


def test_integrating_main_keeps_its_assets(project):
    p, root = project
    tree = root.parent / "work"
    git(root, "worktree", "add", "-b", "work", str(tree))
    (root / "upstream.bin").write_bytes(b"main")
    (root / "code.txt").write_text("main")
    git(root, "add", ".")
    git(root, "commit", "-m", "main")
    (tree / "code.txt").write_text("branch")
    git(tree, "add", ".")
    git(tree, "commit", "-m", "branch")
    with pytest.raises(Refused):
        git(tree, "merge", "main")
    (tree / "code.txt").write_text("both")
    git(tree, "add", ".")
    p.assets(tree, "staged")
    (tree / "upstream.bin").write_bytes(b"edited")
    git(tree, "add", ".")
    with pytest.raises(Refused, match="Claim upstream.bin"):
        p.assets(tree, "staged")


def test_extensions_ignore_case(project):
    p, root = project
    with p.c.transaction() as db:
        db.execute("UPDATE projects SET extensions=?", (json.dumps([".BIN"]),))
    (root / "one.bin").write_bytes(b"one")
    git(root, "add", ".")
    with pytest.raises(Refused, match="Claim one.bin"):
        p.assets(root, "staged")
    p.assets(root, "claim", ["one.bin"])
    p.assets(root, "staged")


def test_staged_hook_in_linked_worktree(project):
    _, root = project
    linked = root.parent / "checkout"
    git(root, "worktree", "add", "-b", "work", str(linked))
    (root / "upstream.bin").write_bytes(b"other session")
    git(root, "add", "upstream.bin")
    git(root, "commit", "-m", "main advanced")
    settings = root.parent / "settings.json"
    settings.write_text(json.dumps({"servers": {"app": "device"}}))
    local = Projects(load(root.parent))
    local.register("lab", root, [".bin"])
    hooks = root.parent / "empty"
    hooks.mkdir()
    script = hooks / "pre-commit"
    script.write_text(
        f"#!/bin/sh\nTOSSUP_HOME='{root.parent.as_posix()}' '{sys.executable.replace(chr(92), '/')}' -m tossup.cli staged\n",
        newline="\n",
    )
    script.chmod(0o755)
    (linked / "code.txt").write_text("unrelated change")
    git(linked, "add", "code.txt")
    git(linked, "commit", "-m", "work on older branch")
    (linked / "one.bin").write_bytes(b"one")
    git(linked, "add", "one.bin")
    with pytest.raises(Refused, match="Claim one.bin"):
        git(linked, "commit", "-m", "unowned")
    local.assets(linked, "claim", ["one.bin"])
    git(linked, "commit", "-m", "owned")


def test_unverified_claim(project, monkeypatch, capsys):
    """A claim from before worktrees were identified needs the operator."""
    from tossup import cli

    p, root = project
    (root.parent / "settings.json").write_text(json.dumps({"servers": {}}))
    p = Projects(load(root.parent))
    p.register("lab", root, [".bin"])
    p.assets(root, "claim", ["old.bin", "new.bin"])
    with p.c.transaction() as db:
        db.execute("UPDATE assets SET generation=NULL WHERE file='old.bin'")
    for action in ("list", "claim", "release"):
        with pytest.raises(Refused, match='tossup.exe" unclaim "lab" "old.bin"'):
            p.assets(root, action, ["old.bin"])

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["tossup", *args])
        monkeypatch.setenv("TOSSUP_HOME", str(root.parent))
        try:
            cli.main()
        except SystemExit:
            return capsys.readouterr().err

    assert "verified" in run("unclaim", "lab", "new.bin")
    assert "No claim" in run("unclaim", "lab", "missing.bin")
    assert run("unclaim", "lab", "OLD.bin") is None
    assert list(p.assets(root, "list")) == ["new.bin"]
    p.assets(root, "claim", ["old.bin"])
    assert "verified" in run("unclaim", "lab", "old.bin")


def test_replaced_worktree_claim(project):
    p, root = project
    tree, moved = root.parent / "work", root.parent / "moved"
    git(root, "worktree", "add", "-b", "work", str(tree))
    p.assets(tree, "claim", ["one.bin", "two.bin"])
    git(root, "worktree", "move", str(tree), str(moved))
    with pytest.raises(Refused, match="verified"):  # It follows the move.
        p.unclaim("lab", "one.bin")
    git(root, "worktree", "add", "-b", "other", str(tree))
    git(root, "worktree", "remove", str(moved))
    with pytest.raises(Refused, match="unclaim"):
        p.assets(root, "list")
    p.unclaim("lab", "one.bin")
    p.unclaim("lab", "two.bin")
    assert p.assets(root, "list") == {}


def test_git_while_stdin_is_being_read(project):
    """An MCP server is always reading its stdin. Git must not wait for that read."""
    code = (
        "import os,sys,threading,time; from tossup.projects import git;"
        "threading.Thread(target=sys.stdin.buffer.raw.read,args=(1,),daemon=True).start();"
        "time.sleep(0.5); git(sys.argv[1],'status'); os._exit(0)"
    )
    args = [sys.executable, "-c", code, str(project[1])]
    p = subprocess.Popen(args, stdin=subprocess.PIPE)
    try:
        assert p.wait(10) == 0
    finally:
        p.stdin.close()
        p.wait(10)
