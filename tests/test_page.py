"""The board's page in a real browser, against a throwaway project on its own port."""

import json
import os
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from tossup.board import Board
from tossup.core import Coordinator
from tossup.desktop import web
from tossup.workers import Factory

if os.environ.get("CI"):  # A release waits for these tests, so there a missing browser is a failure.
    import playwright.sync_api as sync
else:
    sync = pytest.importorskip("playwright.sync_api")
# Scrollbars are shown, as in the real app, and take 15 pixels. Nothing may move when a task hides the window's.


@pytest.fixture(scope="module")
def browser():
    with sync.sync_playwright() as playwright:
        try:
            running = playwright.chromium.launch(ignore_default_args=["--hide-scrollbars"])
        except sync.Error:
            if os.environ.get("CI"):
                raise
            pytest.skip("Run: playwright install chromium")
        yield running
        running.close()


class Page:
    """A board with the given tasks, open in the browser."""

    def __init__(self, board, port, page):
        self.board, self.page = board, page
        self.factory = None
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

    def reach_queue(self):
        """Carry the held card to the queue's edge, which opens it."""
        self.page.mouse.move(self.page.viewport_size["width"] - 30, 500, steps=8)
        self.page.wait_for_timeout(400)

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
    factory = Factory(board, {"running": 0, "models": {}})
    config = uvicorn.Config(web(factory, "key"), port=0, log_level="error")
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
    shown = Page(board, server.servers[0].sockets[0].getsockname()[1], page)
    shown.factory = factory
    yield shown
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
    if not shown:
        tossup.reach_queue()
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
    assert tossup.focused() == "details"
    tossup.queue(True)
    assert page.locator("#title").is_visible()
    page.locator(".bar .danger").click()
    assert page.locator(".bar .destructive").count() == 1
    page.keyboard.press("Escape")
    assert page.locator(".bar .destructive").count() == 0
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
        "all => [all[0].getBoundingClientRect().left, innerWidth - 15 - all.at(-1).getBoundingClientRect().right]")
    assert ends == [27 - 4 * (width <= 700), 27]
    assert page.locator("header button").last.get_attribute("id") == "toggle"
    before = [box.bounding_box() for box in page.locator("header button").all()]
    page.get_by_role("button", name="Done").click()
    page.locator("#toggle").click()
    assert [box.bounding_box() for box in page.locator("header button").all()] == before


def test_history_reads_as_a_conversation(tossup):
    (task,) = tossup.add("Done", "One")
    now = time.time()
    tossup.sql("DELETE FROM history")
    request = '{"tool":"Bash","input":{"command":"make","description":"Build it"}}'
    for ago, author, body in (
        (3 * 86400, "operator", "Created"),
        (3 * 86400 - 60, "worker", "Needs you Which one?"),
        (3 * 86400 - 3600, "operator", "Resume The first"),
        (9000, "operator", "deny " + request + " Not yet"),
        (60, "worker", "Note Latest"),
    ):
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,?,?)", task, now - ago, author, body)
    page = tossup.open()
    page.get_by_role("button", name="Done").click()
    page.locator(".finished").click()
    history = page.locator(".history")
    history.wait_for()
    # A time shows at the start and after more than an hour of quiet.
    assert [item.split(" ")[0] for item in page.locator("#log > div > *").evaluate_all(
        "all => all.map(item => item.matches('time') ? 'time' : item.innerText)")].count("time") == 3
    words = history.locator("blockquote").all_inner_texts()
    assert words == ["Which one?", "The first", "Build it\nBash\nmake", "Not yet", "Latest"]
    assert history.locator(".mine blockquote").all_inner_texts() == ["The first", "Not yet"]
    left, _, right, _ = boxes(page, "#log > div")[0]
    for quote in history.locator(".quote").all():
        box = quote.bounding_box()
        if "mine" in quote.get_attribute("class"):
            assert box["x"] + box["width"] == pytest.approx(right, abs=1)
        else:
            assert box["x"] == pytest.approx(left, abs=1)


def test_done_is_a_timeline_that_goes_further_back(tossup):
    ids = tossup.add("Done", *[f"Task {n}" for n in range(45)])
    now = time.time()
    for n, task in enumerate(ids):
        tossup.sql("UPDATE history SET at=? WHERE task=?", now - n * 40 * 86400, task)
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'operator','Merged abc')", task, now - n * 40 * 86400)
    # Something that happened after a merge does not move the task forward.
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'worker','Note Later')", ids[3], now)
    page = tossup.open()
    page.get_by_role("button", name="Done").click()
    rows = page.locator(".finished .name")
    assert rows.all_inner_texts() == [f"Task {n}" for n in range(40)]
    assert page.locator(".timeline h3").first.inner_text() == "Today" and page.locator("#cards .card").count() == 0
    page.get_by_role("button", name="Show more").click()
    assert rows.count() == 45 and page.get_by_role("button", name="Show more").count() == 0
    assert page.evaluate("document.activeElement.querySelector('.name').textContent") == "Task 40"
    tossup.refresh()
    assert rows.count() == 45
    page.keyboard.press("Enter")
    page.locator("#task .top").wait_for()
    page.keyboard.press("Escape")
    page.locator("#task").wait_for(state="hidden")
    assert page.evaluate("document.activeElement.querySelector('.name').textContent") == "Task 40"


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
            "item => [item.getBoundingClientRect().left, innerWidth - 15 - item.getBoundingClientRect().right]")

    assert margins("#cards .card")[0] == 9
    page.locator("#cards .card").first.click()
    page.locator("#title").wait_for()
    title, = boxes(page, "#title")
    assert (title[0], details_end(page) - title[2]) == (27, 27)
    assert [margins(".bar .danger")[0], page.locator(".bar button").last.evaluate(
        "item => innerWidth - 15 - item.getBoundingClientRect().right"), margins("#toggle")[1]] == [27] * 3


@pytest.mark.parametrize("stage", ["Backlog", "Ready"])
@pytest.mark.parametrize("width", [375, 390, 500, 700, 760, 1440])
def test_task_number_stays_on_the_buttons_row(tossup, stage, width):
    tossup.sql("INSERT INTO sqlite_sequence(name,seq) VALUES('tasks',1233)")
    number, = tossup.add(stage, "One")
    page = tossup.open(width=width)
    if stage == "Ready":
        page.locator("#toggle").click()
    page.locator("#next .card" if stage == "Ready" else "#cards .card").click()
    page.locator("#title").wait_for()
    # Where it would cover the task, the queue has closed by itself.
    if page.locator("#toggle").get_attribute("aria-expanded") == "true":
        page.locator("#toggle").click()
    page.wait_for_timeout(400)
    # The longest buttons this page has.
    page.locator("#title").fill("Changed")
    page.locator(".bar .danger").click()
    label, = boxes(page, ".task-number")
    client = width - 15
    assert page.locator(".task-number").inner_text() == f"Task {number}" and number > 999
    if stage == "Backlog" or width > 480:
        assert (label[0] + label[2]) / 2 == pytest.approx(width / 2, abs=8)
    buttons = boxes(page, ".bar button")
    assert buttons[0][0] == 27 and buttons[-1][2] == client - 27
    for left, top, right, bottom in buttons:
        assert right <= label[0] or left >= label[2]
        assert (top + bottom) / 2 == pytest.approx((label[1] + label[3]) / 2, abs=1)


def test_finished_tasks_show_their_number_at_the_right(tossup):
    long, short = tossup.add("Done", "A finished task whose title is far too long for its card " * 3, "Short")
    page = tossup.open()
    page.get_by_role("button", name="Done").click()
    for number in (long, short):
        card = page.locator(".finished").filter(has=page.get_by_text(str(number), exact=True))
        label = card.locator(".number").bounding_box()
        assert card.locator(".name").bounding_box()["x"] + card.locator(".name").bounding_box()["width"] <= label["x"]


@pytest.mark.parametrize("stage", ["Done", "Working"])
def test_open_task_shows_its_number_at_the_top_right(tossup, stage):
    number, = tossup.add(stage, "A long title that has to wrap before it reaches the number " * 3)
    page = tossup.open()
    page.locator("#toggle" if stage == "Working" else "nav button >> nth=1").click()
    page.locator(".card, .finished").filter(has=page.get_by_text(str(number), exact=True)).click()
    if stage == "Working":
        page.locator("#toggle").click()
        page.wait_for_timeout(400)
    title, label = page.locator("#task h2").first.bounding_box(), page.locator("#task .number").bounding_box()
    assert title["x"] + title["width"] <= label["x"] and abs(title["y"] - label["y"]) <= 1
    assert details_end(page) - label["x"] - label["width"] == pytest.approx(27, abs=1)


