import io
import json
from types import SimpleNamespace

from tossup.acp import converse


class Output(io.StringIO):
    def close(self):
        pass


def test_protocol():
    events = [dict(id=i, result={"sessionId": "s"}) for i in range(1, 5)]
    events.append(
        dict(
            id=15,
            method="session/request_permission",
            params=dict(toolCall=dict(name="mcp_external_write"), options=[]),
        )
    )
    events.append(dict(id=6, result={"stopReason": "end_turn"}))
    process = SimpleNamespace(stdin=Output(), stdout=map(json.dumps, events))
    factory = SimpleNamespace(update=lambda *a, **kw: None)
    converse(
        factory,
        process,
        dict(tree=".", conversation="", model="chosen"),
        {},
        "work",
        dict(
            TOSSUP_CODE_ONLY="1", TOSSUP_ROOT=".", TOSSUP_SESSION="r", TOSSUP_HOME="."
        ),
    )
    sent = [json.loads(s) for s in process.stdin.getvalue().splitlines()]
    assert sent[-1]["result"]["outcome"]["outcome"] == "cancelled"
    assert sent[-2]["method"] == "session/prompt"
    assert len(sent[1]["params"]["mcpServers"]) == 1
