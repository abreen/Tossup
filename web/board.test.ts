import { expect, test } from "bun:test";
import { page } from "./build";
import { type Task, type Entry, historyItems, historyTime, videoMark, cardText, explain,
  report, submittedReport, placeOf, waitingKind, waitingOrder, moved, projectColor, elapsed, clock } from "./board";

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

test("card text shortens paths without hiding errors or changing the report", () => {
  expect(cardText("Check C:\\work\\app\\test.log and /tmp/demo/out.txt")).toBe("Check test.log and out.txt");
  expect(cardText("Check C:\\My Projects\\Demo\\fog test.log")).toBe("Check fog test.log");
  for (const text of ["Support tcp/udp/icmp", "Fix input/output/timing", "See https://example.com/docs/page"]) {
    expect(cardText(text)).toBe(text);
  }
  expect(report(task("Stuck", { outcome: "Stuck Commit open edits", report: "Review old" }))).toBe("Commit open edits");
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
    ["", "Agent resumed work"], ["Your reply", "Keep the lock."],
    ["", "Waiting for your answer"], ["Agent question", "Keep the lock?"],
    ["Agent note", "Created"], ["Agent", "Started"],
    ["", "You added the task to the queue"], ["", "Agent created the task"],
  ]);
  expect(historyItems([row("operator", "Created")])[0].message).toBe("You created the task");
  expect(historyItems([row("operator", "Resume Retry"), row("factory", "Review ")])[0].label)
    .toBe("Your instructions");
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
