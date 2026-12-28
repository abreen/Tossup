"""ACP workers can do code tasks without connecting unqualified shared applications."""

import json

from .core import Refused
from .workers import interpreter


def converse(factory, process, task, model, prompt, env):
    def send(**payload):
        print(json.dumps({"jsonrpc": "2.0", **payload}), file=process.stdin, flush=True)

    def request(i, method, **params):
        send(id=i, method=method, params=params)

    request(
        1,
        "initialize",
        protocolVersion=1,
        clientCapabilities={},
        clientInfo={"name": "tossup", "version": "1"},
    )
    session = task["conversation"]
    messages = []
    for line in process.stdout:
        event = json.loads(line)
        i = event.get("id")
        if "error" in event:
            raise Refused(event["error"])
        if event.get("method"):
            data = event.get("params", {})
            if event["method"] == "session/request_permission":
                choice = {"outcome": "cancelled"}
                call = data["toolCall"]
                name = call.get("name", "")
                args = call.get("args") or call.get("rawInput") or {}
                server = args.get("ServerName") or args.get("serverName")
                foreign = (
                    name.startswith("mcp_") and not name.startswith("mcp_tossup_")
                ) or (name in ("call_mcp_tool", "mcp_tool") and server != "tossup")
                if not foreign and factory.board.ask(task["run"], call)[0] == "allow":
                    for opt in data["options"]:
                        if opt["kind"] == "allow_once":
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
        result = event["result"]
        if i == 1:
            tool = dict(
                name="tossup",
                command=interpreter(),
                args=["-m", "tossup.cli", "mcp"],
                env=[
                    dict(name=k, value=env[k])
                    for k in (
                        "TOSSUP_HOME",
                        "TOSSUP_ROOT",
                        "TOSSUP_SESSION",
                        "TOSSUP_CODE_ONLY",
                    )
                ],
            )
            params = dict(cwd=task["tree"], mcpServers=[tool])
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
            request(
                6,
                "session/prompt",
                sessionId=session,
                prompt=[dict(type="text", text=prompt)],
            )
        elif i == 6:
            if result["stopReason"] != "end_turn":
                raise Refused(result["stopReason"])
            if messages:
                with factory.board.c.transaction() as db:
                    factory.board.log(db, task["id"], "worker", "".join(messages))
            process.stdin.close()
            return
    raise Refused("Interrupted ACP worker")