def test_bottom_bar_text_cannot_be_selected(tossup):
    tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    assert page.locator(".task-number").evaluate("item => getComputedStyle(item.parentElement).userSelect") == "none"
    page.locator(".task-number").dblclick()
    assert page.evaluate("getSelection().toString()") == ""


def test_padding_is_the_same_at_every_width(tossup):
    tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()
    found = set()
    for width in range(1440, 340, -20):
        page.set_viewport_size({"width": width, "height": 800})
        found.add(tuple(page.locator("header, .body, .bar").evaluate_all("all => all.map(item => getComputedStyle(item).paddingLeft)")) + (
            width - page.locator("#toggle").bounding_box()["x"] - page.locator("#toggle").bounding_box()["width"],
            width - boxes(page, ".bar button")[-1][2]))
    assert len(found) == 1


def test_every_outlined_button_matches_its_text(tossup):
    tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()

    def mismatched():
        return page.locator("button:not(nav button, .card, .primary, .destructive):visible").evaluate_all("""all => all.filter(item => {
            const probe = item.ownerDocument.createElement("i");
            probe.style.color = "color-mix(in srgb, " + getComputedStyle(item).color + " 75%, transparent)";
            document.body.append(probe);
            const expected = getComputedStyle(probe).color;
            probe.remove();
            return getComputedStyle(item).borderTopColor !== expected;
        }).map(item => item.textContent)""")

    assert mismatched() == []


@pytest.mark.parametrize("width", [360, 1440])
def test_delete_confirms_in_its_own_button(tossup, width):
    number, = tossup.add("Backlog", "One")
    page = tossup.open(width=width)
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()
    delete = page.locator(".bar .danger")

    def others():
        return page.locator(".bar, .bar > :not(.danger)").evaluate_all(
            "all => all.map(item => JSON.stringify(item.getBoundingClientRect()))")

    before = others()
    left = delete.bounding_box()["x"]
    question = f"Delete task {number}?" if width > 760 else "Delete?"
    delete.dblclick()
    assert delete.inner_text() == question
    assert others() == before and delete.bounding_box()["x"] == left

    page.keyboard.press("Escape")
    assert delete.inner_text() == "Delete…" and page.locator("#title").is_visible()
    page.wait_for_timeout(600)
    delete.click()
    page.locator("#description").click()
    assert delete.inner_text() == "Delete…"
    assert tossup.order("Backlog") == [number]

    page.wait_for_timeout(600)
    delete.click()
    page.wait_for_timeout(600)
    delete.click()
    page.locator("#task").wait_for(state="hidden")
    assert tossup.order("Backlog") == []


@pytest.mark.parametrize("width", [390, 701, 1440])
def test_actions_stay_under_the_header_or_at_the_bottom_of_a_phone(tossup, width):
    tossup.add("Backlog", "One")
    page = tossup.open(width=width, height=400)
    page.locator("#cards .card").click()
    page.locator("#title").wait_for()
    for scroll in (0, 100):
        assert scroll_task(page, scroll) == scroll
        bar = page.locator(".bar").bounding_box()
        assert (bar["y"] == 66) if width > 700 else (bar["y"] + bar["height"] == 400)
        # Smaller than elsewhere, except where they are tapped.
        assert page.locator(".bar button").first.bounding_box()["height"] == (34 if width > 700 else 42)


@pytest.mark.parametrize("width", [390, 1440])
def test_add_to_queue_is_centered_after_the_description(tossup, width):
    number, = tossup.add("Backlog", "One")
    page = tossup.open(width=width)
    page.locator("#cards .card").click()
    page.locator("#description").fill("Changed")
    add = page.get_by_role("button", name="Save and add to queue")
    box, words = add.bounding_box(), page.locator("#description").bounding_box()
    assert box["x"] + box["width"] / 2 == pytest.approx(words["x"] + words["width"] / 2, abs=1)
    assert 0 < box["y"] - words["y"] - words["height"] < 40
    assert page.locator(".bar button").all_inner_texts() == ["Delete…", "Save"]
    add.click()
    page.locator("#task").wait_for(state="hidden")
    assert tossup.order("Ready") == [number]


@pytest.mark.parametrize("width", [390, 1440])
def test_add_to_backlog_is_centered_after_the_description(tossup, width):
    page = tossup.open(width=width)
    page.get_by_role("button", name="New task").click()
    add = page.get_by_role("button", name="Add to Backlog")
    assert add.is_disabled() and page.locator(".bar").count() == 0
    page.locator("#title").fill("Made here")
    (left, top, _, _), (_, second, right, _) = boxes(page, ".next-step button")
    words, = boxes(page, "#description")
    assert (left + right) / 2 == pytest.approx((words[0] + words[2]) / 2, abs=1)
    assert top == second and 0 < top - words[3] < 40
    # A refusal shows beside it and keeps what was written.
    tossup.sql("UPDATE projects SET archived=1")
    add.click()
    error = page.locator(".next-step .error")
    error.wait_for()
    assert error.is_visible() and page.locator("#title").input_value() == "Made here"
    tossup.sql("UPDATE projects SET archived=0")
    add.click()
    page.locator("#task").wait_for(state="hidden")
    assert len(tossup.order("Backlog")) == 1


@pytest.mark.parametrize("width", [360, 1440])
@pytest.mark.parametrize("stage, word, what", [("Review", "Discard", "task {}"), ("Working", "Stop", "agent")])
def test_discard_and_stop_confirm_in_their_own_buttons(tossup, width, stage, word, what):
    number, = tossup.add(stage, "One")
    if stage == "Working":
        tossup.sql("UPDATE tasks SET run=? WHERE id=?", "run", number)
    page = tossup.open(width=width)
    if stage == "Working":
        page.locator("#toggle").click()
    page.locator(".card:visible").first.click()
    button = page.locator(".bar .danger")
    button.wait_for()
    page.wait_for_timeout(400)

    def others():
        return page.locator(".bar, .bar > :not(.danger)").evaluate_all(
            "all => all.map(item => JSON.stringify(item.getBoundingClientRect()))")

    before = others()
    button.click()
    assert button.inner_text() == (word + " " + what.format(number) + "?" if width > 760 else word + "?")
    assert others() == before and page.locator(".decision").count() == 0
    page.keyboard.press("Escape")
    assert button.inner_text() == word + "…" and page.locator("#task").is_visible()


@pytest.mark.parametrize("width", [360, 1440])
@pytest.mark.parametrize("stage", ["Needs you", "Stuck", "Review"])
def test_move_to_backlog(tossup, width, stage):
    number, = tossup.add(stage, "One")
    page = tossup.open(width=width)
    page.locator("#waiting .card, .card:visible").first.click()
    page.locator(".bar button", has_text="Move").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    left, right = page.locator(".bar button").evaluate_all(
        "all => [Math.min(...all.map(b => b.getBoundingClientRect().left)), Math.max(...all.map(b => b.getBoundingClientRect().right))]")
    assert left >= 0 and right <= width
    page.locator(".bar button", has_text="Move").click()
    page.locator("#task").wait_for(state="hidden")
    assert tossup.order("Backlog") == [number]


def test_move_to_backlog_confirms_ignored_files(tossup, monkeypatch):
    number, = tossup.add("Ready", "One")
    sent = []
    tossup.sql("UPDATE tasks SET tree='gone' WHERE id=?", number)

    def asks(task, confirmed=None, move=None, run=""):
        sent.append(confirmed)
        if confirmed != ["Saved/"]:
            return ["Saved/"]
        with tossup.board.c.transaction() as db:
            move(db)

    monkeypatch.setattr(tossup.board, "park", asks)
    page = tossup.open()
    tossup.queue(True)
    page.locator("#next .card").click()
    page.locator(".bar button", has_text="Move").click()
    page.locator(".decision .files").wait_for()
    assert page.locator(".decision .files").inner_text() == "Saved/" and tossup.order("Ready") == [number]
    page.locator("#yes").click()
    page.locator("#task").wait_for(state="hidden")
    assert sent == [None, ["Saved/"]] and tossup.order("Backlog") == [number]


