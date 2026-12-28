import json
import sys
from pathlib import Path

import pytest

from tossup.cli import load
from tossup.core import Refused


def test_example_integration(tmp_path):
    """Each step loads its own copy, as separate hooks and clients do."""
    settings = dict(
        servers={"dev-server": "program"},
        apps={
            "program": {
                "module": str(Path(__file__).parents[1] / "examples/program.py"),
                "class": "Program",
                "options": {
                    "command": [sys.executable, "-c", "import time; time.sleep(60)"]
                },
            }
        },
    )
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()

    def app():
        return load(tmp_path).apps["program"]

    try:
        assert load(tmp_path).acquire("a", one, {"program": ""}) == "owned"
        first = app().process()
        load(tmp_path).begin("a", "dev-server", "1", one)
        load(tmp_path).finish("a", "dev-server", "1")
        load(tmp_path).release("a")
        assert app().process() == first
        assert load(tmp_path).acquire("b", two, {"program": ""}) == "owned"
        assert not first.is_running() and app().process()
        app().close()
        with pytest.raises(Refused, match="stopped"):
            load(tmp_path).begin("b", "dev-server", "2", two)
        load(tmp_path).release("b")
        settings["apps"]["program"]["options"]["command"] = ["missing-program"]
        (tmp_path / "settings.json").write_text(json.dumps(settings))
        with pytest.raises(Refused, match="settings.json"):
            load(tmp_path).acquire("c", one, {"program": ""})
        assert not load(tmp_path).status()
    finally:
        app().close()
