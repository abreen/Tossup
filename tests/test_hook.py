import pytest

from tossup.cli import Coordinator, Refused, hook


def test_hook(tmp_path):
    c = Coordinator(tmp_path / "db", {"app": "device"})
    e = dict(
        tool_name="mcp__app__new_tool",
        session_id="native",
        tool_use_id="id",
        cwd=str(tmp_path),
        hook_event_name="PreToolUse",
    )
    with pytest.raises(Refused):
        hook(c, e, "one")
    c.acquire("one", tmp_path, {"device": ""})
    hook(c, e, "one")
    with pytest.raises(Refused):
        hook(c, dict(e, session_id="second"), "one")
    with pytest.raises(Refused):
        hook(c, e, "two")
    with pytest.raises(Refused):
        c.release("one")
    hook(c, dict(e, hook_event_name="PostToolUse"), "one")
    c.release("one")
