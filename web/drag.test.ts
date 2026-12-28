import { describe, expect, test } from "bun:test";

// drag.ts reads the page's motion setting when it loads.
globalThis.matchMedia ??= (() => ({ matches: false })) as never;
const { slotIndex } = await import("./drag");

describe("dragging a card", () => {
  // A column of four cards 20 high, 10 apart: their middles are 10, 40, 70 and 100.
  const column = [0, 30, 60, 90].map((top) => ({ left: 0, top, width: 200, height: 20 }));
  // A grid of three cards a row, 100 wide and 50 high with 10 between: five cards, two rows.
  const grid = [0, 1, 2, 3, 4].map((at) => ({ left: (at % 3) * 110, top: Math.floor(at / 3) * 60, width: 100, height: 50 }));

  test("the slot opens in the space under the pointer", () => {
    for (const spaces of [column, grid]) {
      spaces.forEach((space, i) => {
        for (const part of [0.02, 0.5, 0.98]) {
          const x = space.left + space.width * part, y = space.top + space.height * part;
          expect(slotIndex(spaces, x, y)).toBe(i);
          expect(slotIndex(spaces, x, y, true)).toBe(i);
        }
      });
    }
  });

  test("past the last card is the end, with a new space if the card has none yet", () => {
    for (const spaces of [column, grid]) {
      const last = spaces.at(-1)!;
      const y = last.top + last.height + 500;
      expect(slotIndex(spaces, last.left + 1, y)).toBe(spaces.length - 1);
      expect(slotIndex(spaces, last.left + 1, y, true)).toBe(spaces.length);
    }
    const last = grid.at(-1)!;
    expect(slotIndex(grid, last.left + last.width + 40, last.top + 5, true)).toBe(grid.length);
    expect(slotIndex([], 50, 500, true)).toBe(0);
  });
});
