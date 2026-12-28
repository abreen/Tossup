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


SHELLS = ("Bash", "PowerShell", "shell", "shell_command", "exec_command")


def guard(settings, event):
    """Why a shell command may not go around a reservation, such as by closing an editor."""
    given = event.get("tool_input") or {}
    command = given.get("command") or given.get("cmd") or ""
    if isinstance(command, list):
        command = " ".join(command)
    for rule in settings.get("shell_deny", []):
        allowed = rule.get("unless")
        if re.search(rule["pattern"], command, re.I) and not (
            allowed and re.fullmatch(allowed, command, re.I)
        ):
            return rule["message"]


def antigravity(settings, event):
    """Its hooks use their own format. It cannot hold a reservation, so shared servers stay closed."""
    try:
        call = event["toolCall"]
        name, args = call["name"], call.get("args") or {}
        server = args.get("ServerName") or args.get("serverName") or ""
        if name.startswith("mcp__"):
            server = name.split("__")[1]
        reason = None
        shared = {tool_name(s).casefold() for s in settings["servers"]}
        if tool_name(server).casefold() in shared:
            reason = "Use a Claude or Codex session for this shared application"
        elif name == "run_command":
            command = args.get("CommandLine") or args.get("command")
            if not command:
                raise Refused("Missing command")
            reason = guard(settings, dict(tool_input=dict(command=command)))
    except Exception as error:
        reason = f"Tossup could not check this call: {error}"
    return dict(decision="deny", reason=reason) if reason else dict(decision="allow")


def hook(c, event, key=None):
    """Clients started without a session key are identified by their own session."""
    name = event.get("tool_name", "")
    agent = event.get("agent_id") or ""
    # Claude and Codex name the turn differently. An interrupted call sends no event, so only
    # its own turn can prove that it returned. A later turn leaves it for the operator.
    turn = event.get("prompt_id") or event.get("turn_id") or ""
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
                        event["tool_use_id"],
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
    """Match a tool call to the session whose hook reported it. Both clients send its ID."""
    sent = (meta and meta.model_extra) or {}
    call = sent.get("claudecode/toolUseId") or sent.get("callId")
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
        if os.environ.get("TOSSUP_CODE_ONLY"):
            raise Refused("This client is limited to code tasks")
        return c.acquire(*who(), targets, wait)

    @api.tool()
    def wait(seconds: float = 10) -> str:
        if os.environ.get("TOSSUP_CODE_ONLY"):
            raise Refused("This client is limited to code tasks")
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
    try:
        command, *args = sys.argv[1:] or [""]
        named = command in ("desktop", "hook", "mcp", "end") and args
        home = profile(args[0] if named else None)
        if not command:
            launch(home)
            return
        event = json.load(sys.stdin) if command == "hook" else {}
        if "toolCall" in event:
            rules = json.loads((home / "settings.json").read_text("utf8"))
            print(json.dumps(antigravity(rules, event)))
            return
        if event.get("tool_name") in SHELLS:
            rules = json.loads((home / "settings.json").read_text("utf8"))
            if reason := guard(rules, event):
                from .projects import Projects

                try:
                    Projects(load(home)).find(checkout(event["cwd"]))
                except Refused:  # User configuration also covers unrelated folders.
                    return
                raise Refused(reason)
            return
        c = load(home)
        key = os.environ.get("TOSSUP_SESSION")
        if command == "desktop":
            from .desktop import desktop

            desktop(home, c, json.loads((home / "settings.json").read_text("utf8")))
        elif command == "preview":
            from .workers import client_config

            config = json.loads((home / "settings.json").read_text("utf8"))
            print(client_config(config, args[0], home))
        elif command == "check":
            from .workers import connections

            config = json.loads((home / "settings.json").read_text("utf8"))
            for agent in ("codex", "claude"):
                connections(config, agent, home)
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
        elif command in {"register", "archive", "restore", "staged", "projects"}:
            from .projects import Projects

            p = Projects(c)
            if command == "register":
                p.register(args[0], args[1], args[2:])
            elif command == "projects":
                print(json.dumps(p.list()))
            elif command == "staged":
                p.assets(Path.cwd(), "staged")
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
        elif command == "run":
            import subprocess
            import uuid

            from .workers import connections

            key = uuid.uuid4().hex
            client = Path(args[0]).stem.lower()
            config = json.loads((home / "settings.json").read_text("utf8"))
            flags = connections(config, client, home)
            code = subprocess.call(
                [args[0], *flags, *args[1:]],
                env=dict(os.environ, TOSSUP_SESSION=key, TOSSUP_ROOT=str(Path.cwd())),
            )
            for item in c.status():
                if item["session"] == key:
                    c.release(key)
            raise SystemExit(code)
        else:
            raise Refused(
                "Commands: desktop, check, status, preview, run, projects, register, archive, restore, staged, mcp, hook"
            )
    except Exception as error:
        print(f"Tossup refused: {error}", file=sys.stderr)
        if command == "desktop" and Path(sys.executable).stem == "pythonw":
            from .tray import message  # Nothing else would show why it did not open.

            message(error)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
