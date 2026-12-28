// The board page: draws what the helper sends, live, and sends the user's changes back.
// Text from tasks is only ever set as text, never as markup.

import {
  actionsFor,
  activityText,
  ago,
  type Approval,
  briefPreview,
  clock,
  COLUMN_NOTES,
  columnTasks,
  type FactoryTask,
  lastWord,
  linkState,
  type LogEntry,
  madeFacts,
  movedLocally,
  type Recording,
  sentence,
  modelWords,
  shownTasks,
  type StripItem,
  stripItems,
  type Snapshot,
  takenFacts,
  usageLine,
  type Task,
  wholeIndex,
} from "./board";
import { CardDrag, type Drop } from "./drag";
import { placeTickers, pulse, setTicker, ticker } from "./ticker";

const TOKEN_KEY = "tossup-board-token";
// The project whose tasks alone the board shows ("" for every project's), and the one a new task
// was last given: kept from one visit to the next.
const FILTER_KEY = "board-project";
const LAST_PROJECT_KEY = "board-new-task-project";
const token = takeToken();
let showing = localStorage.getItem(FILTER_KEY) ?? "";

let board: Snapshot | null = null;
// A board that came while a card was being dragged, drawn when the drag ends.
let held: Snapshot | null = null;
let pendingMove: Snapshot | null = null;
let moving = false;
let live = false;
let lost = !token;
// The task the dialog edits; null while it makes a new one.
let editing: Task | null = null;
// The taken task the view dialog shows.
let viewing: number | null = null;

const lanesEl = byId("lanes");
const backlogCards = byId("backlog-cards");
const backlogCount = byId("backlog-count");
const stripEl = byId("strip");
const noProjects = byId("no-projects");
const linkEl = byId("link");
const noticeEl = byId("notice");
const newButton = byId<HTMLButtonElement>("new-task");
const dialog = byId<HTMLDialogElement>("task-dialog");
const form = byId<HTMLFormElement>("task-form");
const dialogTitle = byId("dialog-title");
const titleInput = byId<HTMLInputElement>("task-title");
const briefInput = byId<HTMLTextAreaElement>("task-brief");
const projectInput = byId<HTMLSelectElement>("task-project");
const projectBox = byId("task-project-box");
const modelInput = byId<HTMLSelectElement>("task-model");
const filterEl = byId<HTMLSelectElement>("project-filter");
const madeEl = byId("task-made");
const rejectedEl = byId("task-rejected");
const errorEl = byId("task-error");
const deleteButton = byId<HTMLButtonElement>("task-delete");
const cancelButton = byId<HTMLButtonElement>("task-cancel");
const saveButton = byId<HTMLButtonElement>("task-save");
const buttonsEl = byId("task-buttons");
const confirmEl = byId("task-confirm");
const confirmText = byId("confirm-text");
const confirmYes = byId<HTMLButtonElement>("confirm-yes");
const confirmNo = byId<HTMLButtonElement>("confirm-no");

const viewDialog = byId<HTMLDialogElement>("view-dialog");
const viewForm = byId<HTMLFormElement>("view-form");
const viewTitle = byId("view-title");
const viewFacts = byId("view-facts");
const viewUsage = byId("view-usage");
const viewActivity = byId("view-activity");
const viewDetail = byId("view-detail");
const viewBrief = byId("view-brief");
const viewQuestion = byId("view-question");
const viewQuestionText = byId("view-question-text");
const viewApprovals = byId("view-approvals");
const viewRecordings = byId("view-recordings");
const viewLog = byId("view-log");
const viewReply = byId("view-reply");
const viewWordsLabel = byId("view-words-label");
const viewWords = byId<HTMLTextAreaElement>("view-words");
const viewError = byId("view-error");
const viewButtons = byId("view-buttons");
const viewStop = byId<HTMLButtonElement>("view-stop");
const viewDiscard = byId<HTMLButtonElement>("view-discard");
const viewClose = byId<HTMLButtonElement>("view-close");
const viewMerge = byId<HTMLButtonElement>("view-merge");
const viewSend = byId<HTMLButtonElement>("view-send");
const viewConfirm = byId("view-confirm");
const viewConfirmText = byId("view-confirm-text");
const viewConfirmYes = byId<HTMLButtonElement>("view-confirm-yes");
const viewConfirmNo = byId<HTMLButtonElement>("view-confirm-no");

function byId<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

/** Why something failed, as the end of a sentence. */
function said(error: unknown): string {
  return sentence((error as Error).message);
}

function el(tag: string, className = "", text = ""): HTMLElement {
  const made = document.createElement(tag);
  if (className) made.className = className;
  if (text) made.textContent = text;
  return made;
}

