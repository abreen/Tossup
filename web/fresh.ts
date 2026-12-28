export const tabs = ["Needs you", "Working", "Ready", "Backlog", "Done"] as const;
export type Tab = typeof tabs[number];
export type Permission = { id: number; request: string; denial: string };
export type Task = {
  id: number;
  title: string;
  brief: string;
  stage: Tab | "Review" | "Stuck" | "Merging";
  tree: string;
  run: string;
  tip: string;
  permissions: Permission[];
  started?: number;
  reported?: number;
  edited?: number;
  changed?: number;
  outcome?: string;
  report?: string;
  cost: number;
  tokens: number;
};
export type Board = { project: { name: string; archived: number }; tasks: Task[] };
export type Entry = { id: number; author: string; body: string; at: number; permission?: Permission };
export type Attachment = { name: string; marks?: string[] };

export function submittedReport(rows: Entry[]): string {
  const submission = rows.find(row => row.author === "worker" && row.body.startsWith("Review "));
  return submission?.body.slice("Review ".length).trim() ?? "";
}

export function tabOf(task: Task): Tab {
  if (task.permissions.length || task.stage === "Review" || task.stage === "Stuck") return "Needs you";
  return task.stage === "Merging" ? "Working" : task.stage;
}

export function startTab(tasks: Task[]): Tab {
  return tabs.find(tab => tab !== "Done" && tasks.some(t => tabOf(t) === tab)) ?? "Backlog";
}

export function report(task: Task): string {
  if (task.stage === "Stuck" && task.outcome?.startsWith("Stuck ") && task.outcome.trim() !== "Stuck") {
    return task.outcome.slice(6);
  }
  if (task.stage === "Backlog" && (!task.report?.startsWith("Backlog ") ||
      (task.reported ?? 0) <= (task.edited ?? 0))) return "";
  return (task.report ?? "").replace(/^(Review|Needs you|Stuck|Backlog|Note) /, "");
}

// Keep card summaries short. The full command and its paths stay visible at decision time.
export function cardText(text: string): string {
  return text
    .replace(/[A-Za-z]:\\(?:[^\\/:*?"<>|\r\n]+\\)*/g, "")
    .replace(/(?:[A-Za-z]:\/|\/)[^\s"'<>]*\/([^\s\/"'<>]+)/g, "$1");
}

function humanKey(key: string): string {
  const text = key.replace(/[_/]/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

type Fields = Record<string, unknown>;
function lines(value: unknown, label = ""): string[] {
  if (value && typeof value === "object") {
    const parts = Object.entries(value);
    if (!parts.length) return [label + " (empty)"];
    return parts.flatMap(([key, field]) =>
      lines(field, [label, Array.isArray(value) ? String(Number(key) + 1) : humanKey(key)].filter(Boolean).join(" / ")));
  }
  return [(label ? label + ": " : "") + (value === "" ? "(empty)" : String(value))];
}

// Workers send tool/input, method/details, or a native toolCall. Preserve arguments,
// including working directory and scope, without showing the transport envelope.
export function explain(permission: Permission) {
  const request = JSON.parse(permission.request);
  const action = request.original ?? request;
  const fields: Fields = {};
  for (const [key, value] of Object.entries(action)) {
    if (["tool", "method", "name", "id", "toolCallId"].includes(key)) continue;
    if (["input", "details", "args", "rawInput"].includes(key) &&
        value && typeof value === "object" && !Array.isArray(value)) {
      for (const [k, v] of Object.entries(value)) {
        if (key === "details" && ["threadId", "turnId", "itemId", "approvalId"].includes(k)) continue;
        fields[k in fields ? key + "/" + k : k] = v;
      }
    } else fields[key] = value;
  }
  const method = String(action.method ?? "").replace(/^item\//, "").replace(/\/requestApproval$/, "");
  const tool = action.tool || action.name || humanKey(method);
  const summaryKey = ["description", "reason", "title", "message"].find(k => typeof fields[k] === "string" && fields[k]);
  const summary = summaryKey ? String(fields[summaryKey]) : tool || "Permission requested";
  if (summaryKey) delete fields[summaryKey];
  const details = Object.entries(fields).flatMap(([key, value]) =>
    lines(value, key === "command" && typeof value === "string" ? "" : humanKey(key)));
  if (summaryKey && tool && tool !== summary) details.unshift(tool);
  return {
    insisted: request.appeal != null,
    explanation: String(request.appeal ?? ""),
    summary,
    preview: summaryKey ? summary : [summary, details[0]].filter(Boolean).join(" — "),
    details: details.join("\n"),
    denial: permission.denial,
  };
}

export function waiting(task: Task) {
  if (task.permissions.length) {
    const request = explain(task.permissions[0]);
    return { kind: request.insisted ? "Insisting" : "Permission",
      text: request.explanation || request.preview };
  }
  return { kind: task.stage === "Needs you" ? "Question" : task.stage, text: report(task).split(/\n\s*\n/)[0] };
}

export function elapsed(task: Task): string {
  const start = task.stage === "Working" ? task.started : undefined;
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

const operatorEvents: Record<string, string> = {
  Created: "You created the task", Edit: "You edited the task",
  Ready: "You moved the task to Ready", Backlog: "You moved the task to Backlog",
  Place: "You reordered the task", Top: "You moved the task to the top",
  Merged: "You merged the task",
};

const workerWriting: Record<string, string> = {
  Note: "Agent note", "Needs you": "Agent question", Review: "Agent report",
  Backlog: "Agent feedback", Stuck: "Agent explanation",
};

// The API returns newest first. Keep that order for display, but read forward
// to distinguish an answer to a question from instructions after a review.
export function historyItems(rows: Entry[]) {
  let question = false, resuming = false;
  return [...rows].reverse().map(entry => {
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
        label = question ? "Your reply" : "Your instructions";
        message = text;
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
      else if (kind === "Needs you") message = "Waiting for your answer";
      else if (kind === "Backlog") message = "Task returned to Backlog";
      else if (kind === "Stuck") message = text ? "Task stopped — " + text : "Task stopped";
    }
    return { entry, label, message };
  }).reverse();
}

export function videoMark(mark: string) {
  const match = /^(\d+(?:\.\d+)?)(?:\s+(.*))?$/.exec(mark);
  return match ? { seconds: Number(match[1]), text: match[2] ?? "" } : null;
}
