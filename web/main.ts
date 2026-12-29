import { type Attachment, type Board, type Entry, type Permission, type Section, type Tab, type Task, tabs, placeOf, sectioned, waitingOrder,
  waitingKind, moved, projectColor, report, stuckReason, backlogProblem, wasStopped, submittedReport, elapsed, cardText, explain, historyItems, finishedGroups, wokeAt } from "./board";
import { carousel } from "./carousel";
import { button, byId, el } from "./dom";
import { CardDrag, type Drop } from "./drag";
import { editor, formatted, releaseEditors } from "./markdown";
import { type Clip, recordings, releaseRecordings } from "./recordings";

const list = byId("list"), cards = byId("cards"), newSection = byId<HTMLFormElement>("new-section"), panel = byId("task"), nav = byId("tabs"), needs = byId("needs");
const waitingRow = byId("waiting"), queue = byId("queue"), running = byId("running"), next = byId("next");
const toggle = byId<HTMLButtonElement>("toggle"), create = byId<HTMLButtonElement>("new-task");

const tokenKey = "tossup-board-token";
if (location.hash.length > 1) {
  localStorage.setItem(tokenKey, location.hash.slice(1));
  history.replaceState(null, "", location.pathname + location.search);
}
history.scrollRestoration = "manual";
const token = localStorage.getItem(tokenKey);
let project = new URLSearchParams(location.search).get("project");
let board: Board | null = null;
let tab: Tab = "Backlog";
let viewing: Task | "new" | null = null;
let connected = false, saving = false, expired = !token;
let revision = 0, signature = "", viewedSignature = "";
let returnY = 0;
const FINISHED_STEP = 40;
let finishedShown = FINISHED_STEP;
let shownWaiting: string[] = [];
let refused: { key: string; text: string } | null = null;  // Shown on the card or divider with that key.
// Unsaved words, by field. They stay until they are saved or sent, through a reload too.
const draftKey = (field: string) => "tossup-draft:" + project + ":" + field;
const drafts = {
  get: (field: string) => sessionStorage.getItem(draftKey(field)),
  has: (field: string) => drafts.get(field) !== null,
  set: (field: string, text: string) => sessionStorage.setItem(draftKey(field), text),
  delete: (field: string) => {
    sessionStorage.removeItem(draftKey(field));
    sessionStorage.removeItem(draftKey(field + ":from"));
  },
};
const backlogLists = () => tab === "Backlog" && !viewing ? [...cards.querySelectorAll<HTMLElement>(".grid")] : [];
const drag = new CardDrag(() => [next, ...backlogLists()], lifted, carried, dropped);

/** The page has nothing to show without a board, so the reason takes its place. An open task stays in
 * the browser's history and opens again with the board. */
function unavailable(text: string) {
  clearTask();
  viewing = board = null;
  signature = "";
  setQueue(false);
  drawConnection();
  needs.hidden = panel.hidden = true;
  list.hidden = false;
  list.classList.remove("dated");
  newSection.hidden = true;
  cards.className = "empty";
  cards.replaceChildren(el("p", text));
}

async function api(op = "", args: object = {}) {
  if (expired || !token) throw Error("Open the board from the Tossup tray.");
  const url = project ? "/api?project=" + encodeURIComponent(project) : "/api";
  const result = await fetch(url, {
    method: op ? "POST" : "GET", cache: "no-store",
    headers: { "x-tossup": token, "content-type": "application/json" },
    body: op ? JSON.stringify({ op, ...args }) : undefined,
  }).catch(() => {
    connected = false;
    throw Error("Not connected");
  });
  connected = true;
  if (result.status === 403) {
    expired = true;
    if (localStorage.getItem(tokenKey) === token) localStorage.removeItem(tokenKey);
    unavailable("Open the board again from the Tossup tray.");
  }
  if (!result.ok) throw Error(await result.json().catch(() => "Tossup had a problem."));
  return op === "Preview" ? result.blob() : result.json();
}

// A refresh replaces the cards, so it waits while one is pressed, dragged or being saved, or a section renamed.
let pressed = false;
window.addEventListener("pointerdown", event => {
  pressed = event.button === 0 && !!(event.target as Element).closest?.("button");
}, true);
for (const type of ["pointerup", "pointercancel"]) window.addEventListener(type, () => { pressed = false; }, true);
window.addEventListener("blur", () => { pressed = false; });  // Not captured, because a press also blurs what had focus.
// A refresh can put another button under a pointer at rest. A click counts only if it began on this one.
let held: Element | null = null, clicked: Element | null = null;
const buttonAt = (event: Event) => (event.target as Element).closest?.("button") ?? null;
window.addEventListener("pointerdown", event => { held = buttonAt(event); }, true);
window.addEventListener("click", event => {
  const node = buttonAt(event);
  const moved = event.detail > 0 && held && !held.isConnected || event.detail > 1 && node !== clicked;
  held = null;
  if (event.detail < 2) clicked = node;
  if (!moved) return;
  event.preventDefault();
  event.stopPropagation();
}, true);
const renaming = () => {
  const name = document.activeElement;
  return name instanceof HTMLInputElement && !!name.closest("#cards .divider") && name.value !== name.defaultValue;
};
const busy = () => pressed || saving || drag.active || renaming();

