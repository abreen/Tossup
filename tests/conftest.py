import pytest

from tossup.core import Coordinator
from tossup.projects import Projects, git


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
