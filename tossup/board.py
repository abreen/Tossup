"""Operator transitions and worker reports share a persistent task history."""

import json, time, uuid
from pathlib import Path
from .core import Refused
from .projects import Projects, git

COLUMNS = [
    "Backlog",
    "Ready",
    "Working",
    "Needs you",
    "Review",
    "Merging",
    "Done",
    "Stuck",
]


class Board:
    def __init__(self, c):
        self.c = c
        self.projects = Projects(c)
        with c.transaction() as db:
            db.executescript("""
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, title TEXT, brief TEXT, model TEXT,
 stage TEXT DEFAULT 'Backlog', place REAL DEFAULT 0, tree TEXT DEFAULT '', branch TEXT DEFAULT '',
 run TEXT DEFAULT '', conversation TEXT DEFAULT '', tip TEXT DEFAULT '', report TEXT DEFAULT '',
 tokens INTEGER DEFAULT 0,cost REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY,task INTEGER,at REAL,author TEXT,body TEXT);
CREATE TABLE IF NOT EXISTS permissions(id INTEGER PRIMARY KEY,run TEXT,task INTEGER,request TEXT,decision TEXT,reason TEXT);
CREATE TABLE IF NOT EXISTS usage(provider TEXT PRIMARY KEY,percent REAL,reset REAL);
""")

    def log(self, db, task, author, body):
        db.execute(
            "INSERT INTO history(task,at,author,body) VALUES(?,?,?,?)",
            (task, time.time(), author, body),
        )

    def tasks(self):
        with self.c.transaction() as db:
            return [
                dict(r) for r in db.execute("SELECT * FROM tasks ORDER BY place,id")
            ]

    def get(self, db, task, stages=COLUMNS):
        r = db.execute("SELECT * FROM tasks WHERE id=?", (task,)).fetchone()
        if not r or r["stage"] not in stages:
            raise Refused("Task changed or unavailable")
        return dict(r)

    def add(self, project, title, brief="", model="", author="operator"):
        if not title.strip() or len(title) > 200 or len(brief) > 20000:
            raise Refused("Check title and brief")
        with self.c.transaction() as db:
            if not db.execute(
                "SELECT 1 FROM projects WHERE name=? AND archived=0", (project,)
            ).fetchone():
                raise Refused("Inactive project")
            task = db.execute(
                "INSERT INTO tasks(project,title,brief,model,place) VALUES(?,?,?,?,?)",
                (project, title, brief, model, time.time()),
            ).lastrowid
            self.log(db, task, author, "Created")
            return task

    def change(self, task, action, text="", **fields):
        with self.c.transaction() as db:
            r = self.get(db, task)
            stage = r["stage"]
            if action in ("Ready", "Backlog", "Edit", "Delete", "Top"):
                self.get(db, task, ["Ready", "Backlog"])
                if action == "Delete":
                    db.execute("DELETE FROM tasks WHERE id=?", (task,))
                    return
                if action == "Edit":
                    for k in ("title", "brief", "model"):
                        if k in fields and (k != "title" or fields[k].strip()):
                            db.execute(
                                f"UPDATE tasks SET {k}=? WHERE id=?", (fields[k], task)
                            )
                elif action == "Top":
                    db.execute(
                        "UPDATE tasks SET place=(SELECT min(place)-1 FROM tasks) WHERE id=?",
                        (task,),
                    )
                else:
                    stage = action
            elif action == "Resume":
                self.get(db, task, ["Review", "Needs you", "Stuck"])
                if r["run"]:
                    raise Refused("Worker still active")
                stage = "Ready"
            elif action != "Note":
                raise Refused(action)
            self.log(db, task, "operator", action + " " + text)
            db.execute("UPDATE tasks SET stage=? WHERE id=?", (stage, task))

    def take(self, settings):
        models = settings.get("models", {})
        with self.c.transaction() as db:
            if db.execute("SELECT count(*) FROM tasks WHERE run!=''").fetchone()[
                0
            ] >= settings.get("running", 0):
                return
            for r in db.execute(
                "SELECT t.*,p.root,p.branch AS base FROM tasks t JOIN projects p ON p.name=t.project WHERE stage='Ready' AND NOT archived ORDER BY place,id"
            ):
                model = r["model"] or settings.get("default_model", "")
                cfg = models.get(model)
                if not cfg or not cfg.get("enabled"):
                    continue
                if db.execute(
                    "SELECT 1 FROM usage WHERE provider=? AND percent>=? AND reset>?",
                    (cfg["agent"], settings.get("usage", 90), time.time()),
                ).fetchone():
                    continue
                if not r["tree"] and db.execute(
                    "SELECT count(*) FROM tasks WHERE project=? AND (tree!='' OR run!='') AND stage!='Done'",
                    (r["project"],),
                ).fetchone()[0] >= settings.get("pool", 2):
                    continue
                run = uuid.uuid4().hex
                db.execute(
                    "UPDATE tasks SET stage='Working',model=?,run=?,report='' WHERE id=?",
                    (model, run, r["id"]),
                )
                return dict(r, run=run, model=model, stage="Working")

    def prepare(self, r):
        root = Path(r["root"])
        if not r["tree"]:
            branch = f"task-{r['id']}-{r['run'][:6]}"
            tree = root.parent / (root.name + "-" + branch)
            git(root, "worktree", "add", "-b", branch, str(tree), r["base"])
            r.update(tree=str(tree), branch=branch)
            with self.c.transaction() as db:
                db.execute(
                    "UPDATE tasks SET tree=?,branch=? WHERE run=?",
                    (str(tree), branch, r["run"]),
                )
        if (
            git(r["tree"], "branch", "--show-current") != r["branch"]
            or self.projects.find(Path(r["tree"]))["name"] != r["project"]
        ):
            raise Refused("Worker checkout changed")
        return Path(r["tree"])

    def report(self, run, kind, text):
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT * FROM tasks WHERE run=? AND run!=''", (run,)
            ).fetchone()
            if not r or r["report"]:
                raise Refused("Inactive worker")
            self.log(db, r["id"], "worker", kind + " " + text)
            if kind in ("Review", "Needs you", "Backlog", "Stuck"):
                db.execute("UPDATE tasks SET report=? WHERE run=?", (kind, run))

    def end(self, run, error=""):
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT * FROM tasks WHERE run=? AND run!=''", (run,)
            ).fetchone()
            if not r:
                return
            if db.execute("SELECT 1 FROM requests WHERE session=?", (run,)).fetchone():
                error = "Inspect unreleased resources. " + error
            stage = "Stuck" if error else r["report"] or "Needs you"
            tip = ""
            if stage == "Review":
                try:
                    if git(r["tree"], "status", "--porcelain"):
                        raise Refused("Commit outstanding edits")
                    tip = git(r["tree"], "rev-parse", "HEAD")
                except Exception as e:
                    stage, error = "Stuck", str(e)
            self.log(db, r["id"], "factory", stage + " " + error)
            db.execute(
                "UPDATE tasks SET stage=?,run='',tip=? WHERE run=?", (stage, tip, run)
            )
            db.execute(
                "UPDATE permissions SET decision='deny' WHERE run=? AND decision IS NULL",
                (run,),
            )

    def ask(self, run, request, timeout=3000):
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT id FROM tasks WHERE run=? AND run!=''", (run,)
            ).fetchone()
            if not r:
                raise Refused("Inactive worker")
            i = db.execute(
                "INSERT INTO permissions(run,task,request) VALUES(?,?,?)",
                (run, r[0], json.dumps(request)),
            ).lastrowid
        until = time.monotonic() + timeout
        while True:
            with self.c.transaction() as db:
                if time.monotonic() >= until:
                    db.execute(
                        "UPDATE permissions SET decision='deny',reason='expired' WHERE id=? AND decision IS NULL",
                        (i,),
                    )
                row = db.execute(
                    "SELECT decision,reason FROM permissions WHERE id=?", (i,)
                ).fetchone()
                if row[0]:
                    return tuple(row)
            time.sleep(0.25)

    def answer(self, i, decision, reason=""):
        if decision not in ("allow", "deny"):
            raise ValueError(decision)
        with self.c.transaction() as db:
            if not db.execute(
                "UPDATE permissions SET decision=?,reason=? WHERE id=? AND decision IS NULL",
                (decision, reason, i),
            ).rowcount:
                raise Refused("Already resolved")

    def merge(self, task):
        with self.c.transaction() as db:
            r = self.get(db, task, ["Review"])
            if db.execute("SELECT 1 FROM requests").fetchone():
                raise Refused("Release resources before merging")
            barrier = f"merge-{task}"
            db.execute(
                "INSERT INTO requests VALUES(?,?,?,'busy','merge')",
                (
                    barrier,
                    r["tree"],
                    json.dumps(dict.fromkeys(self.c.servers.values())),
                ),
            )
            db.execute("UPDATE tasks SET stage='Merging' WHERE id=?", (task,))
        try:
            tree = Path(r["tree"])
            project = self.projects.find(tree)
            root = Path(project["root"])
            if (
                git(root, "branch", "--show-current") != project["branch"]
                or git(tree, "rev-parse", "HEAD") != r["tip"]
            ):
                raise Refused("Branch changed since review")
            if git(root, "status", "--porcelain") or git(tree, "status", "--porcelain"):
                raise Refused("Clean both worktrees")
            for app in self.c.apps.values():
                if hasattr(app, "process") and app.process():
                    raise Refused("Close applications before merge")
            self.projects.assets(tree, "merge")
            git(root, "merge", "--ff-only", r["tip"])
        except Exception as exc:
            with self.c.transaction() as db:
                db.execute("UPDATE tasks SET stage='Review' WHERE id=?", (task,))
                db.execute("DELETE FROM requests WHERE session=?", (barrier,))
                self.log(db, task, "factory", str(exc))
            raise
        with self.c.transaction() as db:
            db.execute("DELETE FROM requests WHERE session=?", (barrier,))
            self.log(db, task, "operator", "Merged " + r["tip"])
            db.execute("UPDATE tasks SET stage='Done' WHERE id=?", (task,))
