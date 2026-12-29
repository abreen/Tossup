import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import psutil
import pytest

from tossup import workers
from tossup.board import Board
from tossup.core import Refused
from tossup.workers import Factory

SLEEP = "import time; time.sleep(60)"
# Starts a child, says so, then waits.
PARENT = f"import subprocess,sys; print(subprocess.Popen([sys.executable,'-c','{SLEEP}']).pid,flush=True); {SLEEP}"


def factory_for(project, **settings):
    p, _ = project
    models = {"demo": dict(agent="claude", enabled=True)}
    return Factory(
        Board(p.c), dict(dict(servers=p.c.servers, models=models, running=1), **settings)
    )


def queued(f):
    task = f.board.add("lab", "Work", model="demo")
    f.board.change(task, "Ready")
    return task


@pytest.fixture
def client():
    """A client with a child, and how the task's row describes it."""
    p = subprocess.Popen([sys.executable, "-c", PARENT], stdout=subprocess.PIPE)
    child = psutil.Process(int(p.stdout.readline()))
    born = psutil.Process(p.pid).create_time()
    yield SimpleNamespace(process=p, child=child, row=json.dumps([[p.pid, born]]))
    for process in (child, p):
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    p.wait()
    p.stdout.close()


def working(f, row):
    """A run that a Tossup which has since closed was working on."""
    task = queued(f)
    t = f.board.take(f.settings)
    f.update(t, client=row)
    return task, t["run"]


def stage(f):
    return f.board.tasks()[0]["stage"]


def test_stop_after_a_restart(project, client):
    f = factory_for(project)
    task, run = working(f, client.row)
    with pytest.raises(Refused, match="changed"):
        f.stop(task, "an earlier run")
    assert client.process.poll() is None and stage(f) == "Working"
    f.stop(task, run)
    client.process.wait(5)
    assert not client.child.is_running() and stage(f) == "Stuck"


def test_stop_leaves_a_process_that_reused_the_number(project, client):
    f = factory_for(project)
    task, _ = working(f, json.dumps([[client.process.pid, 1.0]]))
    f.stop(task)
    assert client.process.poll() is None and stage(f) == "Stuck"


def test_stop_keeps_an_application(project, client):
    f = factory_for(project)
    f.board.c.apps["device"] = SimpleNamespace(process=lambda: client.child)
    task, _ = working(f, client.row)
    f.stop(task)
    client.process.wait(5)
    assert client.child.is_running()


def test_a_child_that_vanishes_does_not_save_the_client(project, client, monkeypatch):
    f = factory_for(project)
    task, _ = working(f, client.row)
    children = psutil.Process.children

    def vanishing(p):
        if p == client.child:
            raise psutil.NoSuchProcess(p.pid)
        return children(p)

    monkeypatch.setattr(psutil.Process, "children", vanishing)
    f.stop(task)
    client.process.wait(5)


def test_a_task_stays_working_until_everything_stopped(project, client, monkeypatch):
    f = factory_for(project)
    task, _ = working(f, client.row)
    kill, wait = psutil.Process.kill, psutil.wait_procs

    def denied(p):
        if p.pid != client.process.pid:
            raise psutil.AccessDenied(p.pid)
        kill(p)

    monkeypatch.setattr(psutil.Process, "kill", denied)
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, _: wait(procs, 1))
    # The client itself is gone the second time. Its child is still known.
    for _ in range(2):
        with pytest.raises(Refused, match=str(client.child.pid)):
            f.stop(task)
        assert stage(f) == "Working"
    monkeypatch.setattr(psutil.Process, "kill", kill)
    f.stop(task)
    assert not client.child.is_running() and stage(f) == "Stuck"


def test_a_failed_stop_keeps_a_live_run_working(project, monkeypatch):
    f = factory_for(project)
    task = queued(f)
    popen = subprocess.Popen

    def start(args, **options):
        if args[0] == "claude":
            args = [sys.executable, "-c", SLEEP]
        return popen(args, **options)

    monkeypatch.setattr(workers.subprocess, "Popen", start)
    kill = workers.kill

    def surviving(known, apps):
        kill(known, apps)
        return known

    monkeypatch.setattr(workers, "kill", surviving)
    f.paused = False
    f.pump()
    until = time.monotonic() + 20
    while not f.board.tasks()[0]["client"] and time.monotonic() < until:
        time.sleep(0.05)
    with pytest.raises(Refused, match="Could not stop"):
        f.stop(task)
    while f.active and time.monotonic() < until:
        time.sleep(0.05)
    assert not f.active and stage(f) == "Working"
    monkeypatch.setattr(workers, "kill", kill)
    f.stop(task)
    assert stage(f) == "Stuck"


def test_instructions_stay_in_the_worktree(project, monkeypatch):
    p, root = project
    (root.parent / "outside.md").write_text("private")
    f = factory_for(project, factory_prompt="../outside.md")
    queued(f)
    f.work(f.board.take(f.settings))
    with p.c.transaction() as db:
        outcome = db.execute("SELECT body FROM history ORDER BY id DESC").fetchone()[0]
    assert stage(f) == "Stuck" and "inside the worktree" in outcome


def test_pausing_waits_for_a_task_being_chosen(project, monkeypatch):
    """Otherwise Quit could find nothing active, then close Tossup under a new worker."""
    f = factory_for(project)
    queued(f)
    monkeypatch.setattr(f, "work", lambda task: None)
    take, choosing, choose = f.board.take, threading.Event(), threading.Event()

    def slow(settings):
        choosing.set()
        assert choose.wait(5)
        return take(settings)

    monkeypatch.setattr(f.board, "take", slow)
    f.paused = False
    pump = threading.Thread(target=f.pump)
    pump.start()
    assert choosing.wait(5)
    busy = []
    pause = threading.Thread(target=lambda: busy.append(f.pause()))
    pause.start()
    pause.join(0.2)
    assert not busy
    choose.set()
    pump.join()
    pause.join()
    assert busy == [True] and f.paused


@pytest.mark.parametrize("enabled", ["false", "true", 1, None])
def test_only_true_enables_a_model(project, enabled):
    f = factory_for(project, models={"demo": dict(agent="claude", enabled=enabled)})
    queued(f)
    assert not f.board.take(f.settings)
