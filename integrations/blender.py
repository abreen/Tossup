"""Open, save and close Blender as it changes hands. Needs Blender's own MCP add-on, set to start by itself."""

import ctypes
import json
import re
import socket
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

import psutil

from tossup.core import Refused

# Runs inside Blender ahead of every request. The record of what was last loaded or saved stays
# there, because the owner's own loads and saves have to update it too.
INSIDE = '''
import os, sys, types
import bpy

kept = sys.modules.setdefault(
    "tossup_scene",
    types.SimpleNamespace(seen=None, loading=None, pending=False, refused="", handlers={}))

def disk(path):
    try:
        now = os.stat(path)
    except OSError:
        return None
    return [os.path.normcase(os.path.abspath(path)), now.st_size, now.st_mtime_ns]

def is_open(path):
    return os.path.normcase(bpy.data.filepath) == os.path.normcase(path)

@bpy.app.handlers.persistent
def load_pre(path, *_):
    kept.loading = disk(path)

@bpy.app.handlers.persistent
def load_post(*_):
    kept.seen = kept.loading

@bpy.app.handlers.persistent
def save_post(path, *_):
    if is_open(path):  # Not a saved copy.
        kept.seen = disk(path)

for handler in (load_pre, load_post, save_post):
    handler = kept.handlers.setdefault(handler.__name__, handler)
    installed = getattr(bpy.app.handlers, handler.__name__)
    if handler not in installed:
        installed.append(handler)

# A file untouched since Blender started is the one it loaded.
if kept.seen is None and (now := disk(bpy.data.filepath)) and now[2] < STARTED * 1e9:
    kept.seen = now

def outdated():
    now = disk(bpy.data.filepath)
    if not now or now == kept.seen:
        return ""
    return (f"{os.path.basename(bpy.data.filepath)} {'has' if kept.seen else 'may have'} changed on disk"
        " since Blender opened or saved it. Save it in Blender (bpy.ops.wm.save_mainfile) to keep"
        " Blender's version, or revert it (bpy.ops.wm.revert_mainfile) to load the file on disk."
        " Then try again")

def painted():
    """Saving a scene leaves out painted images, and opening another drops them."""
    images = [i.name + ("" if i.users else " (unused, so packing does not keep it)")
        for i in bpy.data.images if i.is_dirty and i.source != "VIEWER"]
    return "Save, pack or delete these images first: " + ", ".join(images) if images else ""

def unsaved(path):
    if bpy.data.is_dirty and is_open(path):
        return "Blender has unsaved work, so ask the operator to do this. " + outdated()
    if bpy.data.is_dirty or not bpy.data.filepath:
        return "Blender has unsaved work. Save it before switching"
    return painted()

def switch(path):
    kept.refused, kept.pending = "", False
    if is_open(path) and not outdated():
        return
    def load():
        try:
            kept.refused = unsaved(path)  # Work may have started since the request.
            if not kept.refused:
                bpy.ops.wm.open_mainfile(filepath=path)
        finally:
            if not kept.refused and (not is_open(path) or outdated()):
                kept.refused = "Blender could not open " + path
            kept.pending = False
    kept.refused = unsaved(path)
    if not kept.refused:
        kept.pending = True
        bpy.app.timers.register(load, first_interval=.3)
'''


