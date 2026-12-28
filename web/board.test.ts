import { describe, expect, test } from "bun:test";

import {
  actionsFor,
  activityText,
  ago,
  type Approval,
  briefPreview,
  clock,
  columnTasks,
  duration,
  type Factory,
  lastWord,
  listCost,
  linkState,
  type FactoryTask,
  madeFacts,
  movedLocally,
  money,
  sentence,
  modelWords,
  shownTasks,
  slotIndex,
  type Snapshot,
  type StripItem,
  stripItems,
  type Strip,
  takenFacts,
  usageLine,
  type Task,
  TICKER_HOLD,
  TICKER_SPEED,
  tickerOffset,
  tokensWords,
  wholeIndex,
} from "./board";

const TASK: Task = {
  id: 7, title: "Make AUTO stop a climb", brief: "", column: "Working", place: 0, made_by: "you", made_at: 0,
  changed_at: 0, project: "Atlas", model_choice: "", worktree: "3", branch: "factory/7-make-auto-stop-a-climb",
  model: "Opus", agent: "claude", tokens: 0, overage_usd: 1.254,
  question: "", queued: false, taken_at: 100, rejected: "",
};
const IDLE: FactoryTask = { run: null, discarding: null, approvals: [], insists: 0, log: [], recordings: [] };
const ASKED: Approval = { id: 1, tool: "Bash", words: "Bash: git push", input: "{}", asked_at: 0, insisted: null, your_reason: "" };
const RUNNING: FactoryTask = { ...IDLE, run: { activity: "running Show status", detail: "git status", since: 1000, started: 900, stopping: false } };

