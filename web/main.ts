import { type Attachment, type Board, type Entry, type Permission, type Tab, type Task, tabs, placeOf, waitingOrder,
  waitingKind, moved, projectColor, report, submittedReport, elapsed, cardText, explain, historyItems, historyTime } from "./board";
import { carousel } from "./carousel";
import { button, byId, el } from "./dom";
import { CardDrag, type Drop } from "./drag";
import { type Clip, recordings, releaseRecordings } from "./recordings";

const cards = byId("cards"), panel = byId("task"), nav = byId("tabs"), needs = byId("needs");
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
let shownWaiting: string[] = [];
let refused: { task: number; text: string } | null = null;
// Unsaved words, by field. They stay until they are saved or sent, through a reload too.
const draftKey = (field: string) => "tossup-draft:" + project + ":" + field;
const drafts = {
  get: (field: string) => sessionStorage.getItem(draftKey(field)),
  has: (field: string) => drafts.get(field) !== null,
  set: (field: string, text: string) => sessionStorage.setItem(draftKey(field), text),
  delete: (field: string) => sessionStorage.removeItem(draftKey(field)),
};
const drag = new CardDrag(() => tab === "Backlog" && !viewing ? [next, cards] : [next], lifted, dropped);

/** The page has nothing to show without a board, so the reason takes its place. An open task stays in
 * the browser's history and opens again with the board. */
