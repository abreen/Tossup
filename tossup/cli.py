import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

from .core import Coordinator, Refused


def load(home):
    settings = json.loads((home / "settings.json").read_text("utf8"))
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


def tool_name(server):
    """Clients replace other characters when they name a server's tools."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", server)


def antigravity_server(servers, call):
    """Antigravity names the server in the arguments, or in the name of a preloaded tool."""
    name = call["name"].casefold()
    asked = tool_name((call.get("args") or {}).get("ServerName") or "").casefold()
    for server in sorted(["tossup", *servers], key=len, reverse=True):
        spelled = tool_name(server).casefold()
        if name.startswith(f"mcp_{spelled}_") or (
            name == "call_mcp_tool" and asked == spelled
        ):
            return server


def antigravity(servers, event):
    """Its hook event as Claude would send it, or None when there is nothing to check."""
    kind = event["hookEventName"]
    session = event.get("rootConversationId") or event["conversationId"]
    agent = event["conversationId"]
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
    server = antigravity_server(servers, event["toolCall"])
    if not server:
        return None
    if not event.get("cwd"):
        raise Refused("Open a folder in Antigravity first")
    return dict(
        sent,
        hook_event_name=kind,
        tool_name=f"mcp__{tool_name(server)}__",
        tool_use_id=event["toolCall"]["id"],
        cwd=event["cwd"],
    )


def hook(c, event, key=None):
    """Clients started without a session key are identified by their own session."""
    name = event.get("tool_name", "")
    agent = event.get("agent_id") or ""
    # Claude and Codex name the turn differently. An interrupted call sends no event, so only
    # its own turn can prove that it returned. A later turn leaves it for the operator.
    turn = event.get("prompt_id") or event.get("turn_id") or ""
    if event["hook_event_name"] == "NewTurn":
        c.interrupted(key or event["session_id"], agent, "")
        return
    if turn and event["hook_event_name"] in ("PreToolUse", "Stop", "SubagentStop"):
        c.interrupted(key or event["session_id"], agent, turn)
    if event["hook_event_name"] in ("Stop", "SubagentStop"):
        # A finished turn has every result of its own calls.
        if agent or event["hook_event_name"] == "Stop":
            c.settle(key or event["session_id"], agent, turn=turn)
        return
    if name.startswith("mcp__tossup__"):
        # Clients run these calls one at a time, so this agent's earlier ones have returned.
        # A denied call, and every failed Codex call, sends no event of its own.
        if event["hook_event_name"] == "PreToolUse" and name != "mcp__tossup__approve":
            c.settle(key or event["session_id"], agent, turn=turn)
        if not key and event["hook_event_name"] == "PreToolUse":
            with c.transaction() as db:
                db.execute(
                    "INSERT OR REPLACE INTO identities VALUES(?,?,?)",
                    (
                        event.get("caller") or event["tool_use_id"],
                        event["session_id"],
                        str(checkout(event["cwd"])),
                    ),
                )
        return
    for server in sorted(c.servers, key=len, reverse=True):
        if not name.startswith("mcp__" + tool_name(server) + "__"):
            continue
        session = event["session_id"]
        if not session:
            raise Refused("Missing session identity")
        if key:
            with c.transaction() as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS bindings(key TEXT PRIMARY KEY,session TEXT)"
                )
                db.execute("INSERT OR IGNORE INTO bindings VALUES(?,?)", (key, session))
                if (
                    db.execute(
                        "SELECT session FROM bindings WHERE key=?", (key,)
                    ).fetchone()[0]
                    != session
                ):
                    raise Refused("Start each client with its own Tossup session")
        args = (key or session, server, event["tool_use_id"])
        match event["hook_event_name"]:
            case "PreToolUse":
                if not turn:  # An interruption could later pass for a finished call.
                    raise Refused(
                        "This client sent no turn ID. Send a message in this session and try again, or update the client"
                    )
                c.begin(*args, checkout(event["cwd"]), agent, turn)
            case "PostToolUseFailure" if event.get("is_interrupt"):
                # The application may still be working.
                c.interrupted(args[0], agent, None, args[2])
            case "PostToolUse" | "PostToolUseFailure":
                c.finish(*args)
            case _:
                raise Refused("Unrecognized tool event")
        return


def identify(c, meta):
    """Match a tool call to the session whose hook reported it. Claude and Codex send the
    call's ID. Antigravity sends the conversation, which runs one call at a time."""
    sent = (meta and meta.model_extra) or {}
    call = (
        sent.get("claudecode/toolUseId")
        or sent.get("callId")
        or sent.get("antigravity.google/conversation_id")
    )
    with c.transaction() as db:
        row = db.execute(
            "DELETE FROM identities WHERE id=? RETURNING session,root", (call,)
        ).fetchone()
    if not row:
        raise Refused(
            "Tossup's hook did not report this call. Ask the operator to install or trust it"
        )
    return row["session"], Path(row["root"])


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

    api = LocalTools("Tossup")
    caller = ContextVar("caller", default=(key, root))
    who = caller.get

    @api.tool()
    def status() -> dict:
        return dict(resources=c.servers, requests=c.status(), session=who()[0])

    @api.tool()
    def acquire(targets: dict[str, str | None], wait: float = 0) -> str:
        """Map each resource to a checkout-relative target or an empty string. Null reserves a companion without opening it or authorizing calls. Retry queued requests with identical arguments."""
        return c.acquire(*who(), targets, wait)

    @api.tool()
    def wait(seconds: float = 10) -> str:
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


