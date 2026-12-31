"""Loopback board and Windows notification-area controls."""

import json
import secrets
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.routing import Route

from .board import EVIDENCE, Board
from .core import Refused
from .tray import Operator, board_icon, match_windows, menu_open, notifier, stuck
from .workers import Factory


def web(factory, key):
    b = factory.board
    c = b.c

    def unrecovered():
        """The apps in each worktree that need recovery."""
        found = {}
        for r in c.status(tickets=True):
            if stuck(r):
                found.setdefault(Path(r["root"]), []).extend(r["targets"])
        return found

    def state(project):
        if project is None:  # An older shortcut. The page picks one of these.
            return {
                "projects": [
                    dict(name=p["name"], archived=p["archived"])
                    for p in b.projects.list()
                ]
            }
        held = unrecovered()
        with c.transaction() as db:
            permissions = [
                dict(r)
                for r in db.execute("SELECT * FROM permissions WHERE decision IS NULL")
            ]
            summaries = {
                row["task"]: dict(row)
                for row in db.execute(
                    """
                SELECT task,min(at) AS created,max(at) AS changed,
                    max(CASE WHEN author='factory' AND body='Started' THEN at END) AS started,
                    max(CASE WHEN author='factory' AND body='Merging' THEN at END) AS merging,
                    max(CASE WHEN author='operator' AND body LIKE 'Merged %' THEN at END) AS finished,
                    max(CASE WHEN author='worker' THEN at END) AS reported,
                    max(CASE WHEN author='operator' AND (body LIKE 'Edit %' OR body LIKE 'Ready %') THEN at END) AS edited,
                    (SELECT body FROM history WHERE task=h.task AND author='factory' AND body NOT LIKE 'Reserved %' ORDER BY id DESC LIMIT 1) AS outcome,
                    (SELECT author FROM history WHERE task=h.task ORDER BY id LIMIT 1) AS creator,
                    (SELECT body FROM history WHERE task=h.task AND author='worker' ORDER BY id DESC LIMIT 1) AS report
                FROM history h
                WHERE h.task IN (SELECT id FROM tasks WHERE project=?)
                GROUP BY task
            """,
                    (project,),
                )
            }
            for p in permissions:
                row = db.execute(
                    "SELECT reason FROM permissions WHERE run=? AND decision='deny' ORDER BY id DESC LIMIT 1",
                    (p["run"],),
                ).fetchone()
                p["denial"] = row[0] if row else ""
            info = db.execute(
                "SELECT name,archived FROM projects WHERE name=?", (project,)
            ).fetchone()
            if not info:
                raise Refused("Open a project from the Tossup tray")
            tasks = []
            for row in db.execute(
                "SELECT id,title,brief,stage,place,section,tree,run,tip FROM tasks WHERE project=? ORDER BY place,id",
                (project,),
            ):
                task = dict(row)
                task.update(summaries.get(task["id"], {}))
                task["held"] = held.get(Path(task["tree"]), []) if task["tree"] else []
                task["permissions"] = [p for p in permissions if p["task"] == task["id"]]
                tasks.append(task)
            sections = [
                dict(r)
                for r in db.execute(
                    "SELECT id,name FROM sections WHERE project=? ORDER BY id",
                    (project,),
                )
            ]
            return {
                "project": dict(info),
                "sections": sections,
                "tasks": tasks,
                "paused": factory.paused,
            }

    def action(op, **data):
        if op == "History":
            with c.transaction() as db:
                history = [
                    dict(row)
                    for row in db.execute(
                        "SELECT * FROM history WHERE task=? ORDER BY id DESC",
                        (data["task"],),
                    )
                ]
            # Earlier decisions store a serialized request and a free-text reason
            # in the same history column. Separate them for the board only.
            for entry in history:
                verb, _, text = entry["body"].partition(" ")
                if entry["author"] == "operator" and verb in ("allow", "deny"):
                    entry["body"] = "Allowed" if verb == "allow" else "Denied"
                    try:
                        _, end = json.JSONDecoder().raw_decode(text)
                    except ValueError:
                        continue
                    entry["permission"] = {
                        "id": entry["id"],
                        "request": text[:end],
                        "denial": text[end:].strip(),
                    }
            return history
        if op in ("Open", "Preview"):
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
        elif op == "AddSection":
            b.add_section(**data)
        elif op == "RenameSection":
            b.rename_section(**data)
        elif op == "RemoveSection":
            b.remove_section(**data)
        elif op == "Discard":
            return b.discard(**data)
        elif op == "Merge":
            b.merge(**data)
        elif op == "Answer":
            b.answer(**data)
        elif op == "Stop":
            factory.stop(data["task"], data.get("run"))
        elif op in ("Edit", "Ready", "Backlog", "Place", "Delete", "Resume"):
            return b.change(action=op, **data)
        else:
            raise Refused(f"Unknown action: {op}")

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
            return JSONResponse(
                await run_in_threadpool(state, request.query_params.get("project"))
            )
        except Refused as exc:
            return JSONResponse(str(exc), 400)
        except Exception as exc:
            return JSONResponse(f"Something went wrong in Tossup: {exc}", 400)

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

    def show(project=None):
        project = project or operator.current(factory.board.projects.list())
        if project is None:
            operator.background(operator.register, "register")
            return
        operator.last = project
        query = urlencode({"project": project})
        webbrowser.open(f"http://127.0.0.1:{port}/?{query}#{key}")

    notify = notifier(show)

    def quit_app(icon):
        if factory.pause() or operator.jobs - {"discover"}:
            notify(["Finish active work before quitting"])
            return
        server.should_exit = True
        icon.stop()

    match_windows()
    icon = pystray.Icon(
        "Tossup",
        board_icon(),
        "Tossup",
        pystray.Menu(lambda: operator.items(show, quit_app)),
    )

    def pump():
        next_refresh = 0
        shown = None
        while not server.should_exit:
            try:
                if time.monotonic() >= next_refresh:
                    operator.background(operator.refresh, "discover")
                    next_refresh = time.monotonic() + 15
                operator.pump()
                factory.pump()
                if not menu_open():  # An update destroys it, and it stops following the mouse.
                    icon.update_menu()
                if lines := operator.changes():
                    notify(lines)
                if (dot := operator.dot()) != shown:
                    icon.icon = board_icon(dot)
                    shown = dot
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