def test_task_given_back_says_why_it_is_not_in_the_backlog(tossup):
    number, = tossup.add("Needs you", "One")
    with tossup.board.c.transaction() as db:
        tossup.board.log(db, number, "worker", "Backlog Too vague")
        tossup.board.log(db, number, "factory", "Needs you The worktree has uncommitted edits.")
    page = tossup.open()
    assert "Question" in page.locator(".card:visible").first.inner_text()
    page.locator(".card:visible").first.click()
    words = page.locator(".body .quote").first
    words.wait_for()
    assert "Too vague" in words.inner_text() and "uncommitted edits" in words.inner_text()
    assert page.get_by_role("button", name="Reply").is_visible()
    assert page.locator(".bar button", has_text="Move").is_visible()


def test_queue_shows_its_edge_until_a_card_is_carried_there(tossup):
    (task, *_) = tossup.add("Backlog", *"ABCDEF")
    page = tossup.open()
    state = """() => {
        const queue = document.querySelector("#queue");
        return [Math.round(document.documentElement.clientWidth - queue.getBoundingClientRect().left),
                Math.round(parseFloat(getComputedStyle(document.querySelector("main")).marginRight)), queue.inert];
    }"""
    width = page.locator("#queue").evaluate("queue => queue.offsetWidth")
    tossup.lift("#cards .card")
    assert page.evaluate(state) == [72, 72, True]
    assert page.locator("#edge").evaluate("edge => getComputedStyle(edge).opacity") == "1"
    # Anywhere among the cards it stays put, the last column included.
    page.mouse.move(1300, 300, steps=8)
    page.wait_for_timeout(400)
    assert page.evaluate(state) == [72, 72, True] and page.locator("#next .gap").count() == 0
    tossup.reach_queue()
    assert page.evaluate(state) == [width, width, False] and page.locator("#next .gap").count() == 1
    page.mouse.move(400, 250, steps=8)
    page.wait_for_timeout(700)
    assert page.evaluate(state) == [72, 72, True] and page.locator("#cards .gap").count() == 1
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)
    assert page.evaluate(state)[1:] == [0, True]
    page.mouse.up()
    assert tossup.order("Backlog")[0] == task


def test_quick_throw_to_the_edge_queues(tossup):
    (task, _) = tossup.add("Backlog", "One", "Two")
    page = tossup.open()
    box = page.locator("#cards .card").first.bounding_box()
    page.mouse.move(box["x"] + 60, box["y"] + 40)
    page.mouse.down()
    page.mouse.move(1430, 400, steps=4)
    page.mouse.up()
    page.wait_for_timeout(700)
    assert tossup.order("Ready") == [task]


def sections(page):
    """The Backlog as shown: each divider's name and the titles under it."""
    return page.locator("#cards").evaluate("""cards => [...cards.children].map(item => item.matches(".divider")
        ? item.querySelector("input").value : [...item.querySelectorAll(".name")].map(name => name.textContent))""")


def test_sections_are_added_filled_renamed_and_removed(tossup):
    tossup.add("Backlog", "A", "B", "C", "D")
    page = tossup.open()
    field, plus = page.get_by_placeholder("New section"), page.get_by_role("button", name="Add section")
    assert not plus.is_visible()
    field.fill("Later")
    plus.click()
    page.locator("#cards .divider").wait_for()
    assert sections(page) == [["A", "B", "C", "D"], "Later", []] and field.input_value() == "" and not plus.is_visible()
    field.fill("Someday")
    field.press("Enter")
    page.locator("#cards .divider").nth(1).wait_for()

    for title, section in (("B", "Later"), ("D", "Later"), ("A", "Someday")):
        tossup.lift(f"#cards .card:has(.name:text-is('{title}'))")
        name = page.locator(f"#cards .divider:has(input[value={section}])").bounding_box()
        page.mouse.move(1000, name["y"] + name["height"] + 40, steps=8)
        page.wait_for_timeout(300)
        # Making room can move the section, so follow it.
        name = page.locator(f"#cards .divider:has(input[value={section}])").bounding_box()
        page.mouse.move(1000, name["y"] + name["height"] + 40, steps=4)
        page.wait_for_timeout(300)
        tossup.drop()
    assert sections(page) == [["C"], "Later", ["B", "D"], "Someday", ["A"]]
    page.reload()
    page.locator("#cards .card").first.wait_for()
    assert sections(page) == [["C"], "Later", ["B", "D"], "Someday", ["A"]]

    # Alt and an arrow go past a section's end into the next.
    page.locator("#cards .card", has_text="D").focus()
    page.keyboard.press("Alt+ArrowRight")
    page.wait_for_timeout(500)
    assert sections(page) == [["C"], "Later", ["B"], "Someday", ["D", "A"]]
    assert page.evaluate("document.activeElement.querySelector('.name').textContent") == "D"

    name = page.locator("#cards .divider input").first
    name.fill("Soon")
    tossup.refresh()
    assert name.input_value() == "Soon"
    name.press("Escape")
    assert name.input_value() == "Later"
    name.fill("Next month")
    name.press("Enter")
    page.wait_for_timeout(500)
    page.locator("#cards .divider").nth(1).hover()
    page.get_by_role("button", name="Remove section Someday").click()
    page.wait_for_timeout(500)
    assert sections(page) == [["C"], "Next month", ["B", "D", "A"]]


def test_board_works_with_a_tossup_from_before_sections(tossup):
    tossup.add("Backlog", "A", "B")

    def older(route):
        response = route.fetch()
        data = response.json()
        if isinstance(data, dict):
            data.pop("sections", None)
        route.fulfill(response=response, json=data)

    tossup.page.route("**/api*", older)
    page = tossup.open()
    assert sections(page) == [["A", "B"]] and not page.locator("#new-section").is_visible()


def test_slow_section_save_keeps_what_is_typed_next(tossup):
    page = tossup.open()

    def slow(route):
        if route.request.method == "POST":
            time.sleep(0.8)
        route.continue_()

    page.route("**/api*", slow)
    field = page.get_by_placeholder("New section")
    field.fill("First")
    field.press("Enter")
    field.fill("Second")
    page.locator("#cards .divider").wait_for()
    assert field.input_value() == "Second"


def boxes(page, selector):
    return page.locator(selector).evaluate_all("""all => all.map(item => {
        const { left, top, right, bottom } = item.getBoundingClientRect();
        return [left, top, right, bottom].map(Math.round);
    })""")


@pytest.mark.parametrize("stage, word", [("Working", "Stop"), ("Done", "Discard")])
def test_refused_stop_and_discard_say_why(tossup, stage, word):
    number, = tossup.add(stage, "One")
    tossup.sql("UPDATE tasks SET run='run', tree='gone' WHERE id=?" if stage == "Working"
               else "UPDATE tasks SET tree='gone' WHERE id=?", number)
    page = tossup.open()
    page.locator("#toggle" if stage == "Working" else "#tabs button:last-child").click()
    page.locator(".card:visible, .finished").last.click()
    page.route("**/api*", lambda route: route.abort() if route.request.method == "POST" else route.continue_())
    page.locator(".bar .danger").click()
    page.locator(".bar .danger").click()
    page.locator(".bar .error").wait_for()
    assert page.locator(".bar .error").inner_text() == "Not connected"


@pytest.mark.parametrize("width", [390, 740, 1440])
def test_refusals_show_beside_the_button_pressed(tossup, width):
    tossup.add("Backlog", "One")
    page = tossup.open(width=width)
    page.locator("#cards .card").click()
    page.locator("#description").fill("Changed")
    page.route("**/api*", lambda route: route.fulfill(status=400, json="The task branch or repository changed meanwhile")
               if route.request.method == "POST" else route.continue_())
    buttons = boxes(page, ".bar button")
    page.get_by_role("button", name="Save and add to queue").click()
    page.locator(".next-step .error").wait_for()
    assert page.locator(".bar .error").count() == 0
    page.get_by_role("button", name="Save", exact=True).click()
    page.locator(".bar .error").wait_for()
    assert page.locator(".next-step .error").count() == 0
    after = boxes(page, ".bar button")
    assert [box[::2] for box in after] == [box[::2] for box in buttons] and after[0][1] == after[1][1]


