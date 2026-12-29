import importlib.util
import json
import os
import re
import sys
import threading
import time
from itertools import permutations
from pathlib import Path

from .core import Coordinator, Refused


AGENTS = ("claude", "codex", "antigravity")
# Clients stop waiting for a hook after 60 seconds, and may then run the call.
DEADLINE = 45


def read_settings(home):
    settings = json.loads((home / "settings.json").read_text("utf8"))
    if not isinstance(settings, dict) or not isinstance(settings.get("servers"), dict):
        raise Refused("settings.json must map each server to a resource in servers")
    return settings


def load(home):
    settings = read_settings(home)
    apps = {}
    for resource, cfg in settings.get("apps", {}).items():
        spec = importlib.util.spec_from_file_location(resource, home / cfg["module"])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        apps[resource] = getattr(module, cfg["class"])(home, **cfg["options"])
    return Coordinator(home / "state.sqlite", settings["servers"], apps)


def checkout(folder):
    """The Git checkout holding this folder, or the folder itself outside Git."""
    folder = Path(folder).resolve(strict=True)
    return next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder)


def tool_name(name):
    """Clients replace other characters when they name a server's tools. Codex also replaces
    hyphens, which Claude keeps, so compare both names in this form."""
    return re.sub(r"[^a-zA-Z0-9_]", "_", name)


def check_servers(servers, client):
    """Refuse names whose tools this client could spell alike. Owning one app would allow
    calls to another."""
    if not all(isinstance(x, str) and x for x in [*servers, *servers.values()]):
        raise Refused("servers must map server names to resource names")
    # Antigravity ignores case and puts one underscore before the tool.
    folds = client == "antigravity"
    spelled = [("", "tossup_" if folds else "tossup__")]
    for name in servers:
        prefix = tool_name(name) + ("_" if folds else "__")
        spelled.append((name, prefix.casefold() if folds else prefix))
    for (one, short), (two, long) in permutations(spelled, 2):
        if not long.startswith(short) or (
            one and two and servers[one] == servers[two]
        ):
            continue
        if one and two:
            raise Refused(
                f'Rename the server "{one}" or "{two}". Their tools can look the same in {client}'
            )
        raise Refused(
            f'Rename the server "{one or two}". Its tools can look like Tossup\'s own in {client}'
        )


def check_settings(settings):
    """Name every factory and board setting that would be misread."""
    wrong = []

    def expect(ok, name, need):
        if not ok:
            wrong.append(f"{name} must be {need}")

    for name, least, most in (
        ("running", 0, None),
        ("pool", 0, None),
        ("usage", 0, 100),
        ("port", 1, 65535),
    ):
        value = settings.get(name, least)
        number = type(value) is int or (name == "usage" and type(value) is float)
        expect(
            number and least <= value and (most is None or value <= most),
            name,
            f"a number from {least}" + (f" to {most}" if most else ""),
        )
    opens = settings.get("open_board", False)
    expect(type(opens) is bool, "open_board", "true or false")
    prompt = settings.get("factory_prompt", "")
    expect(isinstance(prompt, str), "factory_prompt", "text")
    models = settings.get("models", {})
    if not isinstance(models, dict):
        expect(False, "models", "an object")
        models = {}
    native = settings.get("native", {})
    listed = list(native.values()) if isinstance(native, dict) else [None]
    named = all(isinstance(x, dict) for x in listed)
    expect(named, "native", "an object for each server")
    default = settings.get("default_model", "")
    known = default == "" or default in list(models)
    expect(known, "default_model", "a name in models")
    for name, model in models.items():
        name = f"models.{name}"
        if not isinstance(model, dict):
            expect(False, name, "an object")
            continue
        expect(model.get("agent") in AGENTS, f"{name}.agent", " or ".join(AGENTS))
        enabled = model.get("enabled", False)
        expect(type(enabled) is bool, f"{name}.enabled", "true or false")
        for field in ("model", "effort", "label"):
            value = model.get(field)
            expect(value is None or isinstance(value, str), f"{name}.{field}", "text")
        exe = model.get("exe", "client")
        expect(isinstance(exe, str) and exe, f"{name}.exe", "a program")
    if wrong:
        raise Refused("Correct settings.json: " + ". ".join(wrong))


def check_clients(settings, home):
    """What each client can use. A name that one client cannot use is fine if only the others
    have it, so this fails only when the settings suit none or a model needs that client."""
    from .workers import client_config, connections

    needed = {
        m["agent"] for m in settings.get("models", {}).values() if m.get("enabled")
    }
    result = {}
    for agent in AGENTS:
        try:
            client_config(settings, agent, home)
            if agent == "codex" and agent in needed:  # Its workers accept fewer names.
                connections(settings, agent, home)
            result[agent] = "ok"
        except Refused as error:
            result[agent] = str(error)
    for agent, state in result.items():
        # The other clients refuse every name that Claude cannot tell apart.
        if state != "ok" and (agent == "claude" or agent in needed):
            raise Refused(state)
    return result


