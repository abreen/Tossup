import { clock } from "./board";
import { CardDrag, type Drop } from "./drag";
import { type Board, type Tab, type Task, type Entry, type Attachment, type Permission,
  tabs, tabOf, startTab, report, submittedReport, waiting, elapsed, cardText, explain,
  historyItems, historyTime, videoMark } from "./fresh";

function byId<T extends HTMLElement = HTMLElement>(id: string) {
  return document.getElementById(id) as T;
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, text = "", cls = "") {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  return node;
}

function button(text: string, cls: string, click: () => void) {
  const node = el("button", text, cls);
  node.type = "button";
  node.onclick = click;
  return node;
}

const cards = byId("cards"), panel = byId("task"), nav = byId("tabs");
const dialog = byId<HTMLDialogElement>("editor");
const edit = byId<HTMLFormElement>("edit"), decide = byId<HTMLFormElement>("decide");
const title = byId<HTMLInputElement>("title"), description = byId<HTMLTextAreaElement>("description");
const save = byId<HTMLButtonElement>("save"), move = byId<HTMLButtonElement>("move");
const remove = byId<HTMLButtonElement>("remove"), create = byId<HTMLButtonElement>("new-task");
const reason = byId<HTMLTextAreaElement>("reason"), yes = byId<HTMLButtonElement>("yes");

const tokenKey = "tossup-board-token";
if (location.hash.length > 1) {
  localStorage.setItem(tokenKey, location.hash.slice(1));
  history.replaceState(null, "", location.pathname + location.search);
}
const token = localStorage.getItem(tokenKey);
let project = new URLSearchParams(location.search).get("project");
let board: Board | null = null;
let tab: Tab = "Backlog";
let editing: Task | null = null;
let viewing: Task | null = null;
let connected = false, saving = false, expired = !token;
let revision = 0, signature = "", viewedSignature = "";
let returnY = 0;
const drag = new CardDrag(() => [cards], () => {}, dropped);

function errorNode() {
  const area = dialog.open ? (decide.hidden ? edit : decide) : viewing ? panel : null;
  return area?.querySelector<HTMLElement>(".error") ?? byId("status");
}

function fail(error: unknown) {
  errorNode().textContent = error instanceof Error ? error.message : String(error);
}

async function api(op = "", args: object = {}) {
  if (expired || !token) throw Error("Open the board from the Tossup tray.");
  const url = project ? "/api?project=" + encodeURIComponent(project) : "/api";
  const result = await fetch(url, {
    method: op ? "POST" : "GET", cache: "no-store",
    headers: { "x-tossup": token, "content-type": "application/json" },
    body: op ? JSON.stringify({ op, ...args }) : undefined,
  });
  if (result.status === 403) {
    expired = true;
    if (localStorage.getItem(tokenKey) === token) localStorage.removeItem(tokenKey);
    dialog.close();
    closeTask();
    cards.replaceChildren();
    nav.replaceChildren();
    board = null;
    byId("status").textContent = "Open the board again from the Tossup tray.";
  }
  if (!result.ok) throw Error(await result.json());
  return op === "Preview" ? result.blob() : result.json();
}

async function refresh() {
  if (expired || drag.active) return;
  const seq = ++revision;
  try {
    // Old shortcuts have no project. Resolve one board and give it its own URL.
    if (!project) {
      const { projects } = await api();
      if (seq !== revision) return;
      project = projects.find((p: Board["project"]) => !p.archived)?.name ?? projects[0]?.name;
      if (!project) throw Error("Register a project in the Tossup tray.");
      history.replaceState(null, "", "/?project=" + encodeURIComponent(project!));
    }
    const data: Board = await api();
    if (seq !== revision || drag.active) return;
    if (!connected) errorNode().textContent = "";
    connected = true;
    const next = JSON.stringify(data);
    if (next !== signature) {
      if (!board) tab = startTab(data.tasks);
      board = data;
      signature = next;
      render();
    }
    create.disabled = !!data.project.archived;
    if (viewing) await loadTask(viewing.id);
  } catch (error) {
    if (seq !== revision || expired) return;
    connected = false;
    create.disabled = true;
    fail(error instanceof TypeError ? "Not connected" : error);
  }
}

