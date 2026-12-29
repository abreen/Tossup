from concurrent.futures import ThreadPoolExecutor

import pytest

from tossup.core import Coordinator, Refused


def test_race(tmp_path):
    def start():
        return Coordinator(tmp_path / "db", {"x": "a", "y": "b", "z": "c"})

    c = start()
    with ThreadPoolExecutor(8) as pool:
        assert (
            list(
                pool.map(lambda i: c.acquire(str(i), tmp_path, {"a": ""}), range(8))
            ).count("owned")
            == 1
        )
    first, second, *rest = c.status()
    c.begin(first["session"], "x", "123", tmp_path)
    c = start()
    with pytest.raises(Refused):
        c.release(first["session"])
    with pytest.raises(Refused):
        c.begin(second["session"], "x", "123", tmp_path)
    c.finish(first["session"], "x", "123")
    c.release(first["session"])
    assert c.acquire("both", tmp_path, {"a": "", "b": ""}) == "queued"
    assert c.acquire("other", tmp_path, {"b": ""}) == "queued"
    assert c.acquire("free", tmp_path, {"c": ""}) == "owned"
    assert c.acquire(second["session"], tmp_path, {"a": ""}) == "owned"
    with pytest.raises(Refused):
        c.acquire("free", tmp_path, {"a": "", "c": ""})


def test_fault(tmp_path):
    class App:
        def prepare(self, *args):
            raise TimeoutError()

    c = Coordinator(tmp_path / "db", {"x": "a"}, {"a": App()})
    with pytest.raises(TimeoutError):
        c.acquire("a", tmp_path, {"a": ""})
    assert c.status()[0]["phase"] == "recovery"
    assert c.acquire("b", tmp_path, {"a": ""}) == "queued"
    c.reconcile("a", c.status(tickets=True)[0]["ticket"])
    c.release("b")
    assert not c.status()


def test_known_failures_keep_working(tmp_path):
    """A refusal leaves nothing uncertain, so nobody has to recover it."""

    class App:
        broken = "prepare"

        def step(self, name):
            if self.broken == name:
                raise Refused("known problem")

        def prepare(self, *args):
            self.step("prepare")

        def verify(self, *args):
            self.step("verify")

        def release(self, *args):
            self.step("release")

    app = App()
    c = Coordinator(tmp_path / "db", {"x": "a", "y": "b"}, {"a": app})
    with pytest.raises(Refused, match="known"):
        c.acquire("one", tmp_path, {"a": ""})
    assert not c.status()
    app.broken = ""
    assert c.acquire("two", tmp_path, {"a": ""}) == "owned"
    app.broken = "verify"
    for _ in range(2):
        with pytest.raises(Refused, match="known"):
            c.begin("two", "x", "call", tmp_path)
    app.broken = "release"
    with pytest.raises(Refused, match="known"):
        c.release("two")
    app.broken = ""
    with pytest.raises(Refused, match="known"):
        with c.operation("two", "a", temporary=("b",)):
            raise Refused("known problem")
    [row] = c.status()
    assert (row["phase"], row["active"], row["targets"]) == ("owned", 0, {"a": ""})
    c.release("two")
    assert not c.status()


def test_cancellation(tmp_path):
    import time

    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("a", tmp_path, {"device": ""})
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(c.acquire, "b", tmp_path, {"device": ""}, 2)
        for _ in range(100):
            if len(c.status()) == 2:
                break
            time.sleep(0.01)
        c.release("b")
        c.release("a")
        with pytest.raises(Refused):
            pending.result()
        assert not c.status()


@pytest.mark.parametrize("stage", ["prepare", "verify", "release"])
def test_late_response_after_operator_recovery(tmp_path, stage):
    from threading import Event

    entered, resume = Event(), Event()

    def pause(*args):
        entered.set()
        assert resume.wait(5)
        if stage == "prepare":
            raise TimeoutError("old launch failed")

    class App:
        def prepare(self, *args):
            pass

    app = App()
    setattr(app, stage, pause)
    c = Coordinator(tmp_path / "db", {"x": "a", "y": "b"}, {"a": app})
    with ThreadPoolExecutor() as pool:
        if stage == "prepare":
            pending = pool.submit(c.acquire, "same", tmp_path, {"a": ""})
        else:
            c.acquire("same", tmp_path, {"a": ""})
            if stage == "verify":
                pending = pool.submit(c.begin, "same", "x", "call", tmp_path)
            else:
                pending = pool.submit(c.release, "same")
        assert entered.wait(5)
        c.reconcile("same", c.status(tickets=True)[0]["ticket"])
        assert c.acquire("same", tmp_path, {"b": ""}) == "owned"
        resume.set()
        with pytest.raises(TimeoutError if stage == "prepare" else Refused):
            pending.result()
        [row] = c.status()
        assert row["phase"] == "owned" and row["targets"] == {"b": ""}