function button(text: string, className: string, onClick: () => void, title = ""): HTMLButtonElement {
  const made = el("button", className, text) as HTMLButtonElement;
  made.type = "button";
  if (title) made.title = title;
  made.addEventListener("click", onClick);
  return made;
}

function takeToken(): string | null {
  const given = location.hash.slice(1);
  if (given) {
    localStorage.setItem(TOKEN_KEY, given);
    history.replaceState(null, "", location.pathname + location.search);
  }
  return localStorage.getItem(TOKEN_KEY);
}

// --- talking to the helper ---

class Refused extends Error {}

import {snapshot} from "./fresh";
let data, revision=0, previous="";
async function request(op?:string,args={}) {
  if(lost || !token) throw new Refused("Open the board from the tray");
  const res=await fetch("/api",{method:op?"POST":"GET",cache:"no-store",
    headers:{"x-tossup":token,"content-type":"application/json"},
    body:op?JSON.stringify({op,...args}):undefined});
  if(res.status===403){loseToken();throw new Refused("Reopen the board from the tray")}
  if(!res.ok)throw Error(await res.json());
  return op==="Preview"?res.blob():res.json();
}
async function call(op:string,args={}) {
  const result=await request(op,args);
  await refresh();
  return result;
}
async function refresh(){
  const seq=++revision,id=viewing;
  try{
    const next=await request();
    const signature=JSON.stringify([next,id]);
    if(seq!==revision)return;
    if(signature!==previous || pendingMove){
      const history=id===null?[]:(await request("History",{task:id})).reverse();
      if(seq!==revision||id!==viewing)return;
      data=next;
      receive(snapshot(data,id,history));
      drawControls();
      previous=signature;
    }
    setLive(true);
  }catch(error){setLive(false);if(!lost) console.error(error)}
}
async function listen(){
  while(!lost){
    await refresh();
    await new Promise(resolve=>setTimeout(resolve,1500));
  }
}
async function act(what: string, change: () => Promise<unknown>): Promise<void> {
  // A new try takes back what the last one said went wrong.
  viewError.hidden = true;
  try {
    await change();
  } catch (error) {
    if (error instanceof Refused) return;
    const text = `Could not ${what}: ${said(error)}`;
    // An open dialog covers the notice: it says it itself.
    if (byId<HTMLDialogElement>("controls").open) alert(text);
    else if (viewDialog.open) showViewError(text);
    else say(text);
  }
}

function receive(snapshot: Snapshot): void {
  if (drag.active) {
    held = snapshot;
    return;
  }
  board = snapshot;
  pendingMove = null;
  render();
}

function setLive(now: boolean): void {
  if (live === now && stripEl.childElementCount) return;
  live = now;
  renderStrip();
}

function loseToken(): void {
  lost = true;
  // Another tab may have kept a newer key since: only this page's own is taken away.
  if (token && localStorage.getItem(TOKEN_KEY) === token) localStorage.removeItem(TOKEN_KEY);
  setLive(false);
  board = held = pendingMove = null;
  lanesEl.replaceChildren();
  backlogCards.replaceChildren();
  backlogCount.textContent = "";
  filterEl.hidden = noProjects.hidden = true;
  newButton.disabled = true;
  renderStrip();
  byId<HTMLDialogElement>("controls").close();
  if (dialog.open) dialog.close();
  if (viewDialog.open) viewDialog.close();
  say(token
    ? "Open the board again from the Tossup tray icon."
    : "Choose Open board from the Tossup tray icon.", true);
}

let noticeTimer = 0;
function say(text: string, lasting = false): void {
  noticeEl.textContent = text;
  noticeEl.hidden = false;
  clearTimeout(noticeTimer);
  if (!lasting) noticeTimer = window.setTimeout(() => (noticeEl.hidden = true), 8000);
}

// --- drawing ---

function factoryOf(task: Task): FactoryTask | undefined {
  return board?.factory_tasks[String(task.id)];
}

/** Whether the helper serves more than one project: cards then say whose they are. */
function several(): boolean {
  return (board?.projects.length ?? 0) > 1;
}

/** A select's choices, changed only when they differ, with `value` chosen if it is one of them. */
function setChoices(select: HTMLSelectElement, choices: [string, string][], value: string): void {
  const now = [...select.options].map((option) => `${option.value}\n${option.textContent}`).join("\n\n");
  if (now !== choices.map(([id, label]) => `${id}\n${label}`).join("\n\n")) {
    select.replaceChildren(...choices.map(([id, label]) => {
      const option = document.createElement("option");
      option.value = id;
      option.textContent = label;
      return option;
    }));
  }
  select.value = choices.some(([id]) => id === value) ? value : choices[0]?.[0] ?? "";
}

