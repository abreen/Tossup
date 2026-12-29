"""Antigravity workers speak the Agent Client Protocol."""

import json

from .cli import antigravity_server
from .core import Refused


def permitted(board, run, call):
    """Reservations guard shared apps, so their calls skip the board once Tossup's hook has
    recorded them."""
    server = antigravity_server(
        board.c.servers, dict(name=call.get("name", ""), args=call.get("args"))
    )
    if server == "tossup":
        return "allow", ""
    if server:
        with board.c.transaction() as db:
            if db.execute(
                "SELECT 1 FROM calls WHERE session=? AND id=? AND server=?",
                (run, call["toolCallId"], server),
            ).fetchone():
                return "allow", ""
        raise Refused("Antigravity did not run Tossup's hooks. Update it and try again")
    # A repeated request differs only in its ID.
    request = {k: v for k, v in call.items() if k != "toolCallId"}
    return board.ask(run, dict(request, id=call["toolCallId"]))


def converse(factory, process, task, model, prompt):
    def send(**payload):
        print(json.dumps({"jsonrpc": "2.0", **payload}), file=process.stdin, flush=True)

    waiting = None

    def request(i, method, **params):
        nonlocal waiting
        waiting = i
        send(id=i, method=method, params=params)

    request(
        1,
        "initialize",
        protocolVersion=1,
        clientCapabilities={},
        clientInfo={"name": "tossup", "version": "1"},
    )

    def say(i, text):
        content = [dict(type="text", text=text)]
        request(i, "session/prompt", sessionId=session, prompt=content)

    session = task["conversation"]
    messages = []
    denied = ""
    for line in process.stdout:
        event = json.loads(line)
        i = event.get("id")
        if event.get("method"):
            data = event.get("params", {})
            if event["method"] == "session/request_permission":
                choice = {"outcome": "cancelled"}
                decision, reason = permitted(
                    factory.board, task["run"], data["toolCall"]
                )
                if decision != "allow":
                    denied = f"Your request was denied: {reason or 'no reason given'}"
                wanted = "allow_once" if decision == "allow" else "reject_once"
                for opt in data["options"]:
                    if opt["kind"] == wanted:
                        choice = dict(outcome="selected", optionId=opt["optionId"])
                        break
                send(id=i, result=dict(outcome=choice))
            elif i is not None:
                send(id=i, error=dict(code=-32601, message="Unsupported request"))
            elif event["method"] == "session/update":
                u = data.get("update", {})
                if u.get("sessionUpdate") == "agent_message_chunk":
                    messages.append(u["content"].get("text", ""))
            continue
        if i != waiting:
            continue
        if "error" in event:
            raise Refused(event["error"])
        result = event["result"]
        if i == 1:
            params = dict(cwd=task["tree"], mcpServers=[])  # Its folder lists them.
            if session:
                params.update(sessionId=session)
            request(2, "session/resume" if session else "session/new", **params)
        elif i == 2:
            session = result.get("sessionId") or session
            factory.update(task, conversation=session)
            request(3, "session/set_mode", sessionId=session, modeId="default")
        elif i == 3:
            request(
                4,
                "session/set_model",
                sessionId=session,
                modelId=model.get("model") or task["model"],
            )
        elif i == 4 and model.get("effort"):
            request(
                5,
                "session/set_config_option",
                sessionId=session,
                configId="thought_level",
                value=model["effort"],
            )
        elif i in (4, 5):
            say(6, prompt)
        elif i >= 6:
            if result["stopReason"] != "end_turn":
                raise Refused(result["stopReason"])
            if denied:  # A denial ends the turn and has no room for a reason.
                say(i + 1, denied)
                denied = ""
                continue
            if messages:
                with factory.board.c.transaction() as db:
                    factory.board.log(db, task["id"], "worker", "".join(messages))
            process.stdin.close()
            return
    raise Refused("Interrupted ACP worker")
