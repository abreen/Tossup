"""One durable queue per profile. Never hold a database lock during application I/O."""

import json
import sqlite3
import time
import uuid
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
                "CREATE TABLE IF NOT EXISTS requests(session TEXT PRIMARY KEY, root TEXT, targets TEXT, phase TEXT, reason TEXT, ticket TEXT)"
            )
            if not any(
                r["name"] == "ticket" for r in db.execute("PRAGMA table_info(requests)")
            ):
                db.execute("ALTER TABLE requests ADD COLUMN ticket TEXT")
            db.execute(
                "UPDATE requests SET ticket=hex(randomblob(16)) WHERE ticket IS NULL"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls(session TEXT, id TEXT, server TEXT, PRIMARY KEY(session,id))"
            )
            present = {r["name"] for r in db.execute("PRAGMA table_info(calls)")}
            for name, kind in (
                ("agent", "TEXT DEFAULT ''"),
                ("turn", "TEXT DEFAULT ''"),
                ("ticket", "TEXT"),
                ("interrupted", "INTEGER DEFAULT 0"),
                ("began", "REAL DEFAULT 0"),
                # Where the client logs the end of this call, and under what name. Without a
                # name, the order of its client's reports is proof enough.
                ("log", "TEXT DEFAULT ''"),
                ("proof", "TEXT DEFAULT ''"),
            ):
                if name not in present:
                    db.execute(f"ALTER TABLE calls ADD COLUMN {name} {kind}")
            if "interrupted" not in present:  # The turn once held this mark.
                db.execute(
                    "UPDATE calls SET interrupted=1,turn='' WHERE turn='interrupted'"
                )
            db.execute(
                "CREATE TABLE IF NOT EXISTS identities(id TEXT PRIMARY KEY, session TEXT, root TEXT)"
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

    def status(self, *, tickets=False):
        with self.transaction() as db:
            return [
                dict(r, targets=json.loads(r["targets"]))
                for r in db.execute(
                    "SELECT "
                    + (
                        "ticket,EXISTS(SELECT 1 FROM calls c WHERE c.session=requests.session AND c.interrupted) AS interrupted,"
                        if tickets
                        else ""
                    )
                    + "session,root,targets,phase, CASE WHEN EXISTS(SELECT 1 FROM calls c WHERE c.session=requests.session AND c.interrupted)"
                    + " THEN 'Interrupted call. The operator must check the application and use Recover'"
                    + " WHEN EXISTS(SELECT 1 FROM calls c WHERE c.session=requests.session AND c.proof!='' AND c.turn='')"
                    + " THEN 'Waiting for a call in the background. If it was stopped, the operator must check the application and use Recover' ELSE reason END AS reason, (SELECT count(*) FROM calls c WHERE c.session=requests.session) AS active FROM requests ORDER BY rowid"
                )
            ]

    def acquire(self, session, root, targets, wait=0, *, adopt_pid=None, temporary=()):
        root = str(Path(root).resolve(strict=True))
        if not session or not targets or set(targets) - set(self.servers.values()):
            raise Refused("Specify a session and registered resources")
        if adopt_pid is not None and (
            len(targets) != 1
            or session not in ("operator", "operator:" + next(iter(targets)))
        ):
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
                "INSERT OR IGNORE INTO requests VALUES(?,?,?,'queued','',hex(randomblob(16)))",
                (session, root, encoded),
            )
            ticket = db.execute(
                "SELECT ticket FROM requests WHERE session=?", (session,)
            ).fetchone()[0]
        return self.advance(ticket, session, root, encoded, until, adopt_pid, temporary)

    def advance(
        self, ticket, session, root, encoded, until=0, adopt_pid=None, temporary=()
    ):
        """Continue only the original queue entry. A cancellation cannot enqueue it again."""
        targets = json.loads(encoded)
        while True:
            with self.transaction() as db:
                blocked = False
                for row in db.execute("SELECT * FROM requests ORDER BY rowid"):
                    if row["session"] == session:
                        if row["ticket"] != ticket:
                            raise Refused("Reservation was cancelled")
                        if (root, encoded) != (row["root"], row["targets"]):
                            raise Refused(
                                "Release or cancel before changing the resource set"
                            )
                        if row["phase"] != "queued":
                            return row["phase"]
                        break
                    if row["phase"] in ("merging", "switching"):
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
                    self.phase(db, ticket, "preparing")
                    break
            if time.monotonic() >= until:
                return "queued"
            time.sleep(0.15)
        retained = {
            k: v for k, v in targets.items() if k not in temporary or v is not None
        }
        with self.protect(
            ticket, "owned", retained if temporary else None, refused=None
        ):
            for name, target in targets.items():
                if name in self.apps and target is not None:
                    if adopt_pid is not None:
                        self.apps[name].adopt(Path(root), target, adopt_pid)
                    else:
                        self.apps[name].prepare(Path(root), target)
        return "owned"

    def phase(self, db, ticket, phase, reason=""):
        return db.execute(
            "UPDATE requests SET phase=?,reason=? WHERE ticket=?",
            (phase, reason, ticket),
        ).rowcount

    @contextmanager
    def protect(self, ticket, success, targets=None, *, refused="owned", held=None):
        """Refused means a known state, so the reservation returns to its owner or ends.
        Any other failure leaves the application uncertain and needs recovery."""
        try:
            yield
        except Refused:
            with self.transaction() as db:
                if refused:
                    self.phase(db, ticket, refused)
                    if held is not None:
                        self.retarget(db, ticket, held)
                else:
                    db.execute("DELETE FROM requests WHERE ticket=?", (ticket,))
            raise
        except Exception as error:
            with self.transaction() as db:
                self.phase(db, ticket, "recovery", str(error))
            raise
        with self.transaction() as db:
            if success:
                current = self.phase(db, ticket, success)
                if targets is not None:
                    self.retarget(db, ticket, targets)
            else:
                current = db.execute(
                    "DELETE FROM requests WHERE ticket=?", (ticket,)
                ).rowcount
            if not current:
                raise Refused("Reservation changed during operation")

    def retarget(self, db, ticket, targets):
        db.execute(
            "UPDATE requests SET targets=? WHERE ticket=?",
            (json.dumps(targets, sort_keys=True), ticket),
        )

    def owner(self, db, session):
        row = db.execute(
            "SELECT * FROM requests WHERE session=?", (session,)
        ).fetchone()
        if row and row["phase"] == "recovery":
            raise Refused(
                "This reservation needs recovery. Stop, and ask the operator to check the app and use Recover in the Tossup tray menu"
            )
        if not row or row["phase"] != "owned":
            raise Refused("Acquire this resource in this session first")
        return Path(row["root"]), json.loads(row["targets"]), row["ticket"]

    def begin(
        self, session, server, call, root, agent="", turn="", *, log="", proof=""
    ):
        own = uuid.uuid4().hex
        with self.transaction() as db:
            path, targets, ticket = self.owner(db, session)
            name = self.servers[server]
            if not call or targets.get(name) is None or Path(root).resolve() != path:
                raise Refused(f"Acquire {name} in this worktree first")
            try:
                db.execute(
                    "INSERT INTO calls(session,id,server,agent,turn,ticket,began) VALUES(?,?,?,?,?,?,?)",
                    (session, call, server, agent, turn, own, time.time()),
                )
            except sqlite3.IntegrityError:
                raise Refused(
                    "The client reused the ID of a call that has not finished. If it refuses every call, remove older Tossup hooks from its settings"
                ) from None
        try:
            if name in self.apps:
                self.apps[name].verify(path, targets[name])
            with self.transaction() as db:
                if self.owner(db, session)[2] != ticket:
                    raise Refused("Reservation changed during operation")
                # The call can start only now. No earlier report can be about it, and until now
                # its end needed no proof.
                if not db.execute(
                    "UPDATE calls SET began=?,log=?,proof=? WHERE ticket=?",
                    (time.time(), log, proof, own),
                ).rowcount:
                    raise Refused("The call was settled during its check. Try again")
        except Exception:  # The client has not run this call.
            with self.transaction() as db:
                db.execute("DELETE FROM calls WHERE ticket=?", (own,))
            raise

    # In these, `sent` is when the client's report began. A call recorded after that is a newer
    # one, even if it has the same ID or turn.

    def finish(self, session, server, call, agent=None, turn=None, sent=None):
        """An older record may have no turn."""
        with self.transaction() as db:
            if not db.execute(
                "DELETE FROM calls WHERE session=? AND id=? AND server=? AND agent=ifnull(?,agent) AND turn IN ('',ifnull(?,turn)) AND began<=ifnull(?,began)",
                (session, call, server, agent, turn, sent),
            ).rowcount:
                raise Refused("Unknown call")

    def settle(self, session, agent=None, turn=None, sent=None):
        """Forget calls their client is known to have returned from. A turn proves nothing
        about calls recorded without one, nor about those whose end needs proof."""
        with self.transaction() as db:
            db.execute(
                "DELETE FROM calls WHERE session=? AND NOT interrupted AND proof='' AND agent=ifnull(?,agent) AND (? IS NULL OR turn=nullif(?,'')) AND began<=ifnull(?,began)",
                (session, agent, turn, turn, sent),
            )

    def outlast(self, session, server, call, proof, sent=None):
        """Keep a call that runs on after its report. It no longer belongs to a turn."""
        with self.transaction() as db:
            if not db.execute(
                "UPDATE calls SET turn='',interrupted=0,proof=? WHERE session=? AND id=? AND server=? AND began<=ifnull(?,began)",
                (proof, session, call, server, sent),
            ).rowcount:
                raise Refused("Unknown call")

    def prove(self, session, ended, turn=None):
        """Forget calls whose end their client logged, except those of the given turn."""
        with self.transaction() as db:
            calls = db.execute(
                "SELECT ticket,log,proof FROM calls WHERE session=? AND proof!='' AND (? IS NULL OR turn!=?)",
                (session, turn, turn),
            ).fetchall()
        proven = [(r["ticket"],) for r in calls if ended(r["log"], r["proof"])]
        if proven:
            with self.transaction() as db:
                db.executemany("DELETE FROM calls WHERE ticket=?", proven)

    def interrupted(self, session, agent, turn, call=None, sent=None):
        """Mark one call, or those this agent left open before the given turn. Only completion
        or recovery clears them."""
        with self.transaction() as db:
            db.execute(
                "UPDATE calls SET interrupted=1 WHERE session=? AND agent=? AND (id=? OR (turn!='' AND turn!=?)) AND began<=ifnull(?,began)",
                (session, agent, call, turn, sent),
            )

    def idle(self, db, session):
        if db.execute("SELECT 1 FROM calls WHERE session=?", (session,)).fetchone():
            raise Refused(
                "Outstanding operation. Wait for it to end. If it was interrupted or stopped, ask the operator to check the application and use Recover"
            )

    @contextmanager
    def operation(
        self, session, resource, *companions, drop=(), temporary=(), expected=None
    ):
        with self.transaction() as db:
            root, targets, ticket = self.owner(db, session)
            if expected is not None and expected != ticket:
                raise Refused("Reservation changed. Check Status")
            self.idle(db, session)
            if (
                not {resource, *companions} <= targets.keys()
                or targets[resource] is None
            ):
                raise Refused(f"Acquire {resource} together with {companions}")
            extra = set(temporary) - targets.keys()
            if extra:
                if extra - set(self.servers.values()) or any(
                    extra & json.loads(r[0]).keys()
                    for r in db.execute("SELECT targets FROM requests")
                ):
                    raise Refused(
                        "A required resource is busy or queued. Try again when free"
                    )
                self.retarget(db, ticket, targets | dict.fromkeys(extra))
            self.phase(db, ticket, "busy")
        with self.protect(
            ticket, "owned", targets if drop or extra else None, held=dict(targets)
        ):
            if resource in self.apps:
                self.apps[resource].verify(root, targets[resource])
            yield root, targets[resource]
            for name in drop:
                if targets.get(name) is None:
                    targets.pop(name, None)

    def cancel(self, session, ticket):
        with self.transaction() as db:
            if not db.execute(
                "DELETE FROM requests WHERE session=? AND ticket=? AND phase='queued'",
                (session, ticket),
            ).rowcount:
                raise Refused("Request has already changed. Check Status")

    def release(self, session, close=None, *, expected=None):
        with self.transaction() as db:
            if (
                expected is not None
                and not db.execute(
                    "SELECT 1 FROM requests WHERE session=? AND ticket=? AND phase IN ('owned','queued')",
                    (session, expected),
                ).fetchone()
            ):
                raise Refused("Reservation changed. Check Status")
            if close is not None:
                _, held, _ = self.owner(db, session)
                if held.get(close) is None:
                    raise Refused("Acquire the application before closing it")
            if db.execute(
                "DELETE FROM requests WHERE session=? AND phase='queued'", (session,)
            ).rowcount:
                return
            root, targets, ticket = self.owner(db, session)
            self.idle(db, session)
            self.phase(db, ticket, "releasing")
        with self.protect(ticket, None):
            for name, target in targets.items():
                if name in self.apps and target is not None:
                    if name == close:
                        self.apps[name].verify(root, target)
                        self.apps[name].close()
                    else:
                        self.apps[name].release(root, target)

    def abandon(self, session, stopped=False):
        """Leave what a closed client was doing for recovery. One that was not stopped may
        still be releasing outside its own process."""
        with self.transaction() as db:
            db.execute("UPDATE calls SET interrupted=1 WHERE session=?", (session,))
            db.execute(
                "UPDATE requests SET phase='recovery',reason='The agent closed while Tossup was working with the app' WHERE session=? AND (phase IN ('preparing','busy') OR (phase='releasing' AND ?))",
                (session, stopped),
            )

    def reconcile(self, session, ticket):
        """Operator only, after checking outstanding work and preserving edits."""
        with self.transaction() as db:
            if not db.execute(
                "DELETE FROM requests WHERE session=? AND ticket=? AND phase NOT IN ('merging','switching')",
                (session, ticket),
            ).rowcount:
                raise Refused("Reservation changed. Check Status")
            db.execute("DELETE FROM calls WHERE session=?", (session,))
