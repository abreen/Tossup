import asyncio
import io
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session

from tossup import cli
from tossup.cli import (
    Coordinator,
    Refused,
    antigravity,
    antigravity_server,
    check_clients,
    check_servers,
    check_settings,
    hook,
    load,
    server,
)
from tossup.projects import git
from tossup.workers import Factory, client_config, connections, hooks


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
        if sent == codex:  # It sends its turn with every call.
            event["turn_id"] = "t"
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


def codex_log(call, **item):
    """A line that Codex 0.179 wrote, with the given call and outcome."""
    item = dict(type="McpToolCall", id=call, server="app", tool="edit", **item)
    item["duration"] = {"secs": 0, "nanos": 1755300}
    payload = dict(type="item_completed", thread_id="s", turn_id="t", item=item)
    record = dict(timestamp="2026-12-29T03:48:08.302Z", ordinal=22, type="event_msg")
    return json.dumps(dict(record, payload=payload)) + "\n"


FAILED = dict(
    status="failed",
    result=dict(content=[dict(type="text", text="no F")], isError=True),
)
REJECTED = dict(status="failed", error=dict(message="user rejected MCP tool call"))


def claude_log(
    task, status="completed", operation="enqueue", kind="queue-operation", result=None
):
    """A line that Claude Code 2.1.334 wrote when a call in the background ended."""
    text = f"<task-notification>\n<task-id>{task}</task-id>\n<status>{status}</status>\n<summary>MCP task {task} (app/edit) {status}.</summary>\n"
    if result:
        text += f"<result>\n{result}\n</result>\n"
    text += "</task-notification>"
    record = dict(type=kind, operation=operation, sessionId="s", content=text)
    return json.dumps(dict(record, timestamp="2026-12-29T03:52:11.172Z")) + "\n"


def moved(task):
    text = f'MCP tool "app/edit" is still running after 120s. It was moved to the background as task {task} and keeps running; you\'ll receive a notification with the result when it completes.'
    return [dict(type="text", text=text)]


def test_codex_call_needs_its_result(tmp_path):
    """A Codex script can end its turn, or call Tossup, while its app call still runs. A
    failed call sends no event."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    log = tmp_path / "rollout.jsonl"
    c.acquire("s", tmp_path, {"device": ""})

    def send(kind, turn="t", **more):
        path = str(log)
        hook(c, tool_event(tmp_path, kind, turn_id=turn, transcript_path=path, **more))

    def settle(line=""):
        with log.open("a") as file:
            file.write(line)
        send("PreToolUse", tool="tossup__status", call="next")
        return not c.status()[0]["active"]

    send("PreToolUse", call="exec-1")
    assert not settle()  # No log yet
    unproven = [
        codex_log("exec-1", status="failed", error=dict(message="timed out")),
        codex_log("exec-1", status="failed", result=None),
        codex_log("exec-12", **FAILED),
        codex_log("exec-2", status="completed", result=codex_log("exec-1", **FAILED)),
        json.dumps(dict(type="event_msg", payload=codex_log("exec-1", **FAILED))) + "\n",
        '["McpToolCall", "exec-1"]\n',
        codex_log("exec-1", **FAILED)[:-20] + "\n",
    ]
    assert not settle("".join(unproven))
    c.settle("s")  # A worker's normal exit proves no more.
    assert c.status()[0]["active"] == 1
    send("Stop")
    assert "Recover" in c.status()[0]["reason"]
    with pytest.raises(Refused, match="Outstanding"):
        c.release("s")
    # The record can come late, and a later turn can find it.
    with log.open("a") as file:
        file.write(codex_log("exec-1", **FAILED))
    send("PreToolUse", "later", call="exec-3")
    assert c.status()[0]["active"] == 1 and not c.status()[0]["reason"]
    assert settle(codex_log("exec-3", **REJECTED))
    send("PreToolUse", call="exec-4")
    send("PostToolUse", call="exec-4")
    c.release("s")


def test_claude_call_in_the_background(tmp_path):
    """Claude reports a long call as finished when it moves it to the background."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    log = tmp_path / "session.jsonl"
    c.acquire("s", tmp_path, {"device": ""})

    def send(kind, turn="t", **more):
        path = str(log)
        more.update(prompt_id=turn, transcript_path=path)
        hook(c, tool_event(tmp_path, kind, **more))

    def waiting():
        [row] = c.status()
        return row["active"] == 1 and "background" in row["reason"]

    send("PreToolUse")
    send("PostToolUse", tool_response=moved("kfx5w34pj"))
    assert waiting()
    send("PreToolUse", tool="tossup__status", call="2")
    send("Stop")
    send("PreToolUse", "next", call="3")
    assert "background" in c.status()[0]["reason"]
    send("PostToolUse", "next", call="3", tool_response='{"result":"done"}')
    assert waiting()
    log.write_text(
        claude_log("other")
        + claude_log("kfx5w34pj", "killed")
        + claude_log("kfx5w34pj", kind="user")
        + claude_log("kfx5w34pj", operation="remove")
        + json.dumps(dict(type="queue-operation", content=claude_log("kfx5w34pj")))
        + "\n"
    )
    send("Stop", "next")
    assert waiting()
    with pytest.raises(Refused, match="Outstanding"):
        c.release("s")
    with log.open("a") as file:
        file.write(claude_log("kfx5w34pj"))
    send("Stop", "notified")
    c.release("s")