describe("a taken task", () => {
  test("offers what the helper allows in its column", () => {
    expect(actionsFor(TASK, RUNNING)).toEqual(["stop"]);
    expect(actionsFor({ ...TASK, queued: true }, IDLE)).toEqual(["stop"]);
    const asking = { ...RUNNING, approvals: [ASKED] };
    expect(actionsFor({ ...TASK, column: "Needs you" }, asking)).toEqual(["allow", "deny", "stop"]);
    expect(actionsFor({ ...TASK, column: "Needs you", question: "Which?" }, IDLE)).toEqual(["reply"]);
    expect(actionsFor({ ...TASK, column: "Review" }, IDLE)).toEqual(["merge", "send_back", "discard"]);
    expect(actionsFor({ ...TASK, column: "Review", queued: true }, IDLE)).toEqual(["stop"]);
    expect(actionsFor({ ...TASK, column: "Stuck" }, IDLE)).toEqual(["send_back", "discard"]);
    expect(actionsFor({ ...TASK, column: "Review" }, { ...IDLE, discarding: 100 })).toEqual([]);
    expect(actionsFor({ ...TASK, column: "Merging" }, RUNNING)).toEqual(["stop"]);
    expect(actionsFor({ ...TASK, column: "Done", worktree: "" }, IDLE)).toEqual([]);
    expect(actionsFor({ ...TASK, column: "Done", worktree: "C:/work" }, IDLE)).toEqual(["discard"]);
    expect(actionsFor({ ...TASK, column: "Done", worktree: "" }, undefined)).toEqual([]);
  });

  test("says what its session is doing and for how long", () => {
    expect(activityText(TASK, RUNNING, 1300)).toEqual({ text: "running Show status", tail: "5 min" });
    expect(activityText(TASK, { ...RUNNING, run: { ...RUNNING.run!, stopping: true } }, 1010))
      .toEqual({ text: "stopping", tail: "under a minute" });
    expect(activityText({ ...TASK, queued: true }, IDLE, 0)).toEqual({ text: "waits for a free session", tail: "" });
    expect(activityText({ ...TASK, column: "Review" }, { ...IDLE, discarding: 1000 }, 1130))
      .toEqual({ text: "discarding its work", tail: "2 min" });
    expect(activityText(TASK, IDLE, 0)).toBeNull();
  });

  test("its last word passes over the factory's lists", () => {
    const entry = (id: number, kind: string, by: string) => ({ id, task_id: 7, at: id, kind, by, text: kind, files: [] });
    expect(lastWord([entry(1, "taken", "factory"), entry(2, "done", "session"), entry(3, "recordings", "factory")])?.id).toBe(2);
    expect(lastWord([entry(1, "taken", "factory")])).toBeUndefined();
  });

  test("its facts, cost and video times", () => {
    expect(takenFacts(TASK)).toEqual(["worktree 3", "Opus", "~$1.25 over plan"]);
    expect(takenFacts({ ...TASK, worktree: "", model: "", overage_usd: 0 })).toEqual([]);
    expect(takenFacts(TASK, { ...IDLE, insists: 1 })).toEqual(["worktree 3", "Opus", "~$1.25 over plan", "insisted once"]);
    expect(takenFacts(TASK, { ...IDLE, insists: 3 }).at(-1)).toBe("insisted 3 times");
    expect(money(0.004)).toBe("under ~$0.01");
    const backlog = { ...TASK, column: "Backlog", worktree: "", model: "", made_at: 700 };
    expect(madeFacts(backlog, 1000)).toBe("you · 5 min ago · ~$1.25");
    expect(madeFacts({ ...backlog, overage_usd: 0 }, 1000)).toBe("you · 5 min ago");
    // Where the helper serves several projects a card says whose it is, and the model chosen for it.
    expect(madeFacts({ ...backlog, overage_usd: 0, model: "GPT-6.3 Astra", model_choice: "gpt-6.3-astra" }, 1000, true))
      .toBe("Atlas · GPT-6.3 Astra · you · 5 min ago");
    const astra = { ...TASK, project: "Beacon", model: "GPT-6.3 Astra", agent: "codex", tokens: 184_300, overage_usd: 0 };
    expect(takenFacts(astra, IDLE, true)).toEqual(["Beacon", "worktree 3", "GPT-6.3 Astra", "184k tokens"]);
    expect(takenFacts(astra)).toEqual(["worktree 3", "GPT-6.3 Astra", "184k tokens"]);
    expect([0, 640, 184_300, 999_800, 2_340_000].map(tokensWords)).toEqual(["", "640 tokens", "184k tokens", "1.0M tokens", "2.3M tokens"]);
    // A task whose tokens are known in their parts says what it cost at list prices, what it wrote
    // and how full its conversation is: never the sum of all it read, which counts the conversation
    // again for every model call.
    const usage = { fresh: 86_400, cached: 3_656_000, written: 13_700, calls: 52, context: 86_300, window: 0 };
    const counted = { ...astra, tokens: 3_756_100, cost_usd: 4.539, usage };
    expect(takenFacts(counted)).toEqual(["worktree 3", "GPT-6.3 Astra", "$4.54 list", "wrote 14k", "context 86k"]);
    expect(takenFacts({ ...counted, overage_usd: 1.25, usage: { ...usage, window: 512_000 } }))
      .toEqual(["worktree 3", "GPT-6.3 Astra", "$4.54 list", "wrote 14k", "context 86k of 512k", "~$1.25 over plan"]);
    expect(usageLine(counted))
      .toBe("52 model calls: read 86k new and 3.7M from the cache, wrote 14k. The conversation holds 86k tokens now.");
    expect(usageLine({ ...counted, usage: { ...usage, calls: 1, context: 0 } }))
      .toBe("1 model call: read 86k new and 3.7M from the cache, wrote 14k.");
    expect(usageLine({ ...counted, usage: { ...usage, calls: 0, window: 1_000_000 } }))
      .toBe("read 86k new and 3.7M from the cache, wrote 14k. The conversation holds 86k of 1.0M tokens now.");
    expect([usageLine(astra), usageLine(TASK), listCost(0), listCost(0.004)]).toEqual(["", "", "", "under $0.01 list"]);
    expect(sentence("Only a task in Review can be merged.")).toBe("Only a task in Review can be merged.");
    expect(sentence("the helper answered 500 ")).toBe("the helper answered 500.");
    expect(clock(9.741)).toBe("0:09");
    expect(clock(125)).toBe("2:05");
  });
});

