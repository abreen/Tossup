// Dragging the user's cards with the pointer, within Backlog or the queue or between them: the card
// follows the pointer, a gap opens where it would land, the other cards slide aside, and the page
// (or the queue, when the pointer is over it) scrolls while the pointer is near its edge.

import { stillness } from "./dom";

/** Where a dragged card was let go: its list's column and section, and its index among that list's other cards. */
export type Drop = { id: number; from: string; to: string; section?: number | null; index: number };

type Press = { card: HTMLElement; id: number; column: string; index: number; x: number; y: number; pointer: number };
type Drag = Press & { gap: HTMLElement; hole: HTMLElement; home: HTMLElement; settled: boolean; width: number; grab: number; pointerX: number; pointerY: number; frame: number };

// How far the pointer moves before a press becomes a drag: less is a click.
const START = 5;
// How far a lifted card moves before it leaves its place.
const LEAVE = 24;
// How near the window's edge, or the queue's, the pointer scrolls it, and how fast it scrolls at the
// very edge, in pixels a second (by the clock, so a faster screen scrolls no faster).
const EDGE = 72;
const FASTEST = 1200;
const SLIDE = "transform 160ms ease";

export class CardDrag {
  private press: Press | null = null;
  private drag: Drag | null = null;
  // A click that comes straight after a drag is the end of the drag, not a click on a card.
  private quietUntil = 0;
  private touch = false;