def test_upgrade_preserves_outstanding_call_and_queue(tmp_path):
    import sqlite3

    db = sqlite3.connect(tmp_path / "db")
    db.executescript("""
        CREATE TABLE requests(session TEXT PRIMARY KEY, root TEXT, targets TEXT, phase TEXT, reason TEXT);
        CREATE TABLE calls(session TEXT, id TEXT, server TEXT, PRIMARY KEY(session,id));
        INSERT INTO calls VALUES('a','1','app');
    """)
    with db:
        db.executemany(
            """INSERT INTO requests VALUES(?,?,'{"device": ""}',?,'')""",
            [("a", str(tmp_path), "owned"), ("b", str(tmp_path), "queued")],
        )
    db.close()
    c = Coordinator(tmp_path / "db", {"app": "device"})
    with pytest.raises(Refused):
        c.release("a")
    c.finish("a", "app", "1")
    c.release("a")
    assert c.acquire("b", tmp_path, {"device": ""}) == "owned"


def test_failed_stop_retains_quiet_companion(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device", "other": "quiet"})
    c.acquire("a", tmp_path, {"device": "", "quiet": None})
    with pytest.raises(TimeoutError):
        with c.operation("a", "device", drop=("quiet",)):
            raise TimeoutError
    assert c.status()[0]["phase"] == "recovery"
    assert c.acquire("b", tmp_path, {"quiet": ""}) == "queued"


def test_companions(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device", "other": "quiet"})
    c.acquire("a", tmp_path, {"device": "", "quiet": None})
    with pytest.raises(Refused):
        c.begin("a", "other", "x", tmp_path)
    assert c.acquire("b", tmp_path, {"quiet": ""}) == "queued"


@pytest.mark.parametrize("change", ["recovered", "settled"])
def test_call_changed_during_its_check(tmp_path, change):
    """The check must neither pass without its record nor remove a newer one."""

    class App:
        busy = False

        def prepare(self, *args):
            pass

        def verify(self, *args):
            if self.busy:
                return
            self.busy = True
            if change == "settled":
                c.settle("s", "", "turn")
                return
            c.reconcile("s", c.status(tickets=True)[0]["ticket"])
            c.acquire("s", tmp_path, {"a": ""})
            c.begin("s", "x", "1", tmp_path, turn="turn")

    c = Coordinator(tmp_path / "db", {"x": "a"}, {"a": App()})
    c.acquire("s", tmp_path, {"a": ""})
    with pytest.raises(Refused):
        c.begin("s", "x", "1", tmp_path, turn="turn")
    assert c.status()[0]["active"] == (change == "recovered")


def test_upgrade_keeps_interrupted_calls(tmp_path):
    import sqlite3

    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})
    db = sqlite3.connect(tmp_path / "db")
    with db:
        db.executescript("""
            DROP TABLE calls;
            CREATE TABLE calls(session TEXT, id TEXT, server TEXT, agent TEXT DEFAULT '', turn TEXT DEFAULT '', PRIMARY KEY(session,id));
            INSERT INTO calls VALUES('s','1','app','','interrupted');
            INSERT INTO calls VALUES('s','2','app','','');
        """)
    db.close()
    c = Coordinator(tmp_path / "db", {"app": "device"})
    assert "Recover" in c.status()[0]["reason"]
    for turn in ("interrupted", "", "later"):
        c.settle("s", "", turn)
    c.settle("s", "other")
    assert c.status()[0]["active"] == 2
    c.settle("s")  # Everything that was not interrupted
    assert c.status()[0]["active"] == 1
    c.finish("s", "app", "1", turn="first")
    c.release("s")


def test_a_reservation_in_recovery_says_so(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    c.acquire("s", tmp_path, {"device": ""})
    with pytest.raises(RuntimeError, match="lost"):
        with c.operation("s", "device"):
            raise RuntimeError("lost")
    with pytest.raises(Refused, match="use Recover"):
        c.begin("s", "app", "1", tmp_path, turn="turn")
    with pytest.raises(Refused, match="use Recover"):
        c.release("s")
