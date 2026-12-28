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


class Blender:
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
        except psutil.NoSuchProcess:
            return None
        if p.create_time() != born or Path(p.exe()) != self.exe:
            raise RuntimeError("Another process has Blender's ID")
        return p

    def run(self, code):
        p = self.process()
        if not p:
            raise RuntimeError("Blender is not running")
        with socket.create_connection(("127.0.0.1", self.port), timeout=60) as s:
            if not any(
                c.laddr == s.getpeername() and c.raddr == s.getsockname()
                for c in p.net_connections("tcp")
            ):
                raise RuntimeError(f"Another program is using port {self.port}")
            s.sendall(
                json.dumps(
                    dict(
                        type="execute",
                        code="import bpy\n" + code + "\nresult=dict(value=result)",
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
        """Whether a Blender that Tossup did not open has a scene here. One whose scene is unknown
        counts only when `unknown` is set."""
        owned = self.process()
        pids = {
            p.pid
            for p in psutil.process_iter(["name"])
            if (p.info["name"] or "").lower() == "blender.exe" and p != owned
        }
        if not pids:
            return False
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
                    return True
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
                    return True
            elif any(scene.is_relative_to(path) for path in paths):
                return True
        return False

    def check_external(self, file, **options):
        if self.external(file, **options):
            raise Refused(
                "The operator has this scene open in another Blender. Ask them to close it"
            )

    def check_images(self):
        """Saving a scene leaves out painted images, and opening another drops them."""
        images = self.run(
            "result=[i.name for i in bpy.data.images if i.is_dirty and i.users and i.source!='VIEWER']"
        )
        if images:
            raise Refused(f"Save or pack these images first: {', '.join(images)}")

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
        self.check_images()
        saved = self.run(
            f"assert bpy.data.filepath == {str(file)!r}\nresult=list(bpy.ops.wm.save_mainfile())"
        )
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
        except Exception:
            self.state.unlink()
            raise

    def conflicts(self, *trees):
        if self.external(*trees):
            return True
        if not self.process():
            return False
        file = Path(self.run("result=bpy.data.filepath"))
        return any(file.is_relative_to(tree) for tree in trees)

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
            current = self.run("result=bpy.data.filepath")
            if Path(current) != file:
                if not current or self.run("result=bpy.data.is_dirty"):
                    raise Refused("Blender has unsaved work. Save it before switching")
                self.check_images()
                self.run(
                    f"bpy.app.timers.register(lambda: (bpy.ops.wm.open_mainfile(filepath={str(file)!r}),None)[1], first_interval=.3)\nresult=True"
                )
        deadline = time.monotonic() + 90
        while True:
            try:
                return self.verify(root, target)
            except (ConnectionRefusedError, RuntimeError) as error:
                if not self.process() or time.monotonic() >= deadline:
                    raise RuntimeError(
                        f"Blender did not open the scene. Check that its MCP add-on starts by itself: {error}"
                    )
                time.sleep(0.3)