async function listen() {
  while (!expired) {
    await refresh();
    await new Promise(resolve => setTimeout(resolve, 1500));
  }
}

async function change(op: string, args: object, done: (result: any) => void) {
  if (saving) return;
  if (!connected) return fail("Not connected");
  errorNode().textContent = "";
  saving = true;
  document.body.classList.add("saving");
  try {
    const result = await api(op, args);
    if (viewing) dialog.close();
    done(result);
  } catch (error) {
    if (dialog.open && !decide.hidden && !reason.value) cancelDecision();
    if (!expired) fail(error);
  } finally {
    saving = false;
    document.body.classList.remove("saving");
    await refresh();
  }
}

function select(next: Tab) {
  if (saving) return;
  if (viewing) return leave(() => select(next));
  tab = next;
  byId("status").textContent = "";
  render();
  window.scrollTo(0, 0);
}

for (const name of tabs) {
  const item = button("", "", () => select(name));
  if (name === "Ready" || name === "Backlog") item.dataset.drop = name;
  item.append(el("span", name), el("span", "", "count"));
  nav.append(item);
}

function render() {
  if (!board) return;
  byId("project").textContent = board.project.name;
  document.title = board.project.name + " — Tossup";
  create.classList.toggle("primary", tab === "Backlog");
  const tasks = board.tasks;
  tabs.forEach((name, i) => {
    const count = tasks.filter(t => tabOf(t) === name).length;
    const item = nav.children[i];
    item.lastElementChild!.textContent = count ? String(count) : "";
    item.setAttribute("aria-pressed", String(name === tab));
  });
  cards.hidden = !!viewing;
  panel.hidden = !viewing;
  if (viewing) return;
  const focused = (document.activeElement as HTMLElement)?.dataset.task;
  const grid = tab === "Backlog" || tab === "Done" || tab === "Needs you";
  cards.className = (grid ? "grid " : "") + tab.split(" ")[0].toLowerCase();
  cards.dataset.column = tab;
  cards.setAttribute("aria-label", tab);
  const shown = tasks.filter(t => tabOf(t) === tab);
  cards.replaceChildren(...shown.map(card));
  if (focused) cards.querySelector<HTMLElement>('[data-task="' + focused + '"]')?.focus({ preventScroll: true });
}

function card(task: Task, index: number) {
  const editable = tab === "Backlog" || tab === "Ready";
  const node = button("", "card title " + tab.split(" ")[0].toLowerCase(),
    () => editable ? openEditor(task) : openTask(task));
  node.dataset.task = String(task.id);
  const name = el("span", cardText(task.title), "name");
  if (tab === "Needs you") {
    const { kind, text } = waiting(task);
    node.append(el("span", kind, kind === "Stuck" ? "danger" : "muted"), name);
    if (text) node.append(el("span", cardText(text), "excerpt"));
  } else if (tab === "Working") {
    const detail = el("span", "", "time");
    detail.append(el("span", task.stage, "muted"), el("span", elapsed(task)));
    node.append(name, detail);
  } else if (tab === "Backlog") {
    const heading = el("span");
    heading.append(el("span", String(task.id), "task-number"), name);
    node.append(heading);
    const excerpt = cardText(task.brief).trim();
    if (excerpt) node.append(el("span", excerpt, "backlog-excerpt"));
    const rejection = report(task);
    if (rejection) node.append(el("span", cardText(rejection), "rejection"));
  } else {
    if (tab === "Ready") node.append(el("span", String(index + 1), "position"));
    node.append(name);
  }
  if (editable) {
    drag.attach(node, task.id, tab, index);
    node.onkeydown = event => {
      const step = ({ ArrowUp: -1, ArrowDown: 1, ArrowLeft: -1, ArrowRight: 1 } as Record<string, number>)[event.key];
      if (!event.altKey || !step) return;
      event.preventDefault();
      if (index + step >= 0 && index + step < cards.children.length) place(task.id, index + step);
    };
  }
  return node;
}

function dropped(drop: Drop | null) {
  render();
  if (!drop) return;
  if (drop.from === drop.to) place(drop.id, drop.index);
  else void change(drop.to, { task: drop.id, expected_stage: drop.from }, () => { tab = drop.to as Tab; });
}

function place(task: number, index: number) {
  void change("Place", { task, project_index: index, expected_stage: tab }, () => {});
}

