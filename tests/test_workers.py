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
from tossup.workers import Factory, hooks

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


@pytest.mark.parametrize("phase", ["owned", "preparing", "busy", "releasing", "recovery"])
def test_stop_leaves_unfinished_app_work_for_recovery(project, client, phase):
    f = factory_for(project)
    c = f.board.c
    task, run = working(f, client.row)
    c.acquire(run, project[1], {"device": ""})
    with c.transaction() as db:
        db.execute("UPDATE requests SET phase=?", (phase,))
    f.stop(task, run)
    with c.transaction() as db:
        bodies = [r[0] for r in db.execute("SELECT body FROM history WHERE author='factory' ORDER BY id")]
    assert stage(f) == "Stuck" and "Stopped " in bodies
    # Only an idle reservation can be released.
    assert [r["phase"] for r in c.status()] == ["recovery"] * (phase != "owned")
    assert ("Reserved device" in bodies) == (phase != "owned")


def test_a_refused_release_says_why(project, client):
    f = factory_for(project)
    c = f.board.c

    def busy(root, target):
        raise Refused("The app is busy")

    c.apps["device"] = SimpleNamespace(prepare=lambda *_: None, release=busy)
    task, run = working(f, client.row)
    c.acquire(run, project[1], {"device": ""})
    f.stop(task, run)
    with c.transaction() as db:
        bodies = [r[0] for r in db.execute("SELECT body FROM history")]
    assert "Stopped Release the agent's apps in the tray. Tossup could not: The app is busy" in bodies
    assert [r["phase"] for r in c.status()] == ["owned"]


def test_agents_are_told_how_to_use_tossup(project):
    import asyncio

    from tossup.cli import server

    f = factory_for(project)
    c, root = f.board.c, project[1]
    _, run = working(f, "[]")
    f.update(dict(run=run), tree=str(root))
    c.apps["device"] = SimpleNamespace(instructions="Device: the target is a file.")
    api = server(c, run, root)
    tools = {t.name: t.description for t in asyncio.run(api.list_tools())}
    assert "task_ask" in tools and "status" in tools
    assert not [name for name, about in tools.items() if not about]
    assert api.instructions.endswith("Device: the target is a file.")
    # Codex cuts the rest off.
    assert len(api.instructions.split("\n")[0]) < 240


def test_a_missing_client_is_named(project):
    f = factory_for(project, models={"demo": dict(agent="claude", enabled=True, exe="no-such-client")})
    queued(f)
    f.work(f.board.take(f.settings))
    with f.board.c.transaction() as db:
        outcome = db.execute("SELECT body FROM history ORDER BY id DESC").fetchone()[0]
    assert outcome.startswith("Stuck Could not find no-such-client")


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


def test_an_application_that_cannot_be_checked(project, client):
    """It matters only while something is left to stop."""
    f = factory_for(project)

    def unknown():
        raise RuntimeError("Another process has this ID")

    f.board.c.apps["device"] = SimpleNamespace(process=unknown)
    task, _ = working(f, client.row)
    with pytest.raises(RuntimeError):
        f.stop(task)
    assert client.process.poll() is None and stage(f) == "Working"
    client.process.kill()
    client.process.wait(5)
    f.stop(task)
    assert stage(f) == "Stuck"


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


# Codex's messages, as its app server's own schema describes them.
IDS = dict(threadId="thread", turnId="turn", startedAtMs=1)


def started(**item):
    return dict(method="item/started", params=dict(IDS, item=item))


def completed(thread="thread", turn="turn", status="completed"):
    ended = dict(id=turn, items=[], status=status)
    return dict(method="turn/completed", params=dict(threadId=thread, turn=ended))