@pytest.mark.parametrize(
    "status, result, over",
    [
        (
            "failed",
            "Task failed: Parameter error: Unable to import JSON value into property script Unable to import JSON string into CodeBlock property script.",
            True,
        ),
        (
            "failed",
            'Task failed: RuntimeError: line 6: KeyError: "no F"\nTraceback (script frames only):\n  File "&lt;script&gt;", line 6',
            True,
        ),
        (
            "failed",
            'Task failed: MCP server "app" tool "edit" sent no response or progress for 1800s; aborting.',
            False,
        ),
        (
            "failed",
            'Task failed: MCP server "app" connection closed before the tool call was answered. The tool may have run: check whether it did before running it again.',
            False,
        ),
        ("failed", "Task failed: MCP error -32000: Connection closed", False),
        ("failed", "Something new", False),
        ("failed", None, False),
        (
            "stopped",
            "Task outcome unknown: the server rejected this task's id (error -32602), which normally means it no longer knows the task.",
            False,
        ),
    ],
)
def test_background_call_that_did_not_complete(tmp_path, status, result, over):
    """An error from the server ends the call. Losing track of the server does not."""
    log = tmp_path / "session.jsonl"
    log.write_text(claude_log("other", status, result=result))
    assert not cli.claude_ended(log, "a1")
    log.write_text(claude_log("a1", status, result=result))
    assert cli.claude_ended(log, "a1") == over


@pytest.mark.parametrize(
    "text",
    [
        'MCP tool "app/edit" was moved to the background as task a1 so that a message that arrived while it was running can reach you',
        'MCP tool "app/edit" started server-side task 9. It was moved to the background as task a1 and keeps running on the server',
        'MCP tool "app/edit" started server-side task 9, running in the background as task a1. The server\'s own note follows',
    ],
)
def test_other_moves_to_the_background(text):
    """Claude Code 2.1.334 has these messages too."""
    assert cli.background_task(dict(tool_response=[dict(text=text)])) == "a1"
    assert not cli.background_task(dict(tool_response='{"result":"done"}'))
    assert not cli.background_task({})


@pytest.mark.parametrize("log", [None, "", "missing.jsonl", ".", "\0", 5])
def test_unreadable_log_proves_nothing(tmp_path, log):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})
    event = tool_event(tmp_path, turn_id="t", transcript_path=log)
    hook(c, event)
    hook(c, dict(event, hook_event_name="Stop"))
    assert c.status()[0]["active"] == 1


