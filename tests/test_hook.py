import asyncio
import io
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session

from tossup.cli import (
    Coordinator,
    Refused,
    antigravity,
    antigravity_server,
    hook,
    load,
    server,
)
from tossup.projects import git
from tossup.workers import Factory, connections, hooks


def test_hook(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    e = dict(
        tool_name="mcp__app__new_tool",
        session_id="native",
        tool_use_id="id",
        cwd=str(tmp_path),
        hook_event_name="PreToolUse",
        prompt_id="turn",
    )
    with pytest.raises(Refused):
        hook(c, e, "one")
    c.acquire("one", tmp_path, {"device": ""})
    with pytest.raises(Refused, match="turn ID"):
        hook(c, {k: v for k, v in e.items() if k != "prompt_id"}, "one")
    assert not c.status()[0]["active"]
    hook(c, e, "one")
    with pytest.raises(Refused):
        hook(c, dict(e, session_id="second"), "one")
    with pytest.raises(Refused):
        hook(c, e, "two")
    with pytest.raises(Refused):
        c.release("one")
    hook(c, dict(e, hook_event_name="PostToolUse"), "one")
    c.release("one")


@pytest.mark.parametrize("name", ["My Server", "dot.ted", "plugin:a:b", "plain-name_1"])
def test_client_spelling_of_server_names(tmp_path, name):
    """Claude names tools with only letters, digits, underscores and hyphens."""
    c = Coordinator(tmp_path / "db", {name: "device"})
    tool = "mcp__" + re.sub("[ .:]", "_", name) + "__edit"
    groups = hooks("claude", dict(servers=c.servers), "home")
    assert all(re.search(groups[e][0]["matcher"], tool) for e in groups if "Tool" in e)
    e = dict(tool_name=tool, session_id="s", tool_use_id="1", cwd=str(tmp_path))
    e["prompt_id"] = "turn"
    with pytest.raises(Refused):
        hook(c, dict(e, hook_event_name="PreToolUse"))
    c.acquire("s", tmp_path, {"device": ""})
    hook(c, dict(e, hook_event_name="PreToolUse"))
    assert c.status()[0]["active"] == 1
    hook(c, dict(e, hook_event_name="PostToolUse"))
    c.release("s")


def test_session_without_wrapper(project):
    """A desktop client has no session key. Its hook names the caller of each tool."""
    p, root = project
    c = p.c
    tree = root.parent / "work"
    git(root, "worktree", "add", "-b", "work", str(tree))
    (tree / "Source").mkdir()
    api = server(c)

    def call(session, tool, folder, sent, **args):
        number = str(uuid.uuid4())
        event = dict(session_id=session, tool_use_id=number, cwd=str(folder))
        event["tool_name"] = "mcp__tossup__" + tool
        hook(c, dict(event, hook_event_name="PreToolUse"))
        return use(api, tool, {sent: number}, **args)

    def native(session, folder, event="PreToolUse"):
        e = dict(session_id=session, tool_use_id="n", cwd=str(folder), turn_id="t")
        hook(c, dict(e, tool_name="mcp__app__new_tool", hook_event_name=event))

    claude, codex = "claudecode/toolUseId", "callId"
    target = {"device": ""}
    with pytest.raises(Refused):
        native("one", tree)
    assert "owned" in call("one", "acquire", tree / "Source", claude, targets=target)
    assert "queued" in call("two", "acquire", root, codex, targets=target)
    assert [(r["session"], Path(r["root"])) for r in c.status()] == [
        ("one", tree),
        ("two", root),
    ]
    native("one", tree / "Source")
    native("one", tree, "PostToolUse")
    for session, folder in (("one", root), ("two", root), ("three", tree)):
        with pytest.raises(Refused):
            native(session, folder)
    call("one", "release", tree, claude)
    assert "owned" in call("two", "wait", root, codex, seconds=0)
    native("two", root)


def test_calls_without_completion(tmp_path):
    """A denied call and a failed Codex call end without an event."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})

    def event(name, tool="app__edit", call="", **extra):
        e = dict(session_id="s", tool_use_id=call, cwd=str(tmp_path), **extra)
        e["turn_id"] = "turn"
        hook(c, dict(e, tool_name="mcp__" + tool, hook_event_name=name))

    def active():
        return c.status()[0]["active"]

    event("PreToolUse", call="1")
    event("PostToolUseFailure", call="1")
    assert not active()
    event("PreToolUse", call="2")
    event("PreToolUse", call="3", agent_id="helper")
    event("PreToolUse", "tossup__approve", "4")
    assert active() == 2
    event("PreToolUse", "tossup__release", "5")
    assert active() == 1
    with pytest.raises(Refused, match="Outstanding"):
        c.release("s")
    event("SubagentStop", agent_id="helper")
    c.release("s")


@pytest.mark.parametrize("field", ["prompt_id", "turn_id"])
@pytest.mark.parametrize("reported", [False, True])
def test_interrupted_call_needs_recovery(tmp_path, field, reported):
    """Neither client reports an interrupted call. The next turn has a new ID."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})

    def event(name, turn, tool="app__edit", call="", **extra):
        e = dict(session_id="s", tool_use_id=call, cwd=str(tmp_path), **extra)
        hook(
            c, dict(e, tool_name="mcp__" + tool, hook_event_name=name, **{field: turn})
        )

    event("PreToolUse", "first", call="denied")
    event("PreToolUse", "first", "tossup__status", "1")
    assert not c.status()[0]["active"]
    event("PreToolUse", "first", call="lost")
    if reported:
        event("PostToolUseFailure", "first", call="lost", is_interrupt=True)
    assert bool(c.status()[0]["reason"]) == reported
    event("PreToolUse", "helping", call="help", agent_id="helper")
    assert bool(c.status()[0]["reason"]) == reported  # Another agent has its own turns.
    event("PostToolUse", "helping", call="help", agent_id="helper")
    event("PreToolUse", "second", call="2")
    row = c.status()[0]
    assert row["phase"] == "owned" and "Recover" in row["reason"]
    event("PostToolUse", "second", call="2")
    event("PreToolUse", "second", "tossup__release", "3")
    event("Stop", "second")
    with pytest.raises(Refused, match="Recover"):
        c.release("s")
    assert c.acquire("other", tmp_path, {"device": ""}) == "queued"
    c.reconcile("s", c.status(tickets=True)[0]["ticket"])
    assert c.acquire("other", tmp_path, {"device": ""}) == "owned"


def test_late_completion_clears_an_interruption(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})

    def event(name, turn, call):
        e = dict(session_id="s", cwd=str(tmp_path), tool_name="mcp__app__edit")
        hook(c, dict(e, hook_event_name=name, prompt_id=turn, tool_use_id=call))

    event("PreToolUse", "first", "slow")
    event("PreToolUse", "second", "next")
    assert "Recover" in c.status()[0]["reason"]
    event("PostToolUse", "first", "slow")
    assert not c.status()[0]["reason"]
    event("PostToolUse", "second", "next")
    c.release("s")