async function refresh() {
  if (expired || busy()) return;
  const seq = ++revision, returning = !connected;
  let data: Board;
  try {
    // Old shortcuts have no project. Resolve one board and give it its own URL.
    if (!project) {
      const { projects } = await api();
      if (seq !== revision) return;
      project = projects.find((p: Board["project"]) => !p.archived)?.name ?? projects[0]?.name;
      if (!project) throw Error("Register a project in the Tossup tray.");
      history.replaceState(null, "", "/?project=" + encodeURIComponent(project!));
    }
    data = await api();
  } catch (error) {
    // Without a connection the board stays on screen. A refusal means there is no board.
    if (seq === revision && !expired && (connected || !board)) unavailable((error as Error).message);
    return;
  } finally {
    drawConnection();
  }
  if (seq !== revision || busy()) return;
  const first = !board, latest = JSON.stringify(data) + new Date().toDateString();  // At midnight, today becomes yesterday.
  if (latest !== signature) {
    // The refresh right after a refused move keeps the reason on its card. Later news replaces it.
    if (signature || returning) refused = null;
    board = data;
    render();
    signature = latest;
  }
  if (first) followHistory();
  if (viewing && viewing !== "new") await loadTask(viewing.id);
}

function drawConnection() {
  const offline = !connected && !!board;
  toggle.disabled = !board;
  create.disabled = !connected || !board || !!board.project.archived;
  create.classList.toggle("offline", offline);
  create.querySelector("span")!.textContent = offline ? "Offline" : "New task";
}

async function listen() {
  while (!expired) {
    await refresh().catch(console.error);
    await new Promise(resolve => setTimeout(resolve, 1500));
  }
}

/** Send one change. A refusal is reported to `failed`, which shows it where the change was made.
 *  Editing a task sends what was `expected` there, and takes more typing meanwhile. Other words are sent
 *  once, so the page waits with them. */
async function change(op: string, args: object, done: (result: any) => void, failed: (text: string) => void) {
  if (saving) return;
  failed("");
  saving = true;
  document.body.classList.add("saving");
  const focused = document.activeElement as HTMLElement | null;
  panel.inert = !("expected" in args);
  let result: any, problem = "";
  try {
    result = await api(op, args);
  } catch (error) {
    problem = (error as Error).message;
  }
  saving = false;
  document.body.classList.remove("saving");
  if (panel.inert) {
    panel.inert = false;
    if (panel.contains(focused)) focused!.focus({ preventScroll: true });
  }
  if (expired) return;
  if (problem) failed(problem);
  else done(result);
  await refresh();
}

// ---- The board

function select(name: Tab) {
  if (saving) return;
  const same = tab === name && !!viewing;
  tab = name;
  if (viewing) closeTask();
  if (same) return;
  render();
  window.scrollTo(0, 0);
}

for (const name of tabs) {
  const item = button("", "", () => select(name));
  const label = el("span", name);
  label.dataset.label = name;
  item.append(label, el("i"));
  nav.append(item);
}

function setCount(parent: Element, count: number) {
  parent.querySelector("i")!.textContent = count ? String(count) : "";
}

function render() {
  if (!board) return;
  const { tasks } = board;
  drawConnection();
  document.documentElement.className = projectColor(board.project.name);
  byId("project").textContent = board.project.name;
  document.title = board.project.name + " — Tossup";
  const at = (place: string) => tasks.filter(t => placeOf(t) === place);
  const now = at("Now"), after = at("Next");
  tabs.forEach((name, i) => {
    setCount(nav.children[i], at(name).length);
    nav.children[i].setAttribute("aria-pressed", String(!viewing && name === tab));
  });
  setCount(toggle, now.length + after.length);
  setCount(byId("edge"), now.length + after.length);

  const focused = document.activeElement as HTMLElement;
  const focusedIn = focused?.dataset.task && focused.closest<HTMLElement>("#cards, #waiting, #running, #next");
  const focusedSection = focused?.closest<HTMLElement>("#cards .divider")?.dataset.section;
  running.hidden = !now.length;
  running.lastElementChild!.replaceChildren(...now.map(runningCard));
  byId("upcoming").classList.toggle("idle", !after.length);
  byId("empty").hidden = !!(now.length || after.length);
  byId("paused").hidden = !board.paused;
  next.replaceChildren(...after.map((task, i) => taskCard(task, i, next)));

  list.hidden = !!viewing;
  newSection.hidden = tab !== "Backlog" || !board.sections;
  list.classList.toggle("dated", tab === "Done");
  panel.hidden = !viewing;
  drawWaiting(tasks);
  if (!viewing) {
    cards.className = "";
    cards.setAttribute("aria-label", tab);
    if (tab === "Backlog") {
      cards.replaceChildren(...sectioned(board).flatMap(({ section, tasks }) => {
        const grid = el("div", "", "grid");
        grid.dataset.column = "Backlog";
        grid.dataset.section = String(section?.id ?? "");
        grid.append(...tasks.map((task, i) => taskCard(task, i, grid)));
        return section ? [divider(section), grid] : [grid];
      }));
    } else {
      cards.replaceChildren(timeline(at(tab)));
    }
  }
  if (focusedIn) focusCard(focused.dataset.task!, focusedIn);
  if (focusedSection) cards.querySelector<HTMLElement>(`.divider[data-section="${focusedSection}"] input`)?.focus({ preventScroll: true });
}

function focusCard(id: string | number, within: ParentNode = document) {
  within.querySelector<HTMLElement>('[data-task="' + id + '"]')?.focus({ preventScroll: true });
}

function cardFor(task: Task, cls: string) {
  const node = button("", "card " + cls, () => openTask(task));
  node.dataset.task = String(task.id);
  return node;
}

function nameAndNumber(task: Task) {
  const line = el("span", "", "line");
  line.append(el("span", task.title, "name"), el("span", String(task.id), "number"));
  return line;
}

