import importlib.util
import json
import os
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


def hook(c, event, key):
    name = event.get("tool_name", "")
    for server in sorted(c.servers, key=len, reverse=True):
        if not name.startswith("mcp__" + server + "__"):
            continue
        session = event["session_id"]
        if not key or not session:
            raise Refused("Missing session identity")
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
        args = (key, server, event["tool_use_id"])
        match event["hook_event_name"]:
            case "PreToolUse":
                c.begin(*args, event["cwd"])
            case "PostToolUse":
                c.finish(*args)
            case "PostToolUseFailure":
                pass  # uncertain execution requires reconciliation
            case _:
                raise Refused("Unrecognized tool event")
        return


def server(c, key, root):
    import asyncio
    import functools

    from mcp.server.fastmcp import FastMCP

    class LocalTools(FastMCP):
        # Application lifecycle and Git calls can block or run their own async clients.
        def tool(self, **options):
            register = super().tool(**options)

            def decorate(fn):
                @functools.wraps(fn)
                async def run(*args, **kwargs):
                    return await asyncio.to_thread(fn, *args, **kwargs)

                register(run)
                return fn

            return decorate

    api = LocalTools("Tossup")

    @api.tool()
    def status() -> dict:
        return dict(resources=c.servers, requests=c.status(), session=key)

    @api.tool()
    def acquire(targets: dict[str, str | None], wait: float = 0) -> str:
        """Map each resource to a checkout-relative target or an empty string. Null reserves a companion without opening it or authorizing calls. Retry queued requests with identical arguments."""
        if os.environ.get("TOSSUP_CODE_ONLY"):
            raise Refused("This client is limited to code tasks")
        return c.acquire(key, root, targets, wait)

    @api.tool()
    def wait(seconds: float = 10) -> str:
        if os.environ.get("TOSSUP_CODE_ONLY"):
            raise Refused("This client is limited to code tasks")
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
        c.release(key)
        return "released"

    from .board import Board
    from .projects import asset_tools
    from .workers import worker_tools

    worker_tools(api, Board(c), key, root)
    asset_tools(api, c, root)
    for name, app in c.apps.items():
        if hasattr(app, "tools"):
            app.tools(api, c, key, root)
    return api


def main():
    try:
        command, *args = sys.argv[1:]
        home = Path(
            args[0] if command == "desktop" and args else os.environ["TOSSUP_HOME"]
        ).resolve(strict=True)
        c = load(home)
        if command == "desktop":
            from .desktop import desktop

            desktop(home, c, json.loads((home / "settings.json").read_text("utf8")))
        elif command == "preview":
            from .workers import hooks

            print(json.dumps({"hooks": hooks(args[0])}, indent=2))
        elif command == "check":
            from .workers import connections

            config = json.loads((home / "settings.json").read_text("utf8"))
            for agent in ("codex", "claude"):
                connections(config, agent)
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
            hook(c, json.load(sys.stdin), os.environ["TOSSUP_SESSION"])
        elif command == "mcp":
            server(
                c,
                os.environ["TOSSUP_SESSION"],
                Path(os.environ["TOSSUP_ROOT"]).resolve(strict=True),
            ).run()
        elif command == "run":
            import subprocess
            import uuid

            from .workers import connections

            key = uuid.uuid4().hex
            client = Path(args[0]).stem.lower()
            config = json.loads((home / "settings.json").read_text("utf8"))
            flags = connections(config, client)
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
        raise SystemExit(2)


if __name__ == "__main__":
    main()