def test_session_end_keeps_an_open_call(tmp_path):
    """Only a finished turn proves that its calls returned. Closing the client does not."""
    (tmp_path / "settings.json").write_text(json.dumps({"servers": {"app": "device"}}))
    c = load(tmp_path)

    def send(name, **extra):
        e = dict(session_id="s", cwd=str(tmp_path), hook_event_name=name, **extra)
        hook(c, dict(e, prompt_id="turn"))

    def end():
        args = [sys.executable, "-m", "tossup.cli", "end", str(tmp_path), "s"]
        subprocess.run(args, capture_output=True)
        return c.status()

    call = dict(tool_name="mcp__app__edit", tool_use_id="1")
    c.acquire("s", tmp_path, {"device": ""})
    send("PreToolUse", **call)
    assert end()[0]["active"] == 1
    send("Stop")
    assert not end()
    assert {"Stop", "SessionEnd"} <= hooks("codex", dict(servers={}), "home").keys()


@pytest.mark.parametrize("untrusted", [False, True])
def test_codex_worker_needs_every_tool_hook(tmp_path, untrusted):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    settings = dict(servers=c.servers)
    listed = []
    for event, groups in hooks("codex", settings, tmp_path).items():
        for group in groups:
            listed.append(
                dict(
                    eventName=event[0].lower() + event[1:],
                    enabled=True,
                    trustStatus="untrusted" if untrusted else "trusted",
                    command=group["hooks"][0]["command"],
                    matcher=group.get("matcher"),
                )
            )
    replies = [
        dict(id=1, result={}),
        dict(id=2, result=dict(data=[dict(hooks=listed)])),
    ]
    client = SimpleNamespace(stdin=io.StringIO(), stdout=map(json.dumps, replies))
    task = dict(tree=str(tmp_path), conversation="", run="r", id=1)
    reason = "/hooks" if untrusted else "interrupted"
    with pytest.raises(Refused, match=reason):
        Factory(SimpleNamespace(c=c), settings).codex(client, task, {}, "work")
    assert ("thread/start" in client.stdin.getvalue()) == (not untrusted)


