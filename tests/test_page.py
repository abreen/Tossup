"""The board's page in a real browser, against a throwaway project on its own port."""

import threading
import time

import pytest
import uvicorn

from tossup.board import Board
from tossup.core import Coordinator
from tossup.desktop import web
from tossup.workers import Factory

sync = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync.sync_playwright() as playwright:
        try:
            running = playwright.chromium.launch()
        except sync.Error:
            pytest.skip("Run: playwright install chromium")
        yield running
        running.close()


class Page:
    """A board with the given tasks, open in the browser."""

    def __init__(self, board, port, page):
        self.board, self.page = board, page
        self.url = f"http://127.0.0.1:{port}/?project=Pier#key"

    def sql(self, text, *args):
        with self.board.c.transaction() as db:
            return [tuple(row) for row in db.execute(text, args).fetchall()]

    def add(self, stage, *titles):
        ids = [self.board.add("Pier", title, "") for title in titles]
        for task in ids:
            self.sql("UPDATE tasks SET stage=? WHERE id=?", stage, task)
        return ids

    def order(self, stage):
        return [r[0] for r in self.sql("SELECT id FROM tasks WHERE stage=? ORDER BY place,id", stage)]

    def open(self, **size):
        self.page.set_viewport_size({"width": 1440, "height": 900, **size})
        self.page.goto(self.url)
        self.page.locator("#new-task:enabled").wait_for()
        return self.page

    def queue(self, shown):
        if (self.page.locator("#toggle").get_attribute("aria-expanded") == "true") != shown:
            self.page.locator("#toggle").click()
        self.page.wait_for_timeout(400)

    def lift(self, card):
        box = self.page.locator(card).first.bounding_box()
        self.page.mouse.move(box["x"] + 60, box["y"] + 40)
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + 68, box["y"] + 43, steps=2)
        self.page.wait_for_timeout(450)
        return box

    def drop(self):
        self.page.mouse.up()
        self.page.wait_for_timeout(500)

    def refresh(self):
        self.page.wait_for_timeout(1900)

    def focused(self):
        return self.page.evaluate("document.activeElement.id || document.activeElement.textContent")


@pytest.fixture
def tossup(browser, tmp_path, monkeypatch):
    monkeypatch.setenv("TOSSUP_HOME", str(tmp_path))
    board = Board(Coordinator(tmp_path / "test.sqlite", {}))
    with board.c.transaction() as db:
        db.execute("INSERT INTO projects(name,root) VALUES('Pier',?)", (str(tmp_path),))
    config = uvicorn.Config(web(Factory(board, {"running": 0, "models": {}}), "key"), port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    context = browser.new_context()
    page = context.new_page()
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    yield Page(board, server.servers[0].sockets[0].getsockname()[1], page)
    context.close()
    server.should_exit = True
    thread.join(5)
    assert not errors


@pytest.mark.parametrize("shown", [True, False], ids=["queue open", "queue closed"])
@pytest.mark.parametrize("queued", [0, 3])
def test_card_drops_into_queue_at_pointer(tossup, queued, shown):
    task, _ = tossup.add("Backlog", "One", "Two")
    tossup.add("Ready", *["Next"] * queued)
    page = tossup.open()
    tossup.queue(shown)
    tossup.lift("#cards .card")
    held = page.locator(".floating").bounding_box()
    assert held["width"] > 300 and abs(held["height"] - 94) < 1
    y = page.locator("#next .card").nth(1).bounding_box()["y"] + 5 if queued else 500
    page.mouse.move(1250, y, steps=5)
    page.wait_for_timeout(250)
    slot = page.locator("#next .gap").bounding_box()
    assert slot["width"] > 300 and (not queued or slot["y"] <= y <= slot["y"] + slot["height"])
    tossup.drop()
    assert tossup.order("Ready").index(task) == (1 if queued else 0)


@pytest.mark.parametrize("others", [0, 7])
def test_card_drops_into_backlog_at_pointer(tossup, others):
    tossup.add("Backlog", *["Later"] * others)
    task, _ = tossup.add("Ready", "One", "Two")
    page = tossup.open()
    tossup.queue(True)
    tossup.lift("#next .card")
    if others:
        target = page.locator("#cards .card").nth(4).bounding_box()
        page.mouse.move(target["x"] + 280, target["y"] + 80, steps=5)
    else:
        # The Backlog takes a card anywhere down to the window's edge.
        page.mouse.move(300, 870, steps=5)
    tossup.page.wait_for_timeout(250)
    assert page.locator("#cards .gap").count() == 1
    tossup.drop()
    assert tossup.order("Backlog").index(task) == (4 if others else 0)


def test_backlog_reorders_at_pointer(tossup):
    ids = tossup.add("Backlog", *["Task"] * 7)
    page = tossup.open()
    tossup.queue(True)
    target = page.locator("#cards .card").nth(5).bounding_box()
    tossup.lift("#cards .card")
    page.mouse.move(target["x"] + 10, target["y"] + 10, steps=5)
    page.wait_for_timeout(250)
    tossup.drop()
    assert tossup.order("Backlog") == [*ids[1:6], ids[0], ids[6]]


def test_holding_a_card_on_a_phone_reorders_the_backlog(tossup):
    one, two, three = tossup.add("Backlog", "One", "Two", "Three")
    page = tossup.open(width=390, height=800)
    touches = page.context.new_cdp_session(page)

    def touch(kind, *points):
        touches.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y} for x, y in points]})

    last = page.locator("#cards .card").nth(2).bounding_box()
    box = page.locator("#cards .card").first.bounding_box()
    # Past where the open queue's edge would be.
    touch("touchStart", (250, box["y"] + 40))
    page.wait_for_timeout(500)
    assert page.locator("#toggle").get_attribute("aria-expanded") == "false"
    for part in range(1, 6):
        touch("touchMove", (250, box["y"] + 40 + (last["y"] - box["y"]) * part / 5))
    page.wait_for_timeout(250)
    touch("touchEnd")
    page.wait_for_timeout(500)
    assert tossup.order("Backlog") == [two, three, one] and not tossup.order("Ready")