  /** `lists` are the lists a card may be let go in, each with `data-column` and inside an element
   * with `data-zone` (the area over which it takes the card, "scroll" if it scrolls by itself); `started` is
   * told when a card is lifted; `carried` is told where the pointer takes it; `ended` is told when a drag ends,
   * with where the card was let go or null for a drag given up. */
  constructor(private lists: () => HTMLElement[], private started: () => void, private carried: (x: number) => void,
              private ended: (drop: Drop | null) => void) {
    // A new press is intentional, even immediately after a drop.
    window.addEventListener("pointerdown", () => this.quietUntil = 0, true);
    window.addEventListener("pointermove", (event) => this.move(event));
    window.addEventListener("pointerup", (event) => this.up(event));
    window.addEventListener("pointercancel", () => this.cancel());
    // Leave swipes to the browser until a long press actually lifts a card.
    window.addEventListener("touchmove", event => {
      if (this.touch && this.drag && event.cancelable) event.preventDefault();
    }, { passive: false });
    window.addEventListener("blur", () => this.cancel());
    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.drag) {
        event.preventDefault();
        event.stopPropagation();
        this.cancel();
      }
    }, true);
    window.addEventListener("click", (event) => {
      if (performance.now() < this.quietUntil) {
        event.preventDefault();
        event.stopPropagation();
      }
    }, true);
  }

  get active(): boolean {
    return this.drag !== null;
  }

  /** Makes a card one the pointer can pick up, `index` being its place in its column. */
  attach(card: HTMLElement, id: number, column: string, index: number): void {
    card.classList.add("movable");
    card.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || this.drag) return;
      const press = { card, id, column, index, x: event.clientX, y: event.clientY, pointer: event.pointerId };
      this.press = press;
      this.touch = event.pointerType === "touch";
      if (this.touch) window.setTimeout(() => {
        if (this.press === press && card.isConnected) this.begin(press);
      }, 380);
    });
    card.addEventListener("contextmenu", event => {
      if (this.touch && (this.press || this.drag)) event.preventDefault();
    });
  }

  private move(event: PointerEvent): void {
    if (this.press && !this.drag) {
      if (event.pointerId !== this.press.pointer) return;
      if (Math.hypot(event.clientX - this.press.x, event.clientY - this.press.y) < START) return;
      if (this.touch || !this.press.card.isConnected) {
        this.press = null;
        return;
      }
      this.begin(this.press);
    }
    const drag = this.drag;
    if (!drag || event.pointerId !== drag.pointer) return;
    event.preventDefault();
    drag.pointerX = event.clientX;
    drag.pointerY = event.clientY;
    this.follow(drag);
    this.carried(drag.pointerX);
  }

  private begin(press: Press): void {
    const card = press.card;
    const box = card.getBoundingClientRect();
    const home = card.parentElement!;
    const [gap, hole] = ["gap", "hole"].map((name) => {
      const node = document.createElement("div");
      node.className = name;
      node.style.height = `${box.height}px`;
      return node;
    });
    card.replaceWith(gap);
    // The card leaves its list and floats over the page.
    card.classList.add("floating");
    Object.assign(card.style, { height: `${box.height}px`, top: `${box.top - press.y}px` });
    document.body.append(card);
    document.body.classList.add("dragging-card");
    window.getSelection()?.removeAllRanges();
    this.press = null;
    const drag: Drag = { ...press, gap, hole, home, settled: false, width: box.width, grab: (press.x - box.left) / box.width, pointerX: press.x,
                         pointerY: press.y, frame: 0 };
    this.drag = drag;
    this.fit(drag, box.width);
    this.follow(drag);
    this.started();
    this.settle();
    let last = performance.now();
    const tick = (now: number) => {
      if (this.drag !== drag) return;
      // A frame late by more than a twentieth of a second scrolls no further than one that is not.
      const seconds = Math.min(0.05, Math.max(0, now - last) / 1000);
      last = now;
      this.scroll(drag, seconds);
      // Cards also move under a still pointer, as the page scrolls or makes room.
      this.place(drag);
      drag.frame = requestAnimationFrame(tick);
    };
    drag.frame = requestAnimationFrame(tick);
  }

  /** The page may be making room for the queue. Until it has, cards pass under a still pointer. */
  settle(): void {
    const drag = this.drag;
    if (!drag) return;
    drag.settled = false;
    const moving = document.querySelector("main")!.getAnimations().map((animation) => animation.finished);
    void Promise.allSettled(moving).then(() => drag.settled = true);
  }

  private follow(drag: Drag): void {
    drag.card.style.transform = `translate(${drag.pointerX}px, ${drag.pointerY}px)`;
  }

  /** The card keeps its width unless the list it is over is narrower, and stays held at the same spot. */
  private fit(drag: Drag, room: number): void {
    const width = Math.min(drag.width, room);
    drag.card.style.width = `${width}px`;
    drag.card.style.left = `${-drag.grab * width}px`;
  }

  /** Scrolls the queue while the pointer is over it, or else the page, near their edges. */
  private scroll(drag: Drag, seconds: number): void {
    const queue = this.zones().find((zone) => zone.dataset.zone === "scroll" && over(zone, drag));
    const target = queue ?? document.scrollingElement!;
    const top = queue ? queue.getBoundingClientRect().top : document.querySelector("header")!.offsetHeight;
    const y = drag.pointerY;
    const speed = (into: number) => Math.ceil(FASTEST * seconds * Math.min(1, into / EDGE));
    if (y < top + EDGE) target.scrollTop -= speed(top + EDGE - y);
    else if (y > window.innerHeight - EDGE) target.scrollTop += speed(y - (window.innerHeight - EDGE));
  }

  private zones(): HTMLElement[] {
    return this.lists().map((list) => list.closest<HTMLElement>("[data-zone]") ?? list);
  }

  /** The list under the pointer. Of several in one zone, the last that starts above the pointer. */
  private target(drag: Drag): HTMLElement | undefined {
    const zones = this.zones(), zone = zones.find((zone) => over(zone, drag));
    const lists = this.lists().filter((_, i) => zones[i] === zone);
    return lists.filter((list) => list.getBoundingClientRect().top <= drag.pointerY).at(-1) ?? lists[0];
  }

  /** Opens the gap in the space under the pointer, sliding the other cards aside. */
  private place(drag: Drag): void {
    const list = this.target(drag);
    // Off every list, the gap stays where it last was.
    if (!list) return;
    this.fit(drag, list.dataset.section === undefined ? list.clientWidth : drag.width);
    // The page makes room under a card just lifted. Until the operator moves it, it has not gone anywhere.
    if (!drag.settled || Math.hypot(drag.pointerX - drag.x, drag.pointerY - drag.y) < LEAVE) return;
    const cards = [...list.querySelectorAll<HTMLElement>(":scope > .card")];
    const box = list.getBoundingClientRect();
    const x = drag.pointerX - box.left - list.clientLeft + list.scrollLeft;
    const y = drag.pointerY - box.top - list.clientTop + list.scrollTop;
    const spaces = [...list.children].filter((node) => node.matches(".card, .gap, .hole")) as HTMLElement[];
    const boxes: Box[] = spaces.map((node) => ({ left: node.offsetLeft, top: node.offsetTop, width: node.offsetWidth,
                                                 height: node.offsetHeight }));
    const index = slotIndex(boxes, x, y, spaces.length === cards.length);
    if (drag.gap.parentElement === list && gapIndex(list, drag.gap) === index) return;
    slide(this.lists(), () => {
      // Its old place stays open while it is over the other list, so nothing there moves.
      if (list === drag.home) drag.hole.remove();
      else if (!drag.hole.isConnected) {
        const after = drag.home.querySelectorAll(":scope > .card")[drag.index];
        drag.home.insertBefore(drag.hole, after ?? null);
      }
      const next = cards[index];
      if (next) list.insertBefore(drag.gap, next);
      else list.append(drag.gap);
    });
  }

  private up(event: PointerEvent): void {
    if (this.press && event.pointerId === this.press.pointer) this.press = null;
    const drag = this.drag;
    if (!drag || event.pointerId !== drag.pointer) return;
    drag.settled = true;
    drag.pointerX = event.clientX;
    drag.pointerY = event.clientY;
    this.place(drag);
    const list = drag.gap.parentElement;
    const to = list?.dataset.column;
    const same = list === drag.home;
    const section = list?.dataset.section;
    const drop = list && to ? { id: drag.id, from: drag.column, to, index: gapIndex(list, drag.gap),
                                section: section === undefined ? undefined : Number(section) || null } : null;
    this.quietUntil = performance.now() + 300;
    this.finish(drag);
    this.ended(drop && (!same || drop.index !== drag.index) ? drop : null);
  }

  private cancel(): void {
    this.press = null;
    const drag = this.drag;
    if (!drag) return;
    this.finish(drag);
    this.ended(null);
  }

  private finish(drag: Drag): void {
    cancelAnimationFrame(drag.frame);
    this.drag = null;
    drag.gap.remove();
    drag.hole.remove();
    drag.card.remove();
    document.body.classList.remove("dragging-card");
  }
}