def antigravity_server(servers, call):
    """Antigravity names the server in the arguments, or in the name of a preloaded tool."""
    name = tool_name(call["name"]).casefold()
    asked = tool_name((call.get("args") or {}).get("ServerName") or "").casefold()
    for server in sorted(["tossup", *servers], key=len, reverse=True):
        spelled = tool_name(server).casefold()
        if name.startswith(f"mcp_{spelled}_") or (
            name == "call_mcp_tool" and asked == spelled
        ):
            return server


def antigravity(servers, event):
    """Its hook event as Claude would send it, or None when there is nothing to check."""
    kind = event.get("hookEventName")
    agent = event.get("conversationId")
    if not agent or not isinstance(agent, str):
        raise Refused("Antigravity sent no conversation ID")
    session = event.get("rootConversationId") or agent
    # It sends no turn ID, but counts from zero in each turn. Calls run one at a time, so any
    # still open when a turn starts was interrupted, or rejected in a way that ended the turn.
    sent = dict(
        session_id=session,
        agent_id="" if agent == session else agent,
        turn_id="current",
        caller=agent,
    )
    if kind == "PreInvocation":
        return None if event["invocationNum"] else dict(sent, hook_event_name="NewTurn")
    if kind == "Stop":
        cancelled = event.get("terminationReason") == "USER_CANCELED"
        return dict(sent, hook_event_name="NewTurn" if cancelled else "Stop")
    if kind == "PreToolUse":
        check_servers(servers, "antigravity")
    call = event.get("toolCall")
    if not isinstance(call, dict) or not isinstance(call.get("name"), str):
        raise Refused("Antigravity sent no tool name")
    if call["name"].casefold() == "call_mcp_tool":
        args = call.get("args")
        asked = args.get("ServerName") if isinstance(args, dict) else None
        if not asked or not isinstance(asked, str):
            raise Refused("Antigravity sent no server name")
    server = antigravity_server(servers, call)
    if not server:
        return None
    if not event.get("cwd"):
        raise Refused("Open a folder in Antigravity first")
    return dict(
        sent,
        hook_event_name=kind,
        tool_name=f"mcp__{tool_name(server)}__",
        tool_use_id=call.get("id"),
        cwd=event["cwd"],
    )


def log_records(path, *names):
    """Records in a client's session log that mention these names. The format is private and
    the log quotes untrusted output, so callers match whole fields and expect the unfamiliar."""
    try:
        with open(path, "rb") as file:
            for line in file:
                if all(name.encode() in line for name in names):
                    try:
                        yield json.loads(line)
                    except ValueError:  # Perhaps still being written
                        pass
    except (OSError, ValueError):
        pass


def codex_ended(log, call):
    """A result means that the server answered, and a call the user rejected never ran. After
    any other error, such as a timeout, the app may still be working."""
    for record in log_records(log, "McpToolCall", call):
        match record:
            case {
                "type": "event_msg",
                "payload": {
                    "type": "item_completed",
                    "item": {"type": "McpToolCall", "id": found, **item},
                },
            } if found == call:
                match item:
                    case {"result": {"content": _}}:
                        return True
                    case {"error": {"message": "user rejected MCP tool call"}}:
                        return True
    return False


def claude_ended(log, task):
    """A task ends when it completes or the server answers with an error. After it is stopped,
    or fails because Claude gave up on the server, the app may still be working."""
    start = f"<task-notification>\n<task-id>{task}</task-id>\n<status>"
    for record in log_records(log, "queue-operation", task):
        match record:
            case {"type": "queue-operation", "operation": "enqueue", "content": str(said)}:
                if said.startswith(start + "completed</status>"):
                    return True
                if said.startswith(start + "failed</status>"):
                    error = re.search(
                        r"<result>\nTask failed: (.+)\n</result>", said, re.DOTALL
                    )
                    if error and not gave_up(dict(error=error[1])):
                        return True
    return False


def ended(log, proof):
    client, _, name = proof.partition(":")
    return dict(codex=codex_ended, claude=claude_ended)[client](log, name)


def gave_up(event):
    """Whether Claude stopped waiting for a server, or lost it, rather than getting an answer.
    The app may still be working."""
    if event.get("is_interrupt"):
        return True
    error = event.get("error")
    return isinstance(error, str) and bool(
        re.match(r'MCP server "|MCP error -3200[01]\b|Connection closed$', error)
    )