def test_empty_queue_looks_the_same_during_a_drag(tossup):
    tossup.add("Backlog", "One", "Two")
    page = tossup.open()
    tossup.queue(True)
    empty = page.locator("#empty")
    before = empty.bounding_box()
    tossup.lift("#cards .card")
    page.mouse.move(400, 500, steps=3)
    page.wait_for_timeout(200)
    assert empty.bounding_box() == before and not page.get_by_role("heading", name="Next").is_visible()
    page.mouse.move(1250, 500, steps=3)
    page.wait_for_timeout(200)
    assert not empty.is_visible() and page.locator("#next .gap").is_visible()
    page.keyboard.press("Escape")
    assert empty.bounding_box() == before


def test_escape_closes_the_question_then_the_queue_then_the_task(tossup):
    tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()
    assert tossup.focused() == "task"
    tossup.queue(True)
    assert page.locator("#title").is_visible()
    delete = page.get_by_role("button", name="Delete…")
    delete.click()
    page.locator(".decision").wait_for()
    assert not delete.is_visible()
    page.keyboard.press("Escape")
    assert page.locator(".decision").count() == 0
    assert page.evaluate("document.activeElement.textContent") == "Delete…"
    page.keyboard.press("Escape")
    assert page.locator("#toggle").get_attribute("aria-expanded") == "false" and page.locator("#title").is_visible()
    page.keyboard.press("Escape")
    assert not page.locator("#task").is_visible()
    assert page.evaluate("document.activeElement.className").startswith("card")


def test_unsaved_words_survive_closing_reloading_and_a_restart(tossup):
    (task,) = tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#description").fill("Half a thought")
    page.keyboard.press("Escape")
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()
    assert page.locator("#description").input_value() == "Half a thought"
    page.reload()
    page.locator("#title").wait_for()
    assert page.locator("#description").input_value() == "Half a thought"
    # A restarted Tossup has a new key.
    page.route("**/api*", lambda route: route.fulfill(status=403, body='"Expired"'))
    page.get_by_text("Open the board again from the Tossup tray.").wait_for()
    assert page.locator("#new-task").is_disabled() and not page.locator("#task").is_visible()
    page.unroute("**/api*")
    page.goto("about:blank")
    page.goto(tossup.url)
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()
    assert page.locator("#description").input_value() == "Half a thought"
    page.get_by_role("button", name="Save", exact=True).click()
    page.locator("#cards .card").wait_for()
    assert tossup.sql("SELECT brief FROM tasks WHERE id=?", task) == [("Half a thought",)]


def test_refresh_does_not_swallow_a_press(tossup):
    one, two = tossup.add("Backlog", "One", "Two")
    page = tossup.open()
    box = page.locator("#cards .card").first.bounding_box()
    page.mouse.move(box["x"] + 50, box["y"] + 40)
    page.mouse.down()
    tossup.sql("UPDATE tasks SET brief='Changed' WHERE id=?", two)
    tossup.refresh()
    page.mouse.up()
    page.locator("#title").wait_for()
    page.keyboard.press("Escape")
    page.get_by_text("Changed").wait_for()


def test_slow_move_does_not_flicker_back(tossup):
    one, two = tossup.add("Backlog", "One", "Two")
    page = tossup.open()
    page.evaluate("""() => {
        const send = fetch;
        window.fetch = async (url, options) => {
            if (options.method === "POST") await new Promise(done => setTimeout(done, 2500));
            return send(url, options);
        };
        const names = () => [...document.querySelectorAll("#cards .name")].map(node => node.textContent).join();
        window.seen = [names()];
        new MutationObserver(() => { if (names() !== seen.at(-1)) seen.push(names()); })
            .observe(document.getElementById("cards"), { childList: true });
    }""")
    page.locator("#cards .card").first.focus()
    page.keyboard.press("Alt+ArrowRight")
    page.wait_for_timeout(4500)
    assert page.evaluate("seen") == ["One,Two", "Two,One"]
    assert tossup.order("Backlog") == [two, one]


