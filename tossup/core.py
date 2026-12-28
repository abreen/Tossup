"""One durable queue per profile. Never hold a database lock during application I/O."""

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class Refused(RuntimeError):
    pass


class Coordinator:
    def __init__(self, database, servers, apps=None):
        self.database = database
        self.servers = servers
        self.apps = apps or {}
        with self.transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS requests(session TEXT PRIMARY KEY, root TEXT, targets TEXT, phase TEXT, reason TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls(session TEXT, id TEXT, server TEXT, PRIMARY KEY(session,id))"
            )

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def status(self):
        with self.transaction() as db:
            return [
                dict(r, targets=json.loads(r["targets"]))
                for r in db.execute(
                    "SELECT *, (SELECT count(*) FROM calls c WHERE c.session=requests.session) AS active FROM requests ORDER BY rowid"
                )
            ]

    def acquire(self, session, root, targets, wait=0, *, adopt_pid=None):
        root = str(Path(root).resolve(strict=True))
        if not session or not targets or set(targets) - set(self.servers.values()):
            raise Refused("Specify a session and registered resources")
        if adopt_pid is not None and (len(targets) != 1 or session != "operator"):
            raise Refused("Only the operator may adopt one process")
        for resource, target in targets.items():
            app = self.apps.get(resource)
            if (
                target is not None
                and hasattr(app, "requirements")
                and adopt_pid is None
            ):
                missing = set(app.requirements(Path(root), target)) - targets.keys()
                if missing:
                    raise Refused(
                        f"Include {sorted(missing)} in the reservation with a null target"
                    )
        encoded = json.dumps(targets, sort_keys=True)
        until = time.monotonic() + wait
        with self.transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO requests VALUES(?,?,?,'queued','')",
                (session, root, encoded),
            )
        while True:
            with self.transaction() as db:
                blocked = False
                for row in db.execute("SELECT * FROM requests ORDER BY rowid"):
                    if row["session"] == session:
                        if (root, encoded) != (row["root"], row["targets"]):
                            raise Refused(
                                "Release or cancel before changing the resource set"
                            )
                        if row["phase"] != "queued":
                            return row["phase"]
                        break
                    if row["phase"] == "merging":
                        blocked |= Path(root) == Path(row["root"])
                    else:
                        blocked |= bool(
                            targets.keys() & json.loads(row["targets"]).keys()
                        )
                else:
                    raise Refused("Reservation was cancelled")
                if blocked and adopt_pid is not None:
                    db.execute("DELETE FROM requests WHERE session=?", (session,))
                    return "Release the conflicting reservation before adopting this process"
                if not blocked:
                    self.phase(db, session, "preparing")
                    break
            if time.monotonic() >= until:
                return "queued"
            time.sleep(0.15)
        with self.protect(session, "owned"):
            for name, target in targets.items():
                if name in self.apps and target is not None:
                    if adopt_pid is not None:
                        self.apps[name].adopt(Path(root), target, adopt_pid)
                    else:
                        self.apps[name].prepare(Path(root), target)
        return "owned"

    def phase(self, db, session, phase, reason=""):
        db.execute(
            "UPDATE requests SET phase=?,reason=? WHERE session=?",
            (phase, reason, session),
        )

    @contextmanager
    def protect(self, session, success):
        try:
            yield
        except Exception as error:
            with self.transaction() as db:
                self.phase(db, session, "recovery", str(error))
            raise
        with self.transaction() as db:
            if success:
                self.phase(db, session, success)
            else:
                db.execute("DELETE FROM requests WHERE session=?", (session,))

    def owner(self, db, session):
        row = db.execute(
            "SELECT * FROM requests WHERE session=?", (session,)
        ).fetchone()
        if not row or row["phase"] != "owned":
            raise Refused("Acquire this resource in this session first")
        return Path(row["root"]), json.loads(row["targets"])

    def begin(self, session, server, call, root):
        with self.transaction() as db:
            path, targets = self.owner(db, session)
            name = self.servers[server]
            if not call or targets.get(name) is None or Path(root).resolve() != path:
                raise Refused(f"Acquire {name} in this worktree first")
            db.execute("INSERT INTO calls VALUES(?,?,?)", (session, call, server))
        if name in self.apps:
            try:
                self.apps[name].verify(path, targets[name])
            except Exception as error:
                with self.transaction() as db:
                    self.phase(db, session, "recovery", str(error))
                raise

    def finish(self, session, server, call):
        with self.transaction() as db:
            if not db.execute(
                "DELETE FROM calls WHERE session=? AND id=? AND server=?",
                (session, call, server),
            ).rowcount:
                raise Refused("Unknown call")

    def idle(self, db, session):
        if db.execute("SELECT 1 FROM calls WHERE session=?", (session,)).fetchone():
            raise Refused("Outstanding operation. Check completion before recovery")

    @contextmanager
    def operation(self, session, resource, *companions):
        with self.transaction() as db:
            root, targets = self.owner(db, session)
            self.idle(db, session)
            if (
                not {resource, *companions} <= targets.keys()
                or targets[resource] is None
            ):
                raise Refused(f"Acquire {resource} together with {companions}")
            self.phase(db, session, "busy")
        with self.protect(session, "owned"):
            if resource in self.apps:
                self.apps[resource].verify(root, targets[resource])
            yield root, targets[resource]

    def drop_companions(self, session, *names):
        """End an exclusive quiet period after the application confirms completion."""
        with self.transaction() as db:
            row = db.execute(
                "SELECT targets FROM requests WHERE session=? AND phase='busy'",
                (session,),
            ).fetchone()
            if not row:
                raise Refused("No lifecycle action")
            targets = json.loads(row[0])
            for name in names:
                if targets.get(name) is None:
                    targets.pop(name, None)
            db.execute(
                "UPDATE requests SET targets=? WHERE session=?",
                (json.dumps(targets, sort_keys=True), session),
            )

    def release(self, session, close=None):
        with self.transaction() as db:
            if close is not None:
                _, held = self.owner(db, session)
                if held.get(close) is None:
                    raise Refused("Acquire the application before closing it")
            if db.execute(
                "DELETE FROM requests WHERE session=? AND phase='queued'", (session,)
            ).rowcount:
                return
            root, targets = self.owner(db, session)
            self.idle(db, session)
            self.phase(db, session, "releasing")
        with self.protect(session, None):
            for name, target in targets.items():
                if name in self.apps and target is not None:
                    if name == close:
                        self.apps[name].verify(root, target)
                        self.apps[name].close()
                    else:
                        self.apps[name].release(root, target)

    def reconcile(self, session):
        """Operator only, after checking outstanding work and preserving edits."""
        with self.transaction() as db:
            db.execute("DELETE FROM calls WHERE session=?", (session,))
            db.execute("DELETE FROM requests WHERE session=?", (session,))