def antigravity_event(
    folder, kind="PreToolUse", server="app", conversation="one", **more
):
    """As Antigravity 1.6 sends it."""
    args = dict(ServerName=server, ToolName="edit", Arguments={})
    call = dict(id="call", name="call_mcp_tool", args=args)
    return dict(
        dict(hookEventName=kind, conversationId=conversation, cwd=str(folder)),
        **(dict(toolCall=call, stepIdx=2) if "Tool" in kind else {}),
        **more,
    )


def test_antigravity_session(project):
    p, root = project
    c = p.c
    api = server(c)

    def send(kind="PreToolUse", folder=root, **more):
        if event := antigravity(c.servers, antigravity_event(folder, kind, **more)):
            hook(c, event)

    def call(tool, conversation="one", **args):
        send(server="tossup", conversation=conversation)
        sent = {"antigravity.google/conversation_id": conversation}
        return use(api, tool, sent, **args)

    send("PreInvocation", invocationNum=0)
    with pytest.raises(Refused, match="Acquire"):
        send()
    assert "owned" in call("acquire", targets={"device": ""})
    assert c.status()[0]["session"] == "one"
    assert "queued" in call("acquire", "two", targets={"device": ""})
    with pytest.raises(Refused):
        send(conversation="two")
    send()
    assert c.status()[0]["active"] == 1
    send("PostToolUse")
    assert not c.status()[0]["active"]
    # A subagent uses its parent's reservation. A call that never ran ends with the turn.
    send(conversation="child", rootConversationId="one")
    send("PreInvocation", invocationNum=1)
    send("Stop", conversation="child", rootConversationId="one")
    assert not c.status()[0]["active"]
    # A cancelled call sends nothing more, or a cancelled Stop. The app may still be working.
    for end in (
        dict(kind="PreInvocation", invocationNum=0),
        dict(kind="Stop", terminationReason="USER_CANCELED"),
    ):
        send()
        send(**end)
        send("Stop", terminationReason="NO_TOOL_CALL")
        with pytest.raises(ToolError, match="Recover"):
            call("release")
        send("PostToolUse")
    assert "released" in call("release")
    with pytest.raises(Refused, match="folder"):
        send(folder="")


def test_antigravity_server_names():
    servers = {"Blender": "blender", "blender_two": "other", "a.b": "x"}

    def match(name, server=None):
        return antigravity_server(
            servers, dict(name=name, args=dict(ServerName=server))
        )

    assert match("call_mcp_tool", "blender") == "Blender"
    assert match("call_mcp_tool", "tossup") == "tossup"
    assert match("call_mcp_tool", "a_b") == "a.b"
    assert match("mcp_Blender_edit") == "Blender"
    assert match("mcp_blender_two_edit") == "blender_two"
    assert not match("call_mcp_tool", "files")
    assert not match("mcp_files_edit")
    assert not match("run_command", "Blender")
    matcher = hooks("antigravity", dict(servers=servers), "home")["PreToolUse"][0]
    for name in ("call_mcp_tool", "mcp_Blender_edit", "mcp_tossup_wait"):
        assert re.search(matcher["matcher"], name)
    assert not re.search(matcher["matcher"], "run_command")