function unavailable(text: string) {
  clearTask();
  viewing = board = null;
  signature = "";
  setQueue(false);
  drawConnection();
  needs.hidden = panel.hidden = true;
  cards.hidden = false;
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

// A refresh replaces the cards, so it waits while one is pressed, dragged or being saved.
let pressed = false;
window.addEventListener("pointerdown", event => {
  pressed = event.button === 0 && !!(event.target as Element).closest?.("button");
}, true);
for (const type of ["pointerup", "pointercancel", "blur"]) window.addEventListener(type, () => { pressed = false; }, true);
const busy = () => pressed || saving || drag.active;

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
  const first = !board, latest = JSON.stringify(data);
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

/** Send one change. A refusal is reported to `failed`, which shows it where the change was made. */
async function change(op: string, args: object, done: (result: any) => void, failed: (text: string) => void) {
  if (saving) return;
  failed("");
  saving = true;
  document.body.classList.add("saving");
  let result: any, problem = "";
  try {
    result = await api(op, args);
  } catch (error) {
    problem = (error as Error).message;
  }
  saving = false;
  document.body.classList.remove("saving");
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

  const focused = document.activeElement as HTMLElement;
  const focusedIn = focused?.dataset.task && focused.parentElement;
  running.hidden = !now.length;
  running.lastElementChild!.replaceChildren(...now.map(runningCard));
  byId("upcoming").classList.toggle("idle", !after.length);
  byId("empty").hidden = !!(now.length || after.length);
  next.replaceChildren(...after.map((task, i) => taskCard(task, i, next)));

  cards.hidden = !!viewing;
  panel.hidden = !viewing;
  drawWaiting(tasks);
  if (!viewing) {
    cards.className = "grid";
    cards.dataset.column = tab;
    cards.setAttribute("aria-label", tab);
    cards.replaceChildren(...at(tab).map((task, i) => tab === "Backlog" ? taskCard(task, i, cards) : doneCard(task)));
  }
  if (focusedIn) focusCard(focused.dataset.task!, focusedIn);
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
  const problem = refused?.task === task.id ? refused.text : "";
  const feedback = report(task);
  const text = problem || cardText(task.stage === "Backlog" && feedback || task.brief).trim();
  if (text) node.append(el("span", text, "excerpt" + (problem ? " error" : feedback && task.stage === "Backlog" ? " feedback" : "")));
  drag.attach(node, task.id, task.stage, index);
  node.onkeydown = event => {
    const across = getComputedStyle(list).gridTemplateColumns.split(" ").length;
    const step = ({ ArrowUp: -across, ArrowDown: across, ArrowLeft: -1, ArrowRight: 1 } as Record<string, number>)[event.key];
    if (!event.altKey || !step) return;
    event.preventDefault();
    if (index + step >= 0 && index + step < list.children.length) {
      place({ id: task.id, from: task.stage, fromIndex: index, to: task.stage, index: index + step });
    }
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

function doneCard(task: Task) {
  const node = cardFor(task, "done");
  node.append(el("span", task.title, "name"));
  return node;
}

function place(drop: Drop) {
  if (!board || saving) return;
  const from = board.tasks;
  refused = null;
  board = { ...board, tasks: moved(from, drop.id, drop.to as Task["stage"], drop.index) };
  signature = "";
  render();
  void change(drop.from === drop.to ? "Place" : drop.to,
    { task: drop.id, project_index: drop.index, expected_stage: drop.from }, () => {}, text => {
      if (!text) return;
      refused = { task: drop.id, text };
      board = { ...board!, tasks: from };
      render();
    });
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
const SEE_IT_LAND = 450;  // How long a queue opened for a drag stays after a drop in it, in ms.

function setQueue(open: boolean) {
  clearTimeout(putAway);
  lent = false;
  if (!open && queue.contains(document.activeElement)) toggle.focus({ preventScroll: true });
  document.body.classList.toggle("queueing", open);
  toggle.setAttribute("aria-expanded", String(open));
  queue.inert = !open;
}

const queueOpen = () => document.body.classList.contains("queueing");

toggle.onclick = () => {
  if (!saving) setQueue(!queueOpen());
};

function lifted() {
  clearTimeout(putAway);
  // On a phone it would hide the Backlog the card may be moving within.
  if (queueOpen() || phone.matches) return;
  setQueue(true);
  lent = true;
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
  if (!viewing) returnY = window.scrollY;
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

const editable = (task: Task) => task.stage === "Backlog" || task.stage === "Ready";

async function loadTask(id: number) {
  const task = board?.tasks.find(t => t.id === id);
  if (saving || !viewing || viewing === "new" || viewing.id !== id) return;
  // Keep unsaved edits on screen if a worker takes the task meanwhile. Saving then explains why it cannot.
  const unsaved = drafts.has(id + ":title") || drafts.has(id + ":brief");
  if (viewedSignature && unsaved && editable(viewing) && !(task && editable(task))) return;
  if (!task) return closeTask();
  // Reordering other tasks also moves this one. That changes nothing on its page.
  const key = JSON.stringify({ ...task, place: 0 });
  if (viewedSignature === key) return;
  const seq = ++loadId;
  let entries: Entry[];
  try {
    entries = await api("History", { task: id });
  } catch (error) {
    if (seq === loadId && !viewedSignature) panel.replaceChildren(el("p", (error as Error).message, "error"));
    return;
  }
  if (seq !== loadId || viewedId() !== id) return;
  const before = viewing as Task;
  const first = !viewedSignature;
  if (task.stage !== before.stage || task.tip !== before.tip ||
      task.permissions[0]?.id !== before.permissions[0]?.id) decision = null;
  viewing = task;
  viewedSignature = key;
  if (editable(task)) drawEditor(task, entries);
  else drawTask(task, entries);
  if (first && !panel.contains(document.activeElement)) panel.focus({ preventScroll: true });
}

function draw(content: Node[], actions: HTMLElement) {
  const active = document.activeElement as HTMLTextAreaElement | null;
  const focus = panel.contains(active) && active!.id;
  const caret = focus ? [active!.selectionStart, active!.selectionEnd] : [];
  const body = el("div", "", "body");
  body.append(...content);
  actions.hidden = !!decision;
  panel.replaceChildren(body, ...(actions.childElementCount ? [actions] : []), ...(decision ? [decision] : []));
  if (!focus) return;
  const again = document.getElementById(focus) as HTMLTextAreaElement | null;
  again?.focus({ preventScroll: true });
  if (caret[0] != null) again?.setSelectionRange?.(caret[0], caret[1]);
}

/** Put a refusal beside the buttons that caused it. */
function refuse(text: string) {
  const bar = panel.querySelector<HTMLElement>(".bar:not([hidden])");
  bar?.querySelector(".error")?.remove();
  if (!text) return;
  const error = el("p", text, "error");
  error.setAttribute("role", "alert");
  const question = bar?.querySelector(".question");
  if (question) question.after(error);
  else bar?.querySelector("button:not(.danger)")?.before(error);
}

function actionBar(...buttons: HTMLElement[]) {
  const bar = el("div", "", "bar");
  // Named by place, so focus survives a redraw.
  buttons.forEach((item, i) => item.id = "action-" + i);
  bar.append(...buttons);
  return bar;
}

/** Ask in place of the page's buttons. */
function ask(question: string, action: string, accept: (value: string) => void,
             options: { danger?: boolean; input?: string; files?: string[] } = {}) {
  const { danger = false, input = "", files } = options;
  const form = el("form", "", "bar decision");
  const about = el("div");
  about.append(el("h2", question, "question"));
  if (files) about.append(el("p", files.join("\n"), "files"));
  const no = button("Cancel", "", cancelDecision), yes = el("button", action, danger ? "destructive" : "primary");
  no.id = "no";
  yes.id = "yes";
  let words: HTMLTextAreaElement | undefined;
  if (input) {
    words = textArea("reason", input);
    words.setAttribute("aria-label", question);
    const check = () => yes.disabled = !words!.value.trim();
    words.addEventListener("input", check);
    check();
    about.append(words);
  }
  const buttons = el("div", "", "buttons");
  buttons.append(no, yes);
  form.append(about, buttons);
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
  const input = el("textarea");
  input.id = id;
  keepDraft(input, key, stored);
  return input;
}

function keepDraft(input: HTMLInputElement | HTMLTextAreaElement, key: string, stored: string) {
  input.value = drafts.get(key) ?? stored;
  input.addEventListener("input", () => {
    if (input.value === stored) drafts.delete(key);
    else drafts.set(key, input.value);
  });
}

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
  const brief = textArea("description", keys[1], task?.brief);
  brief.maxLength = 20000;

  function send(op: string) {
    const fields = { title: title.value.trim(), brief: brief.value };
    void change(op, task ? { task: id, expected_stage: task.stage, ...fields } : { ...fields, project }, () => {
      keys.forEach(key => drafts.delete(key));
      tab = task && tab === "Done" ? "Done" : "Backlog";
      closeTask();
    }, refuse);
  }

  const queued = task?.stage === "Ready";
  const target = queued ? "Backlog" : "Ready";
  const save = button(task ? "Save" : "Add to Backlog", queued || !task ? "primary" : "", () => send(task ? "Edit" : "Add"));
  const move = button("", queued ? "" : "primary", () => send(target));
  const check = () => {
    const changed = keys.some(key => drafts.has(key));
    save.disabled = !changed || !title.value.trim();
    move.disabled = !title.value.trim();
    move.textContent = queued ? changed ? "Save and move to Backlog" : "Move to Backlog"
      : changed ? "Save and add to queue" : "Add to queue";
  };
  title.addEventListener("input", check);
  brief.addEventListener("input", check);
  title.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) event.preventDefault(); };
  check();

  const buttons: HTMLElement[] = [];
  if (task?.tree && !queued) buttons.push(button("Discard…", "danger", () => discard(task)));
  if (task && !task.tree) {
    buttons.push(button("Delete…", "danger", () => ask("Delete this task?", "Delete task",
      () => void change("Delete", { task: id, expected_stage: task.stage }, closeTask, refuse), { danger: true })));
  }
  if (!task) buttons.push(save);
  else buttons.push(...(queued ? [move, save] : [save, move]));

  const content: Node[] = [field("Title", title), field("Description", brief)];
  const feedback = task ? report(task) : "";
  if (feedback && task!.stage === "Backlog") content.unshift(section("Agent feedback", feedback));
  if (entries.length) content.push(historySection(entries));
  draw(content, actionBar(...buttons));
  if (!task) title.focus({ preventScroll: true });
}

function discard(task: Task) {
  function submit(confirmed?: string[]) {
    void change("Discard", { task: task.id, confirmed, expected_stage: task.stage }, (files: string[] | null) => {
      if (files) ask("Delete these files too?", "Delete files", () => submit(files), { danger: true, files });
      else closeTask();
    }, refuse);
  }
  ask("Discard this task and delete its worktree folder?", "Discard task", () => submit(), { danger: true });
}

function section(heading: string, text: string) {
  const box = el("section");
  box.append(el("h3", heading), el("p", text));
  return box;
}

function fileLink(id: number, name: string) {
  const link = button(name, "file", () => {
    link.nextElementSibling?.matches(".error") && link.nextElementSibling.remove();
    api("Open", { id }).catch(error => link.after(el("p", error.message, "error")));
  });
  return link;
}

function historySection(entries: Entry[]) {
  const box = el("section", "", "history");
  box.append(el("h3", "History"));
  const today = new Date();
  let day = today.toDateString(), minute = -1;
  let group: HTMLElement | undefined;
  for (const { entry, label, message } of historyItems(entries)) {
    const date = new Date(entry.at * 1000);
    if (day !== date.toDateString()) {
      day = date.toDateString();
      const heading = date.toLocaleDateString("en-US", {
        month: "short", day: "numeric", year: date.getFullYear() === today.getFullYear() ? undefined : "numeric",
      });
      box.append(el("div", heading, "day"));
    }
    if (!group || minute !== Math.floor(entry.at / 60)) {
      minute = Math.floor(entry.at / 60);
      const row = el("div", "", "moment");
      const when = el("time", historyTime(date));
      when.dateTime = date.toISOString();
      group = el("div");
      row.append(when, group);
      box.append(row);
    }
    if (entry.author === "attachment") {
      group.append(fileLink(entry.id, JSON.parse(entry.body).name));
    } else if (entry.permission) {
      const info = explain(entry.permission);
      group.append(el("p", "You " + message.toLowerCase() + " — " + info.summary, "event"));
      if (info.details) group.append(el("p", info.details));
      if (info.explanation) group.append(section("Agent explanation", info.explanation));
      if (info.denial) group.append(section("Your reason", info.denial));
    } else if (label) {
      group.append(section(label, message));
    } else {
      group.append(el("p", message, "event"));
    }
  }
  return box;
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
  const content: Node[] = [el("h2", task.title)];
  const main: Node[] = [], actions: HTMLElement[] = [];
  const act = (op: string, args: object, done = closeTask, key = "") => void change(op, args, () => {
    drafts.delete(key);
    done();
  }, refuse);
  const resume = (key: string) => (text: string) => act("Resume", { task: id, text, expected_stage: stage }, closeTask, key);

  if (task.run) {
    actions.push(button(permission ? "Stop agent…" : "Stop…", "danger", () =>
      ask("Stop this agent?", "Stop agent", () => act("Stop", { task: id }), { danger: true })));
  } else if (stage === "Review" || stage === "Stuck" || (stage === "Done" && task.tree)) {
    actions.push(button("Discard…", "danger", () => discard(task)));
  }

  if (permission) {
    content.push(...permissionView(task, permission, actions, act));
  } else if (stage === "Needs you" || stage === "Stuck") {
    const question = stage === "Needs you", key = id + ":reply";
    const words = textArea("reply", key);
    const send = button(question ? "Reply" : "Send back", "primary", () => resume(key)(words.value.trim()));
    const check = () => send.disabled = !words.value.trim();
    words.addEventListener("input", check);
    check();
    main.push(section(question ? "Question" : "Stuck", report(task)), field(question ? "Your answer" : "Instructions", words));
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
  if (submitted) main.push(section("Report", submitted));
  const aside: Node[] = [], clips: Clip[] = [];
  if (task.brief && !permission) aside.push(section("Description", task.brief));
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
  if (entries.length) content.push(historySection(entries));
  draw(content, actionBar(...actions));
}

function permissionView(task: Task, permission: Permission, actions: HTMLElement[],
                        act: (op: string, args: object, done?: () => void, key?: string) => void) {
  const info = explain(permission), key = "deny:" + permission.id;
  const answer = (decision: string, reason = "") => act("Answer", { i: permission.id, decision, reason }, () => {
    if (task.permissions.length === 1) closeTask();
  }, key);
  const left: Node[] = [];
  if (info.insisted) {
    if (info.denial) left.push(section("You denied this", info.denial));
    left.push(section("The agent’s explanation", info.explanation));
    actions.push(button("Deny for good…", "", () => ask("Deny for good", "Deny for good",
      value => answer("deny", value), { danger: true, input: key })));
  } else {
    const why = textArea("denial", key);
    left.push(field("Reason for denial", why));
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
  return [el("p", info.summary, "request"), ...columns("ask", left, right)];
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