def end_session(home, session):
    """Save and release outside the hook. The closing client can stop its own hooks."""
    import subprocess

    from .workers import interpreter

    subprocess.Popen(
        [interpreter(), "-m", "tossup.cli", "end", str(home), session],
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
        [str(python), "-m", "tossup.cli", "desktop", str(home)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main():
    command = ""
    event = {}
    try:
        command, *args = sys.argv[1:] or [""]
        if command == "hook":
            event = json.load(sys.stdin.buffer)  # UTF-8, unlike sys.stdin
        named = command in ("desktop", "hook", "mcp", "end") and args
        home = profile(args[0] if named else None)
        if not command:
            launch(home)
            return
        key = os.environ.get("TOSSUP_SESSION")
        if "hookEventName" in event:
            config = json.loads((home / "settings.json").read_text("utf8"))
            if known := antigravity(config["servers"], event):
                hook(load(home), known, key)
            print("{}")
            return
        c = load(home)
        if command == "desktop":
            from .desktop import desktop

            desktop(home, c, json.loads((home / "settings.json").read_text("utf8")))
        elif command == "preview":
            from .workers import client_config

            config = json.loads((home / "settings.json").read_text("utf8"))
            print(client_config(config, args[0], home))
        elif command == "check":
            from .workers import client_config

            config = json.loads((home / "settings.json").read_text("utf8"))
            for agent in ("codex", "claude", "antigravity"):
                client_config(config, agent, home)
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
        elif command == "hook":
            if event["hook_event_name"] == "SessionEnd":
                if not key:
                    end_session(home, event["session_id"])
            else:
                hook(c, event, key)
        elif command == "end":
            c.release(args[1])
        elif command == "mcp":
            root = checkout(os.environ["TOSSUP_ROOT"]) if key else None
            server(c, key, root).run()
        else:
            raise Refused(
                "Commands: desktop, check, status, preview, projects, register, archive, restore, staged, unclaim, mcp, hook"
            )
    except Exception as error:
        print(f"Tossup refused: {error}", file=sys.stderr)
        if "hookEventName" in event:
            # Antigravity runs the call after any other kind of failure.
            deny = dict(decision="deny", reason=f"Tossup refused: {error}")
            print(json.dumps(deny if event["hookEventName"] == "PreToolUse" else {}))
            return
        if command == "desktop" and Path(sys.executable).stem == "pythonw":
            from .tray import message  # Nothing else would show why it did not open.

            message(error)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