def test_antigravity_is_always_answered(tmp_path):
    """It runs the call if a hook fails, so every failure has to be a denial."""

    def run(event):
        command = [sys.executable, "-m", "tossup.cli", "hook", str(tmp_path)]
        env = {k: v for k, v in os.environ.items() if k != "TOSSUP_SESSION"}
        text = json.dumps(event, ensure_ascii=False).encode()
        done = subprocess.run(command, input=text, capture_output=True, env=env)
        assert done.returncode == 0
        return json.loads(done.stdout)

    folder = tmp_path / "Café"
    folder.mkdir()
    event = antigravity_event(folder)
    assert run(event)["decision"] == "deny"  # No profile
    (tmp_path / "settings.json").write_text('{"servers": {"app": "device"}}')
    answer = run(event)
    assert answer["decision"] == "deny" and "Acquire" in answer["reason"]
    assert run(antigravity_event(tmp_path, server="files")) == {}
    assert run(antigravity_event(tmp_path, "Stop")) == {}
    assert run(dict(hookEventName="PreToolUse"))["decision"] == "deny"


def test_antigravity_worker_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini/GEMINI.md").write_text("Never post")
    settings = dict(servers={"app": "device"}, native={"app": {"command": "x"}})
    flag, folder = connections(settings, "antigravity", tmp_path / "home")
    folder = Path(folder)
    assert flag == "--gemini-dir" and (folder / "GEMINI.md").read_text() == "Never post"
    servers = json.loads((folder / "config/mcp_config.json").read_text())["mcpServers"]
    assert set(servers) == {"app", "tossup"}
    assert all(s["timeoutSeconds"] == 3600 for s in servers.values())
    assert (
        "PreToolUse" in json.loads((folder / "config/hooks.json").read_text())["tossup"]
    )


def test_unreported_call_is_refused(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    for sent in ({}, {"callId": "unknown"}):
        with pytest.raises(ToolError, match="hook"):
            use(server(c), "acquire", sent, targets={"device": ""})
    assert not c.status()


def use(api, tool, sent, **args):
    async def run():
        async with create_connected_server_and_client_session(api) as client:
            return await client.call_tool(tool, args, meta=sent)

    result = asyncio.run(run())
    text = "".join(getattr(x, "text", "") for x in result.content)
    if result.isError:
        raise ToolError(text)
    return text


def test_codex_worker_hears_why_it_was_denied(project):
    p, root = project
    settings = dict(servers=p.c.servers)
    trusted = [
        dict(
            eventName=event[0].lower() + event[1:],
            enabled=True,
            trustStatus="trusted",
            command=group["hooks"][0]["command"],
            matcher=group.get("matcher"),
        )
        for event, groups in hooks("codex", settings, root.parent).items()
        for group in groups
    ]
    asked = dict(threadId="thread", turnId="turn", command="rm data")
    unmatched = dict(turnId=None)
    replies = [
        dict(id=1, result={}),
        dict(id=2, result=dict(data=[dict(hooks=trusted)])),
        dict(id=3, result=dict(thread=dict(id="thread"))),
        dict(id=4, result=dict(turn=dict(id="turn"))),
        dict(id=7, method="item/commandExecution/requestApproval", params=asked),
        dict(id="denied", error=dict(message="cannot steer")),
        dict(id=8, method="mcpServer/elicitation/request", params=unmatched),
        dict(id=9, method="item/commandExecution/requestApproval", params=asked),
        dict(
            method="turn/completed",
            params=dict(threadId="thread", turn=dict(id="turn", status="completed")),
        ),
    ]
    answers = iter([("deny", "Keep the data"), ("deny", "Not now"), ("allow", "")])
    board = SimpleNamespace(c=p.c, ask=lambda *_: next(answers))
    sent = io.StringIO()
    client = SimpleNamespace(
        stdin=SimpleNamespace(write=sent.write, flush=sent.flush, close=lambda: None),
        stdout=map(json.dumps, replies),
    )
    factory = Factory(board, settings)
    factory.update = lambda *_, **__: None
    factory.codex(client, dict(tree=str(root), conversation="", run="r"), {}, "work")
    said = [json.loads(line) for line in sent.getvalue().splitlines()][-5:]
    # The reason goes first, so the agent reads it together with the denial.
    for steer, reply, reason in (
        (said[0], said[1], "Keep the data"),
        (said[2], said[3], "Not now"),
    ):
        assert steer["method"] == "turn/steer"
        assert steer["params"]["threadId"] == "thread"
        assert steer["params"]["expectedTurnId"] == "turn"
        assert reason in steer["params"]["input"][0]["text"]
        assert "decline" in reply["result"].values()
    assert said[4] == dict(id=9, result=dict(decision="accept"))