class Blender:
    # Seconds. A read has to answer well inside a client's hook deadline.
    read, write = 10, 60
    instructions = "Blender: the target is an existing .blend file in the worktree. Tossup opens and saves it. Never start or close Blender yourself."

    def __init__(self, profile, exe, port=9876, arguments=()):
        self.state = Path(profile) / "blender.json"
        self.exe = Path(exe)
        self.port = port
        self.arguments = arguments

    def check(self):
        if not self.exe.is_file():
            raise FileNotFoundError(self.exe)

    def process(self):
        if not self.state.exists():
            return None
        pid, born = json.loads(self.state.read_text())
        try:
            p = psutil.Process(pid)
            # Windows reuses process IDs.
            return p if p.create_time() == born and Path(p.exe()) == self.exe else None
        except psutil.NoSuchProcess:
            return None

    def run(self, code, writes=False):
        """Reading changes nothing, so a Blender too busy to answer is a refusal. When the code
        writes, the outcome is unknown."""
        try:
            return self.send(code, self.write if writes else self.read)
        except TimeoutError:
            if writes:
                raise
            raise Refused("Blender is busy and did not answer. Try again when it is done")

    def send(self, code, timeout):
        p = self.process()
        if not p:
            raise RuntimeError("Blender is not running")
        with socket.create_connection(("127.0.0.1", self.port), timeout=timeout) as s:
            if not any(
                c.laddr == s.getpeername() and c.raddr == s.getsockname()
                for c in p.net_connections("tcp")
            ):
                raise RuntimeError(f"Another program is using port {self.port}")
            s.sendall(
                json.dumps(
                    dict(
                        type="execute",
                        code=f"STARTED={p.create_time()}\n{INSIDE}\n{code}\nresult=dict(value=result)",
                        strict_json=True,
                    )
                ).encode()
                + b"\0"
            )
            data = bytearray()
            while b"\0" not in data:
                chunk = s.recv(65536)
                if not chunk:
                    raise ConnectionError("Blender did not answer")
                data.extend(chunk)
        response = json.loads(data.rstrip(b"\0"))
        if response["status"] != "ok":
            raise RuntimeError(response.get("message", str(response)))
        return response["result"]["value"]

    def scene(self, root, target):
        file = (root / target).resolve()
        if (
            not file.is_file()
            or not file.is_relative_to(root)
            or file.suffix.lower() != ".blend"
        ):
            raise Refused(f"Choose an existing .blend in this worktree: {target}")
        return file

    def external(self, *paths, unknown=True):
        """Says which scene a Blender that Tossup did not open has here, if any. One whose scene is
        unknown counts only when `unknown` is set."""
        unclear = "Blender is open, but Tossup cannot tell which file it has"
        owned = self.process()
        pids = {
            p.pid
            for p in psutil.process_iter(["name"])
            if (p.info["name"] or "").lower() == "blender.exe" and p != owned
        }
        if not pids:
            return None
        user = ctypes.windll.user32
        scenes = {}

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _):
            pid = wintypes.DWORD()
            handle = wintypes.HWND(hwnd)
            user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            if pid.value in pids and user.IsWindowVisible(handle):
                title = ctypes.create_unicode_buffer(32768)
                user.GetWindowTextW(handle, title, len(title))
                match = re.search(
                    r"\[((?:[A-Za-z]:|\\\\).*?\.blend)\]", title.value, re.I
                )
                if match:
                    scenes[pid.value] = Path(match[1]).resolve()
            return True

        user.EnumWindows(visit, 0)
        for pid in pids:
            scene = scenes.get(pid)
            if scene is None:
                try:
                    args = psutil.Process(pid).cmdline()[1:]
                except psutil.NoSuchProcess:
                    continue
                except psutil.AccessDenied:
                    return unclear
                scene = next(
                    (
                        Path(arg).resolve()
                        for arg in args
                        if arg.lower().endswith(".blend") and Path(arg).is_absolute()
                    ),
                    None,
                )
            if scene is None:
                if unknown:
                    return unclear
            elif any(scene.is_relative_to(path) for path in paths):
                return f"Blender has {scene} open"
        return None

    def check_external(self, file, **options):
        if self.external(file, **options):
            raise Refused(
                "The operator has this scene open in another Blender. Ask them to close it"
            )

    def verify(self, root, target):
        file = self.scene(root, target)
        self.check_external(file, unknown=False)
        if not self.process() or Path(self.run("result=bpy.data.filepath")) != file:
            raise Refused(
                "Blender does not have this scene open. Release, then acquire again"
            )

    def release(self, root, target):
        if not self.process():  # Closed or crashed. Nothing is left to save.
            return
        file = (root / target).resolve()  # Saving restores a scene moved meanwhile.
        self.check_external(file, unknown=False)
        saved = self.run(
            f"assert is_open({str(file)!r})\nresult=painted() or outdated() or list(bpy.ops.wm.save_mainfile())",
            writes=True,
        )
        if isinstance(saved, str):
            raise Refused(saved)
        if saved != ["FINISHED"]:
            raise RuntimeError("Blender did not save the scene")
        self.verify(root, target)

    def adopt(self, root, target, pid):
        p = psutil.Process(pid)
        if (
            self.process()
            or Path(p.exe()) != self.exe
            or not any(
                c.status == "LISTEN" and c.laddr == ("127.0.0.1", self.port)
                for c in p.net_connections("tcp")
            )
        ):
            raise Refused(f"Choose a Blender whose MCP add-on uses port {self.port}")
        self.state.write_text(json.dumps([pid, p.create_time()]))
        try:
            self.verify(root, target)
            if changed := self.run("result=outdated()"):
                raise Refused(changed)
        except Exception:
            self.state.unlink()
            raise

    def conflicts(self, *trees):
        if found := self.external(*trees):
            return found
        if not self.process():
            return None
        file = Path(self.run("result=bpy.data.filepath"))
        if any(file.is_relative_to(tree) for tree in trees):
            return f"Blender has {file} open"

    def close(self):
        p = self.process()
        path = Path(self.run("result=bpy.data.filepath"))
        self.release(path.parent, path.name)
        user = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def request(hwnd, _):
            pid = wintypes.DWORD()
            window = wintypes.HWND(hwnd)
            user.GetWindowThreadProcessId(window, ctypes.byref(pid))
            if pid.value == p.pid and user.IsWindowVisible(window):
                user.PostMessageW(window, 0x10, 0, 0)
            return True

        user.EnumWindows(request, 0)
        if p.wait(45) != 0:
            raise RuntimeError("Blender did not close normally")

    def tray(self, operator, name, row):
        from pystray import Menu, MenuItem

        def choose():
            from tkinter import Tk, filedialog

            window = Tk()
            window.withdraw()
            try:
                path = filedialog.askopenfilename(
                    parent=window,
                    title="Open Blender scene",
                    filetypes=[("Blender scenes", "*.blend")],
                )
            finally:
                window.destroy()
            if path:
                file = Path(path).resolve(strict=True)
                roots = [
                    root
                    for entries in operator.trees.values()
                    for _, root in entries
                    if file.is_relative_to(root)
                ]
                root = max(roots, key=lambda p: len(p.parts), default=file.parent)
                operator.open(name, root, file.relative_to(root).as_posix())

        return MenuItem(
            "Blender",
            Menu(
                operator.action("Open for myself…", choose, row is None),
                MenuItem(
                    "Queued · " + str(row["targets"].get(name)) if row else "Queued",
                    None,
                    enabled=False,
                    visible=bool(row and row["phase"] == "queued"),
                ),
                operator.handoff(row),
            ),
        )

    def tools(self, api, c, who):
        @api.tool()
        def close_blender() -> str:
            """Save, close Blender and release the reservation."""
            c.release(who()[0], close="blender")
            return "released"

    def prepare(self, root, target):
        file = self.scene(root, target)
        self.check_external(file)
        if not self.process():
            if any(
                c.laddr.port == self.port and c.status == "LISTEN"
                for c in psutil.net_connections("tcp")
            ):
                raise Refused(
                    f"Another program is using port {self.port}. Ask the operator to close it"
                )
            child = subprocess.Popen(
                [self.exe, *self.arguments, file],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.state.write_text(
                json.dumps([child.pid, psutil.Process(child.pid).create_time()])
            )
        else:
            self.run(f"switch({str(file)!r})\nresult=True", writes=True)
        deadline = time.monotonic() + 90
        while True:
            try:
                pending, refused = self.run("result=[kept.pending, kept.refused]")
                if refused:
                    break
                if not pending:
                    return self.verify(root, target)
                error = "It is still loading"
            except (ConnectionRefusedError, RuntimeError) as failure:
                error = failure
            if not self.process() or time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Blender did not open the scene. Check that its MCP add-on starts by itself: {error}"
                )
            time.sleep(0.3)
        raise Refused(refused)