// Switch forms in place so a confirmation never covers another dialog.
let draftScroll = 0;
let draftFocus: HTMLElement | null = null;

function showForm(form: HTMLFormElement, label: string) {
  edit.hidden = form !== edit;
  decide.hidden = form !== decide;
  dialog.setAttribute("aria-label", label);
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}

function ask(heading: string, message: string, action: string, accept: (value: string) => void,
             dangerous = false, input = false) {
  byId("decision-title").textContent = heading;
  byId("message").textContent = message;
  reason.hidden = !input;
  reason.required = input;
  reason.value = "";
  yes.className = dangerous ? "destructive" : "primary";
  yes.textContent = action;
  yes.disabled = input;
  reason.oninput = () => yes.disabled = !reason.value.trim();
  decide.onsubmit = event => {
    event.preventDefault();
    if (!saving) accept(reason.value.trim());
  };
  decide.querySelector(".error")!.textContent = "";
  if (dialog.open && !edit.hidden) {
    draftScroll = dialog.scrollTop;
    draftFocus = document.activeElement as HTMLElement;
  }
  showForm(decide, heading);
  (input ? reason : byId("no")).focus();
}

function cancelDecision() {
  if (viewing) return dialog.close();
  showForm(edit, editing?.title ?? "New task");
  dialog.scrollTop = draftScroll;
  draftFocus?.focus({ preventScroll: true });
}

byId("no").onclick = () => { if (!saving) cancelDecision(); };
function dismissDialog(event: Event) {
  event.preventDefault();
  if (saving) return;
  if (decide.hidden) cancelEdit();
  else cancelDecision();
}
dialog.oncancel = dismissDialog;

function openEditor(task: Task | null) {
  if (saving) return;
  if (viewing) return leave(() => openEditor(task));
  editing = task;
  byId("editor-title").hidden = !!task;
  title.value = task?.title ?? "";
  description.value = task?.brief ?? "";
  byId("rejected").textContent = task ? report(task) : "";
  byId("edit-extra").replaceChildren(...(task ? [historySection(task)] : []));
  edit.querySelector(".error")!.textContent = "";
  remove.hidden = !task || (!!task.tree && task.stage === "Ready");
  remove.textContent = task?.tree ? "Discard…" : "Delete…";
  save.textContent = task ? "Save" : "Add to Backlog";
  save.classList.toggle("primary", !task);
  move.hidden = !task;
  move.textContent = task?.stage === "Ready" ? "Move to Backlog" : "Move to Ready";
  showForm(edit, task?.title ?? "New task");
  if (matchMedia("(pointer: fine)").matches) title.focus();
  else {
    title.setSelectionRange(0, 0);
    title.scrollLeft = 0;
  }
}

edit.onsubmit = event => {
  event.preventDefault();
  if (!title.value.trim()) return fail("Enter a title.");
  const task = editing;
  const fields = { title: title.value.trim(), brief: description.value };
  if (!task) return void change("Add", { ...fields, project }, () => {
    dialog.close();
    tab = "Backlog";
  });
  const target = task.stage === "Ready" ? "Backlog" : "Ready";
  const moving = (event as SubmitEvent).submitter === move;
  void change(moving ? target : "Edit", { task: task.id, expected_stage: task.stage, ...fields }, () => {
    dialog.close();
    if (moving) tab = target;
  });
};

function cancelEdit() {
  if (saving) return;
  if (title.value !== (editing?.title ?? "") || description.value !== (editing?.brief ?? "")) {
    ask("Close without saving?", "Your changes will be lost.", "Close without saving", () => dialog.close(), true);
  } else dialog.close();
}

byId("cancel").onclick = cancelEdit;
create.onclick = () => openEditor(null);
remove.onclick = () => {
  const task = editing!;
  if (task.tree) return discard(task);
  ask("Permanently delete “" + task.title + "”?", "", "Delete",
    () => void change("Delete", { task: task.id, expected_stage: task.stage }, () => dialog.close()), true);
};

