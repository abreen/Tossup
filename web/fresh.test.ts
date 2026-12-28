import { expect, test } from "bun:test";
import { type Task, type Entry, historyItems, historyTime, videoMark, cardText, explain,
  report, submittedReport, startTab, tabOf, waiting } from "./fresh";

const task = (stage: Task["stage"], fields: Partial<Task> = {}): Task => ({
  stage, id: 1, title: "Test", brief: "", tree: "", run: "", tip: "",
  tokens: 0, cost: 0, permissions: [], ...fields,
});
const permission = (request: object) => ({ id: 4, denial: "Keep the original.", request: JSON.stringify(request) });

test("each task belongs to one board tab without changing its stage", () => {
  const busy = task("Working", { permissions: [permission({ tool: "Read" })] });
  expect([task("Review"), task("Stuck"), busy, task("Needs you")].map(tabOf)).toEqual(Array(4).fill("Needs you"));
  expect(tabOf(task("Merging"))).toBe("Working");
  expect(startTab([task("Backlog"), task("Done")])).toBe("Backlog");
  expect(startTab([task("Backlog"), busy])).toBe("Needs you");
  expect(busy.stage).toBe("Working");
});

test("permission previews leave full commands and context for the actual decision", () => {
  const original = { tool: "Bash", input: { command: "python check.py", description: "Check the build." }, id: "private" };
  const item = permission(original);
  expect(waiting(task("Working", { permissions: [item] }))).toEqual({ kind: "Permission", text: "Check the build." });
  expect(explain(item).details).toBe("Bash\npython check.py");
  const retry = permission({ original, appeal: "It works on a copy." });
  expect(explain(retry)).toMatchObject({ insisted: true, explanation: "It works on a copy.", denial: item.denial });
  expect(waiting(task("Working", { permissions: [retry] })).kind).toBe("Insisting");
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
  expect(report(task("Stuck", { outcome: "Stuck Commit open edits", report: "Review old" }))).toBe("Commit open edits");
  expect(report(task("Backlog", { report: "Backlog No files", reported: 1, edited: 2 }))).toBe("");
  expect(report(task("Backlog", { report: "Backlog No files", reported: 2, edited: 1 }))).toBe("No files");
  expect(report(task("Needs you", { report: "Needs you Where?" }))).toBe("Where?");
});

test("history keeps agent writing distinct from actions, including identical words", () => {
  const row = (author: string, body: string): Entry => ({ author, body, at: 1, id: 1 });
  const rows = [
    row("factory", "Started"), row("operator", "Resume Keep the lock."),
    row("factory", "Needs you "), row("worker", "Needs you Keep the lock?"),
    row("worker", "Note Created"), row("assistant", "Started"),
    row("operator", "Ready "), row("agent", "Created"),
  ];
  expect(historyItems(rows).map(({ label, message }) => [label, message])).toEqual([
    ["", "Agent resumed work"], ["Your reply", "Keep the lock."],
    ["", "Waiting for your answer"], ["Agent question", "Keep the lock?"],
    ["Agent note", "Created"], ["Agent", "Started"],
    ["", "You moved the task to Ready"], ["", "Agent created the task"],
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

test("recording marks retain fractional seconds and plain labels", () => {
  expect(videoMark("8.25 View returned")).toEqual({ seconds: 8.25, text: "View returned" });
  expect(videoMark("0 Start")).toEqual({ seconds: 0, text: "Start" });
  expect(videoMark("Camera locked")).toBeNull();
});