function renderFilter(): void {
  const projects = board?.projects ?? [];
  filterEl.hidden = projects.length < 2;
  if (!projects.includes(showing)) showing = "";
  if (document.activeElement !== filterEl) {
    setChoices(filterEl, [["", "All projects"], ...projects.map((name): [string, string] => [name, name])], showing);
  }
}

filterEl.addEventListener("change", () => {
  showing = filterEl.value;
  localStorage.setItem(FILTER_KEY, showing);
  render();
});

function render(): void {
  renderStrip();
  if (!board) return;
  noProjects.hidden = data.projects.some(p=>!p.archived);
  newButton.disabled = lost || !noProjects.hidden;
  renderFilter();
  const focused = (document.activeElement as HTMLElement | null)?.dataset.task;
  const now = Date.now() / 1000;
  const users = new Set(board.users_columns);
  const tasks = shownTasks((pendingMove ?? board).tasks, showing);
  lanesEl.replaceChildren(...board.columns.filter((column) => column !== "Backlog").map((column) =>
    renderLane(column, columnTasks(tasks, column), users.has(column), now)));
  const backlog = columnTasks(tasks, "Backlog");
  backlogCount.textContent = backlog.length ? String(backlog.length) : "";
  backlogCards.replaceChildren(...backlog.map((task, index) => renderCard(task, index, now)));
  if (focused) document.querySelector<HTMLElement>(`button.title[data-task="${focused}"]`)?.focus();
  if (viewDialog.open) renderView();
  placeTickers();
}

// The strip's chips by their slot's key, changed in place from one board to the next.
const chips = new Map<string, HTMLElement>();

/** The line along the top, one line of slots whose widths never follow their words, and the tag that
 * says when the page does not hear the helper. */
function renderStrip(): void {
  const link = linkState(live, lost);
  linkEl.textContent = link?.text ?? "Connected";
  linkEl.className = `tag link ${link ? link.tone : "live"}`;

  const items = board ? stripItems(board.strip, board.factory, Date.now() / 1000) : [];
  const shown = items.map((item) => chipFor(item));
  for (const key of [...chips.keys()]) if (!items.some((item) => item.key === key)) chips.delete(key);
  const order = [...stripEl.children];
  if (order.length !== shown.length || shown.some((chip, index) => order[index] !== chip)) stripEl.replaceChildren(...shown);
  placeTickers();
}

function chipFor(item: StripItem): HTMLElement {
  let chip = chips.get(item.key);
  if (!chip) {
    chip = el("span", "chip");
    chip.append(el("span", "label"), ticker(`strip:${item.key}`, item.text, "text"), el("span", "tail"));
    chips.set(item.key, chip);
  }
  const [label, text, tail] = chip.children as unknown as HTMLElement[];
  chip.className = `chip ${item.tone}`.trim();
  chip.style.flexGrow = String(item.weight);
  if (label.textContent !== item.label) label.textContent = item.label;
  setTicker(text, item.text);
  if (tail.textContent !== item.tail) tail.textContent = item.tail;
  chip.title = item.tail ? `${item.label}: ${item.text}, ${item.tail}` : `${item.label}: ${item.text}`;
  return chip;
}

function renderLane(name: string, tasks: Task[], users: boolean, now: number): HTMLElement {
  const section = el("section", users ? "column users" : "column");
  const heading = el("h2");
  heading.title = COLUMN_NOTES[name] ?? "";
  heading.append(el("span", "", name), el("span", "count", tasks.length ? String(tasks.length) : ""));
  const list = el("div", "cards");
  tasks.forEach((task, index) => list.append(users ? renderCard(task, index, now) : renderTakenCard(task, now)));
  if (users) {
    section.dataset.zone = name;
    list.dataset.column = name;
  }
  section.append(heading, list);
  return section;
}

