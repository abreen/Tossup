import pytest
from tossup.projects import Refused, git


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
