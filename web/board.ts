// The board page's logic that needs no page: what the helper sends, and how it is shown in words.

export type Task = {
  id: number;
  title: string;
  brief: string;
  column: string;
  place: number;
  made_by: string;
  made_at: number;
  changed_at: number;
  // The project it belongs to, by name.
  project: string;
  // The model the user chose for it, by id; "" is the default.
  model_choice: string;
  // What the factory keeps on a task it has taken; empty before.
  worktree: string;
  tip?: string;
  branch: string;
  // The model it runs on, in words (before it is taken, the one chosen for it; "" for the default).
  model: string;
  // The program its session runs in ("claude", "codex" or "antigravity"), and all the tokens its
  // sessions read and wrote: every model call reads the whole conversation again, so `usage` says more.
  agent: string;
  tokens: number;
  // What its sessions cost at list prices, whoever paid.
  cost_usd?: number;
  usage?: Usage;
  overage_usd: number;   // its sessions' estimated cost beyond the subscription
  question: string;
  queued: boolean;
  taken_at: number;
  // Why its session rejected it, until the user edits it or moves it; empty otherwise.
  rejected: string;
};

export type FileView = { path: string; name: string; folder: string; openable: boolean };
export type LogEntry = { id: number; task_id: number; at: number; kind: string; by: string; text: string; files: FileView[] };
export type Mark = { seconds: number; text: string };
export type Recording = { name: string; state: string; seconds: number | null; started: number; video: FileView; marks: Mark[] };
/** A request waiting for the user's answer. For one its session insisted on, `your_reason` is the
 * user's reason for the no and `insisted` the session's answer to it (null otherwise). */
export type Approval = {
  id: number;
  tool: string;
  words: string;
  input: string;
  asked_at: number;
  insisted: string | null;
  your_reason: string;
};
/** A session's run now: what it is doing in a few words (its card's), and the whole of it (a command in
 * full, for its dialog alone; "" when the words say it all). */
export type Run = { activity: string; detail: string; since: number; started: number; stopping: boolean };
/** What the factory keeps on one task: its run now, since when its work is being discarded, its
 * approvals waiting, how often its session has insisted, everything said, its plays. */
export type FactoryTask = {
  run: Run | null;
  discarding: number | null;
  approvals: Approval[];
  insists: number;
  log: LogEntry[];
  recordings: Recording[];
};
export type UsageWindow = { utilization: number | null; resets_at: number };
/** The factory's line along the top. */
export type Factory = {
  running: number;
  most: number;
  held: number;
  pool: number;
  usage: Record<string, UsageWindow>;
  usage_limit: number;
  model: string;
  waiting_because: string | null;
  unclean: { worktree: string; why: string }[];
};

export type Request = { what: string; step: string; since: number };

export type Strip = {
  helper: string;
  stopped_because: string | null;
  managed: boolean;
  merging: string | null;
  resources: Record<string, string>;
  activities?: {plugin: string; tool: string; worktree: string; running: boolean; expires: number}[];
  prompts?: string[];
  reports?: Record<string, {resource: string; managed: boolean; summary: string}>;
  running: Request[];
  waiting: Request[];
  stopped_checkouts: { checkout: string; why: string }[];
};

/** A task's tokens over all its sessions' model calls: read and not from the cache, read from the
 * cache, written; how many calls those were; and what its session's conversation holds now, with
 * the most it can (0 where not known). */
export type Usage = { fresh: number; cached: number; written: number; calls: number; context: number; window: number };

/** A model a task may be given: its id ("" is the default), the words for it, and its list prices
 * in US dollars a million tokens, input and output ("$4 / $20"; "" where they are not known). */
export type ModelChoice = { id: string; label: string; price?: string };

/** A model as the task dialog lists it. */
export function modelWords(model: ModelChoice): string {
  if (!model.id) return "Default";
  return model.price ? `${model.label} · ${model.price}` : model.label;
}

export type Snapshot = {
  columns: string[];
  users_columns: string[];
  // What a task may be given: the projects the helper serves, and the models.
  projects: string[];
  models: ModelChoice[];
  tasks: Task[];
  strip: Strip;
  factory: Factory | null;
  factory_tasks: Record<string, FactoryTask>;
};

// What each column holds, said when the pointer rests on its name.
export const COLUMN_NOTES: Record<string, string> = {
  Backlog: "Drafts and ideas, yours and the sessions', and tasks a session rejected. Nothing here is started.",
  Ready: "Yours to put in order: the factory takes the topmost one whose project has a worktree free and whose model's usage allows, when a session is free.",
  Working: "A session is working on it, or is about to.",
  "Needs you": "Its session asked you something, waits for your approval, or insists on a no of yours.",
  Review: "Its session says it is done: yours to look at, then Merge or Send back.",
  Merging: "Its session is merging it into its project's main branch.",
  Done: "In its project's main branch.",
  Stuck: "Its session stopped and cannot go on by itself: Send back with notes to carry on.",
};