/** A card in Backlog or Ready: the user's to edit, move and put in order. */
function renderCard(task: Task, index: number, now: number): HTMLElement {
  const card = el("article", "card");
  const title = button(task.title, "title", () => openDialog(task));
  title.dataset.task = String(task.id);
  card.append(title);
  if (task.rejected) {
    card.classList.add("rejected");
    card.append(el("p", "rejected", `Rejected: ${briefPreview(task.rejected, 3, 200)}`));
  }
  const preview = briefPreview(task.brief);
  if (preview) card.append(el("p", "brief", preview));
  const foot = el("footer");
  foot.append(el("span", "made", madeFacts(task, now, several())));
  card.append(foot);

  title.addEventListener("keydown", (event) => {
    // Alt and an arrow moves the card earlier or later in its column.
    const step = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[event.key];
    if (!event.altKey || !step) return;
    event.preventDefault();
    const to = index + step;
    if (to < 0 || !board) return;
    const place = wholeIndex(board.tasks, task.column, showing, task.id, to);
    act("put it in order", () => call("Place",{task:task.id,index:place}));
  });
  card.addEventListener("click", (event) => {
    if (!(event.target as HTMLElement).closest("button")) openDialog(task);
  });

  const backlog = task.column === "Backlog";
  foot.append(button(backlog ? "↑ Ready" : "↓ Backlog", "move",
    () => act("move it", () => call(backlog?"Ready":"Backlog",{task:task.id})),
    backlog ? "Move it to the bottom of Ready" : "Move it back to the bottom of Backlog"));
  foot.append(button("History","",()=>openView(task.id)));
  if (!moving) drag.attach(card, task.id, task.column, index);
  return card;
}

/** A card the factory has taken: what its session is doing, and the user's buttons for it. */
function renderTakenCard(task: Task, now: number): HTMLElement {
  const factory = factoryOf(task);
  const actions = actionsFor(task, factory);
  const card = el("article", "card taken");
  if (actions.includes("allow") || actions.includes("reply")) card.classList.add("needs");
  const title = button(task.title, "title", () => openView(task.id));
  title.dataset.task = String(task.id);
  card.append(title);

  // One line that keeps its height: a long activity scrolls inside it, and its time stands apart.
  const activity = activityText(task, factory, now);
  if (activity) {
    const line = el("p", factory?.run ? "activity on" : "activity");
    if (factory?.run) line.append(pulse());
    line.append(ticker(`task:${task.id}`, activity.text, "text"));
    if (activity.tail) line.append(el("span", "tail", activity.tail));
    line.title = activity.tail ? `${activity.text}, ${activity.tail}` : activity.text;
    card.append(line);
  }
  if (actions.includes("reply")) card.append(el("p", "question", briefPreview(task.question)));
  for (const approval of factory?.run ? factory.approvals : []) {
    const insisted = approval.insisted !== null;
    const box = el("div", insisted ? "approval insisted" : "approval");
    if (insisted) box.append(el("p", "insists", `It insists: ${briefPreview(approval.insisted!, 3, 200)}`));
    box.append(el("p", "asks", approval.words));
    const row = el("div", "row");
    row.append(
      button("Deny…", "danger", () => openView(task.id, { answer: approval.id }),
        insisted ? "Deny it for good, with your reason" : "Deny it, with your reason"),
      button("Allow", "primary", () => answer(approval.id, "allow", "")),
    );
    box.append(row);
    card.append(box);
  }
  if (task.column === "Review" || task.column === "Stuck") {
    const last = lastWord(factory?.log ?? []);
    if (last) card.append(el("p", "brief", briefPreview(last.text, 2, 160)));
  }

  const foot = el("footer");
  foot.append(el("span", "made", takenFacts(task, factory, several()).join(" · ") || `${task.made_by} · ${ago(now - task.made_at)}`));
  const buttons = el("span", "acts");
  if (actions.includes("reply")) buttons.append(button("Reply…", "primary", () => openView(task.id, "words")));
  if (actions.includes("merge")) buttons.append(button("Merge…", "primary", () => openView(task.id, "merge")));
  if (actions.includes("send_back")) buttons.append(button("Send back…", "", () => openView(task.id, "words")));
  if (actions.includes("discard")) buttons.append(button("Discard…", "danger", () => openView(task.id, "discard")));
  if (actions.includes("stop")) buttons.append(button("Stop…", "danger", () => openView(task.id, "stop")));
  if (buttons.childElementCount) foot.append(buttons);
  card.append(foot);
  card.addEventListener("click", (event) => {
    if (!(event.target as HTMLElement).closest("button")) openView(task.id);
  });
  return card;
}

/** Allows a request, or denies it with the user's reason, which its session goes by. */
function answer(approval: number, how: "allow" | "deny", reason: string): void {
  act(how === "allow" ? "allow it" : "deny it", () => call("Answer",{i:approval,decision:how,reason}));
}

function openFile(task: number, path: string): void {
  act("open it", () => call("Open",{id:Number(path)}));
}

// --- dragging a card within Backlog or Ready, or between them ---

const drag = new CardDrag(() => [backlogCards, ...lanesEl.querySelectorAll<HTMLElement>(".cards[data-column]")],
  () => undefined, dropped);

