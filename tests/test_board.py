import json
import subprocess
import sys
import time

import pytest

from tossup import board, workers
from tossup.board import Board
from tossup.cli import hook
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
            with pytest.raises(Refused, match="removing"):
                b.change(i, "Resume")
            tried.append(1)
        return run(folder, *args)

    monkeypatch.setattr(board, "git", git_during_discard)
    b.discard(i, b.discard(i))
    assert tried and not tree.exists() and not b.tasks()


@pytest.mark.parametrize("ended", ["finished", "stopped", "left a subagent's call"])
def test_worker_with_an_open_call(project, monkeypatch, ended):
    """Only a finished turn proves that its own calls returned, not that the client exited."""
    stopped, kept = ended == "stopped", ended != "finished"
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
        agent = "child" if ended.startswith("left") else ""
        p.c.begin(session, "app", "edit", tree, agent, "turn")
        if not stopped:
            sent = dict(hook_event_name="Stop", session_id="s", prompt_id="turn")
            hook(p.c, sent, session)
        return popen([sys.executable, "-c", code], **options)

    monkeypatch.setattr(workers.subprocess, "Popen", client)
    f = workers.Factory(b, settings)
    f.paused = False
    f.pump()
    until = time.monotonic() + 20
    while f.active and time.monotonic() < until:
        # Once its client has gone, another Stop could come after the run has ended.
        if stopped and json.loads(b.tasks()[0]["client"] or "[]"):
            f.stop(b.tasks()[0]["id"])
        time.sleep(0.05)
    assert not f.active
    assert [r["active"] for r in p.c.status()] == [1] * kept
    assert b.tasks()[0]["stage"] == ("Stuck" if kept else "Needs you")
    with p.c.transaction() as db:
        bodies = [r[0] for r in db.execute("SELECT body FROM history WHERE author='factory' ORDER BY id")]
    assert bodies[1:] == {
        "finished": ["Needs you "],
        "stopped": ["Stopped ", "Reserved device"],
        "left a subagent's call": [
            "Stuck Tossup could not confirm that the agent had finished with device",
            "Reserved device",
        ],
    }[ended]
    assert all(r["interrupted"] for r in p.c.status(tickets=True))
    other = p.c.acquire("other", project[1], {"device": ""})
    assert other == ("queued" if kept else "owned")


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
        db.execute("ALTER TABLE tasks DROP COLUMN client")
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


def ready(b, title="Next"):
    """Queue another task and let the factory take it."""
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    b.change(b.add("lab", title, model="demo"), "Ready")
    return b.take(settings)


@pytest.mark.parametrize("flag", ["assume-unchanged", "skip-worktree"])
def test_hidden_edits_are_kept(project, flag):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    (tree / "plain é.txt").write_text("committed")
    git(tree, "add", ".")
    git(tree, "commit", "-m", "text")
    with p.c.transaction() as db:
        db.execute("UPDATE tasks SET tip=?", (git(tree, "rev-parse", "HEAD"),))
    git(tree, "update-index", "--" + flag, "plain é.txt", "one.bin")
    (tree / "plain é.txt").write_text("precious")
    assert not git(tree, "status", "--porcelain", "--untracked-files=all")
    for act in (lambda: b.discard(i, ["Intermediate/"]), lambda: b.merge(i)):
        with pytest.raises(Refused, match="plain é.txt") as refusal:
            act()
        assert "one.bin" not in str(refusal.value)
    assert (tree / "plain é.txt").read_text() == "precious"
    # An unchanged file is no obstacle, whatever its flag.
    (tree / "plain é.txt").write_text("committed")
    b.merge(i)
    (tree / "plain é.txt").write_text("precious")
    assert b.prepare(ready(b)) != tree
    (tree / "plain é.txt").write_text("committed")
    b.discard(i, ["Intermediate/"])
    assert not tree.exists()


