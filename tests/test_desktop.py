from starlette.testclient import TestClient

from tossup.desktop import Board, Factory, web


def test_board(project):
    p, root = project
    b = Board(p.c)
    with TestClient(web(Factory(b, {}), "test")) as client:
        assert client.get("/api").status_code == 403
        client.headers["x-tossup"] = "test"
        assert client.post(
            "/api", json=dict(op="Add", project="lab", title="Task")
        ).is_success
        assert client.get("/api").json()["tasks"][0]["title"] == "Task"
        assert client.post("/api", json=dict(op="Ready", task=1)).is_success
        assert client.get("/api").json()["tasks"][0]["stage"] == "Ready"
