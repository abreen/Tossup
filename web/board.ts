// What the board knows about tasks and how it words them. Nothing here touches the page.

export const tabs = ["Backlog", "Done"] as const;
export type Tab = typeof tabs[number];
export type Permission = { id: number; request: string; denial: string };
export type Task = {
  section?: number | null;
  id: number;
  title: string;
  brief: string;
  stage: Tab | "Ready" | "Working" | "Merging" | "Needs you" | "Review" | "Stuck";
  tree: string;
  run: string;
  tip: string;
  permissions: Permission[];
  started?: number;
  merging?: number;
  reported?: number;
  edited?: number;
  changed?: number;
  finished?: number;
  creator?: string;
  outcome?: string;
  report?: string;
  held?: string[];  // Apps in its worktree that need recovery.
};
export type Section = { id: number; name: string };
// A Tossup started before sections existed sends none.
export type Board = { project: { name: string; archived: number }; sections?: Section[]; tasks: Task[]; paused?: boolean };
export type Entry = { id: number; author: string; body: string; at: number; permission?: Permission };
export type Attachment = { name: string; marks?: string[] };

export function submittedReport(rows: Entry[]): string {
  const submission = rows.find(row => row.author === "worker" && row.body.startsWith("Review "));
  return submission?.body.slice("Review ".length).trim() ?? "";
}

/** Where the board shows a task. The queue holds what runs now and what comes next. */
export function placeOf(task: Task): Tab | "Needs you" | "Now" | "Next" {
  if (task.permissions.length || ["Needs you", "Review", "Stuck"].includes(task.stage)) return "Needs you";
  if (task.stage === "Working" || task.stage === "Merging") return "Now";
  return task.stage === "Ready" ? "Next" : task.stage as Tab;
}

/** Tasks waiting for the operator, longest first. Those already shown keep their place. */
export function waitingOrder(tasks: Task[], shown: string[]) {
  const place = (key: string) => shown.includes(key) ? shown.indexOf(key) : shown.length;
  return tasks.filter(task => placeOf(task) === "Needs you")
    .map(task => ({ task, key: task.id + ":" + (task.permissions[0]?.id ?? task.stage + task.changed) }))
    .sort((a, b) => place(a.key) - place(b.key) || (a.task.changed ?? 0) - (b.task.changed ?? 0));
}

/** Backlog as it is shown: the tasks under no divider, then each divider with its own. */
export function sectioned(board: Board): { section: Section | null; tasks: Task[] }[] {
  const sections = board.sections ?? [], backlog = board.tasks.filter(task => placeOf(task) === "Backlog");
  const known = new Set(sections.map(section => section.id));
  return [null, ...sections].map(section => ({
    section, tasks: backlog.filter(task => (known.has(task.section!) ? task.section : null) === (section?.id ?? null)),
  }));
}

const monthName = (date: Date) => date.toLocaleDateString("en-US", { month: "long" });
const shortDate = (date: Date, year = false) =>
  date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: year ? "numeric" : undefined });

function daysAgo(date: Date, now: Date) {
  const midnight = (day: Date) => new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime();
  // Rounded, because a day on which the clocks change is not 24 hours.
  return Math.round((midnight(now) - midnight(date)) / 86400000);
}

/** Finished tasks, latest first, in spans that widen with age: days for a week, then months, then years. */
export function finishedGroups(tasks: Task[], now = new Date()) {
  const groups: { label: string; tasks: { task: Task; when: string }[] }[] = [];
  const finished = (task: Task) => task.finished ?? task.changed ?? 0;
  for (const task of [...tasks].sort((a, b) => finished(b) - finished(a))) {
    const date = new Date(finished(task) * 1000), days = daysAgo(date, now), year = date.getFullYear();
    const months = (now.getFullYear() - year) * 12 + now.getMonth() - date.getMonth();
    // Early in a year, the months just before it still go by name.
    const named = (month: number) => year === now.getFullYear() || month < 6;
    const label = days < 1 ? "Today" : days === 1 ? "Yesterday"
      : days < 7 ? date.toLocaleDateString("en-US", { weekday: "long" })
      : months === 0 ? "Earlier this month"
      : named(months) ? monthName(date)
      : named(months - (11 - date.getMonth())) ? "Earlier in " + year : String(year);
    if (groups.at(-1)?.label !== label) groups.push({ label, tasks: [] });
    groups.at(-1)!.tasks.push({ task, when: days < 7 ? historyTime(date) : shortDate(date) });
  }
  return groups;
}

