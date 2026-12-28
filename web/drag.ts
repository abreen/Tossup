// Dragging the user's cards with the pointer, within Backlog or Ready or between them: the card
// follows the pointer, a gap opens where it would land, the other cards slide aside, and the page
// (or a lane that scrolls by itself) scrolls while the pointer is near its edge.

import { type Box, slotIndex } from "./board";

/** Where a dragged card was let go: its list's column and its index among that column's other cards. */
export type Drop = { id: number; from: string; fromIndex: number; to: string; index: number };

type Press = { card: HTMLElement; id: number; column: string; index: number; x: number; y: number; pointer: number };
type Drag = Press & { gap: HTMLElement; grabX: number; grabY: number; pointerX: number; pointerY: number; frame: number };

// How far the pointer moves before a press becomes a drag: less is a click.
const START = 5;
// How near the window's edge, or a lane's, the pointer scrolls it, and how fast it scrolls at the
// very edge, in pixels a second (by the clock, so a faster screen scrolls no faster).
const EDGE = 72;
const LANE_EDGE = 40;
const FASTEST = 1200;
const SLIDE = "transform 160ms ease";

export class CardDrag {
  private press: Press | null = null;
  private drag: Drag | null = null;
  // A click that comes straight after a drag is the end of the drag, not a click on a card.
  private quietUntil = 0;
  private touch = false;

  /** `lists` are the lists a card may be let go in, each with `data-column` and inside an element
   * with `data-zone` (the area over which it takes the card); `ended` is told when a drag ends,
   * with where the card was let go or null for a drag given up. */
  constructor(private lists: () => HTMLElement[], private started: () => void,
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
      // Its own buttons, the title aside, stay buttons.
      if (event.button !== 0 || this.drag || (event.target as HTMLElement).closest("button:not(.title)")) return;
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
    this.place(drag);
  }

  private begin(press: Press): void {
    const card = press.card;
    const box = card.getBoundingClientRect();
    const gap = document.createElement("div");
    gap.className = "gap";
    gap.style.height = `${box.height}px`;
    card.replaceWith(gap);
    // The card leaves its list and floats over the page.
    card.classList.add("floating");
    Object.assign(card.style, { width: `${box.width}px`, height: `${box.height}px`, left: "0", top: "0" });
    document.body.append(card);
    document.body.classList.add("dragging-card");
    window.getSelection()?.removeAllRanges();
    this.press = null;
    const drag: Drag = { ...press, gap, grabX: press.x - box.left, grabY: press.y - box.top, pointerX: press.x,
                         pointerY: press.y, frame: 0 };
    this.drag = drag;
    this.follow(drag);
    this.started();
    let last = performance.now();
    const tick = (now: number) => {
      if (this.drag !== drag) return;
      // A frame late by more than a twentieth of a second scrolls no further than one that is not.
      const seconds = Math.min(0.05, Math.max(0, now - last) / 1000);
      last = now;
      if (this.scroll(drag, seconds)) this.place(drag);
      drag.frame = requestAnimationFrame(tick);
    };
    drag.frame = requestAnimationFrame(tick);
  }

  private follow(drag: Drag): void {
    drag.card.style.transform = `translate(${drag.pointerX - drag.grabX}px, ${drag.pointerY - drag.grabY}px)`;
  }

  /** Scrolls the page, and a lane that scrolls by itself, while the pointer is near their edges;
   * whether anything moved. */
  private scroll(drag: Drag, seconds: number): boolean {
    const y = drag.pointerY;
    const speed = (into: number, edge: number) => Math.ceil(FASTEST * seconds * Math.min(1, into / edge));
    let moved = false;
    const before = window.scrollY;
    if (y < EDGE) window.scrollBy(0, -speed(EDGE - y, EDGE));
    else if (y > window.innerHeight - EDGE) window.scrollBy(0, speed(y - (window.innerHeight - EDGE), EDGE));
    moved ||= window.scrollY !== before;
    for (const list of this.lists()) {
      if (list.scrollHeight <= list.clientHeight) continue;
      const box = list.getBoundingClientRect();
      if (drag.pointerX < box.left || drag.pointerX > box.right || y < box.top - EDGE || y > box.bottom + EDGE) continue;
      const was = list.scrollTop;
      if (y < box.top + LANE_EDGE) list.scrollTop -= speed(box.top + LANE_EDGE - y, LANE_EDGE + EDGE);
      else if (y > box.bottom - LANE_EDGE) list.scrollTop += speed(y - (box.bottom - LANE_EDGE), LANE_EDGE + EDGE);
      moved ||= list.scrollTop !== was;
    }
    return moved;
  }

  /** Puts the gap where the card would land now, sliding the other cards aside. */
  private place(drag: Drag): void {
    const list = this.lists().find((list) => {
      const zone = (list.closest("[data-zone]") ?? list).getBoundingClientRect();
      return drag.pointerX >= zone.left && drag.pointerX <= zone.right && drag.pointerY >= zone.top
        && drag.pointerY <= zone.bottom;
    });
    // Off every list, the gap stays where it last was.
    if (!list) return;
    const cards = [...list.querySelectorAll<HTMLElement>(":scope > .card")];
    const box = list.getBoundingClientRect();
    const x = drag.pointerX - box.left - list.clientLeft + list.scrollLeft;
    const y = drag.pointerY - box.top - list.clientTop + list.scrollTop;
    const boxes: Box[] = cards.map((card) => ({ left: card.offsetLeft, top: card.offsetTop, width: card.offsetWidth,
                                                height: card.offsetHeight }));
    const grid = list.classList.contains("grid") && boxes.some(box => box.width < list.clientWidth * 0.8);
    const index = slotIndex(boxes, x, y, grid);
    if (drag.gap.parentElement === list && gapIndex(list, drag.gap) === index) return;
    const from = drag.gap.parentElement;
    slide([list, ...(from && from !== list ? [from] : [])], () => {
      const next = cards[index];
      if (next) list.insertBefore(drag.gap, next);
      else list.append(drag.gap);
    });
  }

  private up(event: PointerEvent): void {
    if (this.press && event.pointerId === this.press.pointer) this.press = null;
    const drag = this.drag;
    if (!drag || event.pointerId !== drag.pointer) return;
    const list = drag.gap.parentElement;
    const tab = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>("[data-drop]");
    const to = tab?.dataset.drop ?? list?.dataset.column;
    const drop = list && to ? { id: drag.id, from: drag.column, fromIndex: drag.index, to, index: tab ? drag.index : gapIndex(list, drag.gap) } : null;
    this.quietUntil = performance.now() + 300;
    this.finish(drag);
    this.ended(drop && (drop.to !== drop.from || drop.index !== drop.fromIndex) ? drop : null);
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
    drag.card.remove();
    document.body.classList.remove("dragging-card");
  }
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

/** Makes a change to the lists' layout, then slides each of their cards from where it was drawn to
 * where the change put it. */
function slide(lists: HTMLElement[], change: () => void): void {
  const cards = lists.flatMap((list) => [...list.querySelectorAll<HTMLElement>(":scope > .card")]);
  const was = new Map(cards.map((card) => [card, card.getBoundingClientRect()]));
  change();
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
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