def background_task(event):
    """The ID of the task if Claude moved this call to the background. It reports such a call
    at once, while the app keeps working."""
    response = event.get("tool_response")
    for block in response if isinstance(response, list) else [response]:
        text = block.get("text") if isinstance(block, dict) else block
        if isinstance(text, str) and (
            found := re.search(r'background as task "?([\w-]+)', text)
        ):
            return found[1]


def hook(c, event, key=None, sent=None):
    """Clients started without a session key are identified by their own session. `sent` is
    when this report began."""
    sent = sent or time.time()
    kind = event.get("hook_event_name")
    needed = ["session_id"]
    if kind in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        needed += ["tool_name", "tool_use_id"]
    elif kind not in ("NewTurn", "Stop", "SubagentStop"):
        raise Refused("Unrecognized hook event")
    if kind == "PreToolUse":
        needed.append("cwd")
    for field in needed:
        if not event.get(field) or not isinstance(event[field], str):
            raise Refused(f"The client's hook event has no {field}")
    session = key or event["session_id"]
    client = "codex" if "turn_id" in event else "claude"
    if event.get("caller"):
        client = "antigravity"
    if kind == "PreToolUse":
        check_servers(c.servers, client)
    name = event.get("tool_name") or ""
    agent = event.get("agent_id") or ""
    # Claude and Codex name the turn differently. An interrupted call sends no event, so a
    # later turn proves nothing about it and leaves it for the operator.
    turn = event.get("prompt_id") or event.get("turn_id") or ""
    if kind == "NewTurn":
        c.interrupted(session, agent, "", sent=sent)
        return
    ours = name.startswith("mcp__tossup__")
    if kind in ("PreToolUse", "Stop", "SubagentStop"):
        # A native call only needs to know about earlier turns.
        c.prove(session, ended, turn if name and not ours else None)
    if turn and kind in ("PreToolUse", "Stop", "SubagentStop"):
        c.interrupted(session, agent, turn, sent=sent)
    if kind in ("Stop", "SubagentStop"):
        # A finished turn has every result of its own calls, except those that need proof.
        if turn and (agent or kind == "Stop"):
            c.settle(session, agent, turn, sent)
            c.interrupted(session, agent, "", sent=sent)
        return
    if ours:
        # Claude and Antigravity run these calls one at a time, so this agent's earlier ones
        # have returned. A denied call sends no event of its own.
        if kind == "PreToolUse" and name != "mcp__tossup__approve":
            c.settle(session, agent, turn, sent)
        if not key and kind == "PreToolUse":
            caller = f"{client}:{event.get('caller') or event['tool_use_id']}"
            root = str(checkout(event["cwd"]))
            with c.transaction() as db:
                if db.execute(
                    "SELECT 1 FROM identities WHERE id=? AND session!=?",
                    (caller, session),
                ).fetchone():
                    raise Refused("Another session is using this call's ID. Try again")
                db.execute(
                    "INSERT OR REPLACE INTO identities VALUES(?,?,?)",
                    (caller, session, root),
                )
        return
    for server in sorted(c.servers, key=len, reverse=True):
        if not tool_name(name).startswith("mcp__" + tool_name(server) + "__"):
            continue
        if key:
            native = event["session_id"]
            with c.transaction() as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS bindings(key TEXT PRIMARY KEY,session TEXT)"
                )
                db.execute("INSERT OR IGNORE INTO bindings VALUES(?,?)", (key, native))
                if (
                    db.execute(
                        "SELECT session FROM bindings WHERE key=?", (key,)
                    ).fetchone()[0]
                    != native
                ):
                    raise Refused("Start each client with its own Tossup session")
        call = event["tool_use_id"]
        match kind:
            case "PreToolUse":
                if not turn:  # An interruption could later pass for a finished call.
                    raise Refused(
                        "This client sent no turn ID. Send a message in this session and try again, or update the client"
                    )
                log = event.get("transcript_path")
                c.begin(
                    session,
                    server,
                    call,
                    checkout(event["cwd"]),
                    agent,
                    turn,
                    log=log if isinstance(log, str) else "",
                    # A Codex script can go on, and end its turn, while its call still runs.
                    # Codex also sends no event for a failed call.
                    proof=f"codex:{call}" if client == "codex" else "",
                )
            case "PostToolUseFailure" if gave_up(event):
                c.interrupted(session, agent, None, call, sent)
            case _ if client == "claude" and (task := background_task(event)):
                c.outlast(session, server, call, f"claude:{task}", sent)
            case _:
                # Claude sends its latest prompt, which changes while a subagent's call runs.
                own = event.get("turn_id")
                c.finish(session, server, call, agent or None, own, sent)
        return