/** What the user can do to a task the factory has taken, as the helper allows it now. */
export type Action = "allow" | "deny" | "reply" | "merge" | "send_back" | "discard" | "stop";

export function actionsFor(task: Task, factory: FactoryTask | undefined): Action[] {
  if (factory?.discarding) return [];
  const running = !!factory?.run;
  const going = running || task.queued;
  const actions: Action[] = [];
  if (running && factory!.approvals.length) actions.push("allow", "deny");
  if (task.column === "Needs you" && task.question && !running) actions.push("reply");
  if (task.column === "Review" && !going) actions.push("merge");
  if ((task.column === "Review" || task.column === "Stuck") && !going) actions.push("send_back", "discard");
  if ((task.column === "Backlog" || task.column === "Done") && task.worktree && !going) actions.push("discard");
  if (going) actions.push("stop");
  return actions;
}

/** What a taken task's session is doing now, and for how long apart from it (so the words keep still
 * while the time grows), or null when nothing runs. */
export function activityText(task: Task, factory: FactoryTask | undefined, now: number): { text: string; tail: string } | null {
  if (factory?.discarding) return { text: "discarding its work", tail: duration(now - factory.discarding) };
  const run = factory?.run;
  if (run) return { text: run.stopping ? "stopping" : run.activity, tail: duration(now - run.since) };
  if (task.queued) return { text: "waits for a free session", tail: "" };
  return null;
}

// A line too long for its window, as the HUD's annunciator shows one: it stands still at its start,
// moves along to its end, stands still there, and starts again, all on a clock that starts when its
// text changes.
export const TICKER_SPEED = 45;   // px a second
export const TICKER_HOLD = 1.2;   // s at each end

/** How far along (px) a line `overflow` px too long for its window is shown, `elapsed` seconds after
 * its text last changed. */
export function tickerOffset(elapsed: number, overflow: number, speed = TICKER_SPEED, hold = TICKER_HOLD): number {
  if (overflow <= 0) return 0;
  const travel = overflow / speed;
  const into = Math.max(0, elapsed) % (hold + travel + hold);
  return Math.min(overflow, Math.max(0, (into - hold) * speed));
}

/** The last thing said of a task that tells how it stands (its session's finish, why it stopped),
 * passing over the factory's own lists of what it took and recorded. */
export function lastWord(log: LogEntry[]): LogEntry | undefined {
  return log.findLast((entry) => entry.kind !== "recordings" && entry.kind !== "taken");
}

/** Text as a sentence: ended by one full stop, whether or not it came with one. */
export function sentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/** An estimated cost in US dollars, marked as an estimate, or nothing for none. */
export function money(usd: number): string {
  if (!usd) return "";
  return usd < 0.01 ? "under ~$0.01" : `~$${usd.toFixed(2)}`;
}

/** A time in a video, as minutes and seconds. */
export function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/** Who made a task in Backlog or Ready and when, and what its sessions cost beyond the subscription if
 * any did; before them its project, where the helper serves `several`, and the model chosen for it. */
export function madeFacts(task: Task, now: number, several = false): string {
  return [several ? task.project : "", task.model, task.made_by, task.made_at ? ago(now - task.made_at) : "", money(task.overage_usd)]
    .filter(Boolean).join(" · ");
}

/** A count of tokens, short: 640, 184k, 2.3M. */
export function count(tokens: number): string {
  if (!tokens || tokens <= 0) return "0";
  if (tokens < 1000) return String(tokens);
  if (tokens < 999_500) return `${Math.round(tokens / 1000)}k`;
  return `${(tokens / 1_000_000).toFixed(1)}M`;
}

/** How many tokens, in a word. */
export function tokensWords(tokens: number): string {
  return !tokens || tokens <= 0 ? "" : `${count(tokens)} tokens`;
}

/** A cost at list prices, or nothing for none. */
export function listCost(usd: number | undefined): string {
  if (!usd) return "";
  return usd < 0.01 ? "under $0.01 list" : `$${usd.toFixed(2)} list`;
}

/** Whether a task's tokens are known in their parts. One taken before they were kept has only its sum. */
function counted(usage: Usage | undefined): usage is Usage {
  return !!usage && usage.fresh + usage.cached + usage.written > 0;
}

/** What a session's conversation holds now, against the most it can where that is known. */
export function contextWords(usage: Usage | undefined): string {
  if (!usage || usage.context <= 0) return "";
  return usage.window > 0 ? `context ${count(usage.context)} of ${count(usage.window)}` : `context ${count(usage.context)}`;
}