@pytest.mark.parametrize("width", [360, 390, 740])
def test_bar_buttons_stay_in_place_while_editing_a_queued_task(tossup, width):
    tossup.add("Ready", "One")
    page = tossup.open(width=width)
    page.locator("#toggle").click()
    page.locator("#next .card").click()
    page.locator("#description").wait_for()
    page.wait_for_timeout(400)
    where = lambda: (boxes(page, ".bar"), boxes(page, ".bar .danger"), boxes(page, ".bar .primary"))
    before = where()
    page.locator("#description").fill("Changed")
    assert where() == before and before[2][0][2] == width - 15 - 27


def test_lifted_card_narrows_only_over_the_queue(tossup):
    tossup.add("Backlog", *"ABCD")
    page = tossup.open()
    width = page.locator("#cards .card").first.bounding_box()["width"]
    held = lambda: page.locator(".floating").bounding_box()
    tossup.lift("#cards .card")
    assert held()["width"] == pytest.approx(width, abs=1)
    tossup.reach_queue()
    page.mouse.move(1200, 500, steps=4)
    page.wait_for_timeout(400)
    box = held()
    assert box["width"] == pytest.approx(page.locator("#next").evaluate("list => list.clientWidth"), abs=1)
    assert box["x"] <= 1200 <= box["x"] + box["width"]
    page.mouse.move(400, 250, steps=8)
    page.wait_for_timeout(700)
    assert held()["width"] == pytest.approx(width, abs=1)
    page.keyboard.press("Escape")
    page.mouse.up()


def test_lifted_card_keeps_its_size_on_a_phone(tossup):
    tossup.add("Backlog", "A", "B")
    page = tossup.open(width=390)
    width = page.locator("#cards .card").first.bounding_box()["width"]
    tossup.lift("#cards .card")
    assert page.locator(".floating").bounding_box()["width"] == pytest.approx(width, abs=1)
    page.keyboard.press("Escape")
    page.mouse.up()


def test_open_queue_leaves_cards_room(tossup):
    tossup.add("Backlog", *"ABCD")
    tossup.add("Stuck", "Stuck")
    page = tossup.open(width=1016)
    page.locator("#toggle").click()
    page.wait_for_timeout(500)
    assert page.locator("#cards .card").first.bounding_box()["width"] > 270
    assert page.locator("#waiting .card").first.bounding_box()["width"] > 180


def test_header_stays_put_when_the_connection_drops(tossup):
    tossup.add("Ready", "One")
    page = tossup.open()
    before = boxes(page, "header button")
    page.route("**/api*", lambda route: route.abort())
    page.get_by_role("button", name="Offline").wait_for()
    assert boxes(page, "header button") == before


def test_task_that_fails_to_load_keeps_the_page_margin(tossup):
    tossup.add("Backlog", "One")
    page = tossup.open()
    page.route("**/api*", lambda route: route.fulfill(status=400, json="Broken")
               if "History" in (route.request.post_data or "") else route.continue_())
    page.locator("#cards .card").click()
    page.locator("#task .error").wait_for()
    assert page.locator("#task .error").bounding_box()["x"] == 27


@pytest.mark.parametrize("width", [390, 860, 1440])
def test_every_box_sits_beside_its_buttons_alike(tossup, width):
    places = []
    for name in fields(tossup):
        if name == "#description":
            continue
        page = tossup.page
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(200)
        box, = boxes(page, ".decision .editor")
        buttons = boxes(page, ".decision .buttons")[0]
        # Buttons differ in width, so the box may end sooner or later. Nothing else may differ.
        places.append((box[0], box[3] - box[1], buttons[2], buttons[0] - box[2] if width > 700 else box[2], buttons[1] - box[3]))
        page.set_viewport_size({"width": 1440, "height": 900})
    assert len(places) == 3 and places[1:] == [pytest.approx(places[0], abs=1)] * 2


def test_stuck_task_returns_to_the_queue(tossup):
    plain, told = tossup.add("Stuck", "Plain", "Told")
    page = tossup.open()
    page.locator("#waiting .card", has_text="Plain").click()
    page.get_by_label("Instructions (optional)").wait_for()
    page.get_by_role("button", name="Add to queue", exact=True).click()
    page.locator("#task").wait_for(state="hidden")
    assert tossup.order("Ready") == [plain]
    tossup.sql("UPDATE tasks SET stage='Stuck' WHERE id=?", plain)
    page.locator("#waiting .card", has_text="Plain").click()
    page.locator("#log .event", has_text="You added the task to the queue").wait_for()
    assert page.locator("#log .quote").count() == 0
    page.keyboard.press("Escape")
    tossup.sql("UPDATE tasks SET stage='Ready' WHERE id=?", plain)
    page.locator("#waiting .card", has_text="Told").click()
    page.get_by_label("Instructions (optional)").fill("Try again")
    page.get_by_role("button", name="Add to queue", exact=True).click()
    page.locator("#task").wait_for(state="hidden")
    assert set(tossup.order("Ready")) == {plain, told}
    assert tossup.sql("SELECT body FROM history WHERE task=? ORDER BY id DESC LIMIT 1", told) == [("Resume Try again",)]


def test_details_start_below_the_question(tossup):
    tossup.add("Review", "One")
    page = tossup.open()
    page.locator("#waiting .card").click()
    page.get_by_role("button", name="Send back…").click()
    page.wait_for_timeout(200)
    assert boxes(page, ".page")[0][1] == boxes(page, ".decision")[0][3]


def details_end(page):
    """Where the details end, before their scrollbar."""
    return page.evaluate("""() => {
        const all = [document.querySelector(".body"), document.querySelector(".page")];
        return Math.min(...all.map(item => item.getBoundingClientRect().left + item.clientWidth));
    }""")


def scroll_task(page, y):
    """Scroll a task's details, whatever holds them at this width, and say how far they went."""
    return page.evaluate("""y => {
        const all = [document.scrollingElement, document.querySelector(".page"), document.querySelector(".body")];
        all.forEach(item => item.scrollTop = y);
        return Math.max(...all.map(item => item.scrollTop));
    }""", y)


def long_history(tossup, task, count=30):
    for n in range(count):
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,?,?)", task, time.time(), "worker", f"Note Entry {n}")


def in_view(page, text):
    return page.locator("#log blockquote").filter(has_text=text).evaluate("""quote => {
        const log = document.querySelector("#log").getBoundingClientRect(), box = quote.getBoundingClientRect();
        return box.top >= log.top - 1 && box.bottom <= log.bottom + 1;
    }""")


@pytest.mark.parametrize("width", [390, 1440])
def test_history_opens_at_the_latest_and_keeps_your_place(tossup, width):
    task, other = tossup.add("Stuck", "One", "Two")
    long_history(tossup, task)
    long_history(tossup, other)
    page = tossup.open(width=width)
    page.locator("#waiting .card").first.click()
    page.locator("#log").wait_for()
    assert in_view(page, "Entry 29")
    # At the end, a new entry comes into view.
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'worker','Note Fresh')", task, time.time())
    page.locator("#log blockquote", has_text="Fresh").wait_for()
    assert in_view(page, "Fresh")
    # Further back, what is being read stays where it is.
    page.locator("#log").evaluate("log => log.scrollTop = -900")
    reading = page.locator("#log blockquote").filter(has_text="Entry 12")
    before = reading.bounding_box()["y"]
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'worker','Note Newest')", task, time.time())
    page.locator("#log blockquote", has_text="Newest").wait_for()
    assert reading.bounding_box()["y"] == pytest.approx(before, abs=1) and not in_view(page, "Newest")
    # Another task starts at its own end.
    page.keyboard.press("Escape")
    page.locator("#waiting .card").nth(1).click()
    page.locator("#log").wait_for()
    assert in_view(page, "Entry 29")