def codex(project, *events, answer=("allow", "")):
    """Run a scripted Codex turn. Returns what the board was asked, and the replies by ID."""
    p, root = project
    f = factory_for(project)
    listed = [
        dict(
            eventName=event[0].lower() + event[1:],
            enabled=True,
            trustStatus="trusted",
            command=group["hooks"][0]["command"],
            matcher=group.get("matcher"),
        )
        for event, groups in hooks("codex", f.settings, root.parent).items()
        for group in groups
    ]
    replies = [
        dict(id=1, result={}),
        dict(id=2, result=dict(data=[dict(hooks=listed)])),
        dict(id=3, result=dict(thread=dict(id="thread"))),
        dict(id=4, result=dict(turn=dict(id="turn"))),
    ]
    asked, sent = [], []
    f.board = SimpleNamespace(
        c=p.c, ask=lambda run, request: asked.append(request) or answer
    )
    f.update = lambda *_, **__: None
    stdin = SimpleNamespace(write=sent.append, flush=lambda: None, close=lambda: None)
    client = SimpleNamespace(stdin=stdin, stdout=map(json.dumps, [*replies, *events]))
    f.codex(client, dict(tree=str(root), conversation="", run="r"), {}, "work")
    messages = [json.loads(m) for m in "".join(sent).splitlines()]
    return asked, {m["id"]: m for m in messages if "id" in m}


def test_codex_requests_show_what_would_happen(project):
    change = dict(path="a.txt", kind=dict(type="add"), diff="first")
    updated = dict(change, diff="second")
    edit = dict(IDS, itemId="edit")
    command = dict(command="del a", cwd="C:/lab", commandActions=[])
    asks = "item/{}/requestApproval".format
    asked, replies = codex(
        project,
        started(id="edit", type="fileChange", status="inProgress", changes=[change]),
        dict(id=10, method=asks("fileChange"), params=edit),
        dict(
            method="item/fileChange/patchUpdated",
            params=dict(IDS, itemId="edit", changes=[updated]),
        ),
        # A retry outside the sandbox asks again for the same item.
        dict(id=11, method=asks("fileChange"), params=dict(edit, grantRoot="C:/lab")),
        started(id="run", type="commandExecution", status="inProgress", **command),
        dict(id=12, method=asks("commandExecution"), params=dict(IDS, itemId="run")),
        dict(
            id=13,
            method=asks("permissions"),
            params=dict(
                IDS, itemId="p", cwd="C:/lab", permissions=dict(network=dict(enabled=True))
            ),
        ),
        completed(),
    )
    assert [a.get("item") for a in asked] == [
        dict(changes=[change]),
        dict(changes=[updated]),
        command,
        None,
    ]
    assert [a.get("lasts") for a in asked] == [
        None,
        "Until this session ends",
        None,
        "Until this turn ends",
    ]
    assert asked[0]["method"] == asks("fileChange") and asked[0]["details"] == edit
    assert [replies[i]["result"].get("decision") for i in (10, 11, 12)] == ["accept"] * 3
    assert replies[13]["result"]["scope"] == "turn"


def test_codex_requests_that_cannot_be_shown_are_refused(project):
    change = dict(path="a.txt", kind=dict(type="add"), diff="first")
    edit = dict(id="edit", type="fileChange", status="inProgress", changes=[change])
    shell = dict(id="run", type="commandExecution", command="python", cwd="C:/lab")
    asks = "item/{}/requestApproval".format
    typing = dict(IDS, itemId="run", kind="writeStdin")
    asked, replies = codex(
        project,
        dict(id=10, method=asks("fileChange"), params=dict(IDS, itemId="unknown")),
        started(**edit),
        dict(method="item/completed", params=dict(IDS, item=edit)),
        dict(id=11, method=asks("fileChange"), params=dict(IDS, itemId="edit")),
        dict(id=12, method=asks("commandExecution"), params=dict(IDS, itemId="none")),
        started(**shell),
        dict(id=13, method=asks("commandExecution"), params=typing),
        dict(id=14, method="item/tool/requestUserInput", params=dict(IDS, itemId="q")),
        completed(),
    )
    assert not asked
    assert [replies[i]["result"] for i in range(10, 14)] == [dict(decision="decline")] * 4
    assert "cannot show" in replies["denied"]["params"]["input"][0]["text"]
    assert replies[14]["error"]["code"] == -32601


def test_codex_ignores_what_other_turns_and_requests_report(project):
    unrelated = [
        completed("child"),
        completed(turn="earlier", status="failed"),
        dict(id=4, result=dict(turn=dict(id="earlier"))),
        dict(id=77, error=dict(code=1, message="not ours")),
    ]
    with pytest.raises(Refused, match="closed before it finished"):
        codex(project, *unrelated)
    codex(project, *unrelated, completed())
    with pytest.raises(Refused, match="failed"):
        codex(project, completed(status="failed"))
    failed = completed(status="failed")
    failed["params"]["turn"]["error"] = dict(message="The model is overloaded", codexErrorInfo=None)
    with pytest.raises(Refused, match="^The model is overloaded$"):
        codex(project, failed)