function taskCard(task: Task, index: number, list: HTMLElement) {
  const node = cardFor(task, "full");
  node.append(nameAndNumber(task));
  const problem = refused?.key === "task " + task.id ? refused.text : "";
  const feedback = report(task);
  const text = problem || cardText(task.stage === "Backlog" && feedback || task.brief).trim();
  if (text) node.append(el("span", text, "excerpt" + (problem ? " error" : feedback && task.stage === "Backlog" ? " feedback" : "")));
  drag.attach(node, task.id, task.stage, index);
  node.onkeydown = event => {
    const across = getComputedStyle(list).gridTemplateColumns.split(" ").length;
    const step = ({ ArrowUp: -across, ArrowDown: across, ArrowLeft: -1, ArrowRight: 1 } as Record<string, number>)[event.key];
    if (!event.altKey || !step) return;
    event.preventDefault();
    const lists = list === next ? [next] : backlogLists();
    const inside = index + step >= 0 && index + step < list.children.length;
    // Past its ends, on to the section above or below.
    const target = inside ? list : lists[lists.indexOf(list) + Math.sign(step)];
    if (!target) return;
    place({ id: task.id, from: task.stage, to: task.stage, section: target === next ? undefined : Number(target.dataset.section) || null,
            index: inside ? index + step : step < 0 ? target.children.length : 0 });
  };
  return node;
}

function runningCard(task: Task) {
  const node = cardFor(task, "now");
  const state = el("span", "", "line");
  state.append(el("span", task.stage, "state"), el("span", String(task.id), "number"));
  const time = el("span", elapsed(task), "elapsed");
  time.dataset.elapsed = String(task.id);
  node.append(state, el("span", task.title, "name"), time);
  return node;
}

/** Finished tasks by date, as far back as asked for. */
function timeline(tasks: Task[]) {
  const box = el("div", "", "timeline");
  let left = finishedShown;
  for (const group of finishedGroups(tasks)) {
    if (left <= 0) break;
    const part = el("section"), rows = el("div");
    for (const { task, when } of group.tasks.slice(0, left)) {
      const row = button("", "finished", () => openTask(task));
      row.dataset.task = String(task.id);
      row.append(el("time", when), el("span", task.title, "name"), el("span", String(task.id), "number"));
      rows.append(row);
    }
    left -= group.tasks.length;
    part.append(el("h3", group.label), rows);
    box.append(part);
  }
  if (tasks.length > finishedShown) {
    const more = button("Show more", "", () => {
      const shown = finishedShown;
      finishedShown += FINISHED_STEP;
      render();
      cards.querySelectorAll<HTMLElement>(".finished")[shown]?.focus({ preventScroll: true });
    });
    more.id = "show-more";
    box.append(more);
  }
  return box;
}

function place(drop: Drop) {
  if (!board || saving) return;
  const from = board.tasks;
  refused = null;
  board = { ...board, tasks: moved(from, drop.id, drop.to as Task["stage"], drop.index, drop.section) };
  signature = "";
  render();
  void change(drop.from === drop.to ? "Place" : drop.to,
    { task: drop.id, project_index: drop.index, section: drop.section, expected_stage: drop.from },
    files => files && stay("Open this task and choose Move to Backlog. It has files to confirm first."), stay);
  function stay(text: string) {
    if (!text) return;
    refused = { key: "task " + drop.id, text };
    board = { ...board!, tasks: from };
    render();
  }
}

// ---- Sections

function changeSection(key: string, op: string, args: object, done = () => {}) {
  refused = null;
  void change(op, args, () => {
    done();
    signature = "";
  }, text => {
    newSection.querySelector(".error")?.remove();
    if (!text) return;
    if (key === "new") {
      newSection.append(el("p", text, "error"));
      return;
    }
    refused = { key, text };
    render();
  });
}

/** A section's name between two lines. It is renamed in place. */
function divider({ id, name }: Section) {
  const node = el("form", "", "divider"), middle = el("span"), input = el("input"), key = "section " + id;
  node.dataset.section = String(id);
  input.defaultValue = name;
  input.maxLength = 80;
  input.autocomplete = "off";
  input.setAttribute("aria-label", "Section name");
  const remove = button("", "", () => changeSection(key, "RemoveSection", { section: id }));
  remove.innerHTML = '<svg viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18"/></svg>';
  remove.setAttribute("aria-label", "Remove section " + name);
  // Keeps the name focused, so pressing this does not first save an edit to it.
  remove.onpointerdown = event => event.preventDefault();
  middle.append(input, remove);
  node.append(middle);
  if (refused?.key === key) node.append(el("p", refused.text, "error"));
  node.onsubmit = event => {
    event.preventDefault();
    input.blur();
  };
  input.onkeydown = event => {
    if (event.key !== "Escape") return;
    event.stopPropagation();
    input.value = name;
    input.blur();
  };
  input.onblur = () => {
    const text = input.value.trim();
    if (!input.isConnected) return;
    if (text && text !== name) changeSection(key, "RenameSection", { section: id, name: text });
    else input.value = name;
  };
  return node;
}

{
  const input = newSection.querySelector("input")!;
  newSection.onsubmit = event => {
    event.preventDefault();
    const name = input.value.trim();
    if (name) changeSection("new", "AddSection", { project, name }, () => {
      // The next one may already be typed.
      if (input.value.trim() === name) input.value = "";
    });
  };
  input.onkeydown = event => {
    if (event.key !== "Escape") return;
    event.stopPropagation();
    input.value = "";
    input.blur();
  };
}

// ---- Needs you

const drawnWaiting = carousel(waitingRow, needs.querySelector(".arrows")!);