@pytest.mark.parametrize("width", [390, 1000, 1130, 1440])
def test_history_is_beside_the_details_where_it_fits(tossup, width):
    task, = tossup.add("Review", "One")
    long_history(tossup, task)
    page = tossup.open(width=width)
    page.locator("#waiting .card").click()
    page.locator("#log").wait_for()
    page.wait_for_timeout(200)
    (left, top, right, bottom), = boxes(page, ".history")
    details, = boxes(page, ".body")
    client = width - 15
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    if width < 1100:
        assert (left, right) == (27, client - 27) and top >= details[3]
        return
    bar, = boxes(page, ".bar")
    assert (top, right, bottom) == (bar[3], width, 900) and details[2] == left
    # Both scrollbars start right under the bar.
    assert details[1] == boxes(page, "#log")[0][1] == bar[3]
    # A taller question in the bar shortens it.
    page.get_by_role("button", name="Send back…").click()
    page.wait_for_timeout(200)
    assert boxes(page, ".history")[0][1::2] == [boxes(page, ".decision")[0][3], 900] and in_view(page, "Entry 29")
    page.keyboard.press("Escape")
    page.locator("#toggle").click()
    page.wait_for_timeout(500)
    assert boxes(page, ".history")[0][1] >= boxes(page, ".body")[0][3]


@pytest.mark.parametrize("width", [390, 1000, 1440])
def test_done_and_backlog_have_the_same_padding(tossup, width):
    tossup.add("Backlog", "One")
    tossup.add("Done", "Two")
    page = tossup.open(width=width)

    def text(selector):
        return page.locator(selector).first.evaluate("""item => {
            const row = item.closest(".card, .finished") ?? item;
            const range = document.createRange();
            range.selectNodeContents(item);
            const box = range.getBoundingClientRect();
            return [box.left, box.top + box.height / 2, row.getBoundingClientRect().right - box.right];
        }""")

    padding = lambda: page.locator("#cards").evaluate("item => getComputedStyle(item).padding")
    title, number, around = text("#cards .card .name"), text("#cards .card .number"), padding()
    page.get_by_role("button", name="Done").click()
    page.locator(".timeline").wait_for()
    assert padding() == around
    assert text(".timeline h3")[:2] == pytest.approx(title[:2], abs=1)
    assert text(".finished .number")[2] == pytest.approx(number[2], abs=1)


@pytest.mark.parametrize("width", [390, 1440])
def test_new_task_can_go_straight_to_the_queue(tossup, width):
    first, *_ = tossup.add("Ready", *["Already waiting"] * 15)
    page = tossup.open(width=width)
    page.get_by_role("button", name="New task").click()
    add = page.get_by_role("button", name="Add to queue", exact=True)
    assert add.is_disabled()
    page.locator("#title").fill("Do this next")
    page.locator("#description").fill("Exactly this")
    assert add.inner_text() == "Add to queue"
    add.click()
    page.locator("#task").wait_for(state="hidden")
    waiting = tossup.order("Ready")
    assert waiting[0] == first and len(waiting) == 16 and not tossup.order("Backlog")
    assert tossup.sql("SELECT title,brief FROM tasks WHERE id=?", waiting[-1])[0][:] == ("Do this next", "Exactly this")
    # The queue opens and shows it.
    page.wait_for_timeout(500)
    assert page.locator("#toggle").get_attribute("aria-expanded") == "true"
    card = page.locator("#next .card", has_text="Do this next").bounding_box()
    assert 66 <= card["y"] and card["y"] + card["height"] <= page.viewport_size["height"] and card["x"] + card["width"] <= width


@pytest.mark.parametrize("width", [390, 860, 1440])
def test_video_never_covers_its_buttons(tossup, width):
    task, = tossup.add("Review", "One")
    folder = Path(tossup.board.c.database).parent / "attachments"
    folder.mkdir(exist_ok=True)
    marks = [f"{second} Moment {second}" for second in range(30)]
    for name in ("First.webm", "Second.webm"):
        (folder / name).write_bytes(b"")
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'attachment',?)", task, time.time(),
                   json.dumps({"name": name, "file": name, "marks": marks}))
    page = tossup.open(width=width, height=600)
    page.locator("#waiting .card").click()
    page.locator(".mark").first.wait_for()
    assert page.locator("video").count() == 1
    for scroll in range(0, 2000, 100):
        scroll_task(page, scroll)
        video, = boxes(page, ".viewer")
        assert all(box[1] >= video[3] for box in boxes(page, ".clip"))
    # A timestamp brings the video back into view.
    page.locator(".mark").last.click()
    page.wait_for_timeout(100)
    video, = boxes(page, ".viewer")
    assert video[1] >= boxes(page, "header")[0][3] and video[3] <= 600


@pytest.mark.parametrize("width", [800, 1300, 1900])
def test_task_and_history_scroll_separately(tossup, width):
    task, _ = tossup.add("Stuck", "One", "Two")
    tossup.sql("UPDATE tasks SET brief=? WHERE id=?", "A line\n" * 80, task)
    long_history(tossup, task)
    page = tossup.open(width=width)
    page.locator("#waiting .card", has=page.get_by_text("One", exact=True)).click()
    page.locator("#log").wait_for()
    # The window has nothing to scroll.
    assert page.evaluate("[document.scrollingElement.scrollHeight - innerHeight, getComputedStyle(document.documentElement).overflowY]") == [0, "hidden"]
    page.keyboard.press("PageDown")
    page.wait_for_timeout(400)
    details = ".body" if width > 1100 else ".page"
    place = page.locator(details).evaluate("item => item.scrollTop")
    assert place > 200 and page.locator("#log").evaluate("log => log.scrollTop") == 0
    # News keeps it there. Closing the task gives the window its scrollbar back.
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'worker','Note Fresh')", task, time.time())
    page.locator("#log blockquote", has_text="Fresh").wait_for()
    assert page.locator(details).evaluate("item => item.scrollTop") == place
    page.keyboard.press("Escape")
    page.locator("#task").wait_for(state="hidden")
    assert page.evaluate("getComputedStyle(document.documentElement).overflowY") == "scroll"


def test_opening_a_task_beside_the_queue_slides_nothing(tossup):
    tossup.add("Done", "One")
    page = tossup.open()
    page.get_by_role("button", name="Done").click()
    page.locator("#toggle").click()
    page.wait_for_timeout(500)
    # Every place the page's edge is drawn at in the half second after a click.
    places = lambda selector: page.evaluate("""async selector => {
        const seen = new Set(), start = performance.now();
        document.querySelector(selector).click();
        while (performance.now() - start < 500) {
            await new Promise(requestAnimationFrame);
            seen.add(Math.round(document.querySelector("main").getBoundingClientRect().right));
        }
        return [...seen];
    }""", selector)
    assert places(".finished") == places("nav button:last-child") == [1440 - 15 - 400]
    page.locator(".finished").click()
    page.locator("#task h2").wait_for()
    # The queue still slides.
    assert len(places("#toggle")) > 5 and len(places("#toggle")) > 5


@pytest.mark.parametrize("width", [390, 860, 1440])
def test_name_and_number_stay_in_view(tossup, width):
    task, = tossup.add("Done", "A name long enough to need a second line at some of these widths, though not at all of them")
    tossup.sql("UPDATE tasks SET brief=? WHERE id=?", "A line\n" * 120, task)
    folder = Path(tossup.board.c.database).parent / "attachments"
    folder.mkdir(exist_ok=True)
    (folder / "Clip.webm").write_bytes(b"")
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'attachment',?)", task, time.time(),
               json.dumps({"name": "Clip.webm", "file": "Clip.webm", "marks": ["1 Start"]}))
    page = tossup.open(width=width)
    page.get_by_role("button", name="Done").click()
    page.locator(".finished").click()
    page.locator(".recordings").wait_for()
    (_, top, _, _), = boxes(page, ".top h2")
    # In its usual place, clear of what follows.
    assert top == boxes(page, ".page")[0][1] + 22 and boxes(page, ".columns h3")[0][1] >= boxes(page, ".top h2")[0][3]
    assert scroll_task(page, 700) == 700
    after, = boxes(page, ".top h2")
    if width <= 700:
        assert after[1] < 0
        return
    assert after[1] == top == boxes(page, ".top .number")[0][1]
    # The name is what is drawn there, and a video kept beside the text stays below it.
    assert page.evaluate("([x, y]) => !!document.elementFromPoint(x, y).closest('.top')", [after[0] + 5, after[1] + 5])
    # Nothing shows above it.
    assert boxes(page, ".top")[0][1] == boxes(page, ".page")[0][1]
    if width == 1440:
        assert boxes(page, ".recordings")[0][1] >= boxes(page, ".top")[0][3]