def test_refused_move_explains_itself_until_the_board_changes(tossup):
    one, two = tossup.add("Backlog", "One", "Two")
    page = tossup.open()
    refuse = lambda route: route.fulfill(status=400, body='"The task has changed."') if route.request.method == "POST" else route.continue_()
    page.route("**/api*", refuse)
    page.locator("#cards .card").first.focus()
    page.keyboard.press("Alt+ArrowRight")
    error = page.locator("#cards .card").first.get_by_text("The task has changed.")
    error.wait_for()
    tossup.refresh()
    assert error.is_visible()
    page.unroute("**/api*")
    tossup.sql("UPDATE tasks SET brief='New' WHERE id=?", two)
    page.get_by_text("New", exact=True).wait_for()
    assert not error.is_visible()


def test_lost_connection_keeps_the_board(tossup):
    tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()
    page.route("**/api*", lambda route: route.abort())
    page.get_by_role("button", name="Offline").wait_for()
    assert page.locator("#title").is_visible()
    page.unroute("**/api*")
    page.get_by_role("button", name="New task").wait_for()


def test_waiting_arrows_follow_a_shorter_row(tossup):
    ids = tossup.add("Review", *["Task"] * 13)
    page = tossup.open()
    back, forward = page.locator("#needs .arrows button").all()
    for _ in range(2):
        forward.click()
        page.wait_for_timeout(700)
    assert forward.is_disabled()
    tossup.sql(f"UPDATE tasks SET stage='Done' WHERE id>{ids[5]}")
    tossup.refresh()
    row = page.locator("#waiting")
    assert row.evaluate("row => row.scrollLeft") > 100
    back.click()
    page.wait_for_timeout(700)
    assert row.evaluate("row => row.scrollLeft") == 0 and back.is_disabled()


@pytest.mark.parametrize("width", [360, 700, 701, 1001, 1440])
def test_header_stays_in_one_row(tossup, width):
    tossup.add("Ready", "One")
    page = tossup.open(width=width)
    small = width <= 700
    assert page.locator("header").bounding_box()["height"] == 66
    assert page.locator("#project").is_visible() is not small and page.locator(".logo").is_visible() is not small
    assert page.locator("header button svg:visible").count() == (2 if small else 0)
    edges = page.locator("header button").evaluate_all("all => all.flatMap(b => [b.offsetLeft, b.offsetLeft + b.offsetWidth])")
    assert edges == sorted(edges)
    ends = page.locator("header > :is(.logo, nav, button):visible").evaluate_all(
        "all => [all[0].getBoundingClientRect().left, innerWidth - all.at(-1).getBoundingClientRect().right]")
    assert ends == pytest.approx([min(27, width * .04) - 4 * (width <= 700), min(27, width * .04)], abs=.5)
    assert page.locator("header button").last.get_attribute("id") == "toggle"
    before = [box.bounding_box() for box in page.locator("header button").all()]
    page.get_by_role("button", name="Done").click()
    page.locator("#toggle").click()
    assert [box.bounding_box() for box in page.locator("header button").all()] == before


def test_history_is_open_with_days_apart(tossup):
    (task,) = tossup.add("Done", "One")
    now = time.time()
    tossup.sql("UPDATE history SET at=?", now - 3 * 86400)
    for at, body in ((now - 3 * 86400, "Note Earlier"), (now - 1, "Note Latest")):
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,?,?)", task, at, "worker", body)
    page = tossup.open()
    page.get_by_role("button", name="Done").click()
    page.locator("#cards .card").click()
    history = page.locator(".history")
    history.wait_for()
    assert page.locator(".day").count() == 1 and page.locator("details").count() == 0
    text = history.inner_text()
    assert text.index("Latest") < text.index("Earlier")


def test_resizing_does_not_move_the_header(tossup):
    page = tossup.open(width=1440)
    places = set()
    for width in (1440, 1001, 1000, 800, 701):
        page.set_viewport_size({"width": width, "height": 800})
        places.add(tuple(page.locator("header > .logo, h1, nav button").evaluate_all(
            "all => all.map(item => item.getBoundingClientRect().left)")
            + page.locator("header > button").evaluate_all(
                "all => all.map(item => document.documentElement.clientWidth - item.getBoundingClientRect().right)")))
    assert len(places) == 1


@pytest.mark.parametrize("width", [390, 900, 1440])
def test_task_page_lines_up_with_the_header(tossup, width):
    tossup.add("Backlog", "One")
    page = tossup.open(width=width)

    def margins(selector):
        return page.locator(selector).first.evaluate(
            "item => [item.getBoundingClientRect().left, document.documentElement.clientWidth - item.getBoundingClientRect().right]")

    assert margins("#cards .card")[0] == 9
    page.locator("#cards .card").first.click()
    margin = pytest.approx(min(27, width * .04), abs=.5)
    assert margins("#title") == [margin, margin]
    assert [margins(".bar .danger")[0], margins(".bar .primary")[1], margins("#toggle")[1]] == [margin] * 3
