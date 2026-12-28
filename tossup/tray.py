"""Windows operator controls. Integrations supply their own application menus."""

import ctypes
import json
import threading
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

from .core import Refused
from .projects import git

Item, Menu = pystray.MenuItem, pystray.Menu


def board_icon():
    image = Image.new("RGB", (256, 256), "#009c9f")
    draw = ImageDraw.Draw(image)
    for i, h in enumerate((0.46, 0.32, 0.40)):
        x = 256 * (0.25 + i * (0.4 / 3 + 0.05))
        draw.rounded_rectangle(
            (x, 256 * 0.27, x + 256 * 0.4 / 3, 256 * (0.27 + h)),
            radius=256 * 0.035,
            fill="white",
        )
    return image.resize((64, 64), Image.Resampling.LANCZOS)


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


class Operator:
    def __init__(self, factory):
        self.factory = factory
        self.c = factory.board.c
        self.trees = {}
        self.discovery_error = ""
        self.loop_error = ""
        self.jobs = set()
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
        message("\n\n".join(lines))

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
            f.paused = not f.paused

        yield Item("Open board", show, default=True)
        yield self.action("Status", self.status)
        yield Menu.SEPARATOR
        rows = {r["session"]: r for r in self.c.status(tickets=True)}
        for name, app in self.c.apps.items():
            if hasattr(app, "tray"):
                yield app.tray(self, name, rows.get("operator:" + name))
        choices = [choice(k, v) for k, v in f.settings.get("models", {}).items()]
        yield Item(
            "Factory",
            Menu(
                Item("Resume" if f.paused else "Pause", toggle),
                Item(
                    "Default model",
                    Menu(*choices) if choices else None,
                    enabled=bool(choices),
                ),
            ),
        )
        yield Menu.SEPARATOR
        yield Item("Quit", quit_app)