def test_queue_shows_when_the_factory_is_paused(tossup):
    page = tossup.open()
    tossup.queue(True)
    assert page.locator("#paused").is_visible()
    tossup.factory.paused = False
    tossup.refresh()
    assert not page.locator("#paused").is_visible()


def fields(tossup):
    """Open each field that takes Markdown, in turn."""
    asks, stuck, review = (tossup.add(stage, stage)[0] for stage in ("Working", "Stuck", "Review"))
    tossup.sql("INSERT INTO permissions(task,request) VALUES(?,?)", asks, '{"tool":"Bash","input":{"command":"make"}}')
    page = tossup.open()
    page.get_by_role("button", name="New task").click()
    yield "#description"
    page.keyboard.press("Escape")
    for title, name in (("Working", "#denial"), ("Stuck", "#reply"), ("Review", "#reason")):
        page.locator("#waiting .card", has_text=title if title != "Working" else "Permission").click()
        if name == "#reason":
            page.get_by_role("button", name="Send back…").click()
        yield name
        page.keyboard.press("Escape")
        if name == "#reason":
            page.keyboard.press("Escape")


LAYERS = """input => {
    const copy = input.parentElement.querySelector(".overtype-preview");
    const all = [input, copy].map(item => {
        const style = getComputedStyle(item), box = item.getBoundingClientRect();
        return [box.x, box.y, box.width, box.height, item.clientWidth, item.scrollHeight, item.scrollTop, style.font, style.padding].join();
    });
    return all[0] === all[1] ? "" : all.join(" / ");
}"""


@pytest.mark.parametrize("width", [390, 1440])
def test_every_field_styles_its_markdown_in_place(tossup, width):
    text = "# Heading\n\n**bold** and _slanted_ and `code`, " + "long enough to wrap at any width, " * 12 + "\n- one\n- two\n\n```\nx = 1\n\ny\n```\n" + "end\n" * 20
    seen = []
    for name in fields(tossup):
        page = tossup.page
        page.set_viewport_size({"width": width, "height": 900})
        field = page.locator(name)
        field.fill(text)
        copy = page.locator(f".editor:has({name}) .overtype-preview")
        assert copy.locator("h1").inner_text() == "# Heading" and copy.locator("strong").inner_text() == "**bold**"
        assert "Accent Mono" in field.evaluate("input => getComputedStyle(input).fontFamily")
        assert page.evaluate("document.fonts.ready.then(() => document.fonts.check('15px \"Accent Mono\"'))")
        # The caret is drawn by one and the text by the other.
        assert field.evaluate(LAYERS) == ""
        field.evaluate("input => { input.scrollTop = 200; }")
        page.wait_for_timeout(100)
        assert field.evaluate("input => input.scrollTop") > 100 and field.evaluate(LAYERS) == ""
        field.fill("")
        page.set_viewport_size({"width": 1440, "height": 900})
        seen.append(name)
    assert seen == ["#description", "#denial", "#reply", "#reason"]


def test_drafts_and_the_caret_survive_redraws(tossup):
    task, = tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#description").click()
    page.keyboard.type("- **one**")
    page.keyboard.press("Enter")
    page.keyboard.type("two")
    assert page.locator("#description").input_value() == "- **one**\n- two"
    page.keyboard.press("ArrowLeft")
    tossup.sql("UPDATE tasks SET title='Renamed' WHERE id=?", task)
    page.wait_for_function("document.querySelector('#title').value === 'Renamed'")
    page.keyboard.type("!")
    assert page.locator("#description").input_value() == "- **one**\n- tw!o"
    page.reload()
    page.locator(".overtype-preview strong", has_text="**one**").wait_for()
    assert page.locator("#description").input_value() == "- **one**\n- tw!o"
    page.locator("#description").focus()
    page.keyboard.press("Escape")
    page.locator("#task").wait_for(state="hidden")


def test_an_open_question_keeps_its_editor_through_a_refresh(tossup):
    task, = tossup.add("Review", "One")
    page = tossup.open()
    page.locator("#waiting .card").click()
    page.get_by_role("button", name="Send back…").click()
    page.keyboard.type("**Again")
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'worker','Note Fresh')", task, time.time())
    page.locator("#log blockquote", has_text="Fresh").wait_for()
    page.keyboard.type("**")
    assert page.locator(".decision .overtype-preview strong").inner_text() == "**Again**"


@pytest.mark.parametrize("width", [390, 1440])
def test_saved_markdown_is_formatted(tossup, width):
    task, = tossup.add("Stuck", "One")
    brief = "# Goal\nFirst\nSecond\n\n- **one**\n  - two\n- [x] done\n\n```\na = 1\n\nb\n```\nSee `x.py` and [the site](https://example.com/a)."
    tossup.sql("UPDATE tasks SET brief=? WHERE id=?", brief, task)
    page = tossup.open(width=width)
    page.locator("#waiting .card").click()
    words = page.locator(".columns .quote", has_text="Description").locator("blockquote")
    words.wait_for()
    text = words.inner_text().replace("\xa0", "")
    assert "**" not in text and "`" not in text and "#" not in text and "Goal\nFirst\nSecond" in text
    one, two, _ = words.locator("li").evaluate_all("all => all.map(item => item.getBoundingClientRect().left)")
    assert two > one + 10
    assert words.locator("li").count() == 3 and words.locator("strong").inner_text() == "one"
    assert words.locator("pre").inner_text() == "a = 1\n\nb"
    assert words.locator("input").is_disabled() and words.locator("input").is_checked()
    link = words.locator("a")
    assert [link.get_attribute(name) for name in ("href", "target", "rel")] == ["https://example.com/a", "_blank", "noopener noreferrer"]


def test_an_agents_text_cannot_act(tossup):
    """The page holds the key that answers permission requests."""
    task, = tossup.add("Stuck", "One")
    hostile = ('<img src=x onerror="window.hit=1"><script>window.hit=1</script>\n[a](javascript:window.hit=1) [b](#stolen) [c](/api) '
               '[d](https://e.x/"onmouseover="window.hit=1)\n```"><img src=x onerror=window.hit=1>\n<img src=x onerror=window.hit=1>\n```\n`<svg onload=window.hit=1>`')
    tossup.sql("UPDATE tasks SET brief=? WHERE id=?", hostile, task)
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'worker',?)", task, time.time(), "Note " + hostile)
    page = tossup.open()
    page.locator("#waiting .card").click()
    page.locator("#log blockquote").first.wait_for()
    assert page.locator("blockquote :is(img, script, svg)").count() == 0
    allowed = {"class", "href", "target", "rel"}
    assert set(page.locator("blockquote *").evaluate_all("all => all.flatMap(node => node.getAttributeNames())")) <= allowed
    assert all(link.startswith("https://e.x/") for link in page.locator("blockquote a[href]").evaluate_all("all => all.map(a => a.getAttribute('href'))"))
    page.locator("blockquote a", has_text="b").first.click()
    page.locator("#reply").fill(hostile)
    page.locator("#reply").press("ArrowLeft")
    page.wait_for_timeout(300)
    assert not page.locator(".overtype-link-tooltip").is_visible()
    assert page.evaluate("[window.hit ?? null, localStorage.getItem('tossup-board-token'), location.hash]") == [None, "key", ""]


def test_a_stopped_task_says_so(tossup, tmp_path):
    task, = tossup.add("Stuck", "One")
    tree = str(tmp_path / "tree")
    tossup.sql("UPDATE tasks SET tree=? WHERE id=?", tree, task)
    for body in ("Started", "Stopped ", "Reserved Blender"):
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'factory',?)", task, time.time(), body)
    tossup.sql("INSERT INTO requests VALUES('run',?,'{\"Blender\": \"a.blend\"}','recovery','','t')", tree)
    page = tossup.open()
    assert page.locator("#waiting .kind").inner_text() == "Stopped"
    page.locator("#waiting .card").click()
    words = page.locator(".body .quote", has=page.locator("h3", has_text="Stopped")).locator("blockquote")
    words.wait_for()
    assert "You stopped the agent." in words.inner_text() and "Blender is still reserved." in words.inner_text()
    assert page.locator("#log .event").all_inner_texts()[-2:] == ["You stopped the agent", "Blender stayed reserved"]
    # Once it is recovered, only the history mentions it.
    tossup.sql("DELETE FROM requests")
    page.locator(".body blockquote", has_text="still reserved").wait_for(state="detached")
    assert "You stopped the agent." in words.inner_text()