def test_hidden_edits_are_not_submitted(project):
    p, root = project
    b = Board(p.c)
    task = ready(b)
    tree = b.prepare(task)
    (tree / "a.txt").write_text("one")
    git(tree, "add", ".")
    git(tree, "commit", "-m", "edit")
    git(tree, "update-index", "--skip-worktree", "a.txt")
    (tree / "a.txt").write_text("two")
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    assert b.tasks()[0]["stage"] == "Stuck"


def test_sparse_worktree_is_clean(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    (tree / "far").mkdir()
    (tree / "far/away.txt").write_text("x")
    git(tree, "add", ".")
    git(tree, "commit", "-m", "folder")
    git(tree, "sparse-checkout", "set", "near")
    assert not (tree / "far").exists()
    with p.c.transaction() as db:
        db.execute("UPDATE tasks SET tip=?", (git(tree, "rev-parse", "HEAD"),))
    b.merge(i)
    b.discard(i, b.discard(i))
    assert not tree.exists()


def test_settings_cannot_hide_edits(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    git(root, "config", "status.showUntrackedFiles", "no")
    (tree / "stray").write_text("new")
    with pytest.raises(Refused, match="open edits"):
        b.merge(i)
    (tree / "stray").unlink()
    # The same setting would leave ignored files out of the list to confirm.
    assert b.discard(i) == ["Intermediate/"]
    monitor = root / ".git/monitor"
    monitor.write_text("#!/bin/sh\nprintf 'token\\0'\n", newline="\n")
    monitor.chmod(0o755)
    git(root, "config", "core.fsmonitor", monitor.as_posix())
    git(tree, "status")
    git(tree, "status")
    (tree / "one.bin").write_bytes(b"precious")
    assert not git(tree, "status", "--porcelain")
    with pytest.raises(Refused, match="uncommitted edits"):
        b.discard(i, ["Intermediate/"])
    git(tree, "-c", "core.fsmonitor=false", "checkout", "one.bin")
    b.merge(i)
    (tree / "stray").write_text("new")
    assert b.prepare(ready(b)) != tree


def test_submodule_edits_are_not_ignored(project):
    p, root = project
    b = Board(p.c)
    git(root.parent, "init", "library")
    library = root.parent / "library"
    (library / "code.txt").write_text("one")
    git(library, "add", ".")
    author = ("-c", "user.name=Lab", "-c", "user.email=test@example.invalid")
    git(library, *author, "commit", "-m", "library")
    task = ready(b)
    tree = b.prepare(task)
    local = ("-c", "protocol.file.allow=always")
    git(tree, *local, "submodule", "add", library.as_posix(), "library")
    git(tree, "config", "-f", ".gitmodules", "submodule.library.ignore", "all")
    git(tree, "add", ".")
    git(tree, "commit", "-m", "library")
    (tree / "library/code.txt").write_text("two")
    assert not git(tree, "status", "--porcelain")
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    assert b.tasks()[0]["stage"] == "Stuck"


def test_submission_keeps_to_its_branch(project):
    p, root = project
    b = Board(p.c)
    task = ready(b)
    tree = b.prepare(task)
    git(tree, "switch", "-c", "elsewhere")
    git(tree, "commit", "--allow-empty", "-m", "unrelated")
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    assert b.tasks()[0]["stage"] == "Stuck"
    git(tree, "switch", task["branch"])
    b.change(task["id"], "Resume")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    task = b.take(settings)
    b.prepare(task)
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    assert b.tasks()[0]["stage"] == "Review"
    git(tree, "switch", "-C", "elsewhere")  # The reviewed commit, on another branch.
    with pytest.raises(Refused, match="branch"):
        b.merge(task["id"])


def test_merging_integrated_work(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    git(root, "merge", "--ff-only", b.tasks()[0]["branch"])
    git(root, "commit", "--allow-empty", "-m", "later")
    head = git(root, "rev-parse", "HEAD")
    b.merge(i)
    assert b.tasks()[0]["stage"] == "Done"
    assert git(root, "rev-parse", "HEAD") == head


def test_reuse_skips_a_worktree_with_new_files(project):
    p, root = project
    b = Board(p.c)
    trees = []
    for n in range(2):
        task = ready(b)
        trees.append(b.prepare(task))
        if n:  # The first is Done by now and could be reused.
            assert trees[0] != trees[1]
        b.report(task["run"], "Review", "done")
        b.end(task["run"])
        b.merge(task["id"])
        if not n:
            (trees[0] / "stray.txt").write_text("keep")
    assert b.prepare(ready(b)) == trees[1]
    assert (trees[0] / "stray.txt").exists()


def test_claims_and_reuse_exclude_each_other(project, monkeypatch):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    b.merge(i)
    usable = b.reusable

    def claimed_after(*args):
        assert usable(*args)
        with pytest.raises(Refused, match="reused"):
            p.assets(tree, "claim", ["late.bin"])
        return True

    monkeypatch.setattr(b, "reusable", claimed_after)
    task = ready(b)
    assert b.prepare(task) == tree
    b.report(task["run"], "Review", "done")
    b.end(task["run"])
    b.merge(task["id"])
    # A claim made after the factory chose this worktree is seen once the fence is up.
    monkeypatch.setattr(b, "reusable", usable)
    task = ready(b)
    assert [r["tree"] for r in task["recycle"]] == [str(tree)]
    p.assets(tree, "claim", ["early.bin"])
    assert b.prepare(task) != tree
    assert p.assets(tree, "list")["early.bin"] == str(tree)


@pytest.mark.parametrize("registered", [False, True])
def test_discard_resumes_after_an_interruption(project, registered):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    branch = b.tasks()[0]["branch"]
    if registered:  # Stopped before Git forgot the worktree.
        import shutil

        shutil.rmtree(tree)
    else:
        killed = """
import os, sys
from tossup.board import Board
from tossup.core import Coordinator
b = Board(Coordinator(sys.argv[1], {}))
b.erase = lambda *_: os._exit(7)
b.discard(int(sys.argv[2]), ["Intermediate/"])
"""
        args = [sys.executable, "-c", killed, str(p.c.database), str(i)]
        assert subprocess.run(args).returncode == 7
        assert not tree.exists() and b.tasks()
        (left,) = p.c.status(tickets=True)
        b.recover(left["session"], left["ticket"])
    git(root, "branch", "-m", branch, "kept")
    with pytest.raises(Refused, match="no longer exists"):
        b.discard(i)
    git(root, "branch", "-m", "kept", branch)
    b.discard(i)
    assert not b.tasks() and not p.c.status() and not p.assets(root, "list")
    assert str(tree.name) not in git(root, "worktree", "list")
    assert git(root, "show", branch + ":one.bin") == "one"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows keeps open files")
@pytest.mark.parametrize("held", ["file", "folder"])
@pytest.mark.parametrize("action", ["discard", "move"])
def test_worktree_in_use_is_left_whole(project, held, action):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    before = b.tasks()

    def remove():
        if action == "discard":
            b.discard(i, ["Intermediate/"])
        else:
            b.change(i, "Backlog", confirmed=["Intermediate/"])

    code = "import sys; f = len(sys.argv) > 1 and open(sys.argv[1]); print(1, flush=True); sys.stdin.read()"
    args = [sys.executable, "-c", code] + [str(tree / "one.bin")] * (held == "file")
    pipes = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    with subprocess.Popen(args, cwd=tree if held == "folder" else root, **pipes) as holder:
        holder.stdout.readline()
        with pytest.raises(Refused, match="still using"):
            remove()
        assert b.tasks() == before and not p.c.status()
        assert (tree / "Intermediate/cache").exists() and git(tree, "status", "--porcelain") == ""
        holder.stdin.close()
    remove()
    assert not tree.exists()


def test_discard_refuses_a_moved_worktree(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    moved = tree.with_name("moved")
    git(root, "worktree", "move", str(tree), str(moved))
    with pytest.raises(Refused, match="moved"):
        b.discard(i, ["Intermediate/"])
    assert (moved / "one.bin").exists() and b.tasks()


@pytest.mark.parametrize("reused", [False, True])
def test_start_interrupted_before_recording_its_worktree(project, monkeypatch, reused):
    p, root = project
    b = Board(p.c)
    if reused:
        prior, _ = finished(b, p, root)
        b.merge(prior)
    task = ready(b)
    run = board.git

    class Killed(BaseException):
        pass

    def killed(folder, *args):
        result = run(folder, *args)
        if args[:2] == ("worktree", "add") or args[0] == "checkout":
            raise Killed
        return result

    with monkeypatch.context() as patch:
        patch.setattr(board, "git", killed)
        with pytest.raises(Killed):
            b.prepare(task)
    b.end(task["run"], "Operator reconciled interrupted worker")
    trees = {t["id"]: t["tree"] for t in b.tasks()}
    made = trees[task["id"]]
    assert made and list(trees.values()).count(made) == 1
    b.change(task["id"], "Resume")
    with pytest.raises(Refused, match="Discard"):
        b.change(task["id"], "Delete")
    b.change(task["id"], "Backlog", confirmed=["Intermediate/"])
    b.change(task["id"], "Delete")
    assert len(git(root, "worktree", "list").splitlines()) == 1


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


def test_deleted_tasks_leave_nothing(project):
    p, root = project
    b = Board(p.c)
    (root / "shared.txt").write_text("shared")
    (root / "own.txt").write_text("own")
    (root / "open.txt").write_text("open")
    stored = root.parent / "attachments"
    kept, gone = b.add("lab", "Kept"), b.add("lab", "Gone")
    b.attach(kept, root, "shared.txt")
    b.attach(gone, root, "shared.txt")
    b.attach(gone, root, "own.txt")
    with p.c.transaction() as db:
        b.log(db, gone, "attachment", json.dumps(dict(file="../db", name="x")))
        db.execute("INSERT INTO permissions(run,task,request) VALUES('r',?,'{}')", (gone,))
        last = db.execute("SELECT max(id) FROM history").fetchone()[0]
    b.change(gone, "Delete", expected_stage="Backlog")
    assert [f.read_text() for f in stored.iterdir()] == ["shared"]
    with p.c.transaction() as db:
        assert {r[0] for r in db.execute("SELECT task FROM history")} == {kept}
        assert not db.execute("SELECT 1 FROM permissions").fetchall()
        # A board still showing the deleted entries must not reach newer ones by number.
        b.log(db, kept, "operator", "later")
        assert db.execute("SELECT max(id) FROM history").fetchone()[0] > last
        permission = "INSERT INTO permissions(run,task,request) VALUES('r',?,'{}')"
        assert db.execute(permission, (kept,)).lastrowid == 2
    b.attach(kept, root, "open.txt")
    if sys.platform == "win32":
        (held,) = [f for f in stored.iterdir() if f.read_text() == "open"]
        with held.open("rb"):
            b.discard(kept)
        assert list(stored.iterdir()) == [held]
        assert not b.tasks()


@pytest.mark.parametrize("stage", ["Review", "Needs you", "Stuck", "Ready"])
def test_backlog_frees_the_worktree_and_keeps_the_branch(project, stage):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    with p.c.transaction() as db:
        db.execute("UPDATE tasks SET stage=?,conversation='old'", (stage,))
    branch = b.tasks()[0]["branch"]
    (tree / "stray").write_text("unsaved")
    with pytest.raises(Refused, match="uncommitted edits"):
        b.change(i, "Backlog")
    assert b.tasks()[0]["stage"] == stage and (tree / "stray").exists()
    (tree / "stray").unlink()
    assert b.change(i, "Backlog") == ["Intermediate/"]
    assert b.tasks()[0]["stage"] == stage and tree.exists()
    assert b.change(i, "Backlog", confirmed=["Intermediate/"]) is None
    (task,) = b.tasks()
    assert (task["stage"], task["tree"], task["conversation"]) == ("Backlog", "", "")
    assert not tree.exists() and not p.c.status() and not p.assets(root, "list")
    # Main moves on. The work is still there when the task starts again.
    git(root, "commit", "--allow-empty", "-m", "later")
    b.change(i, "Ready")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    task = b.take(settings)
    again = b.prepare(task)
    assert task["restarted"] and task["branch"] == branch
    assert (again / "one.bin").read_bytes() == b"one"


def test_backlog_leaves_room_for_other_tasks(project):
    p, root = project
    b = Board(p.c)
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1, pool=1)
    i, tree = finished(b, p, root)
    b.change(b.add("lab", "Other", model="demo"), "Ready")
    assert not b.take(settings)
    b.change(i, "Backlog", confirmed=["Intermediate/"])
    assert b.take(settings)["title"] == "Other"


def test_backlog_keeps_a_queued_task_from_starting(project, monkeypatch):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    b.change(i, "Resume")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    run, tried = board.git, []

    def git_during_removal(folder, *args):
        if args[:2] == ("worktree", "remove"):
            tried.append(b.take(settings))
        return run(folder, *args)

    monkeypatch.setattr(board, "git", git_during_removal)
    b.change(i, "Backlog", confirmed=["Intermediate/"])
    assert tried == [None] and b.tasks()[0]["stage"] == "Backlog"


@pytest.mark.parametrize("change", [
    dict(expected=dict(title="Old")), dict(title=" "), dict(section=9), dict(expected_stage="Ready"),
])
def test_refused_move_to_backlog_keeps_the_worktree(project, change):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    before = b.tasks()
    with pytest.raises(Refused):
        b.change(i, "Backlog", confirmed=["Intermediate/"], **change)
    assert b.tasks() == before and tree.exists() and not p.c.status()
    assert p.assets(root, "list")


def test_restart_skips_a_finished_worktree_with_leftovers(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    b.change(i, "Backlog", confirmed=["Intermediate/"])
    prior = ready(b)
    done = b.prepare(prior)
    (done / ".gitignore").write_text("Saved/\n")
    (done / "Saved").mkdir()
    (done / "Saved/output").write_text("output")
    git(done, "add", ".")
    git(done, "commit", "-m", "edit")
    b.report(prior["run"], "Review", "done")
    b.end(prior["run"])
    b.merge(prior["id"])
    b.change(i, "Ready")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    task = b.take(settings)
    assert b.prepare(task) != done
    assert (done / "Saved/output").exists()
    assert git(done, "branch", "--show-current") == prior["branch"]


def test_returned_task_frees_its_worktree(project):
    p, root = project
    b = Board(p.c)
    task = ready(b)
    tree = b.prepare(task)
    b.report(task["run"], "Backlog", "Too vague")
    b.end(task["run"])
    (left,) = b.tasks()
    assert (left["stage"], left["tree"], left["run"]) == ("Backlog", "", "")
    assert not tree.exists() and not p.c.status()
    # Without work of its own, it starts again from what main has now.
    (root / "new.txt").write_text("new")
    git(root, "add", ".")
    git(root, "commit", "-m", "later")
    b.change(task["id"], "Ready")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    again = b.take(settings)
    assert (b.prepare(again) / "new.txt").exists() and again["branch"] == task["branch"]


def test_returned_task_with_edits_needs_the_operator(project):
    p, root = project
    b = Board(p.c)
    task = ready(b)
    tree = b.prepare(task)
    (tree / "stray").write_text("unsaved")
    b.report(task["run"], "Backlog", "Too vague")
    b.end(task["run"])
    (left,) = b.tasks()
    assert left["stage"] == "Needs you" and left["tree"] == str(tree) and not left["run"]
    with p.c.transaction() as db:
        outcome = db.execute("SELECT body FROM history ORDER BY id DESC").fetchone()[0]
    assert outcome == "Needs you The worktree has uncommitted edits."
    assert (tree / "stray").exists()


def test_restart_leaves_a_checkout_of_the_operators_alone(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    b.change(i, "Backlog", confirmed=["Intermediate/"])
    git(root, "worktree", "add", str(root.parent / "mine"), b.tasks()[0]["branch"])
    b.change(i, "Ready")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    task = b.take(settings)
    with pytest.raises(Refused, match="mine"):
        b.prepare(task)
    b.end(task["run"], "Failed")
    assert b.tasks()[0]["tree"] == ""


def test_restart_reuses_a_finished_worktree(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    b.change(i, "Backlog", confirmed=["Intermediate/"])
    prior = ready(b)
    done = b.prepare(prior)
    git(done, "commit", "--allow-empty", "-m", "edit")
    b.report(prior["run"], "Review", "done")
    b.end(prior["run"])
    b.merge(prior["id"])
    b.change(i, "Ready")
    settings = dict(models={"demo": dict(agent="local", enabled=True)}, running=1)
    task = b.take(settings)
    assert b.prepare(task) == done and (done / "one.bin").exists()


def test_discard_deletes_history(project):
    p, root = project
    b = Board(p.c)
    i, tree = finished(b, p, root)
    (root / "proof.txt").write_text("proof")
    b.attach(i, root, "proof.txt")
    b.discard(i, b.discard(i))
    assert not list((root.parent / "attachments").iterdir())
    with p.c.transaction() as db:
        assert not db.execute("SELECT 1 FROM history").fetchall()


def test_attaching_a_file_while_it_is_deleted(project, monkeypatch):
    """The same content is stored just as the only task that used it goes away."""
    import shutil

    p, root = project
    b = Board(p.c)
    (root / "proof.txt").write_text("proof")
    first, second = b.add("lab", "First"), b.add("lab", "Second")
    b.attach(first, root, "proof.txt")
    copy = shutil.copyfile

    def deleted_after_copy(*args):
        copy(*args)
        b.change(first, "Delete")

    monkeypatch.setattr(shutil, "copyfile", deleted_after_copy)
    b.attach(second, root, "proof.txt")
    (stored,) = (root.parent / "attachments").iterdir()
    assert stored.read_text() == "proof"


def test_older_history_is_kept(project):
    p, root = project
    with p.c.transaction() as db:
        db.execute(
            "CREATE TABLE history(id INTEGER PRIMARY KEY,task INTEGER,at REAL,author TEXT,body TEXT)"
        )
        db.execute("CREATE INDEX task_history ON history(task,id)")
        db.execute("INSERT INTO history VALUES(7,1,5.5,'operator','Created')")
        db.execute(
            "CREATE TABLE permissions(id INTEGER PRIMARY KEY,run TEXT,task INTEGER,request TEXT,decision TEXT,reason TEXT)"
        )
        db.execute("INSERT INTO permissions VALUES(3,'r',1,'{}',NULL,NULL)")
    Board(p.c)
    b = Board(p.c)
    with p.c.transaction() as db:
        assert [tuple(r) for r in db.execute("SELECT * FROM history")] == [
            (7, 1, 5.5, "operator", "Created")
        ]
        assert db.execute("SELECT id FROM permissions").fetchone()[0] == 3
        db.execute("DELETE FROM history")
        b.log(db, 1, "operator", "next")
        assert db.execute("SELECT id FROM history").fetchone()[0] == 8
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
    assert "task_history" in names and not any(n.startswith("old_") for n in names)