function discard(task: Task) {
  function submit(confirmed?: string[]) {
    void change("Discard", { task: task.id, confirmed, expected_stage: task.stage }, (ignored: string[] | null) => {
      if (ignored) {
        ask("Delete the ignored files too?", "Discarding this task will permanently delete these items. Git has no copy of them.\n\n" +
          ignored.join("\n"), "Delete and discard", () => submit(ignored), true);
      } else if (dialog.open) dialog.close();
      else closeTask();
    });
  }
  ask("Discard “" + task.title + "”?", "This removes the task and its worktree. " +
    (task.stage === "Done" ? "The merge stays in place. " : "") + "The Git branch and its commits stay.",
    "Discard", () => submit(), true);
}

let loadId = 0;
const mediaURLs = new Map<number, string>();

function openTask(task: Task) {
  if (saving) return;
  viewing = task;
  returnY = window.scrollY;
  render();
  window.scrollTo(0, 0);
  void loadTask(task.id).catch(fail);
}

function closeTask() {
  if (!viewing) return;
  const id = viewing.id;
  ++loadId;
  viewing = null;
  viewedSignature = "";
  panel.replaceChildren();
  for (const url of mediaURLs.values()) URL.revokeObjectURL(url);
  mediaURLs.clear();
  render();
  window.scrollTo(0, returnY);
  cards.querySelector<HTMLElement>('[data-task="' + id + '"]')?.focus({ preventScroll: true });
}

function leave(then?: () => void) {
  if (saving) return;
  const close = () => { closeTask(); then?.(); };
  if ([...panel.querySelectorAll("textarea")].some(input => input.value.trim())) {
    ask("Close without sending?", "Your changes will be lost.", "Close without sending", () => {
      dialog.close();
      close();
    }, true);
  } else close();
}

document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || event.isComposing) return;
  event.preventDefault();
  if (event.repeat) return;
  if (dialog.open) dismissDialog(event);
  else if (viewing) leave();
});

async function loadTask(id: number) {
  const task = board?.tasks.find(t => t.id === id);
  if (!task || task.stage === "Backlog" || task.stage === "Ready") {
    dialog.close();
    closeTask();
    return;
  }
  const key = JSON.stringify(task);
  if (viewedSignature === key) return;
  const seq = ++loadId;
  const entries: Entry[] = await api("History", { task: id });
  if (seq !== loadId || viewing?.id !== id) return;
  const initial = !viewedSignature;
  if (!initial && dialog.open && !saving && (task.stage !== viewing.stage || task.tip !== viewing.tip ||
      task.permissions[0]?.id !== viewing.permissions[0]?.id)) dialog.close();
  viewing = task;
  viewedSignature = key;
  drawTask(task, entries);
  if (initial) panel.querySelector("button")?.focus({ preventScroll: true });
}

function section(heading: string, text: string) {
  const box = el("section");
  box.append(el("h3", heading), el("p", text));
  return box;
}

function inputArea(label: string, id: string, parent: HTMLElement) {
  const input = panel.querySelector<HTMLTextAreaElement>("#" + id) ?? el("textarea");
  input.id = id;
  input.rows = 4;
  const field = el("label", label);
  field.append(input);
  parent.append(field);
  return input;
}

function fileLink(id: number, name: string) {
  return button(name, "link file", () => { void api("Open", { id }).catch(fail); });
}

type Clip = Attachment & { id: number };