def identify(c, meta):
    """Match a tool call to the session whose hook reported it. Claude and Codex send the
    call's ID. Antigravity sends the conversation, which runs one call at a time."""
    sent = (meta and meta.model_extra) or {}
    row = None
    for client, field in (
        ("claude", "claudecode/toolUseId"),
        ("codex", "callId"),
        ("antigravity", "antigravity.google/conversation_id"),
    ):
        if sent.get(field):
            with c.transaction() as db:
                row = db.execute(
                    "DELETE FROM identities WHERE id=? RETURNING session,root",
                    (f"{client}:{sent[field]}",),
                ).fetchone()
            break
    if not row:
        raise Refused(
            "Tossup's hook did not report this call. Ask the operator to install or trust it"
        )
    return row["session"], Path(row["root"])


# Codex shows its agent only about the first 250 characters, so those have to be enough.
INSTRUCTIONS = """Agents share this computer's apps. Acquire an app before using its own tools, and release it when done. While queued, call wait until owned. If refused, do what the message says. If it mentions recovery, stop and ask the operator.

- The operator is the user, who runs Tossup from the tray. status shows the apps and who has them.
- Acquire everything you need in one call. To change the set, release first.
- Never end your turn while queued. release leaves the queue.
- Once it is owned, call the app's own tools directly, from the worktree that acquired it.
- Claim files that Git cannot merge with checkout before changing or creating them.
- Release before you hand anything to the user.
- If an app needs recovery, crashed or stopped answering, do not retry. Say what you were doing and what is unsaved. Factory workers ask with task_ask."""


def server(c, key=None, root=None):
    """A key fixes one session for a worker. Otherwise each call names its session."""
    import asyncio
    import functools
    from contextvars import ContextVar

    from mcp.server.fastmcp import FastMCP

    class LocalTools(FastMCP):
        # Application lifecycle and Git calls can block or run their own async clients.
        def tool(self, **options):
            register = super().tool(**options)

            def decorate(fn):
                @functools.wraps(fn)
                async def run(*args, **kwargs):
                    if not key:
                        meta = api.get_context().request_context.meta
                        caller.set(await asyncio.to_thread(identify, c, meta))
                    return await asyncio.to_thread(fn, *args, **kwargs)

                register(run)
                return fn

            return decorate

    about = [a.instructions for a in c.apps.values() if hasattr(a, "instructions")]
    api = LocalTools("Tossup", instructions="\n\n".join([INSTRUCTIONS, *about]))
    caller = ContextVar("caller", default=(key, root))
    who = caller.get

    @api.tool()
    def status() -> dict:
        """The app behind each MCP server, every reservation, and this session's ID."""
        return dict(resources=c.servers, requests=c.status(), session=who()[0])

    @api.tool()
    def acquire(targets: dict[str, str | None], wait: float = 0) -> str:
        """Reserve shared apps before using their own tools. Map each resource to a checkout-relative target or an empty string. Null reserves a companion without opening it or authorizing calls. Retry queued requests with identical arguments."""
        return c.acquire(*who(), targets, wait)

    @api.tool()
    def wait(seconds: float = 10) -> str:
        """Keep waiting for a queued reservation. Call again until it is owned."""
        key, root = who()
        for r in c.status(tickets=True):
            if r["session"] == key and Path(r["root"]) == Path(root).resolve():
                return c.advance(
                    r["ticket"],
                    key,
                    r["root"],
                    json.dumps(r["targets"], sort_keys=True),
                    time.monotonic() + seconds,
                )
        raise Refused("No pending request")

    @api.tool()
    def release() -> str:
        """Save and release this reservation or cancel the queue entry."""
        c.release(who()[0])
        return "released"

    from .board import Board
    from .projects import asset_tools
    from .workers import draft_tool, worker_tools

    board = Board(c)
    draft_tool(api, board, who)
    if key:
        worker_tools(api, board, key, root)
    asset_tools(api, c, who)
    for name, app in c.apps.items():
        if hasattr(app, "tools"):
            app.tools(api, c, who)
    return api


def end_session(home, c, session):
    """Save and release outside the hook. The closing client can stop its own hooks. The
    session may reserve again meanwhile, so only this reservation ends."""
    import subprocess

    from .workers import interpreter

    tickets = {r["session"]: r["ticket"] for r in c.status(tickets=True)}
    if session not in tickets:
        return
    command = [interpreter(), "-I", "-m", "tossup.cli", "end", str(home)]
    subprocess.Popen(
        [*command, session, tickets[session]],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        start_new_session=True,
    )