function drawWaiting(tasks: Task[]) {
  const waiting = waitingOrder(tasks, shownWaiting);
  shownWaiting = waiting.map(item => item.key);
  needs.hidden = !!viewing || !waiting.length;
  setCount(needs, waiting.length);
  waitingRow.replaceChildren(...waiting.map(({ task }) => {
    const node = cardFor(task, "waiting");
    const kind = waitingKind(task);
    node.append(el("span", kind, kind === "Stuck" ? "kind stuck" : "kind"), el("span", task.title, "name"));
    return node;
  }));
  drawnWaiting();
}

// ---- Queue

let lent = false, putAway = 0;
const queueCovers = matchMedia("(max-width: 1000px)");  // As in board.css. On a narrow page it hides the task.
const phone = matchMedia("(max-width: 620px)");  // As in board.css.
const EDGE_WIDTH = 72;  // As in board.css: how much of the queue shows while a card is dragged.
const PULL_AWAY = 40;  // How far a card leaves the open queue before it slides back to its edge.
const SEE_IT_LAND = 450;  // How long a queue opened for a drag stays after a drop in it, in ms.

function setQueue(open: boolean) {
  clearTimeout(putAway);
  lent = false;
  document.body.classList.remove("peeking");
  if (!open && queue.contains(document.activeElement)) toggle.focus({ preventScroll: true });
  slideQueue(open);
}

function slideQueue(open: boolean) {
  document.body.classList.toggle("queueing", open);
  toggle.setAttribute("aria-expanded", String(open));
  queue.inert = !open;
}

const queueOpen = () => document.body.classList.contains("queueing");

// Tab goes past the page while the queue covers it. The pointer still reaches what shows of it.
window.addEventListener("keydown", event => {
  if (event.key !== "Tab" || !queueOpen() || !queueCovers.matches) return;
  const main = document.querySelector("main")!;
  main.inert = true;
  setTimeout(() => { main.inert = false; });
}, true);

toggle.onclick = () => {
  if (!saving) setQueue(!queueOpen());
};

function lifted() {
  clearTimeout(putAway);
  // On a phone it would hide the Backlog the card may be moving within.
  if (queueOpen() || phone.matches) return;
  // Its edge shows, and it opens when the card is carried there.
  document.body.classList.add("peeking");
  lent = true;
}

function carried(x: number) {
  if (!lent) return;
  const right = queue.offsetLeft + queue.offsetWidth;
  if (!queueOpen() && x >= right - EDGE_WIDTH) slideQueue(true);
  else if (queueOpen() && x < queue.offsetLeft - PULL_AWAY) {
    slideQueue(false);
    drag.settle();
  }
}

function dropped(drop: Drop | null) {
  if (lent) putAway = window.setTimeout(() => setQueue(false), drop?.to === "Ready" ? SEE_IT_LAND : 0);
  if (drop) place(drop);
  else render();
}

// ---- Task page

let loadId = 0;
let decision: HTMLFormElement | null = null;
let asked = "";  // The button that opened it.
const viewedId = () => viewing === "new" ? 0 : viewing?.id;

function openTask(task: Task | "new", push = true) {
  if (saving) return;
  if (!viewing) {
    returnY = window.scrollY;
    // The task hides the window's scrollbar. Keep its width, so nothing shifts.
    const root = document.documentElement;
    root.style.setProperty("--scrollbar", window.innerWidth - root.clientWidth + "px");
  }
  clearTask();
  refused = null;
  viewing = task;
  if (lent || queueCovers.matches) setQueue(false);
  const state = { task: viewedId() };
  if (push) {
    if (history.state?.task != null) history.replaceState(state, "");
    else history.pushState(state, "");
  }
  render();
  window.scrollTo(0, 0);
  if (task === "new") drawEditor(null, []);
  else void loadTask(task.id);
}

function clearTask() {
  ++loadId;
  decision = null;
  viewedSignature = "";
  panel.replaceChildren();
  releaseEditors();
  releaseRecordings();
}

function closeTask() {
  if (!viewing) return;
  const id = viewedId()!;
  clearTask();
  viewing = null;
  if (history.state?.task != null) history.back();
  render();
  window.scrollTo(0, returnY);
  if (id) focusCard(id);
  else create.focus({ preventScroll: true });
  // Its card may be gone, or in the closed queue.
  if (document.activeElement === document.body) nav.querySelector<HTMLElement>("[aria-pressed=true]")?.focus({ preventScroll: true });
}

/** Match the page to the browser's history entry, after Back, Forward or a reload. */
function followHistory() {
  const id = history.state?.task;
  if (id === viewedId() || !board) return;
  if (id == null) return closeTask();
  const task = id === 0 ? "new" : board.tasks.find(t => t.id === id);
  if (task) openTask(task, false);
}
window.addEventListener("popstate", followHistory);

create.onclick = () => openTask("new");

document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || event.isComposing || event.repeat || saving) return;
  if (decision) cancelDecision();
  else if (queueOpen()) setQueue(false);
  else if (viewing) closeTask();
  else return;
  event.preventDefault();
});

/** What the page's buttons act on. Once it changes, none of them may stay focused or half confirmed. */
const subject = ({ permissions, stage, run, started, tip }: Task) => JSON.stringify([permissions[0]?.id, stage, run, started, tip]);
const editable = (task: Task) => task.stage === "Backlog" || task.stage === "Ready";

