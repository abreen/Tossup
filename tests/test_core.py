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
    c.reconcile("a")
    c.release("b")
    assert not c.status()