/** A drag has ended: the board as the helper last sent it, with the card where it was let go
 * until the helper has the move. */
function dropped(drop: Drop | null): void {
  if (held) {
    board = held;
    held = null;
  }
  if (!drop || !board) {
    render();
    return;
  }
  if (board.tasks.find(task => task.id === drop.id)?.column !== drop.from) {
    render();
    say("This task changed while you were moving it.");
    return;
  }
  // Where it was let go among the cards shown, as a place among all its column's tasks.
  const index = wholeIndex(board.tasks, drop.to, showing, drop.id, drop.index);
  pendingMove = movedLocally(board, drop.id, drop.to, index);
  moving = true;
  render();
  const crossColumn = drop.to !== drop.from;
  void act(crossColumn ? "move it" : "put it in order", async () => {
    try {
      await call(crossColumn?drop.to:"Place",{task:drop.id,index});
    } finally {
      pendingMove = null;
      moving = false;
      render();
    }
  });
}

// --- the dialog: a new task, or one being edited ---

let confirmed: (() => void) | null = null;
let confirmFocus: HTMLElement | null = null;

function openDialog(task: Task | null): void {
  if (lost) return;
  editing = task;
  dialogTitle.textContent = task ? "Task" : "New task";
  titleInput.value = task?.title ?? "";
  briefInput.value = task?.brief ?? "";
  // A new task is the project's the board shows, or the one the last new task was given.
  const projects = data.projects.filter(p=>!p.archived||p.name===task?.project).map(p=>p.name);
  projectInput.disabled=!!task?.worktree;
  setChoices(projectInput, projects.map((name): [string, string] => [name, name]),
    task?.project ?? (showing || localStorage.getItem(LAST_PROJECT_KEY) || ""));
  projectBox.hidden = projects.length < 2;
  setChoices(modelInput, (board?.models ?? [{ id: "", label: "Your default" }])
    .map((model): [string, string] => [model.id, modelWords(model)]), task?.model_choice ?? "");
  opened = { project: projectInput.value, model: modelInput.value };
  madeEl.textContent = task
    ? `Made by ${task.made_by}${task.made_at ? ", "+ago(Date.now() / 1000 - task.made_at) : ""}. In ${task.column}.`
    : "It goes to the bottom of Backlog.";
  rejectedEl.hidden = !task?.rejected;
  rejectedEl.textContent = task?.rejected
    ? `Its session rejected it: “${task.rejected}” Saving it, or moving it to Ready, takes this away.`
    : "";
  saveButton.textContent = task ? "Save" : "Add to Backlog";
  deleteButton.hidden = !task || !!task.worktree;
  errorEl.hidden = true;
  showConfirm(null);
  dialog.showModal();
  titleInput.focus();
}

// The project and model the dialog opened with.
let opened = { project: "", model: "" };

function changed(): boolean {
  return titleInput.value !== (editing?.title ?? "") || briefInput.value !== (editing?.brief ?? "")
    || projectInput.value !== opened.project || modelInput.value !== opened.model;
}

/** Asks in the dialog before something that cannot be taken back; null puts the buttons back. */
function showConfirm(text: string | null, yes = "", then: (() => void) | null = null): void {
  if (text !== null && confirmEl.hidden) confirmFocus = document.activeElement as HTMLElement | null;
  confirmed = then;
  confirmEl.hidden = text === null;
  buttonsEl.hidden = text !== null;
  confirmText.textContent = text ?? "";
  confirmYes.textContent = yes;
  if (text !== null) confirmNo.focus();
  else {
    confirmFocus?.focus();
    confirmFocus = null;
  }
}

function closeDialog(): void {
  if (changed()) showConfirm("Close it without saving your changes?", "Close without saving", () => dialog.close());
  else dialog.close();
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  saveButton.disabled = true;
  try {
    const body = { title: titleInput.value, brief: briefInput.value, project: projectInput.value, model: modelInput.value };
    await call(editing?"Edit":"Add",editing?{task:editing.id,...body}:body);
    if (!editing) localStorage.setItem(LAST_PROJECT_KEY, projectInput.value);
    dialog.close();
  } catch (error) {
    if (!(error instanceof Refused)) {
      errorEl.textContent = `Not saved: ${said(error)}`;
      errorEl.hidden = false;
    }
  } finally {
    saveButton.disabled = false;
  }
});

