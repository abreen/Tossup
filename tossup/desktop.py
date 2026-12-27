"""Loopback board and Windows notification-area controls."""

import secrets, threading, webbrowser, time
from pathlib import Path
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool
from .board import Board, COLUMNS
from .workers import Factory
from .core import Refused


def web(factory, key):
    b = factory.board
    c = b.c

    def state():
        with c.transaction() as db:
            permissions = [
                dict(r)
                for r in db.execute("SELECT * FROM permissions WHERE decision IS NULL")
            ]
            history = [
                dict(r)
                for r in db.execute("SELECT * FROM history ORDER BY id DESC LIMIT 500")
            ]
            usage = [dict(r) for r in db.execute("SELECT * FROM usage")]
        return dict(
            columns=COLUMNS,
            tasks=b.tasks(),
            history=history,
            permissions=permissions,
            usage=usage,
            projects=b.projects.list(),
            queue=c.status(),
            servers=c.servers,
            paused=factory.paused,
            models=list(factory.settings.get("models", {})),
        )

    def action(op, **data):
        if op == "Add":
            b.add(**data)
        elif op == "Merge":
            b.merge(**data)
        elif op == "Answer":
            b.answer(**data)
        elif op == "Pause":
            factory.paused = data["paused"]
        elif op == "Release":
            c.release(data["session"])
        elif op == "Recover":
            c.reconcile(data["session"])
        elif op == "Reserve":
            return c.acquire(
                "operator", data["root"], data["targets"], adopt_pid=data.get("pid")
            )
        elif op == "Archive":
            b.projects.archive(**data)
        elif op == "Register":
            b.projects.register(**data)
        elif op == "Stop":
            task = data["task"]
            if task in factory.running:
                factory.running[task].terminate()
            else:
                with c.transaction() as db:
                    r = b.get(db, task, ["Working"])
                b.end(r["run"], "Operator reconciled interrupted worker")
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
                return JSONResponse(response)
            return JSONResponse(await run_in_threadpool(state))
        except Exception as exc:
            return JSONResponse(str(exc), 400)

    return Starlette(
        routes=[Route("/", page), Route("/api", api, methods=["GET", "POST"])]
    )


def desktop(home, c, settings):
    import pystray, uvicorn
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
        if factory.running:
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
    icon.run()
    thread.join(5)