/** The board as the server will have it after a drop, shown while the request runs. */
export function moved(tasks: Task[], id: number, stage: Task["stage"], index: number, section?: number | null): Task[] {
  const old = tasks.find(t => t.id === id)!;
  const task = { ...old, stage, section: section === undefined ? old.section : section };
  const rest = tasks.filter(t => t.id !== id);
  const next = rest.filter(t => t.stage === stage && (section === undefined || (t.section ?? null) === section))[index];
  rest.splice(next ? rest.indexOf(next) : rest.length, 0, task);
  return rest;
}

/** Each project keeps one color, taken from its name. */
export function projectColor(name: string) {
  let hash = 2166136261;
  for (const byte of new TextEncoder().encode(name)) hash = Math.imul(hash ^ byte, 16777619) >>> 0;
  return ["red", "green", "blue"][hash % 3];
}

/** The operator stopped its agent. Nothing went wrong. */
export const wasStopped = (task: Task) => task.stage === "Stuck" && /^Stopped( |$)/.test(task.outcome ?? "");

/** Why Tossup says a task is stuck, or "" if only its agent said so. */
export function stuckReason(task: Task): string {
  return task.stage === "Stuck" ? /^(?:Stuck|Stopped) ([^]*)$/.exec(task.outcome ?? "")?.[1].trim() ?? "" : "";
}

/** What the agent wrote about where its task is now. */
export function report(task: Task): string {
  if (wasStopped(task) || task.stage === "Stuck" && !/^(Stuck|Needs you) /.test(task.report ?? "")) return "";
  // An earlier run can have left a report.
  if (["Stuck", "Needs you"].includes(task.stage) && (task.reported ?? 0) < (task.started ?? 0)) return "";
  if (task.stage === "Backlog" && (!task.report?.startsWith("Backlog ") ||
      (task.reported ?? 0) <= (task.edited ?? 0))) return "";
  return (task.report ?? "").replace(/^(Review|Needs you|Stuck|Backlog|Note) /, "");
}

/** Why a task that its agent gave back could not go to the Backlog, or "". */
export function backlogProblem(task: Task): string {
  return task.stage === "Needs you" ? /^Needs you ([^]+)$/.exec(task.outcome ?? "")?.[1].trim() ?? "" : "";
}

