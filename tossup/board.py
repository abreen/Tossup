"""Operator transitions and worker reports share a persistent task history."""

import json
import time
import uuid
from contextlib import suppress
from pathlib import Path

from .core import Refused
from .projects import COMMON, Projects, clean, git, trees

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
# Where the operator can move a task to the Backlog from.
PARKED = ["Ready", "Backlog", "Needs you", "Review", "Stuck"]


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
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT,task INTEGER,at REAL,author TEXT,body TEXT);
CREATE TABLE IF NOT EXISTS permissions(id INTEGER PRIMARY KEY AUTOINCREMENT,run TEXT,task INTEGER,request TEXT,decision TEXT,reason TEXT);
CREATE TABLE IF NOT EXISTS sections(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT,name TEXT);
CREATE TABLE IF NOT EXISTS usage_windows(
 provider TEXT, name TEXT, percent REAL, reset REAL, refused INTEGER, PRIMARY KEY(provider,name));
""")
            if not any(
                r["name"] == "section" for r in db.execute("PRAGMA table_info(tasks)")
            ):
                db.execute("ALTER TABLE tasks ADD COLUMN section INTEGER")
            # Deleted entries must not pass their numbers on. A board may still show the old ones.
            for name in ("history", "permissions"):
                made = db.execute(
                    "SELECT sql FROM sqlite_master WHERE name=?", (name,)
                ).fetchone()[0]
                if "AUTOINCREMENT" not in made:
                    db.execute(f"ALTER TABLE {name} RENAME TO old_{name}")
                    db.execute(
                        made.replace("PRIMARY KEY", "PRIMARY KEY AUTOINCREMENT", 1)
                    )
                    db.execute(f"INSERT INTO {name} SELECT * FROM old_{name}")
                    db.execute(f"DROP TABLE old_{name}")
            db.execute("CREATE INDEX IF NOT EXISTS task_history ON history(task,id)")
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
            raise Refused("This task has changed or was removed. Reopen it to continue")
        return dict(r)

    def add(
        self, project, title, brief="", model="", author="operator", queue=False
    ):
        if not title.strip() or len(title) > 200 or len(brief) > 20000:
            raise Refused(
                "Give the task a title of up to 200 characters and a description of up to 20,000"
            )
        with self.c.transaction() as db:
            if not db.execute(
                "SELECT 1 FROM projects WHERE name=? AND archived=0", (project,)
            ).fetchone():
                raise Refused("This project is archived or was removed. Check Projects in the tray")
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
                raise Refused("This project is archived or was removed. Check Projects in the tray")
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
            raise Refused("Give the section a name of up to 80 characters")
        return name

    @staticmethod
    def section(db, section):
        r = db.execute("SELECT * FROM sections WHERE id=?", (section,)).fetchone()
        if not r:
            raise Refused("That section was removed")
        return r

    def change(self, task, action, text="", **fields):
        if action == "Delete":
            return self.delete(task, **fields)
        confirmed = fields.pop("confirmed", None)

        def apply(db):
            self.apply(db, task, action, text, **fields)

        with self.c.transaction() as db:
            r = self.get(db, task)
            if db.execute(
                "SELECT 1 FROM requests WHERE phase='switching' AND root=?",
                (r["tree"],),
            ).fetchone():
                raise Refused("Tossup is removing this task's worktree")
            # Reordering or saving within the Backlog leaves an older task's worktree alone.
            parking = action == "Backlog" and r["tree"] and r["stage"] != "Backlog"
            if not parking:
                apply(db)
        if parking:
            return self.park(task, confirmed, apply)

    def apply(self, db, task, action, text="", **fields):
        r = self.get(db, task)
        stage = r["stage"]
        if fields.get("expected_stage", stage) != stage:
            raise Refused("The task has changed. Reopen it to continue.")
        if any(r[k] != v for k, v in (fields.get("expected") or {}).items()):
            raise Refused("This task was edited elsewhere. Your draft is kept.")
        if action in ("Ready", "Backlog", "Edit", "Place"):
            self.get(db, task, PARKED if action == "Backlog" else ["Ready", "Backlog"])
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
                    raise Refused(
            "Give the task a title of up to 200 characters and a description of up to 20,000"
        )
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
                index = fields.get("index", len(order))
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
                raise Refused("The agent is still working. Stop it first")
            stage = "Ready"
        else:
            raise Refused(action)
        if action in ("Ready", "Resume") and db.execute(
            "SELECT 1 FROM tasks t JOIN projects p ON p.name=t.project WHERE t.id=? AND archived",
            (task,),
        ).fetchone():
            raise Refused("Restore this project before scheduling its tasks")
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
                "SELECT t.*,p.root,p.branch AS base FROM tasks t JOIN projects p ON p.name=t.project WHERE stage='Ready' AND NOT archived AND tree NOT IN (SELECT root FROM requests WHERE phase='switching') ORDER BY place,id"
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
                recycle = []
                if not r["tree"]:
                    recycle = db.execute(
                        "SELECT * FROM tasks WHERE stage='Done' AND project=? AND tree!='' AND tree NOT IN (SELECT root FROM requests) ORDER BY id",
                        (r["project"],),
                    ).fetchall()
                db.execute(
                    "UPDATE tasks SET stage='Working',model=?,run=?,report='',client='' WHERE id=?",
                    (model, run, r["id"]),
                )
                return dict(r, run=run, model=model, stage="Working", recycle=recycle)

    def prepare(self, r):
        root = Path(r["root"])
        if not r["tree"]:
            # A task that comes back from the Backlog continues on its own branch.
            branch, start = r["branch"], []
            r["restarted"] = bool(branch) and self.held(root, branch) is not None
            if not r["restarted"]:
                branch = f"task-{r['id']}-{r['run'][:6]}"
                start = ["-b", branch, "refs/heads/" + r["base"]]
            tree = root.parent / (root.name + "-" + branch)
            # Recorded first, so an interrupted start can be matched to its worktree.
            with self.c.transaction() as db:
                db.execute("UPDATE tasks SET branch=? WHERE run=?", (branch, r["run"]))
            for prior in r.get("recycle", ()):
                if self.recycle(r, prior, branch, start or [branch]):
                    tree = Path(prior["tree"])
                    break
            else:
                if start:
                    git(root, "worktree", "add", *start[:2], str(tree), start[2])
                else:
                    git(root, "worktree", "add", str(tree), branch)
                with self.c.transaction() as db:
                    db.execute(
                        "UPDATE tasks SET tree=? WHERE run=?", (str(tree), r["run"])
                    )
            r.update(tree=str(tree), branch=branch)
            if r["restarted"]:
                # Without work of its own, it starts from what the project has now.
                with suppress(Refused):
                    git(tree, "merge", "--ff-only", "--no-overwrite-ignore", "refs/heads/" + r["base"])
        self.assigned(r)
        return Path(r["tree"])

    def assigned(self, r):
        """The project of a task's worktree, which must still be on the task's branch."""
        project = self.projects.find(Path(r["tree"]))
        if (
            git(r["tree"], "branch", "--show-current") != r["branch"]
            or project["name"] != r["project"]
        ):
            raise Refused(
                f"The worktree is not on this task's branch. Switch it back to {r['branch']}"
            )
        return project

    def adopt(self, run):
        """Record a worktree that Git finished creating or reusing before an interruption."""
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT t.id,t.branch,t.project,p.root FROM tasks t JOIN projects p ON p.name=t.project WHERE run=? AND run!='' AND tree='' AND t.branch!=''",
                (run,),
            ).fetchone()
        if r and (tree := self.held(r["root"], r["branch"])):
            root = Path(r["root"])
            with self.c.transaction() as db:
                # The operator may have the branch open in a checkout of their own.
                if Path(tree) != root.parent / (root.name + "-" + r["branch"]) and not db.execute(
                    "SELECT 1 FROM tasks WHERE stage='Done' AND project=? AND tree=?",
                    (r["project"], tree),
                ).fetchone():
                    return
                db.execute("UPDATE tasks SET tree='' WHERE tree=?", (tree,))
                db.execute("UPDATE tasks SET tree=? WHERE id=?", (tree, r["id"]))

    @staticmethod
    def held(root, branch):
        """The worktree that has a branch checked out, "" for none, None without the branch."""
        found = git(
            root,
            "for-each-ref",
            "--format=%(refname) %(worktreepath)",
            "refs/heads/" + branch,
        )
        if not found:
            return None
        place = found.partition(" ")[2]
        return place and str(Path(place).resolve())

    def fence(self, db, tree, task):
        """Keep everyone out of a worktree while Git replaces or removes it."""
        if any(Path(r[0]) == tree for r in db.execute("SELECT root FROM requests")):
            raise Refused(
                "An app is reserved in this worktree. Release or recover it in the tray first"
            )
        ticket = uuid.uuid4().hex
        db.execute(
            "INSERT INTO requests VALUES(?,?,'{}','switching',?,?)",
            ("switch-" + ticket, str(tree), str(task), ticket),
        )
        return ticket

    def recycle(self, task, prior, branch, checkout):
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
                *checkout,
            )
            # An older branch may not ignore what the last task left here.
            if not clean(tree):
                git(tree, "checkout", prior["branch"])
                return False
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

    def check_apps(self, retry, *trees):
        for name, app in self.c.apps.items():
            if hasattr(app, "conflicts") and (found := app.conflicts(*trees)):
                if found is True:  # The integration does not say what is open.
                    found = f"{name} has files open in {' or '.join(map(str, trees))}"
                raise Refused(f"{found}. Close it, then {retry}")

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
                and clean(tree)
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
        folder = self.attachments
        folder.mkdir(exist_ok=True)
        temp = folder / uuid.uuid4().hex
        try:
            shutil.copyfile(source, temp)
            with temp.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            dest = folder / (digest + source.suffix.lower())
            with self.c.transaction() as db:
                # Under the lock that sweep takes, so it cannot remove the file in between.
                if not dest.exists():
                    temp.replace(dest)
                self.log(
                    db,
                    task,
                    "attachment",
                    json.dumps(
                        dict(file=dest.name, name=source.name, marks=list(marks))
                    ),
                )
        finally:
            temp.unlink(missing_ok=True)

    @property
    def attachments(self):
        return Path(self.c.database).parent / "attachments"

    def erase(self, db, task):
        """Delete a task and its history. Returns its attachments, for sweep."""
        files = [
            json.loads(r[0])["file"]
            for r in db.execute(
                "SELECT body FROM history WHERE task=? AND author='attachment'", (task,)
            )
        ]
        db.execute("DELETE FROM history WHERE task=?", (task,))
        db.execute("DELETE FROM permissions WHERE task=?", (task,))
        db.execute("DELETE FROM tasks WHERE id=?", (task,))
        return files

    def sweep(self, files):
        """Delete the attachments that no remaining history refers to."""
        with self.c.transaction() as db:
            for name in set(files):
                if (
                    Path(name).name != name
                    or db.execute(
                        "SELECT 1 FROM history WHERE author='attachment' AND instr(body,?)",
                        (name,),
                    ).fetchone()
                ):
                    continue
                try:
                    (self.attachments / name).unlink(missing_ok=True)
                except OSError:
                    pass  # Open in an app. It stays, unused.

    def delete(self, task, expected_stage=None):
        with self.c.transaction() as db:
            r = self.get(db, task)
            if expected_stage is not None and expected_stage != r["stage"]:
                raise Refused("The task has changed. Reopen it to continue.")
            self.get(db, task, ["Ready", "Backlog"])
            if r["tree"]:
                raise Refused("Use Discard for a task with a worktree")
            files = self.erase(db, task)
        self.sweep(files)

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

    def end(self, run, error="", stopped=False):
        """Settle a run. The operator stopped it only if it had not already finished."""
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT * FROM tasks WHERE run=? AND run!='' AND report='Review'",
                (run,),
            ).fetchone()
        tip = problem = ""
        try:
            self.adopt(run)
        except Exception as e:
            error = f"{error}\n{e}".strip()
        if r:
            try:
                self.assigned(r)
                if not clean(r["tree"]):
                    raise Refused("The agent submitted its work with uncommitted edits")
                tip = git(r["tree"], "rev-parse", "HEAD")
            except Exception as e:
                problem = str(e)
        with self.c.transaction() as db:
            returned = db.execute(
                "SELECT id FROM tasks WHERE run=? AND run!='' AND report='Backlog'",
                (run,),
            ).fetchone()
        kept = ""
        if returned and not error:
            try:
                if ignored := self.park(returned["id"], run=run):
                    kept = "Its worktree has files that Git ignores: " + ", ".join(ignored)
            except Exception as e:
                kept = str(e)
        with self.c.transaction() as db:
            r = db.execute(
                "SELECT * FROM tasks WHERE run=? AND run!=''", (run,)
            ).fetchone()
            if not r:
                return
            stopped = stopped and not r["report"]
            left = db.execute(
                "SELECT targets FROM requests WHERE session=?", (run,)
            ).fetchone()
            if left:
                names = ", ".join(json.loads(left[0]))
                if not error and not stopped:
                    error = f"Tossup could not confirm that the agent had finished with {names}"
            stage = "Stuck" if error or stopped else r["report"] or "Needs you"
            if stage == "Review" and not tip:
                stage, error = "Stuck", problem or "The agent submitted its work as it closed. Add it to the queue to submit again"
            if stage == "Backlog" and kept:
                stage, error = "Needs you", kept
            if stage != "Review":
                tip = ""
            outcome = "Stopped" if stopped else stage
            self.log(db, r["id"], "factory", outcome + " " + error)
            if left:
                self.log(db, r["id"], "factory", "Reserved " + names)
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
                raise Refused("This request was already answered")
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
        """Remove a task and its worktree. The branch and its commits stay."""
        files = []
        ignored = self.free(
            task,
            ["Stuck", "Review", "Backlog", "Done"],
            lambda db: files.extend(self.erase(db, task)),
            confirmed,
            expected_stage,
        )
        self.sweep(files)
        return ignored

    def park(self, task, confirmed=None, move=None, run=""):
        """Give up a task's worktree, so it holds none in the Backlog. Its branch stays.
        The operator's move happens with it, or a returning run settles the stage itself."""

        def check(db):
            # Try the move first, so a refusal comes before anything is removed.
            db.execute("SAVEPOINT attempt")
            try:
                move(db)
            finally:
                db.execute("ROLLBACK TO attempt")
                db.execute("RELEASE attempt")

        def finish(db):
            # Clients keep a conversation with its folder, so the next agent starts a new one.
            db.execute(
                "UPDATE tasks SET tree='',tip='',conversation='' WHERE id=?", (task,)
            )
            if move:
                move(db)

        return self.free(
            task, ["Working"] if run else PARKED, finish, confirmed, run=run, check=move and check
        )

    def free(self, task, stages, finish, confirmed, expected_stage=None, run="", check=None):
        """Remove a task's worktree, then record that with finish.
        Ignored files are listed first and deleted only when that same list is confirmed.
        An interrupted removal can be repeated."""
        with self.c.transaction() as db:
            t = self.get(db, task, stages)
            if expected_stage is not None and expected_stage != t["stage"]:
                raise Refused("The task has changed. Reopen it to continue.")
            if t["run"] != run:
                raise Refused("The agent is still working. Stop it first")
            if check:
                check(db)
            if t["tree"]:
                tree = Path(t["tree"])
                p = db.execute(
                    "SELECT root FROM projects WHERE name=?", (t["project"],)
                ).fetchone()
                ticket = self.fence(db, tree, task)
            else:
                finish(db)
        if not t["tree"]:
            return
        try:
            if not p or not t["branch"].startswith(f"task-{task}-"):
                raise Refused("Task branch or repository changed")
            gone = not tree.exists()
            registered = tree in trees(p[0])
            if not gone and not (registered and (tree / ".git").exists()):
                raise Refused(
                    f"{tree} is no longer a worktree. If removing it was interrupted, check and delete what is left of that folder, then try again"
                )
            place = self.held(p[0], t["branch"])
            if place is None:
                raise Refused(
                    f"The branch {t['branch']} no longer exists. Restore it, then try again"
                )
            if bool(place) != registered or (registered and Path(place) != tree):
                raise Refused(
                    "Git has another branch in this worktree, or has moved it. Check git worktree list"
                )
            if not gone and git(tree, *COMMON) != git(p[0], *COMMON):
                raise Refused("Task branch or repository changed")
            self.check_apps("try again", tree)
            if not gone:
                if not clean(tree):
                    raise Refused("The worktree has uncommitted edits.")
                listed = git(
                    tree,
                    "status",
                    "--porcelain",
                    "--untracked-files=normal",
                    "--ignored",
                    "-z",
                ).split("\0")
                ignored = sorted(n.removeprefix("!! ") for n in listed if n)
                if ignored and confirmed != ignored:
                    return ignored
                # Git deletes what it can before it fails. Windows refuses to rename a folder in use.
                aside = tree.with_name(tree.name + "-removing")
                try:
                    tree.rename(aside)
                    aside.rename(tree)
                except OSError:
                    raise Refused(
                        "A program is still using this worktree. Close it, then try again"
                    ) from None
            if registered:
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
                finish(db)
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
                raise Refused(
                    "An app is reserved in this task's worktree or the main one. Release or recover it in the tray, then merge again"
                )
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
            project = self.assigned(r)
            root = Path(project["root"])
            if git(root, "branch", "--show-current") != project["branch"]:
                raise Refused(
                    f"The main worktree is on another branch. Switch it back to {project['branch']}"
                )
            if git(tree, "rev-parse", "HEAD") != r["tip"]:
                raise Refused("The task's branch has changed since it was submitted")
            # Git itself refuses to overwrite untracked or hidden edits in the main checkout.
            if git(
                root,
                "-c",
                "core.fsmonitor=false",
                "status",
                "--porcelain",
                "--untracked-files=no",
            ) or not clean(tree):
                raise Refused("Commit or undo the open edits in both worktrees")
            self.check_apps("merge again", root, tree)
            self.projects.assets(tree, "merge")
            git(root, "merge", "--ff-only", "--no-overwrite-ignore", r["tip"])
            # Git also succeeds when the work was integrated before. That counts as merged.
            if git(
                root, "rev-list", "-1", r["tip"], "^refs/heads/" + project["branch"]
            ):
                raise Refused("The integration branch does not contain this work")
        except Exception as exc:
            with self.c.transaction() as db:
                if not db.execute(
                    "DELETE FROM requests WHERE ticket=?", (ticket,)
                ).rowcount:
                    raise
                db.execute("UPDATE tasks SET stage='Review' WHERE id=?", (task,))
                self.log(db, task, "factory", f"Unmerged {exc}")
            raise
        with self.c.transaction() as db:
            if not db.execute(
                "DELETE FROM requests WHERE ticket=?", (ticket,)
            ).rowcount:
                raise Refused("Merge was reconciled. Verify the integration branch")
            self.log(db, task, "operator", "Merged " + r["tip"])
            db.execute("UPDATE tasks SET stage='Done' WHERE id=?", (task,))