deleteButton.addEventListener("click", () => {
  const task = editing!;
  showConfirm(`Delete “${task.title}” for good? It cannot be brought back.`, "Delete", async () => {
    try {
      await call("Delete", {task:task.id,});
      dialog.close();
    } catch (error) {
      showConfirm(null);
      if (!(error instanceof Refused)) {
        errorEl.textContent = `Not deleted: ${said(error)}`;
        errorEl.hidden = false;
      }
    }
  });
});

confirmYes.addEventListener("click", () => confirmed?.());
confirmNo.addEventListener("click", () => showConfirm(null));
cancelButton.addEventListener("click", closeDialog);
dialog.addEventListener("cancel", (event) => {
  if (!confirmEl.hidden) {
    event.preventDefault();
    showConfirm(null);
  } else if (changed()) {
    event.preventDefault();
    closeDialog();
  }
});
newButton.addEventListener("click", () => openDialog(null));

// --- the view dialog: a task the factory has taken ---

let viewConfirmed: (() => void) | null = null;
let viewConfirmFocus: HTMLElement | null = null;
const WHO: Record<string, string> = { you: "You", session: "Its session", factory: "The factory" };

function viewedTask(): Task | undefined {
  return board?.tasks.find((task) => task.id === viewing);
}

/** Opens the taken task's dialog, then: the words box, Merge's, Discard's or Stop's question, or an approval's words. */
function openView(id: number, then: "words" | "merge" | "discard" | "stop" | { answer: number } | null = null): void {
  if (lost) return;
  if (viewing !== id) viewWords.value = "";
  viewing = id;
  void refresh();
  viewError.hidden = true;
  for (const section of [viewApprovals, viewRecordings, viewLog]) delete section.dataset.drawn;
  showViewConfirm(null);
  renderView();
  if (!viewDialog.open) viewDialog.showModal();
  if (then === "words") viewWords.focus();
  else if (then === "merge") askMerge();
  else if (then === "discard") askDiscard();
  else if (then === "stop") askStop();
  else if (then) viewApprovals.querySelector<HTMLInputElement>(`input[data-approval="${then.answer}"]`)?.focus();
  else viewClose.focus();
}

function renderView(): void {
  const task = viewedTask();
  if (!task) {
    if (viewDialog.open) viewDialog.close();
    return;
  }
  const factory = factoryOf(task);
  const actions = actionsFor(task, factory);
  const now = Date.now() / 1000;
  viewTitle.textContent = task.title;
  const facts = [`In ${task.column}`, ...takenFacts(task, factory, several())];
  if (task.tip) facts.push(task.tip.slice(0,12));
  if (task.branch) facts.push(`on ${task.branch}`);
  if (task.taken_at) facts.push(`taken ${ago(now - task.taken_at)}`);
  viewFacts.textContent = facts.join(" · ") + ".";
  const usage = usageLine(task);
  viewUsage.hidden = !usage;
  viewUsage.textContent = usage.charAt(0).toUpperCase() + usage.slice(1);
  const activity = activityText(task, factory, now);
  viewActivity.hidden = !activity;
  viewActivity.textContent = activity ? `Now: ${activity.text}${activity.tail ? `, ${activity.tail}` : ""}.` : "";
  // The whole of it, which the card leaves out: a command in full.
  const detail = factory?.run?.detail ?? "";
  viewDetail.hidden = !detail;
  if (viewDetail.textContent !== detail) viewDetail.textContent = detail;
  viewBrief.textContent = task.brief || "(no brief)";
  viewQuestion.hidden = !actions.includes("reply");
  viewQuestionText.textContent = task.question;

  drawWhenChanged(viewApprovals, factory?.run ? factory.approvals : [], (approvals) => renderApprovals(approvals), true);
  drawWhenChanged(viewRecordings, factory?.recordings ?? [], (recordings) => renderRecordings(task.id, recordings), true);
  drawWhenChanged(viewLog, factory?.log ?? [], (log) => renderLog(task.id, log), false);

  const reply = actions.includes("reply");
  const sendBack = actions.includes("send_back");
  viewReply.hidden = !reply && !sendBack;
  viewWordsLabel.textContent = reply ? "Your answer" : "Notes for its session: what to do now";
  viewSend.hidden = !reply && !sendBack;
  viewSend.textContent = reply ? "Reply" : "Send back";
  viewMerge.hidden = !actions.includes("merge");
  viewStop.hidden = !actions.includes("stop");
  viewDiscard.hidden = !actions.includes("discard");
  // A question asked about something that can no longer be done is taken back.
  const asking = viewConfirm.dataset.action as "merge" | "discard" | "stop" | undefined;
  if (!viewConfirm.hidden && asking && !actions.includes(asking)) showViewConfirm(null);
}