def test_an_approved_retry_is_recognised_once(project):
    f = factory_for(project)
    queued(f)
    run = f.board.take(f.settings)["run"]

    def request(n, **changed):
        sent = dict(threadId="t", turnId=f"turn{n}", itemId=f"i{n}", startedAtMs=n)
        sent |= dict(approvalId=f"a{n}", command="del a", cwd="C:/lab") | changed
        method = "item/commandExecution/requestApproval"
        item = dict(id=f"i{n}", command=sent["command"], startedAtMs=n, processId=str(n))
        return workers.approval(method, sent, item)

    def allow():
        with f.board.c.transaction() as db:
            db.execute(
                "INSERT INTO permissions(run,task,request,decision) VALUES(?,1,?,'allow')",
                (run, json.dumps(dict(appeal="please", original=request(1)))),
            )

    allow()
    assert f.board.ask(run, request(2), 0) == ("allow", "")
    assert f.board.ask(run, request(3), 0) == ("deny", "expired")
    for changed in (dict(command="del b"), dict(cwd="C:/"), dict(kind="other")):
        allow()
        assert f.board.ask(run, request(2, **changed), 0) == ("deny", "expired")


def app_call(i, server="app", tool="work"):
    """A call to an app, and the prompt that follows it. The prompt does not name the call."""
    item = dict(id=f"exec-{i}", type="mcpToolCall", status="inProgress", arguments={})
    meta = dict(codex_approval_kind="mcp_tool_call", tool_name=tool, tool_params={})
    asked = dict(threadId="thread", turnId="turn", serverName=server, mode="form")
    asked |= dict(message="Allow?", requestedSchema=dict(type="object", properties={}))
    return [
        started(**item, server=server, tool=tool),
        dict(id=i, method="mcpServer/elicitation/request", params=asked | dict(_meta=meta)),
    ]


ACCEPTED = dict(action="accept", content={})


def test_codex_app_calls_need_the_hook_and_not_the_operator(project):
    p, root = project
    p.c.servers["other"] = "device"
    p.c.acquire("r", root, {"device": ""})
    for i in (10, 11):
        p.c.begin("r", "app", f"exec-{i}", root, turn="turn")
    asked, replies = codex(project, *app_call(10), *app_call(11), completed())
    assert not asked
    assert [replies[i]["result"] for i in (10, 11)] == [ACCEPTED] * 2
    call, prompt = app_call(10)
    elsewhere = dict(prompt, params=dict(prompt["params"], threadId="child"))
    for unchecked in (
        app_call(12),
        app_call(10, server="other"),
        [call, app_call(10, tool="more")[1]],
        [call, elsewhere],
        # One checked call does not cover a second one beside it.
        [call, app_call(12)[0], prompt, dict(prompt, id=12)],
    ):
        with pytest.raises(Refused, match="hooks"):
            codex(project, *unchecked, completed())
    # Ended calls are no longer in progress.
    ended = dict(method="item/completed", params=call["params"])
    with pytest.raises(Refused, match="hooks"):
        codex(project, call, ended, prompt, completed())


def test_codex_asks_the_operator_about_other_prompts(project):
    own = app_call(10)[1]
    del own["params"]["_meta"]
    personal = app_call(11, server="personal")
    asked, replies = codex(project, own, *personal, completed())
    assert [a["details"]["serverName"] for a in asked] == ["app", "personal"]
    assert [replies[i]["result"] for i in (10, 11)] == [ACCEPTED] * 2


def test_codex_prompts_for_every_app_but_not_for_tossup(project, monkeypatch):
    f = factory_for(
        project,
        models={"demo": dict(agent="codex", enabled=True)},
        native={"app": dict(url="http://127.0.0.1:1/mcp")},
    )
    queued(f)
    popen, flags = subprocess.Popen, []

    def start(args, **options):
        if args[0] != "codex":
            return popen(args, **options)
        flags.extend(args)
        raise OSError("not started")

    monkeypatch.setattr(workers.subprocess, "Popen", start)
    f.work(f.board.take(f.settings))
    modes = [a.rpartition("=")[2] for a in flags if "approval_mode" in a]
    assert modes == ['"approve"', '"prompt"']