function over(zone: HTMLElement, drag: Drag): boolean {
  // The queue takes cards where it will rest, even while it is still sliding in.
  if (zone.dataset.zone === "scroll") return !zone.inert && drag.pointerX >= zone.offsetLeft && drag.pointerY >= zone.offsetTop;
  const box = zone.getBoundingClientRect();
  return drag.pointerX >= box.left && drag.pointerX <= box.right && drag.pointerY >= box.top && drag.pointerY <= box.bottom;
}

/** A card's box in its list, in the list's own space: where the layout puts it, not where it is drawn
 * while it slides. */
export type Box = { left: number; top: number; width: number; height: number };

/** The space the pointer is in, given each space a list has, in order, and the pointer in the list's
 * own coordinates. The dragged card's own space counts as one, so a card that lands there is under the
 * pointer. Between spaces, the nearest one. Past the last, the end: another space if the list has none
 * for the card yet. */
export function slotIndex(spaces: Box[], x: number, y: number, open = false): number {
  const last = spaces.at(-1);
  if (!last) return 0;
  const end = open ? spaces.length : spaces.length - 1;
  const away = (at: number, from: number, size: number) => Math.max(from - at, at - from - size, 0);
  const below = y - last.top - last.height;
  if (below > 0 && (open || below > last.height)) return end;
  const nearest = Math.min(...spaces.map((space) => away(y, space.top, space.height)));
  const row = spaces.filter((space) => away(y, space.top, space.height) === nearest && space.top === spaces.find(
    (other) => away(y, other.top, other.height) === nearest)!.top);
  if (row.includes(last) && x > last.left + last.width) return end;
  const across = row.map((space) => away(x, space.left, space.width));
  return spaces.indexOf(row[across.indexOf(Math.min(...across))]);
}

/** The gap's index among the list's cards. */
function gapIndex(list: HTMLElement, gap: HTMLElement): number {
  let index = 0;
  for (const child of list.children) {
    if (child === gap) return index;
    if (child.classList.contains("card")) index++;
  }
  return index;
}

/** Makes a change to the lists' layout, then slides each of their cards and the dividers between them from where it was drawn to
 * where the change put it. */
function slide(lists: HTMLElement[], change: () => void): void {
  const cards = [...lists.flatMap((list) => [...list.querySelectorAll<HTMLElement>(":scope > .card")]),
                 ...document.querySelectorAll<HTMLElement>(".divider")];
  const was = new Map(cards.map((card) => [card, card.getBoundingClientRect()]));
  change();
  if (stillness.matches) return;
  const moved: HTMLElement[] = [];
  for (const card of cards) {
    const before = was.get(card)!;
    card.style.transition = "none";
    card.style.transform = "";
    const now = card.getBoundingClientRect();
    const dx = before.left - now.left;
    const dy = before.top - now.top;
    if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) continue;
    card.style.transform = `translate(${dx}px, ${dy}px)`;
    moved.push(card);
  }
  // Drawn where they were, then let go to slide.
  void document.body.offsetWidth;
  for (const card of moved) {
    card.style.transition = SLIDE;
    card.style.transform = "";
  }
}