def test_calls_without_completion(tmp_path):
    """A denied Claude call ends without an event."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})

    def event(name, tool="app__edit", call="", **extra):
        e = dict(session_id="s", tool_use_id=call, cwd=str(tmp_path), **extra)
        e["prompt_id"] = "turn"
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
    log = tmp_path / "log"  # Codex settles a denied call only by its record.
    log.write_text(codex_log("denied", **REJECTED))

    def event(name, turn, tool="app__edit", call="", **extra):
        e = dict(session_id="s", tool_use_id=call, cwd=str(tmp_path), **extra)
        e["transcript_path"] = str(log)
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
    reason = "/hooks" if untrusted else "closed before it finished"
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
    servers = {"Blender": "blender", "blender_two": "blender", "a.b": "x"}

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


def tool_event(folder, kind="PreToolUse", tool="app__edit", call="1", **more):
    e = dict(session_id="s", tool_use_id=call, cwd=str(folder), hook_event_name=kind)
    return dict(e, tool_name="mcp__" + tool, **more)


@pytest.mark.parametrize("kind", ["PostToolUse", "Stop"])
def test_late_report_spares_a_newer_call(tmp_path, kind):
    """A call after Recover can have the ID or the turn of the one it replaced."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    field = "turn_id" if kind == "PostToolUse" else "prompt_id"

    def start(turn):
        c.acquire("s", tmp_path, {"device": ""})
        hook(c, tool_event(tmp_path, **{field: turn}))

    start("first")
    late = tool_event(tmp_path, kind, **{field: "first"})
    began = time.time()
    time.sleep(0.05)
    c.reconcile("s", c.status(tickets=True)[0]["ticket"])
    start("second")
    if kind == "PostToolUse":
        with pytest.raises(Refused, match="Unknown"):
            hook(c, late)
    else:
        hook(c, late, sent=began)
    assert c.status()[0]["active"] == 1 and not c.status()[0]["reason"]
    c.reconcile("s", c.status(tickets=True)[0]["ticket"])
    start("first")
    # Even the turn matches, but this hook started before the call did.
    if kind == "PostToolUse":
        with pytest.raises(Refused, match="Unknown"):
            hook(c, late, sent=began)
    else:
        hook(c, late, sent=began)
    with pytest.raises(Refused, match="Outstanding"):
        c.release("s")
    hook(c, late)
    c.release("s")


def test_claude_completion_after_a_new_prompt(tmp_path):
    """Claude sends the latest prompt's ID, even for a background subagent's older call."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})
    hook(c, tool_event(tmp_path, prompt_id="first", agent_id="helper"))
    done = tool_event(tmp_path, "PostToolUse", prompt_id="second")
    with pytest.raises(Refused, match="Unknown"):
        hook(c, dict(done, agent_id="another"))
    hook(c, dict(done, agent_id="helper"))
    c.release("s")


def test_a_turn_named_interrupted(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})
    hook(c, tool_event(tmp_path, turn_id="first"))
    hook(c, tool_event(tmp_path, "Stop", turn_id="interrupted"))
    with pytest.raises(Refused, match="Recover"):
        c.release("s")


def test_reused_call_id_is_refused(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})
    hook(c, tool_event(tmp_path, turn_id="t"))
    with pytest.raises(Refused, match="reused the ID"):
        hook(c, tool_event(tmp_path, turn_id="t"))
    assert c.status()[0]["active"] == 1


@pytest.mark.parametrize(
    "names, clients",
    [
        (["one.two", "one_two"], "claude codex antigravity"),
        (["app", "app__two"], "claude codex antigravity"),
        (["app", "app_"], "claude codex antigravity"),
        (["one-two", "one_two"], "claude codex antigravity"),
        (["tossup__extra"], "claude codex antigravity"),
        (["tossup"], "claude codex antigravity"),
        (["App", "app"], "antigravity"),
        (["app", "app_two"], "antigravity"),
        (["Tossup"], "antigravity"),
        (["tossup_extra"], "antigravity"),
        (["Blender", "blender-lab"], "antigravity"),
        (["unreal-mcp", "blender-lab", "build"], ""),
    ],
)
def test_ambiguous_server_names(tmp_path, names, clients):
    servers = {name: name + " app" for name in names}
    refused = []
    for client in ("claude", "codex", "antigravity"):
        try:
            hooks(client, dict(servers=servers), "home")
        except Refused as error:
            assert all(f'"{name}"' in str(error) for name in names)
            refused.append(client)
    assert " ".join(refused) == clients
    c = Coordinator(tmp_path / "db", servers)
    for sent, clash in (
        (dict(turn_id="t"), "codex" in refused),
        (dict(prompt_id="t"), "claude" in refused),
    ):
        event = tool_event(tmp_path, tool="tossup__status", **sent)
        if clash:
            with pytest.raises(Refused, match="Rename"):
                hook(c, event)
        else:
            hook(c, event)
    event = antigravity_event(tmp_path, server=names[0])
    if "antigravity" in refused:
        with pytest.raises(Refused, match="Rename"):
            antigravity(servers, event)
    else:
        assert antigravity(servers, event)


@pytest.mark.parametrize("spelled", ["my-lab", "my_lab"])
def test_hyphenated_server(tmp_path, spelled):
    """Codex 0.179 replaces a hyphen in a tool's name. Claude Code keeps it."""
    c = Coordinator(tmp_path / "db", {"my-lab": "device"})
    turn = dict(turn_id="t") if spelled == "my_lab" else dict(prompt_id="t")
    event = tool_event(tmp_path, tool=spelled + "__edit", **turn)
    for client in ("claude", "codex"):
        entry = hooks(client, dict(servers=c.servers), "home")["PreToolUse"][0]
        assert re.search(entry["matcher"], event["tool_name"])
    with pytest.raises(Refused, match="Acquire"):
        hook(c, event)
    c.acquire("s", tmp_path, {"device": ""})
    hook(c, event)
    assert c.status()[0]["active"] == 1
    call = dict(name=f"mcp_{spelled}_edit")
    assert antigravity_server(c.servers, call) == "my-lab"


