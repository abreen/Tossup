"""Keep one background program, such as a development server, running in the owner's worktree."""

import json
import subprocess
from pathlib import Path

import psutil

from tossup.core import Refused


class Program:
    def __init__(self, home, command):
        self.command = command
        # Every hook and client loads its own copy, so what they share must be on disk.
        self.state = Path(home) / "program.json"

    def saved(self):
        return json.loads(self.state.read_text("utf8")) if self.state.exists() else {}

    def process(self):
        saved = self.saved()
        try:
            p = psutil.Process(saved["pid"])
            return p if p.create_time() == saved["born"] else None
        except (KeyError, psutil.NoSuchProcess):
            return None

    def prepare(self, root, target):
        if self.process():
            if Path(self.saved()["root"]) == root:
                return
            self.close()
        try:
            child = subprocess.Popen(
                self.command,
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError as error:  # Nothing started, so nothing is uncertain.
            raise Refused(f"Check the command in settings.json: {error}")
        born = psutil.Process(child.pid).create_time()
        saved = dict(pid=child.pid, born=born, root=str(root))
        self.state.write_text(json.dumps(saved), "utf8")

    def verify(self, root, target):
        if not self.process() or Path(self.saved()["root"]) != root:
            raise Refused("The program stopped. Release, then acquire again")

    def release(self, root, target):
        """Nothing to save here. An editor would save its document and check the result."""

    def close(self):
        if p := self.process():
            family = [*p.children(recursive=True), p]
            for member in family:
                try:
                    member.terminate()
                except psutil.NoSuchProcess:
                    pass
            if psutil.wait_procs(family, 10)[1]:
                raise RuntimeError("The program did not stop")