/** Draws a section again only when what it shows has changed, so what the user typed in it stays. */
function drawWhenChanged<T>(section: HTMLElement, items: T[], draw: (items: T[]) => HTMLElement[], hideEmpty: boolean): void {
  const key = JSON.stringify(items);
  if (section.dataset.drawn === key) return;
  section.dataset.drawn = key;
  section.replaceChildren(...draw(items));
  if (hideEmpty) section.hidden = items.length === 0;
}

function renderApprovals(approvals: Approval[]): HTMLElement[] {
  return [el("h3", "", "It asks your answer"), ...approvals.map((approval) => {
    const insisted = approval.insisted !== null;
    const box = el("div", insisted ? "approval insisted" : "approval");
    if (insisted) {
      box.append(el("p", "said", `You said no: “${approval.your_reason}”`),
        el("p", "insists", `It insists: ${approval.insisted}`));
    }
    box.append(el("p", "asks", approval.words));
    const all = el("details");
    all.append(el("summary", "", "All it would be given"), el("pre", "input", approval.input));
    const reason = document.createElement("input");
    reason.type = "text";
    reason.setAttribute("aria-label", "Reason for denial");
    reason.placeholder = "Your reason, for a no: its session goes by it";
    reason.dataset.approval = String(approval.id);
    reason.addEventListener("keydown", (event) => {
      // Enter here is no Reply.
      if (event.key === "Enter") event.preventDefault();
    });
    // A no needs a reason.
    const deny = button(insisted ? "Deny for good" : "Deny", "danger", () => answer(approval.id, "deny", reason.value));
    deny.disabled = true;
    reason.addEventListener("input", () => (deny.disabled = !reason.value.trim()));
    const row = el("div", "buttons");
    row.append(reason, deny, button("Allow", "primary", () => answer(approval.id, "allow", "")));
    box.append(all, row);
    if (insisted) box.append(el("p", "final", "Your answer is final: it cannot insist again."));
    return box;
  })];
}

function renderRecordings(task: number, recordings: Recording[]): HTMLElement[] {
  return [el("h3", "", "Its plays, recorded"), ...recordings.map((recording) => {
    const box = el("div", "recording");
    const head = el("div", "head");
    const length = typeof recording.seconds === "number" ? clock(recording.seconds) : "?";
    head.append(el("span", "name", `${recording.name} · ${length} · ${recording.state}`), el("span", "grow"),
      button("Open video", "", () => openFile(task, recording.video.path), recording.video.path));
    const video = document.createElement("video");
    video.controls=true;
    video.hidden=true;
    head.append(button("Preview recording","",()=>act("preview recording",async()=>{
      if(video.hidden){
        const blob=await request("Preview",{id:Number(recording.video.path)});
        if(!video.isConnected||!viewDialog.open)return;
        video.src=URL.createObjectURL(blob);
        viewDialog.addEventListener("close",()=>{video.pause();URL.revokeObjectURL(video.src)}, {once:true});
        video.hidden=false;
      }
      await video.play();
    })));
    box.append(head,video);
    if (recording.marks.length) {
      const marks = el("ol", "marks");
      for (const mark of recording.marks) marks.append(el("li", "", `${clock(mark.seconds)}  ${mark.text}`));
      box.append(marks);
    }
    return box;
  })];
}

function renderLog(task: number, log: LogEntry[]): HTMLElement[] {
  if (!log.length) return [el("li", "empty", "Nothing yet.")];
  const now = Date.now() / 1000;
  const items = log.map((entry) => {
    const item = el("li", entry.by);
    const head = el("div", "head");
    head.append(el("span", "who", WHO[entry.by] ?? entry.by), el("span", "when", ago(now - entry.at)));
    item.append(head, el("p", "text", entry.text));
    if (entry.files.length) {
      const files = el("div", "files");
      for (const file of entry.files) {
        files.append(file.openable
          ? button(`Open ${file.name}`, "", () => openFile(task, file.path), file.path)
          : el("span", "file", file.name));
      }
      item.append(files);
    }
    return item;
  });
  // The newest is at the bottom: show it.
  requestAnimationFrame(() => (viewLog.scrollTop = viewLog.scrollHeight));
  return items;
}

function showViewError(text: string): void {
  viewError.textContent = text;
  viewError.hidden = false;
}