async function loadTask(id: number) {
  const task = board?.tasks.find(t => t.id === id);
  if (saving || !viewing || viewing === "new" || viewing.id !== id) return;
  // Keep unsaved edits on screen if a worker takes the task meanwhile. Saving then explains why it cannot.
  const unsaved = drafts.has(id + ":title") || drafts.has(id + ":brief");
  if (viewedSignature && unsaved && editable(viewing) && !(task && editable(task))) return;
  if (!task) return closeTask();
  // Reordering other tasks also moves this one. That changes nothing on its page.
  const key = JSON.stringify({ ...task, place: 0, archived: board!.project.archived });
  if (viewedSignature === key) return;
  const seq = ++loadId;
  let entries: Entry[];
  try {
    entries = await api("History", { task: id });
  } catch (error) {
    if (seq === loadId && !viewedSignature) draw([el("p", (error as Error).message, "error")], actionBar());
    return;
  }
  if (seq !== loadId || viewedId() !== id || busy()) return;  // The next refresh draws it.
  const before = viewing as Task;
  const first = !viewedSignature;
  if (subject(task) !== subject(before)) {
    decision = null;
    const active = document.activeElement;
    if (panel.contains(active) && !active!.matches("#title, #description")) document.getElementById("details")?.focus({ preventScroll: true });
  }
  viewing = task;
  viewedSignature = key;
  if (editable(task)) drawEditor(task, entries);
  else drawTask(task, entries);
  if (first && !panel.contains(document.activeElement)) document.getElementById("details")?.focus({ preventScroll: true });
}
// What scrolls stays clear of the task's name, which can take several lines.
const nameSize = new ResizeObserver(([name]) => {
  panel.style.setProperty("--top", (name.target as HTMLElement).offsetHeight + "px");
});

function draw(content: Node[], actions: HTMLElement, entries: Entry[] = []) {
  const active = document.activeElement as HTMLTextAreaElement | null;
  const focused = panel.contains(active), focus = focused && active!.id;
  const caret = focus ? [active!.selectionStart, active!.selectionEnd] : [];
  const body = el("div", "", "body");
  body.id = "details";
  body.tabIndex = -1;  // Focused, so the keyboard scrolls it.
  body.append(...content);
  const page = el("div", "", "page");
  page.append(body, ...(entries.length ? [historySection(entries)] : []));
  actions.hidden = !!decision;
  // The log counts its scrolling from the latest entry, so staying there needs nothing. Further back, stay with what is on screen.
  const old = document.getElementById("log"), back = old?.scrollTop ?? 0, height = old?.scrollHeight ?? 0;
  const scrolled = [".page", ".body"].map(part => panel.querySelector(part)?.scrollTop ?? 0);
  panel.replaceChildren(page, ...(actions.childElementCount ? [actions] : []), ...(decision ? [decision] : []));
  releaseEditors();
  const log = document.getElementById("log");
  if (log && back < -2) log.scrollTop = back - (log.scrollHeight - height);
  const name = body.querySelector(".top");
  nameSize.disconnect();
  if (name) nameSize.observe(name);
  panel.style.setProperty("--top", (name?.clientHeight ?? 0) + "px");
  [page.scrollTop, body.scrollTop] = scrolled;
  if (!focused) return;
  const again = focus ? document.getElementById(focus) as HTMLTextAreaElement | null : null;
  (again ?? body).focus({ preventScroll: true });
  if (caret[0] != null) again?.setSelectionRange?.(caret[0], caret[1]);
}

/** Put a refusal beside the button that caused it: in the bar, unless `place` says otherwise. */
function refuse(text: string, place: Element | null = panel.querySelector(".bar:not([hidden])")) {
  panel.querySelectorAll(".bar .error, .next-step .error").forEach(error => error.remove());
  if (!text || !place) return;
  const error = el("p", text, "error");
  error.setAttribute("role", "alert");
  const question = place.querySelector(".question"), after = place.querySelector(":scope > :not(.danger)");
  if (question) question.after(error);
  else place.insertBefore(error, after);
}

function actionBar(...buttons: HTMLElement[]) {
  const bar = el("div", "", "bar");
  // Named by what it does, so focus survives a redraw on the same action only.
  buttons.forEach(item => item.id ||= "action-" + item.textContent);
  const others = buttons.filter(item => !item.classList.contains("danger"));
  bar.append(...buttons.filter(item => item.classList.contains("danger")));
  if (others.length) {
    const group = el("div", "", "buttons");
    group.append(...others);
    bar.append(group);
  }
  return bar;
}

/** A bar that says something, or takes words, beside the buttons that act on it. */
function decisionBar(bar: HTMLElement, heading: string, parts: (Node | string)[], buttons: HTMLElement[]) {
  bar.className = "bar decision";
  buttons.forEach(item => item.id ||= "action-" + item.textContent);
  const about = el("div"), group = el("div", "", "buttons");
  about.append(el("h2", heading, "question"), ...parts);
  group.append(...buttons);
  bar.append(about, group);
  return bar;
}

/** Ask in place of the page's buttons. */
function ask(question: string, action: string, accept: (value: string) => void,
             options: { danger?: boolean; input?: string; files?: string[] } = {}) {
  const { danger = false, input = "", files } = options;
  const form = el("form"), parts: Node[] = [];
  if (files) parts.push(el("p", files.join("\n"), "files"));
  const no = button("Cancel", "", cancelDecision), yes = el("button", action, danger ? "destructive" : "primary");
  no.id = "no";
  yes.id = "yes";
  let words: HTMLTextAreaElement | undefined;
  if (input) {
    const { box, input: field } = textArea("reason", input);
    words = field;
    words.setAttribute("aria-label", question);
    const check = () => yes.disabled = !words!.value.trim();
    words.addEventListener("input", check);
    check();
    parts.push(box);
  }
  decisionBar(form, question, parts, [no, yes]);
  form.onsubmit = event => {
    event.preventDefault();
    if (!saving) accept(words?.value.trim() ?? "");
  };
  if (!decision) asked = document.activeElement?.id ?? "";
  decision?.remove();
  decision = form;
  panel.querySelector<HTMLElement>(".bar")!.hidden = true;
  panel.append(form);
  (words ?? no).focus({ preventScroll: true });
}

