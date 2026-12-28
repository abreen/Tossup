import time

from tossup.board import Board
from tossup.workers import Factory


def factory_for(project):
    p, _ = project
    return Factory(
        Board(p.c),
        dict(
            running=2,
            usage=90,
            models={a: dict(agent=a, enabled=True) for a in ("codex", "claude")},
        ),
    )


def ready(b, model):
    i = b.add("lab", "test", model=model)
    b.change(i, "Ready")
    return i


def test_secondary_survives_primary_reset(project, monkeypatch):
    f = factory_for(project)
    task = ready(f.board, "codex")
    f.codex_limits(
        {
            "primary": {"usedPercent": 99, "resetsAt": 110},
            "secondary": {"usedPercent": 91, "resetsAt": 200},
        }
    )
    monkeypatch.setattr(time, "time", lambda: 120)
    assert not f.board.take(f.settings)
    f.codex_limits({"primary": {"usedPercent": 3, "resetsAt": 150}})
    assert not f.board.take(f.settings)
    monkeypatch.setattr(time, "time", lambda: 201)
    assert f.board.take(f.settings)["id"] == task


def test_grouped_windows_partial_updates_and_independent_provider(project):
    f = factory_for(project)
    a = ready(f.board, "claude")
    b = ready(f.board, "codex")
    future = time.time() + 600
    f.claude_limits(
        dict(
            unifiedWindows={
                "daily": dict(utilization=0.2, resetsAt=future),
                "weekly": dict(utilization=0.96, resetsAt=future),
            }
        )
    )
    f.claude_limits(dict(rateLimitType="daily", utilization=0.1, resetsAt=future))
    assert f.board.take(f.settings)["id"] == b
    assert not factory_for(project).board.take(f.settings)
    f.claude_limits(dict(rateLimitType="weekly", status="rejected", resetsAt=future))
    assert not f.board.take(f.settings)
    f.claude_limits(
        dict(
            rateLimitType="weekly",
            status="allowed_warning",
            utilization=0.4,
            resetsAt=future,
        )
    )
    assert f.board.take(f.settings)["id"] == a


def test_missing_reset_cannot_erase_valid_window_or_block_forever(project, monkeypatch):
    f = factory_for(project)
    task = ready(f.board, "codex")
    monkeypatch.setattr(time, "time", lambda: 100)
    f.codex_limits({"primary": {"usedPercent": 99, "resetsAt": 110}})
    f.codex_limits({"primary": {"usedPercent": 2}, "secondary": {"usedPercent": 99}})
    assert not f.board.take(f.settings)
    monkeypatch.setattr(time, "time", lambda: 111)
    assert f.board.take(f.settings)["id"] == task


def test_migrate_usage_once(project):
    p, _ = project
    with p.c.transaction() as db:
        db.execute(
            "CREATE TABLE usage(provider TEXT PRIMARY KEY,percent REAL,reset REAL)"
        )
        db.execute("INSERT INTO usage VALUES('codex',94,?)", (time.time() + 600,))
    f = factory_for(project)
    ready(f.board, "codex")
    assert not factory_for(project).board.take(f.settings)
    with p.c.transaction() as db:
        assert len(f.board.limits(db, f.settings)) == 1
