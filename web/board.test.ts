import { expect, test } from "bun:test";
import { page } from "./build";
import { type Task, type Entry, historyItems, historyTime, finishedGroups, wokeAt, videoMark, cardText, explain,
  report, stuckReason, submittedReport, placeOf, waitingKind, waitingOrder, moved, projectColor, elapsed, clock } from "./board";

const task = (stage: Task["stage"], fields: Partial<Task> = {}): Task => ({
  stage, id: 1, title: "Test", brief: "", tree: "", run: "", tip: "",
  permissions: [], ...fields,
});
const permission = (request: object) => ({ id: 4, denial: "Keep the original.", request: JSON.stringify(request) });

test("each task has one place on the board without changing its stage", () => {
  const busy = task("Working", { permissions: [permission({ tool: "Read" })] });
  expect([task("Review"), task("Stuck"), busy, task("Needs you")].map(placeOf)).toEqual(Array(4).fill("Needs you"));
  expect(["Working", "Merging", "Ready", "Backlog", "Done"].map(stage => placeOf(task(stage as Task["stage"]))))
    .toEqual(["Now", "Now", "Next", "Backlog", "Done"]);
  expect(busy.stage).toBe("Working");
});

test("tasks waiting longest come first and new ones join at the end", () => {
  const old = task("Review", { id: 1, changed: 10 }), later = task("Stuck", { id: 2, changed: 20 });
  const first = waitingOrder([later, task("Done"), old], []);
  expect(first.map(w => w.task.id)).toEqual([1, 2]);
  // An older permission request that turns up now still goes last. A second wait counts as new.
  const shown = first.map(w => w.key);
  const request = task("Working", { id: 3, changed: 5, permissions: [permission({ tool: "Read" })] });
  expect(waitingOrder([request, later, old], shown).map(w => w.task.id)).toEqual([1, 2, 3]);
  expect(waitingOrder([later, { ...old, changed: 30 }], shown).map(w => w.task.id)).toEqual([2, 1]);
});

test("a dropped card lands at its place among its new stage", () => {
  const tasks = [task("Backlog", { id: 1 }), task("Ready", { id: 2 }), task("Backlog", { id: 3 }), task("Ready", { id: 4 })];
  const ready = (list: Task[]) => list.filter(t => t.stage === "Ready").map(t => t.id);
  expect(ready(moved(tasks, 1, "Ready", 1))).toEqual([2, 1, 4]);
  expect(ready(moved(tasks, 1, "Ready", 2))).toEqual([2, 4, 1]);
  expect(ready(moved(tasks, 4, "Ready", 0))).toEqual([4, 2]);
  expect(tasks[0].stage).toBe("Backlog");
});

test("a project's color comes from its name", () => {
  expect(["Breakwater", "Tossup", "Pier"].map(projectColor)).toEqual(["green", "red", "blue"]);
});

test("a merge is timed from its own start", () => {
  const now = Date.now() / 1000;
  expect(elapsed(task("Merging", { started: now - 7200, merging: now - 130 }))).toBe("2 min");
  expect(elapsed(task("Working", { started: now - 3700 }))).toBe("1 hr 1 min");
  expect(elapsed(task("Merging"))).toBe("");
});

test("permission previews leave full commands and context for the actual decision", () => {
  const original = { tool: "Bash", input: { command: "python check.py", description: "Check the build." }, id: "private" };
  const item = permission(original);
  expect(waitingKind(task("Working", { permissions: [item] }))).toBe("Permission");
  expect(explain(item).details).toBe("Bash\npython check.py");
  const timed = permission({ tool: "Bash", input: { ...original.input, timeout: 600000 } });
  expect(explain(timed).parts).toEqual([
    { label: "Command", text: "python check.py", code: true }, { label: "Time limit", text: "10 minutes" }]);
  const retry = permission({ original, appeal: "It works on a copy." });
  expect(explain(retry)).toMatchObject({ insisted: true, explanation: "It works on a copy.", denial: item.denial });
  expect(waitingKind(task("Working", { permissions: [retry] }))).toBe("Insisting");
});