/** The first press turns the button into its own confirmation, such as "Delete task 31?".
 *  Escape or leaving it turns it back. */
function confirmButton(label: string, verb: string, what: string, accept: () => void) {
  const node = button(label, "danger", () => {});
  const reset = () => {
    node.classList.remove("destructive");
    node.textContent = label;
  };
  node.onclick = event => {
    if (event.detail > 1) return;  // A double-click is one press.
    if (node.classList.contains("destructive")) {
      reset();
      return accept();
    }
    node.classList.add("destructive");
    node.replaceChildren(verb, el("span", " " + what), "?");
    node.focus();
  };
  node.onblur = reset;
  node.onkeydown = event => {
    if (event.key === "Enter" && event.repeat) event.preventDefault();
    if (event.key !== "Escape" || !node.classList.contains("destructive")) return;
    event.stopPropagation();
    reset();
  };
  return node;
}

function cancelDecision() {
  if (saving) return;
  decision?.remove();
  decision = null;
  const bar = panel.querySelector<HTMLElement>(".bar");
  if (!bar) return;
  bar.hidden = false;
  (document.getElementById(asked) ?? bar.querySelector("button"))?.focus({ preventScroll: true });
}

function textArea(id: string, key: string, stored = "") {
  const { box, input, redraw } = editor(id);
  keepDraft(input, key, stored);
  redraw();
  return { box, input };
}

function keepDraft(input: HTMLInputElement | HTMLTextAreaElement, key: string, stored: string) {
  if (drafts.get(key) === stored) drafts.delete(key);
  input.value = drafts.get(key) ?? stored;
  input.addEventListener("input", () => {
    if (input.value === stored) return drafts.delete(key);
    if (!drafts.has(key)) drafts.set(key + ":from", stored);
    drafts.set(key, input.value);
  });
}

/** The saved text a draft was written over, exactly as Tossup sent it. It differs from `stored` after an edit elsewhere. */
const writtenOver = (key: string, stored: string) => drafts.has(key) ? drafts.get(key + ":from") ?? stored : stored;

function field(label: string, input: HTMLElement) {
  const node = el("label", label);
  node.append(input);
  return node;
}

function drawEditor(task: Task | null, entries: Entry[]) {
  const id = task?.id ?? 0;
  const keys = [id + ":title", id + ":brief"];
  const title = el("input");
  title.id = "title";
  title.maxLength = 200;
  title.autocomplete = "off";
  keepDraft(title, keys[0], task?.title ?? "");
  const { box, input: brief } = textArea("description", keys[1], task?.brief);
  brief.maxLength = 20000;

  function send(op: string, confirmed?: string[]) {
    const fields = { title: title.value.trim(), brief: brief.value };
    const sent = [title.value, brief.value], saved = [fields.title, fields.brief];
    let added = false, problem = "", answered = false;
    const say = (text: string) => refuse(text, op === "Edit" || queued ? undefined : panel.querySelector(".next-step"));
    void change(task ? op : "Add", task ? { task: id, expected_stage: task.stage, expected: { title: writtenOver(keys[0], task.title), brief: writtenOver(keys[1], task.brief) }, ...fields, ...(confirmed && { confirmed }) }
      : { ...fields, project, ...(op === "Ready" && { queue: true }) }, (files: string[] | null) => {
      if (files) return askFiles(files, () => send(op, files));
      const later = [title.value, brief.value];
      keys.forEach((key, i) => {
        drafts.delete(key);
        if (later[i] === sent[i]) return;
        drafts.set(key + ":from", saved[i]);
        drafts.set(key, later[i]);
      });
      if (keys.some(key => drafts.has(key))) return;  // Typed while it was saved, so not saved yet.
      tab = task && tab === "Done" ? "Done" : "Backlog";
      closeTask();
      added = !task && op === "Ready";
      if (added) setQueue(true);
    }, text => {
      answered = connected;
      say(problem = text);
    }).then(() => {
      if (problem && viewedId() === id) {
        // The refresh may have redrawn the page with what caused the refusal.
        if (!panel.querySelector(".error")) say(problem);
        // Told so, and shown what was saved elsewhere, the operator may save over it.
        if (task && answered) [(viewing as Task).title, (viewing as Task).brief].forEach((stored, i) => {
          if (drafts.has(keys[i])) drafts.set(keys[i] + ":from", stored);
        });
      }
      // It joins the end of the queue, which the refresh has now drawn.
      if (added) [...queue.querySelectorAll("#next .card")].at(-1)?.scrollIntoView({ block: "nearest" });
    });
  }

  const archived = !!board?.project.archived;
  const queued = task?.stage === "Ready", next = el("div", "", "next-step");
  const target = queued ? "Backlog" : "Ready";
  const save = button(task ? "Save" : "Add to Backlog", queued ? "primary" : "", () => send(task ? "Edit" : "Add"));
  const move = button("", queued ? "" : "primary", () => send(target));
  const check = () => {
    const changed = keys.some(key => drafts.has(key));
    save.disabled = !changed || !title.value.trim();
    move.disabled = !title.value.trim() || !queued && archived;
    if (!queued) move.textContent = task && changed ? "Save and add to queue" : "Add to queue";
    else move.replaceChildren(...backlogLabel(changed));
  };
  title.addEventListener("input", check);
  brief.addEventListener("input", check);
  title.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) event.preventDefault(); };
  check();

  move.id = "next-step";

  const buttons: HTMLElement[] = [];
  if (task?.tree && !queued) buttons.push(discardButton(task));
  if (task && !task.tree) {
    buttons.push(confirmButton("Delete…", "Delete", "task " + id, () => void change("Delete", { task: id, expected_stage: task.stage }, closeTask, refuse)));
  }
  if (task) buttons.push(...(queued ? [move, save] : [save]));

  const content: Node[] = [field("Title", title), field("Description", box)];
  if (task && writtenOver(keys[1], task.brief) !== task.brief) content.unshift(quote("Description saved elsewhere", task.brief || "(empty)"));
  if (task && writtenOver(keys[0], task.title) !== task.title) content.unshift(quote("Title saved elsewhere", new Text(task.title)));
  if (!queued) {
    // The next thing to press after writing the description.
    if (!task) next.append(save);
    next.append(move);
    if (archived) next.append(el("p", "Restore this project in the tray to add tasks to its queue.", "archived"));
    content.push(next);
  }
  const feedback = task ? report(task) : "";
  if (feedback && task!.stage === "Backlog") content.unshift(quote("Agent feedback", feedback));
  const bar = actionBar(...buttons);
  if (task) bar.append(el("span", "Task " + task.id, "task-number"));
  draw(content, bar, entries);
  if (!task) title.focus({ preventScroll: true });
}

