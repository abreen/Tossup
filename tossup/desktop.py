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
            queue=c.status(),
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
            b.discard(data["task"])
        elif op == "Merge":
            b.merge(**data)
        elif op == "Answer":
            b.answer(**data)
        elif op == "Pause":
            factory.paused = data["paused"]
        elif op == "Release":
            c.release(data["session"])
        elif op == "Recover":
            b.recover(data["session"])
        elif op == "Reserve":
            targets = data["targets"]
            if not data.get("pid"):
                for name, target in list(targets.items()):
                    app = c.apps.get(name)
                    if hasattr(app, "requirements") and target is not None:
                        for other in app.requirements(
                            Path(data["root"]).resolve(), target
                        ):
                            targets.setdefault(other, None)
            return c.acquire(
                "operator", data["root"], targets, adopt_pid=data.get("pid")
            )
        elif op == "Close":
            c.release("operator", close=data["name"])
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
    from PIL import Image, ImageDraw

    port = settings.get("port", 18767)
    key = secrets.token_urlsafe()
    factory = Factory(Board(c), settings)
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
        if factory.active:
            factory.paused = True
            icon.notify("Finish or stop running workers before quitting")
            return
        server.should_exit = True
        icon.stop()

    def toggle():
        factory.paused = not factory.paused

    def menu():
        yield pystray.MenuItem("Open board", show, default=True)
        yield pystray.MenuItem(
            "Resume factory" if factory.paused else "Pause factory", toggle
        )
        for r in c.status():
            yield pystray.MenuItem(
                f"{r['phase']} · {', '.join(r['targets'])} · {r['session'][:8]}", show
            )
        yield pystray.MenuItem("Quit", quit_app)

    image = Image.new("RGBA", (64, 64), "#183237")
    pen = ImageDraw.Draw(image)
    pen.line([(12, 17), (52, 17)], fill="#90e4c5", width=10)
    pen.line([(32, 17), (32, 53)], fill="#90e4c5", width=10)
    icon = pystray.Icon("Tossup", image, "Tossup", pystray.Menu(menu))

    def pump():
        while not server.should_exit:
            factory.pump()
            icon.update_menu()
            time.sleep(2)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise Refused("Board port unavailable")
        time.sleep(0.1)
    threading.Thread(target=pump, daemon=True).start()
    if settings.get("open_board"):
        show()
    icon.run()
    thread.join(5)