def test_a_stuck_task_shows_what_its_agent_asked(tossup):
    task, = tossup.add("Stuck", "One")
    for author, body in (("factory", "Started"), ("worker", "Needs you Please recover Blender"), ("factory", "Stuck Unconfirmed")):
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,?,?)", task, time.time(), author, body)
    page = tossup.open()
    page.locator("#waiting .card").click()
    quotes = page.locator(".body .quote")
    quotes.first.wait_for()
    assert quotes.all_inner_texts()[:2] == ["Stuck\nUnconfirmed", "Question\nPlease recover Blender"]


def test_a_permission_request_is_shown_exactly(tossup):
    task, = tossup.add("Working", "One")
    command = "rm **/_old_/*.py `x` # not a heading"
    request = json.dumps({"tool": "Bash", "input": {"command": command, "description": "Remove **old** files"}})
    tossup.sql("INSERT INTO permissions(task,request) VALUES(?,?)", task, request)
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'operator',?)", task, time.time(), "allow " + request)
    page = tossup.open()
    page.locator("#waiting .card").click()
    page.locator(".code").wait_for()
    assert page.locator(".code").inner_text() == command and page.locator(".request").inner_text() == "Remove **old** files"
    assert page.locator("#log blockquote").inner_text() == "Remove **old** files\nBash\n" + command


def test_closed_editors_stop_listening(tossup):
    tossup.add("Backlog", "One")
    page = tossup.page
    page.add_init_script("""
        window.listening = 0;
        for (const [name, step] of [["addEventListener", 1], ["removeEventListener", -1]]) {
            const real = document[name];
            document[name] = function (type, ...rest) {
                if (type === "visibilitychange") window.listening += step;
                return real.call(this, type, ...rest);
            };
        }""")
    tossup.open()
    for _ in range(3):
        page.locator("#cards .card").click()
        page.locator("#description").wait_for()
        assert page.evaluate("listening") == 1
        page.keyboard.press("Escape")
        assert page.evaluate("listening") == 0


def ask(tossup, task, request, run="run"):
    tossup.sql("INSERT INTO permissions(run,task,request) VALUES(?,?,?)", run, task, json.dumps(request))
    return tossup.sql("SELECT max(id) FROM permissions")[0][0]


def bash(command):
    return {"tool": "Bash", "input": {"command": command}}


def decisions(tossup):
    return [row[0] for row in tossup.sql("SELECT decision FROM permissions ORDER BY id")]


def delay(page, op, seconds):
    """Hold one kind of request, as a busy Tossup would. `held` counts them."""
    page.evaluate("""([op, wait]) => {
        const send = fetch;
        window.held = 0;
        window.fetch = async (url, options) => {
            if (options.body && JSON.parse(options.body).op === op) {
                held++;
                await new Promise(done => setTimeout(done, wait));
            }
            return send(url, options);
        };
    }""", [op, seconds * 1000])


def test_a_focused_allow_never_moves_to_another_request(tossup):
    task, = tossup.add("Working", "One")
    tossup.sql("UPDATE tasks SET run='run' WHERE id=?", task)
    first = ask(tossup, task, bash("one"))
    page = tossup.open()
    page.locator("#waiting .card").click()
    page.get_by_role("button", name="Allow").focus()
    # News about the same request leaves it focused.
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'worker','Note Fresh')", task, time.time())
    page.locator("#log blockquote", has_text="Fresh").wait_for()
    assert page.evaluate("document.activeElement.textContent") == "Allow"
    tossup.sql("UPDATE permissions SET decision='deny' WHERE id=?", first)
    ask(tossup, task, bash("two"))
    page.locator(".code", has_text="two").wait_for()
    assert tossup.focused() == "details"
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    assert decisions(tossup) == ["deny", None]


def test_answering_moves_focus_to_the_next_request(tossup):
    task, = tossup.add("Working", "One")
    for command in ("one", "two"):
        ask(tossup, task, bash(command))
    page = tossup.open()
    page.locator("#waiting .card").click()
    page.get_by_role("button", name="Allow").focus()
    page.keyboard.press("Enter")
    page.locator(".code", has_text="two").wait_for()
    assert tossup.focused() == "details"
    assert decisions(tossup) == ["allow", None]


def test_a_double_click_answers_one_request(tossup):
    task, = tossup.add("Working", "One")
    for command in ("one", "two"):
        ask(tossup, task, bash(command))
    page = tossup.open()
    page.locator("#waiting .card").click()
    box = page.get_by_role("button", name="Allow").bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 15)
    page.mouse.down()
    page.mouse.up()
    page.locator(".code", has_text="two").wait_for()
    page.mouse.down(click_count=2)
    page.mouse.up(click_count=2)
    page.wait_for_timeout(300)
    assert decisions(tossup) == ["allow", None]
    # A deliberate press still counts.
    page.get_by_role("button", name="Allow").click()
    page.locator("#task").wait_for(state="hidden")
    assert decisions(tossup) == ["allow", "allow"]


def test_a_press_held_while_the_request_changes_answers_what_was_shown(tossup):
    task, = tossup.add("Working", "One")
    first = ask(tossup, task, bash("one"))
    page = tossup.open()
    page.locator("#waiting .card").click()
    allow = page.get_by_role("button", name="Allow")
    allow.wait_for()
    delay(page, "History", 1)
    tossup.sql("UPDATE permissions SET decision='deny' WHERE id=?", first)
    ask(tossup, task, bash("two"))
    # The refresh has seen the new request and waits for its history.
    box = allow.bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 15)
    page.wait_for_function("held")
    page.mouse.down()
    page.wait_for_timeout(1500)
    assert page.locator(".code").inner_text() == "one"
    page.mouse.up()
    page.locator(".code", has_text="two").wait_for()
    assert decisions(tossup) == ["deny", None]


@pytest.mark.parametrize("change", ["tip='second'", "started"])
def test_a_merge_question_closes_when_the_work_changes(tossup, change):
    task, = tossup.add("Review", "One")
    tossup.sql("UPDATE tasks SET tip='first' WHERE id=?", task)
    page = tossup.open()
    page.locator("#waiting .card").click()
    page.get_by_role("button", name="Merge…").click()
    page.locator("#yes").focus()
    if change == "started":
        # It was sent back and submitted again between two looks.
        tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'factory','Started')", task, time.time())
    else:
        tossup.sql(f"UPDATE tasks SET {change} WHERE id=?", task)
    page.locator(".decision").wait_for(state="hidden")
    assert tossup.focused() == "details" and page.get_by_role("button", name="Merge…").is_visible()


def test_stop_names_the_worker_it_was_pressed_for(tossup):
    task, = tossup.add("Working", "One")
    tossup.sql("UPDATE tasks SET run='first' WHERE id=?", task)
    page = tossup.open()
    page.locator("#toggle").click()
    page.locator("#running .card").click()
    stop = page.locator(".bar .danger")
    stop.click()
    assert stop.inner_text() == "Stop agent?"
    tossup.sql("UPDATE tasks SET run='second' WHERE id=?", task)
    page.wait_for_function("document.activeElement.id === 'details'")
    assert stop.inner_text() == "Stop…"
    page.wait_for_timeout(600)
    stop.click()
    page.wait_for_timeout(600)
    with page.expect_request(lambda request: '"op":"Stop"' in (request.post_data or "")) as sent:
        stop.click()
    assert json.loads(sent.value.post_data) == {"op": "Stop", "task": task, "run": "second"}


