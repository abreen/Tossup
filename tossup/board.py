"""Operator transitions and worker reports share a persistent task history."""

import json
import time
import uuid
from pathlib import Path

from .core import Refused
from .projects import COMMON, Projects, git

EVIDENCE = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".mp4",
    ".mov",
    ".webm",
    ".wav",
    ".txt",
    ".log",
}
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
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, title TEXT, brief TEXT, model TEXT,
 stage TEXT DEFAULT 'Backlog', place REAL DEFAULT 0, tree TEXT DEFAULT '', branch TEXT DEFAULT '',
 run TEXT DEFAULT '', conversation TEXT DEFAULT '', tip TEXT DEFAULT '', report TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY,task INTEGER,at REAL,author TEXT,body TEXT);
CREATE INDEX IF NOT EXISTS task_history ON history(task,id);
CREATE TABLE IF NOT EXISTS permissions(id INTEGER PRIMARY KEY,run TEXT,task INTEGER,request TEXT,decision TEXT,reason TEXT);
CREATE TABLE IF NOT EXISTS sections(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT,name TEXT);
CREATE TABLE IF NOT EXISTS usage_windows(
 provider TEXT, name TEXT, percent REAL, reset REAL, refused INTEGER, PRIMARY KEY(provider,name));
""")
            if not any(
                r["name"] == "section" for r in db.execute("PRAGMA table_info(tasks)")
            ):
                db.execute("ALTER TABLE tasks ADD COLUMN section INTEGER")
            # The run's process ID and creation time, to find it after Tossup restarts.
            if not any(
                r["name"] == "client" for r in db.execute("PRAGMA table_info(tasks)")
            ):
                db.execute("ALTER TABLE tasks ADD COLUMN client TEXT DEFAULT ''")
            # Preserve outstanding limits from the original single-window schema.
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='usage'"
            ).fetchone():
                db.execute(
                    "INSERT INTO usage_windows SELECT provider,'previous',percent,reset,0 FROM usage"
                )
                db.execute("DROP TABLE usage")

    def limits(self, db, settings):
        threshold = settings.get("usage", 90)
        return [
            dict(
                row,
                blocked=bool(
                    row["refused"]
                    or (row["percent"] is not None and row["percent"] >= threshold)
                ),
            )
            for row in db.execute(
                "SELECT * FROM usage_windows WHERE reset>? ORDER BY provider,name",
                (time.time(),),
            )
        ]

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

    def add(
        self, project, title, brief="", model="", author="operator", queue=False
    ):
        if not title.strip() or len(title) > 200 or len(brief) > 20000:
            raise Refused("Check title and description")
        with self.c.transaction() as db:
            if not db.execute(
                "SELECT 1 FROM projects WHERE name=? AND archived=0", (project,)
            ).fetchone():
                raise Refused("Inactive project")
            task = db.execute(
                "INSERT INTO tasks(project,title,brief,model,place,stage) VALUES(?,?,?,?,?,?)",
                (
                    project,
                    title,
                    brief,
                    model,
                    time.time(),
                    "Ready" if queue else "Backlog",
                ),
            ).lastrowid
            self.log(db, task, author, "Created")
            if queue:
                self.log(db, task, author, "Ready ")
            return task

    def add_section(self, project, name):
        with self.c.transaction() as db:
            if not db.execute(
                "SELECT 1 FROM projects WHERE name=? AND archived=0", (project,)
            ).fetchone():
                raise Refused("Inactive project")
            return db.execute(
                "INSERT INTO sections(project,name) VALUES(?,?)",
                (project, self.section_name(name)),
            ).lastrowid

    def rename_section(self, section, name):
        with self.c.transaction() as db:
            self.section(db, section)
            db.execute(
                "UPDATE sections SET name=? WHERE id=?",
                (self.section_name(name), section),
            )

    def remove_section(self, section):
        """Remove a divider. Its tasks join the end of the section above."""
        with self.c.transaction() as db:
            project = self.section(db, section)["project"]
            above = db.execute(
                "SELECT max(id) FROM sections WHERE project=? AND id<?",
                (project, section),
            ).fetchone()[0]
            ids = db.execute(
                "SELECT id FROM tasks WHERE stage='Backlog' ORDER BY coalesce(section,0),place,id"
            ).fetchall()
            db.executemany(
                "UPDATE tasks SET place=? WHERE id=?",
                [(place, r["id"]) for place, r in enumerate(ids)],
            )
            db.execute(
                "UPDATE tasks SET section=? WHERE section=?", (above, section)
            )
            db.execute("DELETE FROM sections WHERE id=?", (section,))

    @staticmethod
    def section_name(name):
        name = name.strip()
        if not name or len(name) > 80:
            raise Refused("Check the section name")
        return name

    @staticmethod
    def section(db, section):
        r = db.execute("SELECT * FROM sections WHERE id=?", (section,)).fetchone()
        if not r:
            raise Refused("That section was removed")
        return r

    def change(self, task, action, text="", **fields):
        with self.c.transaction() as db:
            r = self.get(db, task)
            stage = r["stage"]
            if fields.get("expected_stage", stage) != stage:
                raise Refused("The task has changed. Reopen it to continue.")
            if db.execute(
                "SELECT 1 FROM requests WHERE phase='switching' AND root=?",
                (r["tree"],),
            ).fetchone():
                raise Refused("This task is being discarded")
            if action in ("Ready", "Backlog", "Edit", "Delete", "Top", "Place"):
                self.get(db, task, ["Ready", "Backlog"])
                if action == "Delete":
                    if r["tree"]:
                        raise Refused("Use Discard for a task with a worktree")
                    db.execute("DELETE FROM tasks WHERE id=?", (task,))
                    return
                if (
                    action == "Edit"
                    or action in ("Ready", "Backlog")
                    and "title" in fields
                ):
                    title = fields.get("title", r["title"])
                    if (
                        not title.strip()
                        or len(title) > 200
                        or len(fields.get("brief", r["brief"])) > 20000
                    ):
                        raise Refused("Check title and description")
                    if "project" in fields and fields["project"] != r["project"]:
                        if (
                            r["tree"]
                            or not db.execute(
                                "SELECT 1 FROM projects WHERE name=? AND archived=0",
                                (fields["project"],),
                            ).fetchone()
                        ):
                            raise Refused(
                                "Choose an active project before a worktree is assigned"
                            )
                    for k in ("title", "brief", "model", "project"):
                        if k in fields and (k != "title" or fields[k].strip()):
                            db.execute(
                                f"UPDATE tasks SET {k}=? WHERE id=?", (fields[k], task)
                            )
                if action != "Edit":
                    if action in ("Ready", "Backlog"):
                        stage = action
                    sectioned = stage == "Backlog" and "section" in fields
                    if sectioned:
                        if (
                            fields["section"] is not None
                            and self.section(db, fields["section"])["project"]
                            != r["project"]
                        ):
                            raise Refused("That section is in another project")
                        db.execute(
                            "UPDATE tasks SET section=? WHERE id=?",
                            (fields["section"], task),
                        )
                    order = db.execute(
                        "SELECT id,project,section FROM tasks WHERE stage=? AND id!=? ORDER BY place,id",
                        (stage, task),
                    ).fetchall()
                    index = 0 if action == "Top" else fields.get("index", len(order))
                    # Translate a drop on one board into the shared factory queue.
                    if "project_index" in fields:
                        slots = [
                            i
                            for i, other in enumerate(order)
                            if other["project"] == r["project"]
                            and (
                                not sectioned
                                or other["section"] == fields["section"]
                            )
                        ]
                        position = max(0, fields["project_index"])
                        if slots:
                            index = (
                                slots[position]
                                if position < len(slots)
                                else slots[-1] + 1
                            )
                    ids = [other["id"] for other in order]
                    ids.insert(max(0, index), task)
                    db.executemany(
                        "UPDATE tasks SET place=? WHERE id=?", enumerate(ids)
                    )
            elif action == "Resume":
                self.get(db, task, ["Review", "Needs you", "Stuck"])
                if r["run"]:
                    raise Refused("Worker still active")
                stage = "Ready"
            else:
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
            blocked = {w["provider"] for w in self.limits(db, settings) if w["blocked"]}
            for r in db.execute(
                "SELECT t.*,p.root,p.branch AS base FROM tasks t JOIN projects p ON p.name=t.project WHERE stage='Ready' AND NOT archived ORDER BY place,id"
            ):
                model = r["model"] or settings.get("default_model", "")
                cfg = models.get(model)
                if not cfg or cfg.get("enabled") is not True:
                    continue
                if cfg["agent"] in blocked:
                    continue
                if not r["tree"] and db.execute(
                    "SELECT count(*) FROM tasks WHERE project=? AND (tree!='' OR run!='') AND stage!='Done'",
                    (r["project"],),
                ).fetchone()[0] >= settings.get("pool", 2):
                    continue
                run = uuid.uuid4().hex
                self.log(db, r["id"], "factory", "Started")
                recycle = None
                if not r["tree"]:
                    candidate = db.execute(
                        "SELECT * FROM tasks WHERE stage='Done' AND project=? AND tree!='' AND tree NOT IN (SELECT root FROM requests) ORDER BY id LIMIT 1",
                        (r["project"],),
                    ).fetchone()
                    if candidate:
                        recycle = dict(candidate)
                db.execute(
                    "UPDATE tasks SET stage='Working',model=?,run=?,report='',client='' WHERE id=?",
                    (model, run, r["id"]),
                )
                return dict(r, run=run, model=model, stage="Working", recycle=recycle)

    def prepare(self, r):
        root = Path(r["root"])
        if not r["tree"]:
            branch = f"task-{r['id']}-{r['run'][:6]}"
            tree = root.parent / (root.name + "-" + branch)
            prior = r.get("recycle")
            if prior and self.recycle(r, prior, branch):
                tree = Path(prior["tree"])
            else:
                git(root, "worktree", "add", "-b", branch, str(tree), r["base"])
                with self.c.transaction() as db:
                    db.execute(
                        "UPDATE tasks SET tree=?,branch=? WHERE run=?",
                        (str(tree), branch, r["run"]),
                    )
            r.update(tree=str(tree), branch=branch)
        if (
            git(r["tree"], "branch", "--show-current") != r["branch"]
            or self.projects.find(Path(r["tree"]))["name"] != r["project"]
        ):
            raise Refused("Worker checkout changed")
        return Path(r["tree"])

    def fence(self, db, tree, task):
        """Keep everyone out of a worktree while Git replaces or removes it."""
        if any(Path(r[0]) == tree for r in db.execute("SELECT root FROM requests")):
            raise Refused("Release this worktree's resources first")
        ticket = uuid.uuid4().hex
        db.execute(
            "INSERT INTO requests VALUES(?,?,'{}','switching',?,?)",
            ("switch-" + ticket, str(tree), str(task), ticket),
        )
        return ticket

    def recycle(self, task, prior, branch):
        tree = Path(prior["tree"])
        with self.c.transaction() as db:
            if not db.execute(
                "SELECT 1 FROM tasks WHERE id=? AND stage='Done' AND tree=?",
                (prior["id"], str(tree)),
            ).fetchone():
                return False
            try:
                ticket = self.fence(db, tree, task["id"])
            except Refused:
                return False
        try:
            if not self.reusable(prior, task["project"]):
                return False
            git(
                tree,
                "checkout",
                "--no-overwrite-ignore",
                "-b",
                branch,
                "refs/heads/" + task["base"],
            )
            with self.c.transaction() as db:
                if (
                    not db.execute(
                        "SELECT 1 FROM requests WHERE ticket=?", (ticket,)
                    ).fetchone()
                    or not db.execute(
                        "UPDATE tasks SET tree=?,branch=? WHERE run=?",
                        (str(tree), branch, task["run"]),
                    ).rowcount
                ):
                    raise Refused("Worktree reservation changed")
                db.execute("UPDATE tasks SET tree='' WHERE id=?", (prior["id"],))
            return True
        finally:
            with self.c.transaction() as db:
                db.execute("DELETE FROM requests WHERE ticket=?", (ticket,))

    def reusable(self, prior, project):
        tree = Path(prior["tree"])
        try:
            return (
                tree.is_dir()
                and not any(
                    hasattr(app, "conflicts") and app.conflicts(tree)
                    for app in self.c.apps.values()
                )
                and self.projects.find(tree)["name"] == project
                and git(tree, "branch", "--show-current") == prior["branch"]
                and git(tree, "rev-parse", "HEAD") == prior["tip"]
                and not git(tree, "status", "--porcelain")
                and tree not in map(Path, self.projects.assets(tree, "list").values())
            )
        except (OSError, Refused):
            return False

    def attach(self, task, root, file, marks=()):
        import hashlib
        import shutil

        source = (root / file).resolve(strict=True)
        if not source.is_relative_to(root) or source.suffix.lower() not in EVIDENCE:
            raise Refused("Use project images, recordings or text")
        with source.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        folder = Path(self.c.database).parent / "attachments"
        folder.mkdir(exist_ok=True)
        dest = folder / (digest + source.suffix.lower())
        if not dest.exists():
            temp = folder / uuid.uuid4().hex
            shutil.copyfile(source, temp)
            temp.replace(dest)
        with self.c.transaction() as db:
            self.log(
                db,
                task,
                "attachment",
                json.dumps(dict(file=dest.name, name=source.name, marks=list(marks))),
            )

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
                "SELECT * FROM tasks WHERE run=? AND run!='' AND report='Review'",
                (run,),
            ).fetchone()
        tip = problem = ""
        if r:
            try:
                if git(r["tree"], "status", "--porcelain"):
                    raise Refused("Commit outstanding edits")
                tip = git(r["tree"], "rev-parse", "HEAD")
            except Exception as e:
                problem = str(e)
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT * FROM tasks WHERE run=? AND run!=''", (run,)
            ).fetchone()
            if not r:
                return
            if db.execute("SELECT 1 FROM requests WHERE session=?", (run,)).fetchone():
                error = "Inspect unreleased resources. " + error
            stage = "Stuck" if error else r["report"] or "Needs you"
            if stage == "Review" and not tip:
                stage, error = "Stuck", problem or "Submitted while ending"
            if stage != "Review":
                tip = ""
            self.log(db, r["id"], "factory", stage + " " + error)
            db.execute(
                "UPDATE tasks SET stage=?,run='',tip=? WHERE run=?", (stage, tip, run)
            )
            db.execute(
                "UPDATE permissions SET decision='deny' WHERE run=? AND decision IS NULL",
                (run,),
            )

    def insist(self, run, reason):
        with self.c.transaction() as db:
            previous = db.execute(
                "SELECT * FROM permissions WHERE run=? ORDER BY id DESC LIMIT 1", (run,)
            ).fetchone()
            if (
                not previous
                or previous["decision"] != "deny"
                or previous["reason"] == "expired"
            ):
                raise Refused("No recent denial")
            request = json.loads(previous["request"])
            if "appeal" in request:
                raise Refused("Already reconsidered")
        return self.ask(run, dict(appeal=reason, original=request))

    def ask(self, run, request, timeout=3000):
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT id FROM tasks WHERE run=? AND run!=''", (run,)
            ).fetchone()
            if not r:
                raise Refused("Inactive worker")
            prior = db.execute(
                "SELECT * FROM permissions WHERE run=? ORDER BY id DESC LIMIT 1", (run,)
            ).fetchone()
            if prior and prior["decision"] == "allow":
                original = json.loads(prior["request"]).get("original")
                if original and self.same_action(original, request):
                    db.execute(
                        "UPDATE permissions SET decision='used' WHERE id=?",
                        (prior["id"],),
                    )
                    return "allow", ""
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

    @staticmethod
    def same_action(a, b):
        """A repeated request has new IDs. Codex keeps them, and a start time, in the details."""
        ids = ("itemId", "threadId", "turnId", "approvalId", "startedAtMs")

        def operation(request):
            r = {k: v for k, v in request.items() if k != "id"}
            if isinstance(r.get("details"), dict):
                r["details"] = {k: v for k, v in r["details"].items() if k not in ids}
            return r

        return operation(a) == operation(b)

    def answer(self, i, decision, reason=""):
        if decision not in ("allow", "deny"):
            raise ValueError(decision)
        with self.c.transaction() as db:
            if not db.execute(
                "UPDATE permissions SET decision=?,reason=? WHERE id=? AND decision IS NULL",
                (decision, reason, i),
            ).rowcount:
                raise Refused("Already resolved")
            r = db.execute(
                "SELECT task,request FROM permissions WHERE id=?", (i,)
            ).fetchone()
            self.log(
                db,
                r["task"],
                "operator",
                decision + " " + r["request"] + " " + (reason or ""),
            )

    def discard(self, task, confirmed=None, expected_stage=None):
        """Remove a task and its worktree. The branch and its commits stay.
        Ignored files are listed first and deleted only when that same list is confirmed."""
        with self.c.transaction() as db:
            t = self.get(db, task, ["Stuck", "Review", "Backlog", "Done"])
            if expected_stage is not None and expected_stage != t["stage"]:
                raise Refused("The task has changed. Reopen it to continue.")
            if t["run"]:
                raise Refused("Task still active")
            if not t["tree"]:
                db.execute("DELETE FROM tasks WHERE id=?", (task,))
                return
            tree = Path(t["tree"])
            p = db.execute(
                "SELECT root FROM projects WHERE name=?", (t["project"],)
            ).fetchone()
            ticket = self.fence(db, tree, task)
        try:
            if (
                not p
                or not t["branch"].startswith(f"task-{task}-")
                or git(tree, "branch", "--show-current") != t["branch"]
                or git(tree, *COMMON) != git(p[0], *COMMON)
            ):
                raise Refused("Task branch or repository changed")
            for app in self.c.apps.values():
                if hasattr(app, "conflicts") and app.conflicts(tree):
                    raise Refused("Close the application first")
            if git(tree, "status", "--porcelain", "--untracked-files=all"):
                raise Refused("The worktree has uncommitted edits.")
            listed = git(tree, "status", "--porcelain", "--ignored", "-z").split("\0")
            ignored = sorted(n.removeprefix("!! ") for n in listed if n)
            if ignored and confirmed != ignored:
                return ignored
            git(p[0], "worktree", "remove", str(tree))
            with self.c.transaction() as db:
                # The files are gone with their worktree. Only its commits remain.
                for row in db.execute(
                    "SELECT file,owner FROM assets WHERE project=?", (t["project"],)
                ).fetchall():
                    if Path(row["owner"]) == tree:
                        db.execute(
                            "DELETE FROM assets WHERE project=? AND file=?",
                            (t["project"], row["file"]),
                        )
                db.execute("DELETE FROM tasks WHERE id=?", (task,))
        finally:
            with self.c.transaction() as db:
                db.execute("DELETE FROM requests WHERE ticket=?", (ticket,))

    def recover(self, session, ticket):
        with self.c.transaction() as db:
            if db.execute(
                "DELETE FROM requests WHERE session=? AND ticket=? AND phase='switching'",
                (session, ticket),
            ).rowcount:
                return
            interrupted = db.execute(
                "SELECT reason FROM requests WHERE session=? AND ticket=? AND phase='merging'",
                (session, ticket),
            ).fetchone()
            if interrupted:
                task = int(interrupted[0])
                self.get(db, task, ["Merging"])
                db.execute(
                    "DELETE FROM requests WHERE phase='merging' AND reason=?",
                    (str(task),),
                )
                db.execute("UPDATE tasks SET stage='Review' WHERE id=?", (task,))
                self.log(db, task, "operator", "Interrupted merge returned for review")
                return
        self.c.reconcile(session, ticket)

    def merge(self, task, expected_tip=None):
        with self.c.transaction() as db:
            r = self.get(db, task, ["Review"])
            if expected_tip is not None and expected_tip != r["tip"]:
                raise Refused("The reviewed commit changed. Review the new work first.")
            root = db.execute(
                "SELECT root FROM projects WHERE name=?", (r["project"],)
            ).fetchone()[0]
            if db.execute(
                "SELECT 1 FROM requests WHERE root COLLATE NOCASE IN (?,?)",
                (root, r["tree"]),
            ).fetchone():
                raise Refused("Release resources in these two worktrees before merging")
            ticket = uuid.uuid4().hex
            barrier = f"merge-{task}"
            db.executemany(
                "INSERT INTO requests VALUES(?,?,'{}','merging',?,?)",
                [
                    (barrier, root, str(task), ticket),
                    (barrier + "-worker", r["tree"], str(task), ticket),
                ],
            )
            db.execute("UPDATE tasks SET stage='Merging' WHERE id=?", (task,))
            self.log(db, task, "factory", "Merging")
        try:
            tree = Path(r["tree"])
            project = self.projects.find(tree)
            root = Path(project["root"])
            if (
                git(root, "branch", "--show-current") != project["branch"]
                or git(tree, "rev-parse", "HEAD") != r["tip"]
            ):
                raise Refused("Branch changed since review")
            # Git itself refuses to overwrite an untracked file in the main checkout.
            if git(root, "status", "--porcelain", "--untracked-files=no") or git(
                tree, "status", "--porcelain"
            ):
                raise Refused("Commit or undo the open edits in both worktrees")
            for app in self.c.apps.values():
                if hasattr(app, "conflicts") and app.conflicts(root, tree):
                    raise Refused("Close applications before merge")
            self.projects.assets(tree, "merge")
            git(root, "merge", "--ff-only", "--no-overwrite-ignore", r["tip"])
        except Exception as exc:
            with self.c.transaction() as db:
                if not db.execute(
                    "DELETE FROM requests WHERE ticket=?", (ticket,)
                ).rowcount:
                    raise
                db.execute("UPDATE tasks SET stage='Review' WHERE id=?", (task,))
                self.log(db, task, "factory", str(exc))
            raise
        with self.c.transaction() as db:
            if not db.execute(
                "DELETE FROM requests WHERE ticket=?", (ticket,)
            ).rowcount:
                raise Refused("Merge was reconciled. Verify the integration branch")
            self.log(db, task, "operator", "Merged " + r["tip"])
            db.execute("UPDATE tasks SET stage='Done' WHERE id=?", (task,))