def profile(named=None):
    """Not in AppData, where Windows gives Store Python and packaged clients private copies."""
    home = Path(named or os.environ.get("TOSSUP_HOME") or Path.home() / ".tossup")
    if not (home / "settings.json").is_file():
        raise Refused(f"No profile at {home}. Run setup.ps1 or set TOSSUP_HOME")
    return home.resolve()


def launch(home):
    """Open the desktop without holding the terminal."""
    import subprocess

    python = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen(
        [str(python), "-I", "-m", "tossup.cli", "desktop", str(home)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def answer(home=None, client="", *_):
    """Check one hook event. A client may run a call whose hook fails or never answers, so
    this always answers in time and in the client's own format."""
    sent = time.time()
    event = {}
    answering = threading.Lock()

    def finish(error=None):
        if not answering.acquire(blocking=False):
            threading.Event().wait()  # The other answer is ending this process.
        if error is not None:
            print(f"Tossup refused: {error}", file=sys.stderr, flush=True)
        kind = event.get("hookEventName")
        if client != "antigravity" and kind is None:
            return 0 if error is None else 2
        # Antigravity runs the call after any other kind of failure.
        reply = {}
        if error is not None and (kind == "PreToolUse" or not isinstance(kind, str)):
            reply = dict(decision="deny", reason=f"Tossup refused: {error}")
        print(json.dumps(reply), flush=True)
        return 0

    late = "The check took too long. See whether the app is busy, then try again"
    timer = threading.Timer(DEADLINE, lambda: os._exit(finish(late)))
    timer.daemon = True
    timer.start()
    try:
        received = json.load(sys.stdin.buffer)  # UTF-8, unlike sys.stdin
        if not isinstance(received, dict):
            raise Refused("The client sent no hook event")
        event = received
        home = profile(home)
        key = os.environ.get("TOSSUP_SESSION")
        if client == "antigravity" or "hookEventName" in event:
            if known := antigravity(read_settings(home)["servers"], event):
                hook(load(home), known, key, sent)
        elif event.get("hook_event_name") == "SessionEnd":
            if not key:
                c = load(home)
                c.prove(event["session_id"], ended)
                end_session(home, c, event["session_id"])
        else:
            hook(load(home), event, key, sent)
    except Exception as error:
        raise SystemExit(finish(error)) from None
    raise SystemExit(finish())


def main():
    command = ""
    try:
        command, *args = sys.argv[1:] or [""]
        if command == "hook":
            answer(*args)
        named = command in ("desktop", "mcp", "end") and args
        home = profile(args[0] if named else None)
        if not command:
            launch(home)
            return
        key = os.environ.get("TOSSUP_SESSION")
        c = load(home)
        if command == "desktop":
            from .desktop import desktop

            desktop(home, c, read_settings(home))
        elif command == "preview":
            from .workers import client_config

            print(client_config(read_settings(home), args[0], home))
        elif command == "check":
            config = read_settings(home)
            check_settings(config)
            clients = check_clients(config, home)
            with c.transaction() as db:
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise Refused("Database integrity check failed")
            for name, app in c.apps.items():
                if hasattr(app, "check"):
                    app.check()
            print(
                json.dumps(
                    dict(
                        database="ok",
                        servers=c.servers,
                        clients=clients,
                        requests=c.status(),
                        apps=list(c.apps),
                    ),
                    indent=2,
                )
            )
        elif command == "status":
            print(json.dumps(c.status(), indent=2))
        elif command in {
            "register",
            "archive",
            "restore",
            "staged",
            "projects",
            "unclaim",
        }:
            from .projects import Projects

            p = Projects(c)
            if command == "register":
                p.register(args[0], args[1], args[2:])
            elif command == "projects":
                print(json.dumps(p.list()))
            elif command == "staged":
                p.assets(Path.cwd(), "staged")
            elif command == "unclaim":
                p.unclaim(*args)
            else:
                p.archive(args[0], command == "archive")
        elif command == "end":
            c.release(args[1], expected=args[2] if args[2:] else None)
        elif command == "mcp":
            root = checkout(os.environ["TOSSUP_ROOT"]) if key else None
            server(c, key, root).run()
        else:
            raise Refused(
                "Commands: desktop, check, status, preview, projects, register, archive, restore, staged, unclaim, mcp, hook"
            )
    except Exception as error:
        print(f"Tossup refused: {error}", file=sys.stderr)
        if command == "desktop" and Path(sys.executable).stem == "pythonw":
            from .tray import message  # Nothing else would show why it did not open.

            message(error)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