/** A task's tokens for its card: what its sessions wrote, which is their work, and how full the
 * conversation is, which is what each further model call reads. Not the sum of all they read: that
 * counts the conversation again for every call. */
export function usageFacts(task: Task): string[] {
  if (!counted(task.usage)) return [tokensWords(task.tokens)].filter(Boolean);
  return [`wrote ${count(task.usage.written)}`, contextWords(task.usage)].filter(Boolean);
}

/** A task's tokens in full, for its dialog; nothing where they are not known in their parts. */
export function usageLine(task: Task): string {
  const usage = task.usage;
  if (!counted(usage)) return "";
  const calls = usage.calls > 0 ? `${usage.calls} model ${usage.calls === 1 ? "call" : "calls"}: ` : "";
  const read = `read ${count(usage.fresh)} new and ${count(usage.cached)} from the cache, wrote ${count(usage.written)}`;
  const holds = usage.context > 0
    ? ` The conversation holds ${count(usage.context)}${usage.window > 0 ? ` of ${count(usage.window)}` : ""} tokens now.`
    : "";
  return `${calls}${read}.${holds}`;
}

/** The facts of a taken task, for its card and its dialog; its project first, where the helper serves
 * `several`. */
export function takenFacts(task: Task, factory?: FactoryTask, several = false): string[] {
  const facts: string[] = [];
  if (several && task.project) facts.push(task.project);
  if (task.worktree) facts.push(`worktree ${task.worktree}`);
  if (task.model) facts.push(task.model);
  const cost = listCost(task.cost_usd);
  if (cost) facts.push(cost);
  facts.push(...usageFacts(task));
  // What of that was beyond the subscription.
  const over = money(task.overage_usd);
  if (over) facts.push(`${over} over plan`);
  const insists = factory?.insists ?? 0;
  if (insists) facts.push(insists === 1 ? "insisted once" : `insisted ${insists} times`);
  return facts;
}

