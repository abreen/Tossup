"""Loopback board and Windows notification-area controls."""

import secrets
import threading
import time
import webbrowser
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.routing import Route

from .board import COLUMNS, EVIDENCE, Board
from .core import Refused
from .tray import Operator, board_icon, reserve
from .workers import Factory


def web(factory, key):
    b = factory.board
    c = b.c

    def state():
        with c.transaction() as db:
            permissions = [
                dict(r)
                for r in db.execute("SELECT * FROM permissions WHERE decision IS NULL")
            ]
            usage = b.limits(db, factory.settings)
            summaries = {
                row["task"]: dict(row)
                for row in db.execute("""
                SELECT task,min(at) AS created,max(at) AS changed,
                    max(CASE WHEN author='factory' AND body='Started' THEN at END) AS started,
                    (SELECT author FROM history WHERE task=h.task ORDER BY id LIMIT 1) AS creator,
                    (SELECT body FROM history WHERE task=h.task AND author='worker' ORDER BY id DESC LIMIT 1) AS report
                FROM history h GROUP BY task
            """)
            }
            for p in permissions:
                row = db.execute(
                    "SELECT reason FROM permissions WHERE run=? AND decision='deny' ORDER BY id DESC LIMIT 1",
                    (p["run"],),
                ).fetchone()
                p["denial"] = row[0] if row else ""
        cfg = factory.settings
        return dict(
            columns=COLUMNS,
            tasks=b.tasks(),
            permissions=permissions,
            usage=usage,
            projects=b.projects.list(),
            queue=c.status(tickets=True),
            servers=c.servers,
            closable=[k for k, v in c.apps.items() if hasattr(v, "close")],
            paused=factory.paused,
            summaries=summaries,
            models=[
                dict(id=k, label=v.get("label") or k, agent=v["agent"])
                for k, v in cfg.get("models", {}).items()
            ],
            capacity=cfg.get("running", 0),
            pool=cfg.get("pool", 2),
            default=cfg.get("default_model", ""),
            threshold=cfg.get("usage", 90),
        )

    def action(op, **data):
        if op == "History":
            with c.transaction() as db:
                return [
                    dict(row)
                    for row in db.execute(
                        "SELECT * FROM history WHERE task=? ORDER BY id DESC",
                        (data["task"],),
                    )
                ]
        if op in ("Open", "Preview"):
            import json
            import os

            with c.transaction() as db:
                row = db.execute(
                    "SELECT body FROM history WHERE id=? AND author='attachment'",
                    (data["id"],),
                ).fetchone()
            if not row:
                raise Refused("Unavailable attachment")
            folder = Path(c.database).parent / "attachments"
            file = (folder / json.loads(row[0])["file"]).resolve(strict=True)
            if file.parent != folder or file.suffix.lower() not in EVIDENCE:
                raise Refused("Unsupported attachment")
            if op == "Preview":
                return FileResponse(file, headers={"Cache-Control": "no-store"})
            os.startfile(file)
        elif op == "Add":
            b.add(**data)
        elif op == "Discard":
            return b.discard(data["task"], data.get("confirmed"))
        elif op == "Merge":
            b.merge(**data)
        elif op == "Answer":
            b.answer(**data)
        elif op == "Pause":
            factory.paused = data["paused"]
        elif op == "Cancel":
            c.cancel(**data)
        elif op == "Release":
            c.release(data["session"], expected=data.get("ticket"))
        elif op == "Recover":
            b.recover(data["session"], data["ticket"])
        elif op == "Reserve":
            return reserve(c, **data)
        elif op == "Close":
            name = data["name"]
            session = data.get("session", "operator")
            if session not in ("operator", "operator:" + name):
                raise Refused("Only close your own application")
            c.release(session, close=name, expected=data.get("ticket"))
        elif op == "Archive":
            b.projects.archive(**data)
        elif op == "Register":
            b.projects.register(**data)
        elif op == "Stop":
            factory.stop(data["task"])
        else:
            b.change(action=op, **data)

    async def page(request):
        return HTMLResponse(
            Path(__file__).with_name("board.html").read_text("utf8"),
            headers={"Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"},
        )

    async def api(request):
        if not secrets.compare_digest(request.headers.get("x-tossup", ""), key):
            return JSONResponse("Unauthorized", 403)
        try:
            if request.method == "POST":
                response = await run_in_threadpool(action, **await request.json())
                if isinstance(response, FileResponse):
                    return response
                return JSONResponse(response)
            return JSONResponse(await run_in_threadpool(state))
        except Exception as exc:
            return JSONResponse(str(exc), 400)

    return Starlette(
        routes=[Route("/", page), Route("/api", api, methods=["GET", "POST"])]
    )


def desktop(home, c, settings):
    import pystray
    import uvicorn

    port = settings.get("port", 18767)
    key = secrets.token_urlsafe()
    factory = Factory(Board(c), settings)
    operator = Operator(factory)
    server = uvicorn.Server(
        uvicorn.Config(
            web(factory, key),
            host="127.0.0.1",
            port=port,
            access_log=False,
            log_config=None,
        )
    )

    def show():
        webbrowser.open(f"http://127.0.0.1:{port}/#{key}")

    def quit_app(icon):
        if factory.active or operator.jobs - {"discover"}:
            factory.paused = True
            icon.notify("Finish active work before quitting")
            return
        server.should_exit = True
        icon.stop()

    icon = pystray.Icon(
        "Tossup",
        board_icon(),
        "Tossup",
        pystray.Menu(lambda: operator.items(show, quit_app)),
    )

    def pump():
        next_refresh = 0
        while not server.should_exit:
            try:
                if time.monotonic() >= next_refresh:
                    operator.background(operator.refresh, "discover")
                    next_refresh = time.monotonic() + 15
                operator.pump()
                factory.pump()
                icon.update_menu()
                operator.loop_error = ""
            except Exception as error:  # A busy database must not stop the queue.
                operator.loop_error = f"Retrying after an error: {error}"
            time.sleep(2)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise Refused(
                f"Tossup may already be running. Look for its tray icon. Port {port} is in use"
            )
        time.sleep(0.1)
    threading.Thread(target=pump, daemon=True).start()
    if settings.get("open_board"):
        show()
    icon.run()
    thread.join(5)