@pytest.mark.parametrize(
    "error, answered",
    [
        ("no F", True),
        ("The export timed out after 5s", True),
        ('MCP server "app" tool "edit" timed out after 4s', False),
        ('MCP server "app" tool "edit" sent no response or progress for 9s', False),
        ("MCP error -32000: Connection closed", False),
        ("Connection closed", False),
    ],
)
def test_claude_stops_waiting_for_a_call(tmp_path, error, answered):
    """Claude reports a call it gave up on as an ordinary failure."""
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})
    hook(c, tool_event(tmp_path, prompt_id="t"))
    failed = dict(prompt_id="t", error=error, is_interrupt=False)
    hook(c, tool_event(tmp_path, "PostToolUseFailure", **failed))
    hook(c, tool_event(tmp_path, tool="tossup__release", call="2", prompt_id="t"))
    if answered:
        return c.release("s")
    with pytest.raises(Refused, match="Outstanding"):
        c.release("s")
    assert "Recover" in c.status()[0]["reason"]


def test_servers_of_one_app_may_look_alike():
    for client in ("claude", "codex", "antigravity"):
        check_servers({"one.two": "app", "one_two": "app", "one": "app"}, client)


@pytest.mark.parametrize("servers", [{"app": None}, {"": "app"}, {"app": []}])
def test_malformed_server_map(servers):
    with pytest.raises(Refused, match="must map"):
        check_servers(servers, "claude")


def run_hook(home, event, client="", folder=None, code=None):
    """Run the hook as its own process, as clients do."""
    command = [sys.executable, "-I", *(["-c", code] if code else ["-m", "tossup.cli"])]
    command += ["hook", str(home), *([client] if client else [])]
    env = {k: v for k, v in os.environ.items() if k != "TOSSUP_SESSION"}
    text = event if isinstance(event, bytes) else json.dumps(event).encode()
    return subprocess.run(command, input=text, capture_output=True, env=env, cwd=folder)