def test_a_codex_change_is_shown_in_full(tossup):
    task, = tossup.add("Working", "One")
    ids = {"threadId": "thread", "turnId": "turn", "itemId": "item", "startedAtMs": 1789000000000}
    diff = "@@ -1 +1 @@\n-**old** <b>text</b>\n+  # new"
    request = {"method": "item/fileChange/requestApproval", "details": {**ids, "reason": "Needs **write** access", "grantRoot": None},
               "item": {"changes": [
                   {"path": "C:\\Work\\_a_.py", "kind": {"type": "update", "move_path": None}, "diff": diff},
                   {"path": "C:\\Work\\new.txt", "kind": {"type": "add"}, "diff": "hello\n"}]}}
    ask(tossup, task, request)
    tossup.sql("INSERT INTO history(task,at,author,body) VALUES(?,?,'operator',?)", task, time.time(), "allow " + json.dumps(request))
    page = tossup.open(width=390)
    page.locator("#waiting .card").click()
    page.locator(".code").first.wait_for()
    assert page.locator(".request").inner_text() == "Needs **write** access"
    shown = page.locator(".columns section").evaluate_all("all => all.map(part => [...part.children].map(node => node.textContent))")
    assert shown == [["Tool", "File Change"], ["Changed file", "C:\\Work\\_a_.py"], ["Changes", diff],
                     ["New file", "C:\\Work\\new.txt"], ["Contents", "hello\n"]]
    assert page.locator(".columns.ask b, .columns.ask strong").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.locator("#log blockquote").evaluate("quote => quote.textContent") == (
        "Needs **write** access\nFile Change\nChanged file: C:\\Work\\_a_.py\nChanges:\n" + diff + "\nNew file: C:\\Work\\new.txt\nContents:\nhello\n")


def test_what_is_typed_during_a_slow_save_is_kept(tossup):
    task, = tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#description").fill("First")
    delay(page, "Edit", .8)
    page.get_by_role("button", name="Save", exact=True).click()
    page.locator("#description").click()
    page.keyboard.press("End")
    page.keyboard.type(" and second")
    page.wait_for_function("document.querySelector('#log')?.textContent.includes('You edited the task')")
    assert tossup.sql("SELECT brief FROM tasks WHERE id=?", task) == [("First",)]
    # The editor stays, with the later words still to be saved, and still typing where it was.
    page.keyboard.type("!")
    assert page.locator("#description").input_value() == "First and second!"
    page.reload()
    page.locator("#description").wait_for()
    assert page.locator("#description").input_value() == "First and second!" and page.locator(".body .quote").count() == 0
    page.get_by_role("button", name="Save", exact=True).click()
    page.locator("#task").wait_for(state="hidden")
    assert tossup.sql("SELECT brief FROM tasks WHERE id=?", task) == [("First and second!",)]
    assert page.evaluate("Object.keys(sessionStorage)") == []


@pytest.mark.parametrize("refused", [False, True])
def test_a_new_task_waits_while_it_is_added(tossup, refused):
    page = tossup.open()
    page.get_by_role("button", name="New task").click()
    page.locator("#title").fill("One")
    page.locator("#description").fill("- First")
    if refused:
        tossup.sql("UPDATE projects SET archived=1")
    delay(page, "Add", .8)
    page.locator("#description").focus()
    page.get_by_role("button", name="Add to Backlog").dispatch_event("click")
    page.keyboard.type("lost")
    page.keyboard.press("Enter")
    assert page.locator("#description").input_value() == "- First"
    if refused:
        page.locator(".next-step .error").wait_for()
        page.keyboard.type("!")
        assert page.locator("#description").input_value() == "- First!"
        return
    page.locator("#task").wait_for(state="hidden")
    assert tossup.sql("SELECT title,brief FROM tasks") == [("One", "- First")]
    page.get_by_role("button", name="New task").click()
    assert page.locator("#title").input_value() == "" and page.locator("#description").input_value() == ""


@pytest.mark.parametrize("noticed", [True, False])
def test_an_edit_made_elsewhere_is_not_replaced_unseen(tossup, noticed):
    task, = tossup.add("Backlog", "One")
    # Tossup keeps line endings that a text box would change.
    tossup.sql("UPDATE tasks SET brief='Old\r\nwords' WHERE id=?", task)
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#title").fill("Mine")
    page.locator("#description").fill("My words")
    theirs = page.locator(".body .quote", has_text="Description saved elsewhere")
    if not noticed:  # Saved elsewhere just before this board looks again.
        page.route("**/api*", lambda route: route.abort() if route.request.method == "GET" else route.continue_())
        page.get_by_role("button", name="Offline").wait_for()
    tossup.sql("UPDATE tasks SET brief='Their **words**\r\nhere' WHERE id=?", task)
    if noticed:
        theirs.wait_for()
    page.get_by_role("button", name="Save", exact=True).click()
    error = page.locator(".bar .error", has_text="This task was edited elsewhere. Your draft is kept.")
    error.wait_for()
    assert tossup.sql("SELECT title,brief FROM tasks") == [("One", "Their **words**\r\nhere")]
    page.unroute("**/api*")
    # Their version is shown with the draft. Saving again replaces it knowingly.
    theirs.wait_for()
    page.wait_for_timeout(300)
    assert error.is_visible() or not noticed
    assert theirs.locator("strong").inner_text() == "words" and page.locator(".body .quote").count() == 1
    assert page.locator("#title").input_value() == "Mine" and page.locator("#description").input_value() == "My words"
    save = page.get_by_role("button", name="Save", exact=True)
    save.click()
    if not noticed:  # That refusal came without their words, so it takes one more.
        error.wait_for()
        page.wait_for_timeout(300)
        save.click()
    page.locator("#task").wait_for(state="hidden")
    assert tossup.sql("SELECT title,brief FROM tasks") == [("Mine", "My words")]


def test_a_refused_save_still_says_why_after_the_page_catches_up(tossup):
    task, = tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    page.locator("#title").fill("Mine")

    def meanwhile(route):
        if route.request.method == "POST" and '"op":"Edit"' in route.request.post_data:
            tossup.sql("UPDATE tasks SET brief='Theirs' WHERE id=?", task)
        route.continue_()

    page.route("**/api*", meanwhile)
    page.get_by_role("button", name="Save", exact=True).click()
    page.wait_for_function("document.querySelector('#description').value === 'Theirs'")
    page.wait_for_timeout(300)
    assert page.locator(".bar .error").inner_text() == "This task was edited elsewhere. Your draft is kept."
    # Their description is on screen, so saving again keeps it with this title.
    page.unroute("**/api*")
    page.get_by_role("button", name="Save", exact=True).click()
    page.locator("#task").wait_for(state="hidden")
    assert tossup.sql("SELECT title,brief FROM tasks") == [("Mine", "Theirs")]


def test_an_archived_project_takes_nothing_into_its_queue(tossup):
    tossup.add("Backlog", "One")
    page = tossup.open()
    page.locator("#cards .card").click()
    add = page.get_by_role("button", name="Add to queue")
    assert add.is_enabled()
    tossup.sql("UPDATE projects SET archived=1")
    page.get_by_text("Restore this project").wait_for()
    assert add.is_disabled()
    page.locator("#description").fill("Changed")
    assert page.get_by_role("button", name="Save and add to queue").is_disabled()
    assert page.get_by_role("button", name="Save", exact=True).is_enabled()
    tossup.sql("UPDATE projects SET archived=0")
    page.get_by_text("Restore this project").wait_for(state="hidden")
    assert page.get_by_role("button", name="Save and add to queue").is_enabled()


@pytest.mark.parametrize("width", [390, 1000, 1001])
def test_tab_goes_past_the_page_behind_the_queue(tossup, width):
    tossup.add("Backlog", "One", "Two")
    tossup.add("Ready", "Next", "Last")
    page = tossup.open(width=width)
    page.locator("#toggle").click()
    page.wait_for_timeout(400)
    where = lambda: page.evaluate("document.activeElement.closest('header, main, #queue')?.id || document.activeElement.closest('header, main')?.localName")
    page.keyboard.press("Tab")
    assert where() == ("queue" if width <= 1000 else "main")
    if width > 1000:
        return
    page.keyboard.press("Shift+Tab")
    assert tossup.focused() == "toggle"
    for _ in range(2):
        page.keyboard.press("Tab")
    assert where() == "queue"
    # What shows of the page still takes the pointer, and all of it does once the queue is closed.
    page.locator("#cards .card").first.click(position={"x": 5, "y": 40})
    page.locator("#title").wait_for()
    page.keyboard.press("Tab")
    assert where() == "main"


def test_an_old_shortcut_finds_its_project(tossup):
    tossup.sql("INSERT INTO projects(name,root,archived) VALUES('Attic','gone',1)")
    tossup.add("Backlog", "One")
    tossup.page.goto(tossup.url.replace("?project=Pier", ""))
    tossup.page.locator("#cards .card").wait_for()
    assert "project=Pier" in tossup.page.url