/** Discard and Move to Backlog remove the worktree. Files that Git ignores there are confirmed first. */
function removeWorktree(op: "Discard" | "Backlog", task: Task, confirmed?: string[]) {
  void change(op, { task: task.id, confirmed, expected_stage: task.stage }, (files: string[] | null) => {
    if (files) return askFiles(files, () => removeWorktree(op, task, files));
    for (const words of [":reply", ":return"]) drafts.delete(task.id + words);
    closeTask();
  }, refuse);
}

function askFiles(files: string[], accept: () => void) {
  ask("Delete these files too?", "Delete files", accept, { danger: true, files });
}

function discardButton(task: Task) {
  return confirmButton("Discard…", "Discard", "task " + task.id, () => removeWorktree("Discard", task));
}

function backlogLabel(changed = false) {
  return [changed ? el("span", "Save and ") : "", el("b", changed ? "move" : "Move"), el("span", " to Backlog")];
}

function section(heading: string, text: string) {
  const box = el("section");
  box.append(el("h3", heading), el("p", text));
  return box;
}

/** Someone's words, in a bubble. In a task's history the operator's are on the right. */
function quote(heading: string, text: string | Node, mine = false) {
  const box = el("section", "", mine ? "quote mine" : "quote");
  const words = el("blockquote");
  words.append(typeof text === "string" ? formatted(text) : text);
  box.append(el("h3", heading), words);
  return box;
}

/** What the agent of a stuck task asked before something went wrong. */
const askedFirst = (task: Task) => task.report?.startsWith("Needs you ") ? report(task) : "";

/** What the agent asked, or its reason for giving the task back and what keeps it out of the Backlog. */
function questionText(task: Task): string {
  const problem = backlogProblem(task);
  return [report(task), problem && "Tossup could not move this task to the Backlog. " + problem].filter(Boolean).join("\n\n")
    || "The agent finished without a question or a report. Its last messages are in the history.";
}

/** Why a stuck task needs the operator, and what to do about it. */
function stuckText(task: Task): string {
  const stopped = wasStopped(task), held = task.held ?? [];
  const parts = [stuckReason(task), askedFirst(task) ? "" : report(task)];
  if (stopped) parts.unshift("You stopped the agent." + (task.tree ? " Its work so far is kept." : ""));
  if (held.length) parts.push(held.join(", ") + (held.length > 1 ? " are" : " is") + " still reserved. Check the app, then choose Recover in the Tossup tray menu.");
  return parts.filter(Boolean).join("\n") || "The agent gave no reason. Its last messages are in the history.";
}

function fileLink(id: number, name: string) {
  const link = button(name, "file", () => {
    link.nextElementSibling?.matches(".error") && link.nextElementSibling.remove();
    api("Open", { id }).catch(error => link.after(el("p", error.message, "error")));
  });
  return link;
}

/** A task's history, in its own scrolling column. It opens at the latest entry. */
function historySection(entries: Entry[]) {
  const log = el("section", "", "history"), talk = el("div");
  log.id = "log";
  log.tabIndex = 0;
  log.setAttribute("role", "log");
  log.setAttribute("aria-label", "History");
  log.append(talk);
  let before: number | undefined;
  for (const { entry, label, message, mine } of historyItems(entries)) {
    const woke = wokeAt(entry.at, before);
    before = entry.at;
    if (woke) talk.append(el("time", woke, "day"));
    if (entry.author === "attachment") {
      talk.append(fileLink(entry.id, JSON.parse(entry.body).name));
    } else if (entry.permission) {
      const info = explain(entry.permission);
      // Exactly as asked, because that is what was answered.
      talk.append(quote("Permission request", new Text([info.summary, info.details].filter(Boolean).join("\n"))));
      if (info.explanation) talk.append(quote("Agent explanation", info.explanation));
      talk.append(el("p", "You " + message.toLowerCase() + " this", "event"));
      if (info.denial) talk.append(quote("Your reason", info.denial, true));
    } else {
      talk.append(label ? quote(label, message, mine) : el("p", message, "event"));
    }
  }
  return log;
}

/** Two columns, or one when there is nothing for the second. */
function columns(cls: string, left: Node[], right: Node[]) {
  if (!left.length && !right.length) return [];
  const box = el("div", "", "columns " + (left.length && right.length ? cls : "single"));
  for (const side of [left, right]) {
    if (!side.length) continue;
    const column = el("div");
    column.append(...side);
    box.append(column);
  }
  return [box];
}