// Keep card summaries short. The full command and its paths stay visible at decision time.
export function cardText(text: string): string {
  return text
    .replace(/[A-Za-z]:\\(?:[^\\/:*?"<>|\r\n]+\\)*/g, "")
    .replace(/(?<![^\s"'(<])(?:[A-Za-z]:\/|\/)[^\s"'<>]*\/([^\s\/"'<>]+)/g, "$1");
}

function humanKey(key: string): string {
  const text = key.replace(/[_/]/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

type Fields = Record<string, unknown>;
type Part = { label: string; text: string; code?: boolean };

/** The files a change touches, each with what changes in it. */
function fileChanges(changes: unknown): Part[] | null {
  const only = (value: object, ...keys: string[]) => Object.keys(value).every(key => keys.includes(key));
  const known = (c: any) => typeof c?.path === "string" && typeof c.diff === "string" && only(c, "path", "kind", "diff") &&
    ["add", "delete", "update"].includes(c.kind?.type ?? c.kind) &&
    (typeof c.kind === "string" || only(c.kind, "type", "move_path"));  // Anything else is shown as it came.
  if (!Array.isArray(changes) || !changes.length || !changes.every(known)) return null;
  return changes.flatMap(({ path, kind, diff }) => {
    const type = kind?.type ?? kind, whole = type === "add" || type === "delete";
    return [
      { label: type === "add" ? "New file" : type === "delete" ? "Deleted file" : "Changed file", text: path },
      ...(kind?.move_path ? [{ label: "Moved to", text: String(kind.move_path) }] : []),
      { label: whole ? "Contents" : "Changes", text: diff || "(empty)", code: true },
    ];
  });
}

function lines(value: unknown, label = ""): string[] {
  if (value && typeof value === "object") {
    const parts = Object.entries(value);
    if (!parts.length) return [label + " (empty)"];
    return parts.flatMap(([key, field]) =>
      lines(field, [label, Array.isArray(value) ? String(Number(key) + 1) : humanKey(key)].filter(Boolean).join(" / ")));
  }
  return [(label ? label + ": " : "") + (value === "" ? "(empty)" : String(value))];
}

// Codex's IDs, times and answers Tossup never gives, and its own reading of a command that is shown in full.
const ENVELOPE: Record<string, string[]> = {
  details: ["threadId", "turnId", "itemId", "approvalId", "startedAtMs", "availableDecisions"],
  item: ["commandActions", "source", "processId"],
};

// Workers send tool/input, method/details/item, or a native toolCall. Preserve arguments,
// including working directory and scope, without showing the transport envelope.
export function explain(permission: Permission) {
  const request = JSON.parse(permission.request);
  const action = request.original ?? request;
  const fields: Fields = {};
  for (const [key, value] of Object.entries(action)) {
    if (["tool", "method", "name", "id", "toolCallId"].includes(key)) continue;
    if (["input", "details", "item", "args", "rawInput"].includes(key) &&
        value && typeof value === "object" && !Array.isArray(value)) {
      for (const [k, v] of Object.entries(value)) {
        if (ENVELOPE[key]?.includes(k)) continue;
        // Codex sends null for what does not apply, and its item repeats what the request says.
        if (key in ENVELOPE && (v === null || JSON.stringify(v) === JSON.stringify(fields[k]))) continue;
        fields[k in fields ? key + "/" + k : k] = v;
      }
    } else fields[key] = value;
  }
  const method = String(action.method ?? "").replace(/^item\//, "").replace(/\/requestApproval$/, "");
  const tool = action.tool || action.name || humanKey(method);
  const summaryKey = ["description", "reason", "title", "message"].find(k => typeof fields[k] === "string" && fields[k]);
  const summary = summaryKey ? String(fields[summaryKey]) : tool || "Permission requested";
  if (summaryKey) delete fields[summaryKey];
  const files = fileChanges(fields.changes);
  if (files) delete fields.changes;
  const details = Object.entries(fields).flatMap(([key, value]) =>
    lines(value, key === "command" && typeof value === "string" ? "" : humanKey(key)));
  const parts: Part[] = Object.entries(fields).map(([key, value]) =>
    tool === "Bash" && key === "timeout" && typeof value === "number"
      ? { label: "Time limit", text: value % 60000 ? value / 1000 + " seconds" : value / 60000 + (value === 60000 ? " minute" : " minutes") }
      : { label: humanKey(key), text: lines(value).join("\n"), code: key === "command" || key === "item/command" });
  if (files) {
    details.push(...files.map(({ label, text, code }) => label + ":" + (code ? "\n" : " ") + text));
    parts.push(...files);
  }
  if (summaryKey && tool && tool !== summary) {
    details.unshift(tool);
    if (tool !== "Bash") parts.unshift({ label: "Tool", text: tool });
  }
  return {
    insisted: request.appeal != null,
    explanation: String(request.appeal ?? ""),
    summary,
    parts,
    details: details.join("\n"),
    denial: permission.denial,
  };
}

export function waitingKind(task: Task): string {
  if (task.permissions.length) return explain(task.permissions[0]).insisted ? "Insisting" : "Permission";
  return task.stage === "Needs you" ? "Question" : wasStopped(task) ? "Stopped" : task.stage;
}

export function elapsed(task: Task): string {
  const start = task.stage === "Merging" ? task.merging : task.started;
  if (!start) return "";
  const minutes = Math.floor((Date.now() / 1000 - start) / 60);
  if (minutes < 1) return "Less than a minute";
  return minutes < 60 ? minutes + " min" : Math.floor(minutes / 60) + " hr " + minutes % 60 + " min";
}

export function historyTime(date: Date) {
  const hours = date.getHours(), minutes = date.getMinutes();
  const suffix = minutes ? ":" + String(minutes).padStart(2, "0") : "";
  return (hours % 12 || 12) + suffix + (hours < 12 ? " am" : " pm");
}

/** When work picked up again, for an entry that follows more than an hour of quiet. */
export function wokeAt(at: number, before: number | undefined, now = new Date()): string {
  if (before !== undefined && at - before <= 3600) return "";
  const date = new Date(at * 1000), days = daysAgo(date, now);
  const day = days < 1 ? "Today" : days === 1 ? "Yesterday" : shortDate(date, date.getFullYear() !== now.getFullYear());
  return day + ", " + historyTime(date);
}

const operatorEvents: Record<string, string> = {
  Created: "You created the task", Edit: "You edited the task",
  Ready: "You added the task to the queue", Backlog: "You moved the task to Backlog",
  Place: "You reordered the task", Top: "You moved the task to the top",
  Merged: "You merged the task",
};

const problems: Record<string, string> = {
  Stuck: "Agent got stuck", Unstopped: "The agent did not close completely", Unmerged: "The task was not merged",
};

const workerWriting: Record<string, string> = {
  Note: "Agent note", "Needs you": "Agent question", Review: "Agent report",
  Backlog: "Agent feedback", Stuck: "Agent explanation",
};

// The API returns newest first. Read forward, as a conversation, which also
// distinguishes an answer to a question from instructions after a review.
export function historyItems(rows: Entry[]) {
  let question = false, resuming = false;
  // The start of a merge only times it. The merge itself is the event.
  return rows.filter(row => row.author !== "factory" || row.body !== "Merging").reverse().map(entry => {
    const { author, body } = entry;
    const kind = body === "Needs you" || body.startsWith("Needs you ") ? "Needs you" : body.split(" ", 1)[0];
    const text = body.slice(kind.length).trim();
    let label = "", message = body.trim();
    if (author === "assistant") label = "Agent";
    if (author === "agent" && body === "Created") message = "Agent created the task";
    if (author === "worker") {
      label = workerWriting[kind] || "Agent";
      if (workerWriting[kind]) message = text;
    }
    if (author === "operator") {
      if (kind === "Resume") {
        resuming = true;
        if (text) label = question ? "Your reply" : "Your instructions";
        message = text || operatorEvents.Ready;
      } else if (kind === "Note") {
        label = "Your note";
        message = text;
      } else if (operatorEvents[kind]) {
        message = operatorEvents[kind] + (text ? " — " + text : "");
      }
    }
    if (author === "factory") {
      question = kind === "Needs you";
      if (kind === "Started") {
        message = resuming ? "Agent resumed work" : "Agent started work";
        resuming = false;
      } else if (kind === "Review") message = "Agent submitted the task for review";
      else if (kind === "Needs you") message = text ? "The task could not go to the Backlog — " + text : "Waiting for your answer";
      else if (kind === "Backlog") message = "Task returned to Backlog";
      else if (problems[kind]) {
        // The page shows the other reasons where they matter. This one appears nowhere else.
        message = problems[kind] + (kind === "Unstopped" && text ? " — " + text : "");
      } else if (kind === "Stopped") message = "You stopped the agent";
      else if (kind === "Reserved") message = text + " stayed reserved";
    }
    // Older histories hold whole reports without saying so. They are someone's words, not an event.
    if (!label && message === body.trim() && (message.includes("\n") || message.length > 100)) label = author === "operator" ? "You" : "Agent";
    return { entry, label, message, mine: author === "operator" };
  });
}

export function videoMark(mark: string) {
  const match = /^(\d+(?:\.\d+)?)(?:\s+(.*))?$/.exec(mark);
  return match ? { seconds: Number(match[1]), text: match[2] ?? "" } : null;
}

/** A time in a video, as minutes and seconds. */
export function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}