def test_malformed_hook_input_is_refused(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text('{"servers": {"app": "device"}}')
    good = tool_event(tmp_path, turn_id="t")
    assert b"Acquire" in run_hook(tmp_path, good).stderr

    def denied(event, client=""):
        done = run_hook(tmp_path, event, client)
        assert b"Tossup refused" in done.stderr and b"Traceback" not in done.stderr
        if client:
            assert json.loads(done.stdout)["decision"] == "deny"
        assert done.returncode == (0 if client else 2)

    for bad in (b"null", b"[]", b"{}", b'{"hook_event_name": "PreTo'):
        denied(bad)
        denied(bad, "antigravity")
    for field in ("tool_name", "session_id", "tool_use_id", "cwd"):
        denied({k: v for k, v in good.items() if k != field})
    call = antigravity_event(tmp_path)
    denied(dict(call, conversationId=""), "antigravity")
    for args in (None, {}, [], dict(ServerName="")):
        call["toolCall"]["args"] = args
        denied(call, "antigravity")
    for servers in ([], "app", None):
        settings.write_text(json.dumps(dict(servers=servers)))
        denied(good)
        denied(antigravity_event(tmp_path), "antigravity")


def test_slow_check_is_refused_in_time(tmp_path):
    """A client may run the call once its own limit for the hook passes."""
    (tmp_path / "slow.py").write_text(
        "import time\n"
        "class App:\n"
        "    def __init__(self, home): pass\n"
        "    def prepare(self, *_): pass\n"
        "    def release(self, *_): pass\n"
        "    def verify(self, *_): time.sleep(30)\n"
    )
    app = {"module": "slow.py", "class": "App", "options": {}}
    settings = dict(servers={"app": "device"}, apps={"device": app})
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    c = load(tmp_path)
    c.acquire("one", tmp_path, {"device": ""})
    c.acquire("s", tmp_path, {"device": ""})
    code = "import tossup.cli as c; c.DEADLINE = 3; c.main()"
    started = time.monotonic()
    done = run_hook(tmp_path, antigravity_event(tmp_path), "antigravity", code=code)
    answer = json.loads(done.stdout)
    assert done.returncode == 0 and "too long" in answer["reason"]
    c.reconcile("one", c.status(tickets=True)[0]["ticket"])
    c.acquire("s", tmp_path, {"device": ""})
    done = run_hook(tmp_path, tool_event(tmp_path, turn_id="t"), code=code)
    assert done.returncode == 2 and b"too long" in done.stderr
    assert time.monotonic() - started < 25
    # The next call to Tossup in that turn settles the refused one.
    hook(c, tool_event(tmp_path, tool="tossup__release", call="2", turn_id="t"))
    c.release("s")
    for client in ("claude", "codex", "antigravity"):
        for groups in hooks(client, settings, "home").values():
            for run in groups[0].get("hooks", groups):
                assert run["timeout"] == 3 or run["timeout"] > cli.DEADLINE + 10


def test_only_claude_can_block_on_a_failed_hook():
    for client in ("claude", "codex", "antigravity"):
        for event, groups in hooks(client, dict(servers={}), "home").items():
            for run in groups[0].get("hooks", groups):
                blocks = client == "claude" and event == "PreToolUse"
                assert run.get("onFailure") == ("block" if blocks else None)


@pytest.mark.parametrize("queued", [False, True])
def test_session_end_spares_a_newer_reservation(tmp_path, monkeypatch, queued):
    (tmp_path / "settings.json").write_text('{"servers": {"app": "device"}}')
    c = load(tmp_path)
    launched = []
    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "Popen", lambda args, **_: launched.append(args))
        cli.end_session(tmp_path, c, "s")
        assert not launched  # Nothing to release
        if queued:
            c.acquire("first", tmp_path, {"device": ""})
        c.acquire("s", tmp_path, {"device": "old"})
        cli.end_session(tmp_path, c, "s")
        for row in c.status(tickets=True):
            c.reconcile(row["session"], row["ticket"])
        c.acquire("s", tmp_path, {"device": "new"})
        cli.end_session(tmp_path, c, "s")
    stale, current = launched
    assert subprocess.run(stale, capture_output=True).returncode == 2
    assert c.status()[0]["targets"] == {"device": "new"}
    assert subprocess.run(current, capture_output=True).returncode == 0
    assert not c.status()
    # Sessions started before an upgrade name no ticket.
    c.acquire("s", tmp_path, {"device": ""})
    assert subprocess.run(current[:-1], capture_output=True).returncode == 0
    assert not c.status()