describe("a board that shows one project's tasks", () => {
  const card = (id: number, project: string, place: number): Task => ({ ...TASK, id, project, column: "Ready", place });
  // Ready, top to bottom: H1 G2 H3 G4 H5.
  const tasks = [card(1, "Atlas", 0), card(2, "Beacon", 1), card(3, "Atlas", 2), card(4, "Beacon", 3), card(5, "Atlas", 4)];

  test("shows that project's and keeps their order", () => {
    expect(shownTasks(tasks, "Beacon").map((task) => task.id)).toEqual([2, 4]);
    expect(shownTasks(tasks, "")).toEqual(tasks);
  });

  test("puts a card let go among the shown ones where that is among all of them", () => {
    // Showing every project's, the place is the one it was let go at.
    expect(wholeIndex(tasks, "Ready", "", 5, 1)).toBe(1);
    expect(wholeIndex(tasks, "Ready", "", 5, 99)).toBe(4);
    // Showing Beacon's (G2 G4): G4 let go above G2 goes before it; G2 let go below G4, after it.
    expect(wholeIndex(tasks, "Ready", "Beacon", 4, 0)).toBe(1);
    expect(wholeIndex(tasks, "Ready", "Beacon", 2, 1)).toBe(3);
    // Showing Atlas's (H1 H3 H5): H5 let go between H1 and H3 goes before H3, after G2.
    expect(wholeIndex(tasks, "Ready", "Atlas", 5, 1)).toBe(2);
    // A column with none of the project's shown: it goes to the bottom.
    expect(wholeIndex(tasks.filter((task) => task.project === "Atlas"), "Ready", "Beacon", 9, 0)).toBe(3);
  });
});

describe("a long line", () => {
  // 90 px too long at 45 px a second: two seconds on the move between two holds.
  const hold = TICKER_HOLD;
  const travel = 90 / TICKER_SPEED;

  test("stands still at its start, moves to its end, stands still there, and starts again", () => {
    expect(tickerOffset(0, 90)).toBe(0);
    expect(tickerOffset(hold - 0.01, 90)).toBe(0);
    expect(tickerOffset(hold + travel / 2, 90)).toBeCloseTo(45);
    expect(tickerOffset(hold + travel, 90)).toBeCloseTo(90);
    expect(tickerOffset(hold + travel + hold - 0.01, 90)).toBe(90);
    expect(tickerOffset(hold + travel + hold + 0.01, 90)).toBe(0);
    expect(tickerOffset(2 * (hold + travel + hold) + hold + travel / 2, 90)).toBeCloseTo(45);
  });

  test("that fits never moves", () => {
    expect(tickerOffset(5, 0)).toBe(0);
    expect(tickerOffset(5, -20)).toBe(0);
  });
});

describe("times", () => {
  test("a span is said in a word or two", () => {
    expect(duration(12)).toBe("under a minute");
    expect(duration(60)).toBe("1 min");
    expect(duration(59 * 60 + 59)).toBe("59 min");
    expect(duration(3600)).toBe("1 h");
    expect(duration(47 * 3600)).toBe("47 h");
    expect(duration(48 * 3600)).toBe("2 days");
  });

  test("a moment is said as how long ago", () => {
    expect(ago(5)).toBe("just now");
    expect(ago(300)).toBe("5 min ago");
  });
});

describe("a card's brief", () => {
  test("shows its first lines, blank ones left out", () => {
    expect(briefPreview("One\n\n  Two  \r\nThree")).toBe("One\nTwo\nThree");
    expect(briefPreview("One\nTwo\nThree\nFour")).toBe("One\nTwo\nThree…");
    expect(briefPreview("")).toBe("");
  });

  test("is cut short when a line is long", () => {
    const shown = briefPreview("word ".repeat(100));
    expect(shown.endsWith("…")).toBe(true);
    expect(shown.length).toBeLessThanOrEqual(221);
  });
});