test("structured permissions preserve scope, working directory, and nested values", () => {
  const item = permission({ method: "item/permissions/requestApproval", details: {
    threadId: "hidden", reason: "Run the tests", cwd: "C:\\Work", permissions: { network: false, write: ["one", "two"] },
  }});
  const request = explain(item);
  expect(request.summary).toBe("Run the tests");
  expect(request.details).toContain("Cwd: C:\\Work");
  expect(request.details).toContain("Permissions / Network: false");
  expect(request.details).toContain("Write / 2: two");
  expect(request.details).not.toContain("hidden");
  expect(explain(permission({ name: "Save", rawInput: { file: "clip.mp4" } })).details).toBe("File: clip.mp4");
});

test("a Codex request shows its item, how long it lasts, and nothing twice", () => {
  const ids = { threadId: "hidden", turnId: "hidden", itemId: "hidden", startedAtMs: 1, approvalId: null, availableDecisions: ["accept"] };
  const command = { command: "npm test", cwd: "C:\\Work" };
  const item = { ...command, commandActions: [{ type: "unknown", command: "npm test" }], source: "agent", processId: "12", exitCode: null, aggregatedOutput: null };
  const run = { method: "item/commandExecution/requestApproval", details: { ...ids, ...command, reason: "Needs the network" }, item };
  const shown = [{ label: "Tool", text: "Command Execution" }, { label: "Command", text: "npm test", code: true }, { label: "Cwd", text: "C:\\Work", code: false }];
  expect(explain(permission(run))).toMatchObject({ summary: "Needs the network", parts: shown });
  // Only the item may say what would run. If the two differ, both are shown.
  expect(explain(permission({ ...run, details: { ...ids, reason: "Needs the network" } })).parts).toEqual(shown);
  expect(explain(permission({ ...run, item: { ...item, command: "npm publish" } })).parts.map(part => part.text)).toContain("npm publish");
  expect(explain(permission({ original: run, appeal: "Please" }))).toMatchObject({ insisted: true, parts: shown });

  const grant = explain(permission({ method: "item/permissions/requestApproval", details: { ...ids, cwd: "C:\\Work", permissions: { network: { enabled: true } } }, lasts: "Until this turn ends" }));
  expect(grant.parts.at(-1)).toEqual({ label: "Lasts", text: "Until this turn ends", code: false });
  expect(grant.details).toContain("Lasts: Until this turn ends");

  const root = explain(permission({ method: "item/fileChange/requestApproval", details: { ...ids, grantRoot: "C:\\Work" }, lasts: "Until this session ends" }));
  expect(root.parts.map(part => part.text)).toEqual(["C:\\Work", "Until this session ends"]);

  const changed = (changes: unknown) => explain(permission({ method: "item/fileChange/requestApproval", details: { ...ids, reason: null }, item: { changes } })).parts;
  expect(changed([{ path: "a", kind: { type: "delete" }, diff: "old" }, { path: "b", kind: { type: "update", move_path: "c" }, diff: "" }])).toEqual([
    { label: "Deleted file", text: "a" }, { label: "Contents", text: "old", code: true },
    { label: "Changed file", text: "b" }, { label: "Moved to", text: "c" }, { label: "Changes", text: "(empty)", code: true }]);
  // Nothing unfamiliar is dropped.
  expect(changed([{ path: "a", kind: { type: "add" }, diff: "new", mode: "777" }])[0].text).toContain("Mode: 777");
  expect(changed([{ path: "a", kind: { type: "update", mode: "777" }, diff: "new" }])[0].text).toContain("777");
  // Requests stored before Tossup kept the item.
  expect(explain(permission({ method: "item/fileChange/requestApproval", details: ids }))).toMatchObject({ summary: "File Change", parts: [] });
});