function drawTask(task: Task, entries: Entry[]) {
  const { id, stage } = task;
  const permission = task.permissions[0];
  const top = el("div", "", "line top");
  top.append(el("h2", task.title), el("span", String(id), "number"));
  const content: Node[] = [top];
  const main: Node[] = [], actions: HTMLElement[] = [];
  let reply: Reply | undefined;
  const act = (op: string, args: object, done = closeTask, key = "") => void change(op, args, () => {
    drafts.delete(key);
    done();
  }, refuse);
  const resume = (key: string) => (text: string) => act("Resume", { task: id, text, expected_stage: stage }, closeTask, key);

  if (task.run) {
    actions.push(confirmButton("Stop…", "Stop", "agent", () => act("Stop", { task: id, run: task.run })));
  } else if (stage === "Review" || stage === "Stuck" || (stage === "Done" && task.tree)) {
    actions.push(discardButton(task));
  }

  if (!task.run && ["Needs you", "Stuck", "Review"].includes(stage)) {
    const move = button("", "", () => removeWorktree("Backlog", task));
    move.append(...backlogLabel());
    actions.push(move);
  }

  if (permission) {
    const view = permissionView(task, permission, actions, act);
    content.push(...view.content);
    reply = view.reply;
  } else if (stage === "Needs you" || stage === "Stuck") {
    const question = stage === "Needs you", key = id + ":reply";
    const { box, input: words } = textArea("reply", key);
    const send = button(question ? "Reply" : "Add to queue", "primary", () => resume(key)(words.value.trim()));
    const check = () => send.disabled = question && !words.value.trim();
    words.addEventListener("input", check);
    check();
    main.push(question ? quote("Question", questionText(task))
      : quote(waitingKind(task), stuckText(task)));
    if (!question && askedFirst(task)) main.push(quote("Question", askedFirst(task)));
    reply = { heading: question ? "Your answer" : "Instructions (optional)", box, input: words };
    actions.push(send);
  } else if (stage === "Working" || stage === "Merging") {
    const time = el("p", workingState(task), "since");
    time.dataset.since = String(id);
    content.push(time);
  } else if (stage === "Review") {
    const key = id + ":return";
    actions.push(
      button("Send back…", "", () => ask("Send back with instructions", "Send back", resume(key), { input: key })),
      button("Merge…", "primary", () => ask("Merge this task?", "Merge",
        () => act("Merge", { task: id, expected_tip: task.tip }))),
    );
  }

  const submitted = stage === "Review" || stage === "Done" ? submittedReport(entries) : "";
  if (submitted) main.push(quote("Report", submitted));
  const aside: Node[] = [], clips: Clip[] = [];
  if (task.brief && !permission) aside.push(quote("Description", task.brief, task.creator !== "agent"));
  const files = el("section");
  for (const entry of [...entries].reverse()) {
    if (entry.author !== "attachment") continue;
    const file: Attachment = JSON.parse(entry.body);
    if (/\.(mp4|mov|webm)$/i.test(file.name)) clips.push({ ...file, id: entry.id });
    files.append(fileLink(entry.id, file.name));
  }
  if (files.childElementCount) {
    files.prepend(el("h3", "Attachments"));
    aside.push(files);
  }
  content.push(...(clips.length ? columns("watch", [...main, ...aside], [recordings(clips, id => api("Preview", { id }))]) : columns("read", main, aside)));
  reply?.input.setAttribute("aria-label", reply.heading);
  draw(content, reply ? decisionBar(el("div"), reply.heading, [reply.box], actions) : actionBar(...actions), entries);
}

/** Words that go with a task's buttons. */
type Reply = { heading: string; box: HTMLElement; input: HTMLTextAreaElement };

function permissionView(task: Task, permission: Permission, actions: HTMLElement[],
                        act: (op: string, args: object, done?: () => void, key?: string) => void) {
  const info = explain(permission), key = "deny:" + permission.id;
  const answer = (decision: string, reason = "") => act("Answer", { i: permission.id, decision, reason }, () => {
    if (task.permissions.length === 1) closeTask();
  }, key);
  const left: Node[] = [];
  let reply: Reply | undefined;
  if (info.insisted) {
    if (info.denial) left.push(quote("You denied this", info.denial, true));
    left.push(quote("The agent’s explanation", info.explanation));
    actions.push(button("Deny for good…", "", () => ask("Deny for good", "Deny for good",
      value => answer("deny", value), { danger: true, input: key })));
  } else {
    const { box, input: why } = textArea("denial", key);
    reply = { heading: "Reason for denial", box, input: why };
    const deny = button("Deny", "", () => answer("deny", why.value.trim()));
    const check = () => deny.disabled = !why.value.trim();
    why.addEventListener("input", check);
    check();
    actions.push(deny);
  }
  actions.push(button("Allow", "primary", () => answer("allow")));
  const right = info.parts.map(part => {
    const box = section(part.label, part.text);
    if (part.code) box.lastElementChild!.className = "code";
    return box;
  });
  return { content: [el("p", info.summary, "request"), ...columns("ask", left, right)], reply };
}

function workingState(task: Task) {
  const time = elapsed(task);
  return time ? task.stage + " for " + time.toLowerCase() : task.stage;
}

if (expired) unavailable("Open a project from the Tossup tray.");
else void listen();

window.addEventListener("hashchange", () => { if (location.hash.length > 1) location.reload(); });
window.addEventListener("storage", event => {
  if (event.key === tokenKey && event.newValue && event.newValue !== token) location.reload();
});
setInterval(() => {
  for (const node of document.querySelectorAll<HTMLElement>("[data-elapsed], [data-since]")) {
    const task = board?.tasks.find(t => String(t.id) === (node.dataset.elapsed ?? node.dataset.since));
    if (task) node.textContent = node.dataset.since ? workingState(task) : elapsed(task);
  }
}, 30000);
