"""Windows operator controls. Integrations supply their own application menus."""

import ctypes
import ctypes.wintypes
import json
import threading
import time
from html import escape
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

from .core import Refused
from .projects import git

Item, Menu = pystray.MenuItem, pystray.Menu
RED, AMBER, GREEN = "#ff5a4f", "#ffb224", "#3ecf6e"


def board_icon(dot=None):
    # The logo in the board's header, in white: its lines are 5 wide in a square of 22.3.
    scale = 256 / 22.3
    image = Image.new("RGBA", (256, 256), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    for line in (((0, 3.1), (11, 3.1)), ((11, 3.1), (11, 21.7)), ((11, 3.1), (20.5, 12.7))):
        draw.line([(x * scale, y * scale) for x, y in line], fill="white", width=round(5 * scale))
    draw.circle((11 * scale, 3.1 * scale), 2.5 * scale, fill="white")
    if dot:  # In the empty corner. A clear ring separates it from the logo.
        center = (4.7 * scale, 17.6 * scale)
        draw.circle(center, 6.3 * scale, fill=(255, 255, 255, 0))
        draw.circle(center, 4.5 * scale, fill=dot)
    return image.resize((64, 64), Image.Resampling.LANCZOS)


def match_windows():
    """Use the display's scaling and the dark menu. Call this before opening any window."""
    # Per monitor. Otherwise Windows stretches the menu and forms, which blurs them.
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    # Dark menus have no documented call. Without these the menu stays light.
    try:
        theme = ctypes.WinDLL("uxtheme")
        allow, flush = theme[135], theme[136]  # SetPreferredAppMode, FlushMenuThemes
    except (AttributeError, OSError):
        return
    allow(1)  # Dark when Windows is.
    flush()


def menu_open():
    """Whether the tray's menu is on screen. It belongs to the main thread."""

    class Info(ctypes.Structure):  # GUITHREADINFO
        _fields_ = [
            ("size", ctypes.wintypes.DWORD),
            ("flags", ctypes.wintypes.DWORD),
            ("windows", ctypes.wintypes.HWND * 6),
            ("caret", ctypes.wintypes.RECT),
        ]

    info = Info(size=ctypes.sizeof(Info))
    thread = threading.main_thread().native_id
    ctypes.windll.user32.GetGUIThreadInfo(thread, ctypes.byref(info))
    return bool(info.flags & 0x4)  # GUI_INMENUMODE


def reserve(c, root, targets, pid=None):
    targets = dict(targets)
    if len(targets) != 1:
        return c.acquire("operator", root, targets, adopt_pid=pid)
    name, target = next(iter(targets.items()))
    app = c.apps.get(name)
    if target is None:
        raise Refused("Select a target")
    if not pid and hasattr(app, "requirements"):
        targets.update(dict.fromkeys(app.requirements(Path(root).resolve(), target)))
    return c.acquire(
        "operator:" + name,
        root,
        targets,
        adopt_pid=pid,
        temporary=[k for k, v in targets.items() if v is None],
    )


def resume(c, row):
    return c.advance(
        row["ticket"],
        row["session"],
        row["root"],
        json.dumps(row["targets"], sort_keys=True),
        temporary=[k for k, v in row["targets"].items() if v is None],
    )


def checkouts(projects):
    result = {}
    for p in projects.list():
        if p["archived"]:
            continue
        rows = []
        for record in git(p["root"], "worktree", "list", "--porcelain", "-z").split(
            "\0\0"
        ):
            fields = record.split("\0")
            if fields[0].startswith("worktree "):
                path = Path(fields[0][9:]).resolve()
                branch = next(
                    (
                        v.removeprefix("branch refs/heads/")
                        for v in fields
                        if v.startswith("branch ")
                    ),
                    "detached",
                )
                rows.append((f"{branch} · {path.name}", path))
        result[p["name"]] = rows
    return result


def message(text):
    ctypes.windll.user32.MessageBoxW(None, str(text)[:4000], "Tossup", 0x40)


def form(action, fields):
    """Collect all inputs in one tray-owned window."""
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("Tossup")
    icon = Path(__file__).with_name("icon.png")
    window.iconphoto(False, tk.PhotoImage(master=window, file=icon))
    window.columnconfigure(1, weight=1)
    entries = []
    for i, (label, value) in enumerate(fields):
        ttk.Label(window, text=label).grid(row=i, column=0, sticky="w", padx=12)
        if isinstance(value, list):
            widget = ttk.Combobox(window, values=value, state="readonly", width=48)
            if value:
                widget.current(0)
        else:
            widget = ttk.Entry(window, width=48)
            widget.insert(0, value)
        widget.grid(row=i, column=1, sticky="ew", padx=12, pady=8)
        entries.append(widget)
    result = []

    def accept(event=None):
        result.extend(entry.get().strip() for entry in entries)
        window.destroy()

    ttk.Button(window, text=action, command=accept).grid(
        row=len(fields), column=1, sticky="e", padx=12, pady=12
    )
    window.bind("<Return>", accept)
    window.bind("<Escape>", lambda event: window.destroy())
    entries[0].focus_set()
    window.mainloop()
    return result


def held(r):
    return bool(r) and r["phase"] in ("owned", "busy", "releasing")


def stuck(r):
    return bool(r) and bool(r["phase"] == "recovery" or r["interrupted"])


def describe(r, workers):
    """A reservation, for the menu and notifications. Session IDs mean nothing to a reader."""
    names, folder = ", ".join(r["targets"]), Path(r["root"]).name
    if r["phase"] == "merging":
        return f"Merging: {folder}"
    if r["phase"] == "switching":
        return f"Changing worktree: {folder}"
    if stuck(r):
        return f"{names}: needs recovery"
    own = r["session"].partition(":")[0] == "operator"
    who = "you" if own else workers.get(r["session"]) or folder
    if r["phase"] == "queued":
        return f"{names}: waiting, {who}"
    if r["phase"] == "preparing":
        return f"{names}: opening for {who}"
    return f"{names}: ready for you" if own else f"{names}: in use by {who}"


def label(text):
    """Text for a menu item. Windows underlines the letter after a single &."""
    text = " ".join(text.split())
    return (text if len(text) <= 60 else text[:59] + "…").replace("&", "&&")


def summary(lines):
    """A headline and the text under it. Windows shows four short lines there."""
    # XML allows no control characters, and a title can have any.
    lines = ["".join(c for c in " ".join(line.split()) if c.isprintable()) for line in lines]
    first, *rest = lines
    if len(rest) > 4:
        rest = rest[:3] + [f"and {len(rest) - 3} more"]

    def cut(line, size):
        return line if len(line) <= size else line[: size - 1] + "…"

    return cut(first, 90), "\n".join(cut(line, 45) for line in rest)


def notifier(clicked):
    """Notifications through pystray would carry the name of Python. setup.ps1 registers
    the name and icon for this ID."""
    from winrt.windows.data.xml.dom import XmlDocument
    from winrt.windows.ui.notifications import (
        ToastNotification,
        ToastNotificationManager,
    )

    source = ToastNotificationManager.create_toast_notifier("Tossup")

    def notify(lines):
        body = "".join(f"<text>{escape(text)}</text>" for text in summary(lines) if text)
        xml = XmlDocument()
        xml.load_xml(
            f'<toast><visual><binding template="ToastGeneric">{body}</binding></visual></toast>'
        )
        toast = ToastNotification(xml)
        toast.add_activated(lambda *_: clicked())
        source.show(toast)

    return notify


class Operator:
    def __init__(self, factory):
        self.factory = factory
        self.c = factory.board.c
        self.trees = {}
        self.discovery_error = ""
        self.loop_error = ""
        self.jobs = set()
        self.seen = None
        self.last = None  # The project whose board was opened last.
        self.lock = threading.Lock()

    def background(self, fn, key=None):
        with self.lock:
            if key and key in self.jobs:
                return
            key = key or object()
            self.jobs.add(key)

        def work():
            try:
                fn()
            except Exception as error:
                message(error)
            finally:
                with self.lock:
                    self.jobs.discard(key)

        threading.Thread(target=work, daemon=True).start()

    def refresh(self):
        try:
            self.trees = checkouts(self.factory.board.projects)
            self.discovery_error = ""
        except Exception as exc:
            self.trees = {}
            self.discovery_error = str(exc)

    def pump(self):
        for row in self.c.status(tickets=True):
            if row["session"].startswith("operator:") and row["phase"] == "queued":
                self.background(lambda r=row: resume(self.c, r), row["ticket"])

    def changes(self):
        """What changed since the last call, for a notification. Other processes change
        reservations, so only the database shows them all."""
        requests = {
            r["ticket"]: r
            for r in self.c.status(tickets=True)
            if r["phase"] not in ("merging", "switching")
        }
        with self.c.transaction() as db:
            tasks = {
                r["id"]: dict(r) for r in db.execute("SELECT id,title,stage,run FROM tasks")
            }
            stopped = {
                r[0]
                for r in db.execute(
                    "SELECT task FROM history WHERE id IN (SELECT max(id) FROM history WHERE author='factory' AND body NOT LIKE 'Reserved %' GROUP BY task) AND body LIKE 'Stopped%'"
                )
            }
            asked = dict(
                db.execute("SELECT id,task FROM permissions WHERE decision IS NULL").fetchall()
            )
        paused = self.factory.paused
        before, self.seen = self.seen, (paused, requests, tasks, asked)
        if before is None:
            return []
        was_paused, old_requests, old_tasks, old_asked = before
        urgent, routine = [], []
        if paused != was_paused:
            routine.append("Factory paused" if paused else "Factory resumed")
        for i, task in asked.items():
            if i not in old_asked and task in tasks:
                urgent.append(f"Permission needed: {tasks[task]['title']}")
        for i, task in tasks.items():
            stage, old = task["stage"], old_tasks.get(i, {}).get("stage")
            if stage == old:
                continue
            if stage == "Stuck" and i in stopped:
                routine.append(f"Stopped: {task['title']}")
            elif stage in ("Needs you", "Stuck"):
                urgent.append(f"{stage}: {task['title']}")
            elif stage == "Review":
                label = "Not merged" if old == "Merging" else "Ready for review"
                urgent.append(f"{label}: {task['title']}")
            elif stage in ("Working", "Done"):
                label = "Started" if stage == "Working" else "Merged"
                routine.append(f"{label}: {task['title']}")
            elif stage == "Backlog" and old == "Working":
                routine.append(f"Returned to Backlog: {task['title']}")

        workers = {t["run"]: t["title"] for t in tasks.values() if t["run"]}
        for ticket, r in requests.items():
            old = old_requests.get(ticket)
            if stuck(r):
                if not stuck(old):
                    urgent.append(describe(r, workers))
            elif held(r) and not held(old):
                routine.append(describe(r, workers))
        wanted = {name for r in requests.values() for name in r["targets"]}
        for ticket, r in old_requests.items():
            if ticket not in requests and held(r):
                if free := [name for name in r["targets"] if name not in wanted]:
                    routine.append(f"{', '.join(free)}: free")
        return urgent + routine

    def waiting(self):
        """How many tasks each project has in the board's Needs you row."""
        with self.c.transaction() as db:
            return dict(
                db.execute(
                    "SELECT project,count(*) FROM tasks WHERE stage IN ('Needs you','Review','Stuck')"
                    " OR id IN (SELECT task FROM permissions WHERE decision IS NULL) GROUP BY project"
                ).fetchall()
            )

    def dot(self):
        """The color of the icon's dot: the most urgent thing the menu shows."""
        rows = self.c.status(tickets=True)
        if any(stuck(r) for r in rows):
            return RED
        if self.waiting():
            return AMBER
        if self.factory.active or any(r["phase"] != "queued" for r in rows):
            return GREEN
        return None

    def action(self, label, fn, enabled=True):
        return Item(label, lambda: self.background(fn), enabled=enabled)

    def handoff(self, row):
        if row and row["phase"] == "queued":
            return self.action(
                "Cancel request", lambda: self.c.cancel(row["session"], row["ticket"])
            )
        return self.action(
            "Release to agents",
            lambda: self.c.release(row["session"], expected=row["ticket"]),
            bool(row and row["phase"] == "owned"),
        )

    def open(self, name, root, target):
        state = reserve(self.c, root, {name: target})
        if state not in ("owned", "queued"):
            raise Refused("Check Status before using the application")

    def status(self):
        lines = [e for e in (self.discovery_error, self.loop_error) if e]
        for row in self.c.status():
            targets = ", ".join(
                f"{name} · {target}" if target else name
                for name, target in row["targets"].items()
            )
            lines.append(
                f"{row['phase']} · {row['session']} · {row['active']} calls\n{row['root']} · {targets} {row['reason']}"
            )
        if not lines:
            lines.append("No reservations")
        lines.append(
            "Factory "
            + ("paused" if self.factory.paused else "running")
            + f" · {len(self.factory.active)} active · "
            + self.factory.settings.get("default_model", "")
        )
        with self.c.transaction() as db:
            limits = self.factory.board.limits(db, self.factory.settings)
        for u in limits:
            used = "refused" if u["refused"] else f"{u['percent']}%"
            reset = time.strftime("%c", time.localtime(u["reset"]))
            waiting = " (waiting)" if u["blocked"] else ""
            lines.append(f"{u['provider']} {u['name']} {used}{waiting}, resets {reset}")
        message("\n\n".join(lines))

    def register(self):
        values = form(
            "Register",
            [
                ("Project name", ""),
                ("Primary worktree", ""),
                ("Claimable extensions", ""),
            ],
        )
        if values:
            name, root, extensions = values
            if not root:
                raise Refused("Select a primary worktree")
            self.factory.board.projects.register(
                name, root, [e.strip() for e in extensions.split(",") if e.strip()]
            )

    def reserve(self):
        root = next(
            (
                p["root"]
                for p in self.factory.board.projects.list()
                if not p["archived"]
            ),
            "",
        )
        values = form(
            "Reserve",
            [
                ("Worktree", root),
                ("Resource", sorted(set(self.c.servers.values()))),
                ("Relative target", ""),
                ("Process ID to adopt (optional)", ""),
            ],
        )
        if values:
            root, name, target, pid = values
            if not root:
                raise Refused("Select a worktree")
            result = reserve(self.c, root, {name: target}, int(pid) if pid else None)
            if result not in ("owned", "queued"):
                raise Refused(result)

    def session_menu(self, row):
        session, ticket = row["session"], row["ticket"]

        def recover():
            question = (
                f"Recover {', '.join(row['targets'])}?\nReserved by {Path(row['root']).name}\n\n"
                "First look at each app:\n"
                "• Let what it is doing finish, or stop it\n"
                "• Save what you want to keep\n\n"
                "Recover saves and closes nothing. The next in line can then use it."
            )
            # Yes/No, default No. The ticket must still identify this reservation.
            if ctypes.windll.user32.MessageBoxW(None, question, "Tossup", 0x134) == 6:
                self.factory.board.recover(session, ticket)

        if row["phase"] == "queued":
            yield self.action("Cancel", lambda: self.c.cancel(session, ticket))
            if session == "operator":
                yield self.action("Try now", lambda: resume(self.c, row))
        if row["phase"] == "owned":
            yield self.action(
                "Release", lambda: self.c.release(session, expected=ticket)
            )
            if session == "operator" or session.startswith("operator:"):
                for name, target in row["targets"].items():
                    if target is not None and hasattr(self.c.apps.get(name), "close"):
                        yield self.action(
                            f"Save and close {name}",
                            lambda n=name: self.c.release(
                                session, close=n, expected=ticket
                            ),
                        )
        yield self.action("Recover…", recover)

    def select_model(self, name):
        path = Path(self.c.database).parent / "settings.json"
        cfg = json.loads(path.read_text("utf8"))
        if name not in cfg.get("models", {}):
            raise Refused("Model configuration changed")
        cfg["default_model"] = name
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(cfg, indent=2), "utf8")
        temp.replace(path)
        self.factory.settings["default_model"] = name

    def current(self, projects):
        """The project that clicking the icon opens."""
        names = [p["name"] for p in projects]
        active = [p["name"] for p in projects if not p["archived"]]
        return self.last if self.last in names else (active or names or [None])[0]

    def items(self, show, quit_app):
        f = self.factory

        def choice(name, cfg):
            return Item(
                cfg.get("label") or name,
                lambda: self.background(lambda: self.select_model(name), "model"),
                radio=True,
                checked=lambda _: f.settings.get("default_model") == name,
            )

        def toggle():
            with f.lock:
                f.paused = not f.paused

        def board(name, text, default=False):
            return Item(label(text), lambda: show(name), default=default)

        def archive(p, verb):
            return self.action(
                label(f"{verb} {p['name']}"),
                lambda: f.board.projects.archive(p["name"], verb == "Archive"),
            )

        rows = self.c.status(tickets=True)
        with self.c.transaction() as db:
            workers = dict(db.execute("SELECT run,title FROM tasks WHERE run!=''").fetchall())
        waiting = self.waiting()
        projects = f.board.projects.list()
        active = [p for p in projects if not p["archived"]]
        archived = [p for p in projects if p["archived"]]
        current = self.current(projects)
        for p in active:
            name, count = p["name"], waiting.get(p["name"])
            text = f"{name} · {count} need{'s' if count == 1 else ''} you" if count else name
            yield board(name, text, name == current)
        if not active:
            yield Item(
                "Register a project…",
                lambda: self.background(self.register, "register"),
                default=current is None,
            )
        if current in [p["name"] for p in archived]:
            yield Item("", lambda: show(current), visible=False, default=True)
        yield Menu.SEPARATOR
        text = "Resume factory" if f.paused else "Pause factory"
        if working := len(f.active):
            text += f" · {working} working"
        yield Item(text, toggle)
        yield Menu.SEPARATOR
        for r in sorted(rows, key=lambda r: not stuck(r)):
            yield Item(label(describe(r, workers)), Menu(*self.session_menu(r)))
        if self.c.servers:
            yield self.action("Reserve an app…", self.reserve)
        yield Menu.SEPARATOR
        own = {r["session"]: r for r in rows}
        for name, app in self.c.apps.items():
            if hasattr(app, "tray"):
                yield app.tray(self, name, own.get("operator:" + name))
        yield Menu.SEPARATOR
        choices = [choice(k, v) for k, v in f.settings.get("models", {}).items()]
        manage = [self.action("Register…", self.register)]
        manage += [archive(p, "Archive") for p in active]
        for p in archived:
            manage += [board(p["name"], f"Open {p['name']}"), archive(p, "Restore")]
        yield Item(
            "More",
            Menu(
                self.action("Status", self.status),
                Item(
                    "Default model",
                    Menu(*choices) if choices else None,
                    enabled=bool(choices),
                ),
                Item("Projects", Menu(*manage)),
            ),
        )
        yield Item("Quit", quit_app)