test("card text shortens paths without hiding errors or changing the report", () => {
  expect(cardText("Check C:\\work\\app\\test.log and /tmp/demo/out.txt")).toBe("Check test.log and out.txt");
  expect(cardText("Check C:\\My Projects\\Demo\\fog test.log")).toBe("Check fog test.log");
  for (const text of ["Support tcp/udp/icmp", "Fix input/output/timing", "See https://example.com/docs/page"]) {
    expect(cardText(text)).toBe(text);
  }
  expect(report(task("Stuck", { outcome: "Stuck Commit open edits", report: "Review old" }))).toBe("");
  expect(report(task("Backlog", { report: "Backlog No files", reported: 1, edited: 2 }))).toBe("");
  expect(report(task("Backlog", { report: "Backlog No files", reported: 2, edited: 1 }))).toBe("No files");
  expect(report(task("Needs you", { report: "Needs you Where?" }))).toBe("Where?");
});

test("history keeps agent writing distinct from actions, including identical words", () => {
  const row = (author: string, body: string): Entry => ({ author, body, at: 1, id: 1 });
  const rows = [
    row("factory", "Merging"), row("factory", "Started"), row("operator", "Resume Keep the lock."),
    row("factory", "Needs you "), row("worker", "Needs you Keep the lock?"),
    row("worker", "Note Created"), row("assistant", "Started"),
    row("operator", "Ready "), row("agent", "Created"),
  ];
  expect(historyItems(rows).map(({ label, message }) => [label, message])).toEqual([
    ["", "Agent created the task"], ["", "You added the task to the queue"],
    ["Agent", "Started"], ["Agent note", "Created"],
    ["Agent question", "Keep the lock?"], ["", "Waiting for your answer"],
    ["Your reply", "Keep the lock."], ["", "Agent resumed work"],
  ]);
  expect(historyItems([row("operator", "Created")])[0].message).toBe("You created the task");
  // Sent back to the queue without instructions.
  expect(historyItems([row("factory", "Started"), row("operator", "Resume ")]).map(item => [item.label, item.message]))
    .toEqual([["", "You added the task to the queue"], ["", "Agent resumed work"]]);
  expect(historyItems([row("operator", "Resume Retry"), row("factory", "Review ")])[1].label)
    .toBe("Your instructions");
  // Older reports carry no label. Short events do not either, and stay events.
  expect(historyItems([row("factory", "Main is at 47fe6eb.\n\nStill open: frame time."), row("operator", "Merge")]).map(item => item.label))
    .toEqual(["", "Agent"]);
});

test("a stopped task is told apart from one that got stuck", () => {
  const stopped = task("Stuck", { outcome: "Stopped ", report: "Stuck Old reason" });
  expect([waitingKind(stopped), stuckReason(stopped), report(stopped)]).toEqual(["Stopped", "", ""]);
  const failed = task("Stuck", { outcome: "Stuck Two\nlines", report: "Stuck Old reason", reported: 1, started: 2 });
  expect([waitingKind(failed), stuckReason(failed), report(failed)]).toEqual(["Stuck", "Two\nlines", ""]);
  const said = task("Stuck", { outcome: "Stuck ", report: "Stuck No license", reported: 3, started: 2 });
  expect([stuckReason(said), report(said)]).toEqual(["", "No license"]);
  const asked = task("Stuck", { outcome: "Stuck Unconfirmed", report: "Needs you Recover it?", reported: 3, started: 2 });
  expect([stuckReason(asked), report(asked)]).toEqual(["Unconfirmed", "Recover it?"]);
  expect(report({ ...asked, started: 4 })).toBe("");
  const row = (body: string): Entry => ({ author: "factory", body, at: 1, id: 1 });
  expect(historyItems([row("Unmerged Branch\nmoved"), row("Stopped "), row("Reserved device"), row("Stuck No client")])
    .map(({ label, message }) => [label, message])).toEqual([
    ["", "Agent got stuck"], ["", "device stayed reserved"],
    ["", "You stopped the agent"], ["", "The task was not merged"]]);
});