function recordings(clips: Clip[]) {
  const ids = clips.map(c => c.id).join(",");
  const existing = panel.querySelector<HTMLElement>(".recordings");
  if (existing?.dataset.ids === ids) return existing;
  const box = el("div", "", "recordings");
  box.dataset.ids = ids;
  const viewer = el("div", "", "viewer");
  const list = el("div", "", "clips");
  const video = el("video");
  video.controls = true;
  video.playsInline = true;
  video.preload = "metadata";
  box.append(viewer, list);

  let selected: Clip | undefined;
  let seek = 0;
  video.onloadedmetadata = () => { video.currentTime = seek; };
  async function selectClip(clip: Clip, seconds = 0) {
    seek = seconds;
    if (selected === clip) {
      if (video.readyState) video.currentTime = seconds;
      return;
    }
    selected = clip;
    video.pause();
    video.removeAttribute("src");
    video.load();
    video.setAttribute("aria-label", clip.name);
    viewer.replaceChildren(video, fileLink(clip.id, clip.name));
    for (const [i, group] of Array.from(list.children).entries()) {
      group.classList.toggle("selected", clips[i] === clip);
      group.firstElementChild!.setAttribute("aria-pressed", String(clips[i] === clip));
    }
    try {
      let url = mediaURLs.get(clip.id);
      if (!url) {
        const blob = await api("Preview", { id: clip.id });
        if (!box.isConnected || selected !== clip) return;
        url = URL.createObjectURL(blob);
        mediaURLs.set(clip.id, url);
      }
      video.src = url;
    } catch (error) {
      if (box.isConnected && selected === clip) {
        selected = undefined;
        fail(error);
      }
    }
  }

  for (const clip of clips) {
    const group = el("section", "", "clip");
    group.append(button(clip.name, "clip-name", () => void selectClip(clip)));
    for (const mark of clip.marks ?? []) {
      const cue = videoMark(mark);
      if (!cue) {
        group.append(el("p", mark));
        continue;
      }
      const row = button("", "mark", () => void selectClip(clip, cue.seconds));
      row.append(el("span", clock(cue.seconds)), el("span", cue.text));
      row.dataset.seconds = String(cue.seconds);
      group.append(row);
    }
    list.append(group);
  }
  video.ontimeupdate = () => {
    for (const mark of list.querySelectorAll<HTMLElement>(".mark")) {
      mark.classList.toggle("current", mark.parentElement!.classList.contains("selected")
        && Math.floor(video.currentTime) === Math.floor(Number(mark.dataset.seconds)));
    }
  };
  void selectClip(clips[0]);
  return box;
}

function evidence(entries: Entry[], content: HTMLElement, reportText: string) {
  const result = el("div", "", "result");
  if (reportText) result.append(section("Report", reportText));
  const files = el("section", "", "attachments");
  const clips: Clip[] = [];
  for (const entry of entries) {
    if (entry.author !== "attachment") continue;
    const file: Attachment = JSON.parse(entry.body);
    if (/\.(mp4|mov|webm)$/i.test(file.name)) clips.push({ ...file, id: entry.id });
    else files.append(fileLink(entry.id, file.name));
  }
  if (files.childElementCount) {
    files.prepend(el("h3", "Attachments"));
    result.append(files);
  }
  if (result.childElementCount) content.append(result);
  if (clips.length) content.append(recordings(clips));
}

