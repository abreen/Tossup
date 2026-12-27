import pytest

from tossup.core import Coordinator
from tossup.projects import Projects, Refused, git


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "main"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Lab")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "core.hooksPath", str(tmp_path / "empty"))
    git(root, "commit", "--allow-empty", "-m", "initial")
    p = Projects(Coordinator(tmp_path / "db", {"app": "device"}))
    p.register("lab", root, [".bin"])
    return p, root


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