describe("dragging a card", () => {
  // A lane of four cards 20 high, 10 apart: their middles are 10, 40, 70 and 100.
  const lane = [0, 30, 60, 90].map((top) => ({ left: 0, top, width: 200, height: 20 }));
  // A grid of three cards a row, 100 wide and 50 high with 10 between: five cards, two rows.
  const grid = [0, 1, 2, 3, 4].map((at) => ({ left: (at % 3) * 110, top: Math.floor(at / 3) * 60, width: 100, height: 50 }));

  test("in a lane, lands before the first card whose middle is below the pointer", () => {
    expect(slotIndex(lane, 50, 0, false)).toBe(0);
    expect(slotIndex(lane, 50, 11, false)).toBe(1);
    expect(slotIndex(lane, 50, 69, false)).toBe(2);
    expect(slotIndex(lane, 50, 500, false)).toBe(4);
    expect(slotIndex([], 50, 500, false)).toBe(0);
  });

  test("in a grid, lands in reading order: rows above, then cards to the left in the pointer's row", () => {
    expect(slotIndex(grid, 10, 10, true)).toBe(0);
    expect(slotIndex(grid, 60, 10, true)).toBe(1);
    expect(slotIndex(grid, 300, 10, true)).toBe(3);
    // In the gap between the rows, the row above is passed.
    expect(slotIndex(grid, 10, 55, true)).toBe(3);
    expect(slotIndex(grid, 170, 70, true)).toBe(5);
    expect(slotIndex(grid, 10, 70, true)).toBe(3);
    // Past the last card, at the end.
    expect(slotIndex(grid, 300, 90, true)).toBe(5);
    expect(slotIndex(grid, 10, 400, true)).toBe(5);
  });

  const card = (id: number, column: string, place: number): Task => ({ ...TASK, id, column, place, rejected: "" });
  const snapshot = (tasks: Task[]): Snapshot => ({ columns: [], users_columns: [], projects: ["Atlas"], models: [], tasks, strip: {} as Strip, factory: null,
                                                  factory_tasks: {} });

  test("is shown where it was let go before the helper answers", () => {
    const board = snapshot([card(1, "Backlog", 0), { ...card(2, "Backlog", 1), rejected: "No brief." }, card(3, "Backlog", 2),
                            card(4, "Ready", 0)]);
    const up = movedLocally(board, 2, "Ready", 0);
    expect(columnTasks(up.tasks, "Ready").map((task) => task.id)).toEqual([2, 4]);
    expect(columnTasks(up.tasks, "Backlog").map((task) => [task.id, task.place])).toEqual([[1, 0], [3, 1]]);
    expect(up.tasks.find((task) => task.id === 2)!.rejected).toBe("");
    expect(board.tasks.find((task) => task.id === 2)!.column).toBe("Backlog");
    const along = movedLocally(board, 1, "Backlog", 2);
    expect(columnTasks(along.tasks, "Backlog").map((task) => task.id)).toEqual([2, 3, 1]);
    expect(along.tasks.find((task) => task.id === 2)!.rejected).toBe("No brief.");
  });
});

describe("the board's own tag", () => {
  test("says something only while the page does not hear the helper", () => {
    expect(linkState(true, false)).toBeNull();
    expect(linkState(false, false)).toEqual({ text: "Connecting…", tone: "busy" });
    expect(linkState(false, true)).toEqual({ text: "Not connected", tone: "bad" });
  });
});

describe("shared resources", () => {
  const status: Strip = {
    helper:"Tossup", managed:true, merging:null, running:[], waiting:[],
    stopped_because:null, stopped_checkouts:[], resources:{counter:"one", renderer:""},
  };
  test("shows the current worktree next to its resource", () => {
    const items=stripItems(status,null,42);
    expect(items.find(x=>x.label==="counter")?.text).toBe("one");
    expect(items.find(x=>x.label==="renderer")?.text).toBe("available");
  });
  test("keeps a global stop visible", () => {
    expect(stripItems({...status,stopped_because:"crash"},null,42)[0].tone).toBe("bad");
  });
  test("shows the active merge turn", () => {
    expect(stripItems({...status,merging:"two"},null,42).find(x=>x.key==="now")?.text).toContain("two");
  });
});