function historySection(task: Task, entries?: Entry[]) {
  // The board summary supplies "changed" only for tasks with history.
  if (entries ? !entries.length : task.changed == null) return document.createDocumentFragment();
  const box = el("details", "", "history");
  const body = el("div");
  const summary = el("summary");
  summary.append(el("span", "History"));
  const draw = (rows: Entry[]) => {
    const today = new Date();
    let day = today.toDateString(), minute = -1;
    let group: HTMLElement | undefined;
    for (const { entry, label, message } of historyItems(rows)) {
      const date = new Date(entry.at * 1000);
      if (day !== date.toDateString()) {
        day = date.toDateString();
        const heading = date.toLocaleDateString("en-US", {
          month: "short", day: "numeric", year: date.getFullYear() === today.getFullYear() ? undefined : "numeric",
        });
        body.append(el("div", heading, "day"));
      }
      if (!group || minute !== Math.floor(entry.at / 60)) {
        minute = Math.floor(entry.at / 60);
        const row = el("div", "", "moment");
        const when = el("time", historyTime(date));
        when.dateTime = date.toISOString();
        group = el("div");
        row.append(when, group);
        body.append(row);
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
  };
  async function load() {
    try {
      const rows: Entry[] = await api("History", { task: task.id });
      if (!rows.length) box.remove();
      else if (box.isConnected) draw(rows);
    } catch (error) { fail(error); }
  }
  box.append(summary, body);
  box.ontoggle = () => {
    if (!box.open || body.childElementCount) return;
    if (entries) draw(entries);
    else void load();
  };
  box.open = panel.querySelector<HTMLDetailsElement>(".history")?.open ??
    (task.stage === "Done" || (task.stage === "Working" && !task.permissions.length));
  return box;
}

function permissionBox(task: Task, permission: Permission, body: HTMLElement, actions: HTMLElement) {
  const info = explain(permission);
  const scope = section(info.insisted ? "Insisting" : "Permission", info.summary);
  if (info.details) scope.append(el("pre", info.details));
  body.append(scope);
  const answer = (decision: string, reason = "") =>
    void change("Answer", { i: permission.id, decision, reason }, () => {
      if (task.permissions.length === 1) closeTask();
    });
  if (info.insisted) {
    const context = el("div", "", "context");
    context.append(section("Previous denial", info.denial), section("Explanation", info.explanation));
    body.append(context);
    actions.append(button("Deny for good…", "", () =>
      ask("Deny for good", "Reason for denial", "Deny for good", value => answer("deny", value), true, true)));
  } else {
    const why = inputArea("Reason for denial", "deny-" + permission.id, body);
    const deny = button("Deny", "", () => answer("deny", why.value.trim()));
    deny.disabled = !why.value.trim();
    why.oninput = () => deny.disabled = !why.value.trim();
    actions.append(deny);
  }
  actions.append(button("Allow", "primary", () => answer("allow")));
}

function drawTask(task: Task, entries: Entry[]) {
  const heading = el("div", "", "heading");
  heading.append(el("h2", task.title), button("Close", "link", () => leave()));
  const content = el("div", "", "content");
  const actions = el("footer");
  const error = el("p", "", "error");
  error.setAttribute("role", "alert");
  const stage = task.stage;
  const permission = task.permissions[0];
  const resume = (text: string) => void change("Resume", { task: task.id, text, expected_stage: stage }, closeTask);
  if (task.run) {
    actions.append(button("Stop…", "link danger", () =>
      ask("Stop this worker?", "“" + task.title + "” will move to Stuck. You can send it back with instructions to resume work.",
        "Stop", () => void change("Stop", { task: task.id }, closeTask), true)));
  } else if (stage === "Review" || stage === "Stuck" || (stage === "Done" && task.tree)) {
    actions.append(button("Discard…", "link danger", () => discard(task)));
  }
  if (permission) {
    permissionBox(task, permission, content, actions);
  } else if (stage === "Needs you" || stage === "Stuck") {
    const question = stage === "Needs you";
    content.append(section(question ? "Question" : "Stuck", report(task)));
    const words = inputArea(question ? "Your answer" : "Instructions", "response", content);
    const send = button(question ? "Reply" : "Send back", "primary", () => resume(words.value.trim()));
    send.disabled = !words.value.trim();
    words.oninput = () => send.disabled = !words.value.trim();
    actions.append(send);
  } else if (stage === "Working" || stage === "Merging") {
    const state = el("p", workingState(task), "muted");
    state.id = "elapsed";
    content.append(state);
  }
  if (stage === "Review") {
    actions.append(
      button("Send back…", "", () => ask("Send back", task.title, "Send back", resume, false, true)),
      button("Merge…", "primary", () => ask("Merge this task?",
        "Merge “" + task.title + "” into " + project + "’s integration branch? Tossup checks the reviewed commit and both worktrees first.",
        "Merge", () => void change("Merge", { task: task.id, expected_tip: task.tip }, closeTask))),
    );
  }
  const review = stage === "Review" || stage === "Done";
  evidence([...entries].reverse(), content, review ? submittedReport(entries) : "");
  if (task.brief && (review || stage === "Merging" || (stage === "Working" && !permission))) {
    const details = el("details", "", "description");
    details.open = !!panel.querySelector(".description[open]");
    const summary = el("summary");
    summary.append(el("span", "Description"), el("span", task.brief.trim(), "preview"));
    details.append(summary, el("p", task.brief));
    content.append(details);
  }
  panel.className = stage === "Working" && !permission ? "running" : "";
  panel.replaceChildren(heading, content, historySection(task, entries), error, actions);
}

function workingState(task: Task) {
  const time = elapsed(task);
  return time ? task.stage + " for " + time.toLowerCase() : task.stage;
}

if (expired) byId("status").textContent = "Open a project from the Tossup tray.";
else void listen();

window.addEventListener("hashchange", () => { if (location.hash.length > 1) location.reload(); });
window.addEventListener("storage", event => {
  if (event.key === tokenKey && event.newValue && event.newValue !== token) location.reload();
});
setInterval(() => {
  if (drag.active || !board || !connected) return;
  if (viewing && byId("elapsed")) byId("elapsed").textContent = workingState(viewing);
  else if (!viewing && tab === "Working") render();
}, 30000);