/** How long a span of seconds is, in a word or two. */
export function duration(seconds: number): string {
  if (seconds < 60) return "under a minute";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h`;
  return `${Math.floor(hours / 24)} days`;
}

/** How long ago something was, `seconds` before now. */
export function ago(seconds: number): string {
  return seconds < 60 ? "just now" : `${duration(seconds)} ago`;
}

/** The first lines of a brief, for its card: blank lines left out, and an ellipsis if there is more. */
export function briefPreview(brief: string, lines = 3, characters = 220): string {
  const kept = brief.split(/\r?\n/).map((line) => line.trim()).filter((line) => line !== "");
  let text = kept.slice(0, lines).join("\n");
  let more = kept.length > lines;
  if (text.length > characters) {
    text = text.slice(0, characters).trimEnd();
    more = true;
  }
  return more ? `${text}…` : text;
}

/** A card's box in its list, in the list's own space: where the layout puts it, not where it is drawn
 * while it slides. */
export type Box = { left: number; top: number; width: number; height: number };

/** Where a dragged card would land among a list's other cards, given their boxes in the list's order
 * and the pointer in the list's space: the number of cards before it. In a grid, filled left to right
 * and top to bottom, a card is before the pointer when its row is above it, or when it is in the
 * pointer's row and its middle is to the left; in a list of one card a row, when its middle is
 * above the pointer. */
export function slotIndex(boxes: Box[], x: number, y: number, grid: boolean): number {
  let index = 0;
  for (const box of boxes) {
    const before = grid
      ? y >= box.top + box.height || (y >= box.top && x > box.left + box.width / 2)
      : y > box.top + box.height / 2;
    if (before) index++;
  }
  return index;
}

/** The board with a task moved to `index` (0 the top) among the other tasks of `column`, as the
 * helper will have it once it has the move: for the page to show it before the helper answers. */
export function movedLocally(snapshot: Snapshot, id: number, column: string, index: number): Snapshot {
  const tasks = snapshot.tasks.map((task) => ({ ...task }));
  const moved = tasks.find((task) => task.id === id);
  if (!moved) return snapshot;
  const from = moved.column;
  const order = (column: string) => tasks
    .filter((task) => task.column === column && task.id !== id)
    .sort((a, b) => a.place - b.place || a.id - b.id);
  const into = order(column);
  into.splice(Math.max(0, Math.min(index, into.length)), 0, moved);
  if (from !== column) {
    moved.column = column;
    moved.rejected = "";
    order(from).forEach((task, place) => (task.place = place));
  }
  into.forEach((task, place) => (task.place = place));
  return { ...snapshot, tasks };
}

/** The tasks of one column, top first. */
export function columnTasks(tasks: Task[], column: string): Task[] {
  return tasks.filter((task) => task.column === column).sort((a, b) => a.place - b.place || a.id - b.id);
}

/** The tasks the board shows when it shows one project's alone ("" shows every project's). */
export function shownTasks(tasks: Task[], project: string): Task[] {
  return project ? tasks.filter((task) => task.project === project) : tasks;
}

/** Where a task let go at `index` among the cards shown of `column` goes among all the column's
 * tasks, while the board shows `project`'s alone: before the card it was let go before, or after the
 * last one shown. Counted, as the helper counts, without the task itself. */
export function wholeIndex(tasks: Task[], column: string, project: string, id: number, index: number): number {
  const others = columnTasks(tasks, column).filter((task) => task.id !== id);
  if (!project) return Math.max(0, Math.min(index, others.length));
  const shown = shownTasks(others, project);
  if (!shown.length) return others.length;
  if (index >= shown.length) return others.indexOf(shown[shown.length - 1]) + 1;
  return others.indexOf(shown[Math.max(0, index)]);
}
export type Tone = "" | "busy" | "bad";
/** One slot of the line along the top: `key` names it from one board to the next, `tail` is a short
 * part that changes by itself (a time), shown apart from the words, and `weight` its share of the
 * line's width, which never follows its words. */
export type StripItem = { key: string; label: string; text: string; tail: string; tone: Tone; weight: number };

/** Whether the page hears the helper, for the tag beside Managed: null while it does, and otherwise
 * whether it is trying again or has no key to try with. */
export function linkState(live: boolean, lost: boolean): { text: string; tone: Tone } | null {
  if (live) return null;
  return lost ? { text: "Not connected", tone: "bad" } : { text: "Connecting…", tone: "busy" };
}

function item(key: string, label: string, text: string, tone: Tone, weight: number, tail = ""): StripItem {
  return { key, label, text, tail, tone, weight };
}

/** The line along the top of the board, slot by slot, `now` in seconds: what has stopped first, then
 * resource owners and queued work
 * and the optional factory. */
export function stripItems(strip: Strip, factory: Factory | null, now: number): StripItem[] {
  const items: StripItem[] = [];
  if (strip.stopped_because) {
    items.push(item("helper", "Helper", `stopped: ${strip.stopped_because}. Reset it on its tray icon.`, "bad", 3));
  }
  for (const stopped of strip.stopped_checkouts) {
    items.push(item(`stopped:${stopped.checkout}`, stopped.checkout, `stopped: ${stopped.why}`, "bad", 2));
  }
  for (const unclean of factory?.unclean ?? []) {
    items.push(item(`unclean:${unclean.worktree}`, `Worktree ${unclean.worktree}`, `not given out: ${unclean.why}`, "bad", 2));
  }

  for (const [key, owner] of Object.entries(strip.resources)) {
    if (key === "merge") continue;
    const reports = Object.values(strip.reports ?? {}).filter((report) => report.resource === key);
    const text = [owner || "available", ...reports.map((report) => report.summary)].join(" · ");
    items.push(item("resource:" + key, key, text, owner ? "busy" : "", 3));
  }

  // One request's time stands apart from its words; with a merge or several, each says its own.
  const alone = !strip.merging && strip.running.length === 1;
  const doing = [
    ...(strip.prompts ?? []).map((checkout) => `awaiting your decision in ${checkout}`),
    ...(strip.activities ?? []).map((a) =>
      `${a.plugin}.${a.tool} in ${a.worktree} · ${a.running ? "running" : "waiting to start"} · ${Math.max(0, Math.ceil(a.expires - now))} s left`),
    ...(strip.merging ? [`merging ${strip.merging} into main`] : []),
    ...strip.running.map((running) => `${running.what}: ${running.step}${alone ? "" : `, ${duration(now - running.since)}`}`),
  ];
  items.push(item("now", "Now", doing.join("; ") || "nothing", doing.length ? "busy" : "", 3,
    alone ? duration(now - strip.running[0].since) : ""));

  items.push(item("waiting", "Waiting", strip.waiting.length
    ? strip.waiting.map((request) => `${request.what}: ${request.step} (${duration(now - request.since)})`).join("; ")
    : "nothing", "", 2));

  if (factory) {
    const windows = Object.entries(factory.usage)
      .filter(([, window]) => window.resets_at > now && window.utilization !== null)
      .map(([name, window]) => `${name.replace(/_/g, "-")} ${Math.round(window.utilization! * 100)}%`);
    let text = `${factory.running} of ${factory.most} sessions running, ${factory.held} of ${factory.pool} worktrees held`;
    text += `, ${factory.model}`;
    if (windows.length) text += `; usage ${windows.join(", ")}`;
    if (factory.waiting_because) text += `; Ready waits because ${factory.waiting_because}`;
    items.push(item("factory", "Factory", text, factory.running || factory.waiting_because ? "busy" : "", 4));
  }
  return items;
}
