import io
import json
from types import SimpleNamespace

import pytest

from tossup.acp import converse
from tossup.core import Coordinator, Refused


class Output(io.StringIO):
    def close(self):
        pass


def test_protocol(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device", "other": "device"})
    c.acquire("run", tmp_path, {"device": ""})
    c.begin("run", "app", "checked", tmp_path)
    asked = []

    def ask(run, call):
        asked.append(call)
        return ("deny", "Use the other file") if len(asked) == 1 else ("allow", "")

    options = [dict(kind=k, optionId=k) for k in ("reject_once", "allow_once")]

    def permission(i, call, name="call_mcp_tool", **args):
        call = dict(toolCallId=call, name=name, args=args)
        params = dict(toolCall=call, options=options)
        return dict(id=i, method="session/request_permission", params=params)

    done = dict(stopReason="end_turn")
    events = [dict(id=i, result={"sessionId": "s"}) for i in range(1, 5)]
    events += [
        permission(10, "a", ServerName="tossup"),
        permission(11, "checked", ServerName="app"),
        permission(12, "b", "run_command", CommandLine="del a"),
        dict(id=5, result=done),
        dict(id=99, error="not ours"),
        dict(id=6, result=done),
        permission(13, "c", "run_command", CommandLine="dir"),
        dict(id=7, result=done),
    ]
    process = SimpleNamespace(stdin=Output(), stdout=map(json.dumps, events))
    factory = SimpleNamespace(
        update=lambda *a, **kw: None, board=SimpleNamespace(c=c, ask=ask)
    )
    task = dict(tree=".", conversation="", model="chosen", run="run")
    converse(factory, process, task, {}, "work")
    sent = [json.loads(s) for s in process.stdin.getvalue().splitlines()]
    answers = {
        m["id"]: m["result"]["outcome"]["optionId"] for m in sent if "result" in m
    }
    assert answers == {
        10: "allow_once",
        11: "allow_once",
        12: "reject_once",
        13: "allow_once",
    }
    assert [a["id"] for a in asked] == ["b", "c"]
    prompts = [
        m["params"]["prompt"][0]["text"]
        for m in sent
        if m.get("method") == "session/prompt"
    ]
    assert prompts == ["work", "Your request was denied: Use the other file"]
    for call, name in (("unchecked", "app"), ("checked", "other")):
        unchecked = [*events[:4], permission(10, call, ServerName=name)]
        process = SimpleNamespace(stdin=Output(), stdout=map(json.dumps, unchecked))
        with pytest.raises(Refused, match="hooks"):
            converse(factory, process, task, {}, "work")
