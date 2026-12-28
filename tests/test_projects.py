import json
import sys

import pytest

from tossup.cli import load
from tossup.projects import Projects, Refused, git


def test_checkout(project):
    p, root = project
    other = root.parent / "other"
    git(root, "worktree", "add", "-b", "feature", str(other))
    p.assets(other, "claim", ["a.bin"])
    with pytest.raises(Refused):
        p.assets(root, "claim", ["b.bin", "a.bin"])
    assert len(p.assets(root, "list")) == 1
    (other / "a.bin").write_bytes(b"asset")
    git(other, "add", ".")
    p.assets(other, "staged")
    assert p.assets(other, "release", ["a.bin"])
    git(other, "commit", "-m", "binary")
    git(root, "merge", "--ff-only", "feature")
    assert p.assets(root, "list") == {}
    p.archive("lab", True)
    with pytest.raises(Refused):
        p.find(other)
    p.archive("lab", False)
    assert p.find(other)["name"] == "lab"


def test_staged_hook_in_linked_worktree(project):
    _, root = project
    linked = root.parent / "checkout"
    git(root, "worktree", "add", "-b", "work", str(linked))
    (root / "upstream.bin").write_bytes(b"other session")
    git(root, "add", "upstream.bin")
    git(root, "commit", "-m", "main advanced")
    settings = root.parent / "settings.json"
    settings.write_text(json.dumps({"servers": {"app": "device"}}))
    local = Projects(load(root.parent))
    local.register("lab", root, [".bin"])
    hooks = root.parent / "empty"
    hooks.mkdir()
    script = hooks / "pre-commit"
    script.write_text(
        f"#!/bin/sh\nTOSSUP_HOME='{root.parent.as_posix()}' '{sys.executable.replace(chr(92), '/')}' -m tossup.cli staged\n",
        newline="\n",
    )
    script.chmod(0o755)
    (linked / "code.txt").write_text("unrelated change")
    git(linked, "add", "code.txt")
    git(linked, "commit", "-m", "work on older branch")
    (linked / "one.bin").write_bytes(b"one")
    git(linked, "add", "one.bin")
    with pytest.raises(Refused, match="Claim one.bin"):
        git(linked, "commit", "-m", "unowned")
    local.assets(linked, "claim", ["one.bin"])
    git(linked, "commit", "-m", "owned")