/** Asks in the view dialog before Merge, Discard or Stop; null puts the buttons back. */
function showViewConfirm(text: string | null, yes = "", action = "", then: (() => void) | null = null): void {
  if (text !== null && viewConfirm.hidden) viewConfirmFocus = document.activeElement as HTMLElement | null;
  viewConfirmed = then;
  viewConfirm.hidden = text === null;
  viewConfirm.dataset.action = action;
  viewButtons.hidden = text !== null;
  viewConfirmText.textContent = text ?? "";
  viewConfirmYes.textContent = yes;
  viewConfirmYes.className = action === "stop" || action === "discard" ? "danger" : "primary";
  if (text !== null) viewConfirmNo.focus();
  else {
    viewConfirmFocus?.focus();
    viewConfirmFocus = null;
  }
}

byId("view-note").onclick=()=>{
  const task=viewing, text=prompt("Task note");
  if(task && text?.trim()) act("add note",()=>call("Note",{task,text}));
};

function askMerge(): void {
  const task = viewedTask();
  if (!task) return;
  showViewConfirm(`Merge “${task.title}” into the project's main branch? Tossup checks both worktrees and fast-forwards the reviewed commit.`,
    "Merge", "merge", () => viewChange("merge it", "Merge", {task:task.id,}));
}

function askDiscard(): void {
  const task = viewedTask();
  if (!task) return;
  showViewConfirm(`Discard “${task.title}”? This removes the card and its worktree. The branch and its commits are kept.`,
    "Discard", "discard", () => discard(task.id));
}

/** Git keeps no copy of ignored files, so Tossup names them and waits for a second yes. */
async function discard(task: number, confirmed: string[] | null = null): Promise<void> {
  try {
    const ignored: string[] | null = await call("Discard", { task, confirmed });
    if (!ignored) return viewDialog.close();
    const more = ignored.length > 12 ? ` and ${ignored.length - 12} more` : "";
    showViewConfirm(`This permanently deletes files Git ignores: ${ignored.slice(0, 12).join(", ")}${more}. Delete them?`,
      "Delete and discard", "discard", () => discard(task, ignored));
  } catch (error) {
    showViewConfirm(null);
    if (!(error instanceof Refused)) showViewError(`Could not discard it: ${said(error)}`);
  }
}

function askStop(): void {
  const task = viewedTask();
  if (!task) return;
  showViewConfirm("Stop its session now? The card goes to Stuck; Send back with notes carries on from there.",
    "Stop", "stop", () => viewChange("stop it", "Stop", {task:task.id,}));
}

/** A change from the view dialog: closes it when done, says why not when not. */
async function viewChange(what: string, path: string, body: unknown, sending: HTMLButtonElement | null = null): Promise<void> {
  if (sending) sending.disabled = true;
  try {
    await call(path, body);
    viewWords.value = "";
    viewDialog.close();
  } catch (error) {
    showViewConfirm(null);
    if (!(error instanceof Refused)) showViewError(`Could not ${what}: ${said(error)}`);
  } finally {
    if (sending) sending.disabled = false;
  }
}

viewForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const task = viewedTask();
  if (!task) return;
  const actions = actionsFor(task, factoryOf(task));
  if (actions.includes("reply") || actions.includes("send_back")) viewChange("resume it", "Resume", {task:task.id, text: viewWords.value }, viewSend);
});

function closeView(): void {
  if (viewWords.value.trim() && !viewReply.hidden) {
    showViewConfirm("Close it without sending what you wrote?", "Close without sending", "", () => viewDialog.close());
  } else viewDialog.close();
}

viewMerge.addEventListener("click", askMerge);
viewStop.addEventListener("click", askStop);
viewDiscard.addEventListener("click", askDiscard);
viewClose.addEventListener("click", closeView);
viewConfirmYes.addEventListener("click", () => viewConfirmed?.());
viewConfirmNo.addEventListener("click", () => showViewConfirm(null));
viewDialog.addEventListener("cancel", (event) => {
  if (!viewConfirm.hidden) {
    event.preventDefault();
    showViewConfirm(null);
  } else if (viewWords.value.trim() && !viewReply.hidden) {
    event.preventDefault();
    closeView();
  }
});
viewDialog.addEventListener("close", () => {
  viewing = null;
  previous="";
  viewWords.value = "";
});

import {controls} from "./controls";
const drawControls=controls(()=>data,call,act);

// --- start ---
setLive(false);
if (lost) loseToken();
else listen();
// A key given to the page already open (the address changed only after its #): start again with it.
window.addEventListener("hashchange", () => {
  if (!location.hash.slice(1)) return;
  takeToken();
  location.reload();
});
// A key another tab was given (or the installed app's, or a browser tab's): start again with it.
window.addEventListener("storage", (event) => {
  if (event.key === TOKEN_KEY && event.newValue && event.newValue !== token) location.reload();
});
// Ages and waits grow by themselves.
setInterval(() => {
  if (!drag.active) render();
}, 30000);