def test_call_ids_shared_by_sessions(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    (tmp_path / "other").mkdir()
    api = server(c)

    def report(session, folder=tmp_path, **turn):
        event = tool_event(folder, tool="tossup__status", call="same", **turn)
        hook(c, dict(event, session_id=session))

    report("one", prompt_id="t")
    report("two", turn_id="t")
    with pytest.raises(Refused, match="Another session"):
        report("three", tmp_path / "other", turn_id="t")
    assert '"two"' in use(api, "status", {"callId": "same"})
    assert '"one"' in use(api, "status", {"claudecode/toolUseId": "same"})
    report("three", turn_id="t")
    assert '"three"' in use(api, "status", {"callId": "same"})


def test_hook_ignores_a_project_with_its_own_tossup(tmp_path):
    (tmp_path / "settings.json").write_text('{"servers": {"app": "device"}}')
    fake = tmp_path / "project/tossup"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("")
    (fake / "cli.py").write_text("print('hijacked')")
    settings = dict(servers={"app": "device"})
    command = hooks("claude", settings, tmp_path)["Stop"][0]["hooks"][0]["command"]
    event = json.dumps(tool_event(fake.parent, turn_id="t"))
    done = subprocess.run(
        command, input=event, capture_output=True, text=True, cwd=fake.parent
    )
    assert done.returncode == 2 and "Acquire" in done.stderr
    config = json.loads(client_config(settings, "claude", tmp_path))
    assert config["mcpServers"]["tossup"]["args"][:3] == ["-I", "-m", "tossup.cli"]


def test_codex_configuration_names(tmp_path):
    """Codex 0.179 takes these names from its file, but not dots on its command line."""
    text = "caf\u00e9 \U0001f600"

    def settings(name):
        native = {name: dict(command="x", env={"A b": text})}
        return dict(servers={name: "device"}, native=native)

    for name in ("my.app", "plugin:a", "plain-name_1"):
        read = tomllib.loads(client_config(settings(name), "codex", tmp_path))
        assert read["mcp_servers"][name]["env"] == {"A b": text}
        assert set(read["mcp_servers"]) == {name, "tossup"}
    assert any(
        x.startswith("mcp_servers.plugin:a={")
        for x in connections(settings("plugin:a"), "codex", tmp_path)
    )
    with pytest.raises(Refused, match="my.app"):
        connections(settings("my.app"), "codex", tmp_path)
    worker = dict(models={"m": dict(agent="codex", enabled=True)})
    assert check_clients(settings("my.app"), tmp_path)["codex"] == "ok"
    with pytest.raises(Refused, match="my.app"):
        check_clients(settings("my.app") | worker, tmp_path)
    for name in ("My Server", "caf\u00e9"):
        for make in (client_config, connections):
            with pytest.raises(Refused, match=name):
                make(settings(name), "codex", tmp_path)
            make(settings(name), "claude", tmp_path)
        result = check_clients(settings(name), tmp_path)
        assert result["claude"] == "ok" and name in result["codex"]
        model = dict(agent="codex", enabled=True)
        with pytest.raises(Refused, match=name):
            check_clients(dict(settings(name), models={"m": model}), tmp_path)
    broken = dict(servers={"a": "b"}, native={"a": {"command": None}})
    with pytest.raises(Refused, match="command"):
        client_config(broken, "codex", tmp_path)


def test_check_names_misread_settings():
    model = dict(agent="codex", model="m", effort="low", label="M", enabled=True)
    good = dict(running=1, pool=2, usage=90.5, port=18767, open_board=False)
    good.update(models={"m": model}, default_model="m", factory_prompt="AGENTS.md")
    check_settings({})
    check_settings(good)
    for name, bad in (
        ("running", "1"),
        ("running", True),
        ("running", -1),
        ("pool", 1.5),
        ("usage", "90"),
        ("usage", 101),
        ("port", 0),
        ("open_board", "false"),
        ("default_model", "missing"),
        ("factory_prompt", 1),
        ("models", []),
        ("native", {"app": "command"}),
    ):
        with pytest.raises(Refused, match=name):
            check_settings(dict(good, **{name: bad}))
    for field, bad in (
        ("enabled", "false"),
        ("enabled", 1),
        ("agent", "gemini"),
        ("model", 5),
        ("effort", ["low"]),
        ("exe", ""),
    ):
        with pytest.raises(Refused, match=field):
            check_settings(dict(good, models={"m": dict(model, **{field: bad})}))