test("history clock drops whole-hour minutes and keeps midnight and noon distinct", () => {
  const time = (hour: number, minute: number) => historyTime(new Date(2026, 11, 27, hour, minute));
  expect(time(0, 0)).toBe("12 am");
  expect(time(12, 0)).toBe("12 pm");
  expect(time(9, 0)).toBe("9 am");
  expect(time(23, 51)).toBe("11:51 pm");
  expect(time(14, 5)).toBe("2:05 pm");
});

test("the newest submission remains the report when notes follow it", () => {
  const entries = ["Note Extra context", "Review Latest pass", "Review First pass"]
    .map((body, i) => ({ author: "worker", body, at: 3 - i, id: 3 - i }));
  expect(submittedReport(entries)).toBe("Latest pass");
  expect(submittedReport(entries.slice(0, 1))).toBe("");
});

test("recording times read as minutes and seconds", () => {
  expect([9.741, 125].map(clock)).toEqual(["0:09", "2:05"]);
});

test("recording marks retain fractional seconds and plain labels", () => {
  expect(videoMark("8.25 View returned")).toEqual({ seconds: 8.25, text: "View returned" });
  expect(videoMark("0 Start")).toEqual({ seconds: 0, text: "Start" });
  expect(videoMark("Camera locked")).toBeNull();
});

test("the packaged page is built from this source", async () => {
  const lines = (text: string) => text.replaceAll("\r\n", "\n");
  expect(lines(await Bun.file(import.meta.dir + "/../tossup/board.html").text()) === lines(await page())).toBe(true);
});

test("finished tasks group by day, then month, then year", () => {
  const on = (...date: [number, number, number, number?, number?]) => new Date(...date).getTime() / 1000;
  const groups = (now: Date, ...times: number[]) => finishedGroups(
    times.map((finished, id) => ({ id, finished, title: "", brief: "", stage: "Done", tree: "", run: "", tip: "", permissions: [] })), now)
    .map(({ label, tasks }) => [label, ...tasks.map(({ when }) => when)]);
  expect(groups(new Date(2026, 11, 28, 9), on(2026, 11, 27, 23, 59), on(2026, 11, 28, 8), on(2026, 11, 28, 0, 5), on(2026, 11, 22, 12),
    on(2026, 11, 21, 12), on(2026, 11, 2), on(2026, 10, 30), on(2026, 0, 4), on(2025, 11, 31), on(2025, 2, 1))).toEqual([
    ["Today", "8 am", "12:05 am"], ["Yesterday", "11:59 pm"], ["Tuesday", "12 pm"], ["Earlier this month", "Dec 21", "Dec 2"],
    ["November", "Nov 30"], ["January", "Jan 4"], ["2025", "Dec 31", "Mar 1"],
  ]);
  expect(groups(new Date(2026, 0, 3, 9), on(2025, 11, 30, 12), on(2025, 11, 20), on(2025, 7, 9), on(2025, 6, 9), on(2024, 6, 9))).toEqual([
    ["Tuesday", "12 pm"], ["December", "Dec 20"], ["August", "Aug 9"], ["Earlier in 2025", "Jul 9"], ["2024", "Jul 9"],
  ]);
});

test("a history entry shows its time only after an hour of quiet", () => {
  const now = new Date(2026, 11, 28, 15), at = (...date: [number, number, number, number]) => new Date(...date).getTime() / 1000;
  const noon = at(2026, 11, 28, 12);
  expect(wokeAt(noon, undefined, now)).toBe("Today, 12 pm");
  expect(wokeAt(noon, noon - 3600, now)).toBe("");
  expect(wokeAt(noon, noon - 3601, now)).toBe("Today, 12 pm");
  expect(wokeAt(at(2026, 11, 27, 9), undefined, now)).toBe("Yesterday, 9 am");
  expect(wokeAt(at(2025, 11, 26, 9), undefined, now)).toBe("Dec 26, 2025, 9 am");
});
