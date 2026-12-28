// Lines that keep to one line of their own width: a line too long for its window scrolls inside it as
// the HUD's annunciator does (`tickerOffset`), with a fade on each side where it is cut. Each line has
// a key; its clock starts when its text changes, so a line drawn again carries on where it was.

import { tickerOffset } from "./board";

const clocks = new Map<string, { text: string; since: number }>();
const still = matchMedia("(prefers-reduced-motion: reduce)");
// How long a pulsing dot's beat is: board.css's `pulse` animation.
const PULSE_MS = 1600;

/** A line in a window of its own: `<span class="ticker"><span class="run">text</span></span>`. */
export function ticker(key: string, text: string, className = ""): HTMLElement {
  const box = document.createElement("span");
  box.className = `ticker ${className}`.trim();
  box.dataset.key = key;
  const run = document.createElement("span");
  run.className = "run";
  box.append(run);
  setTicker(box, text);
  return box;
}

/** Gives a line new text; the same text keeps its clock. */
export function setTicker(box: HTMLElement, text: string): void {
  const run = box.firstElementChild as HTMLElement;
  if (run.textContent !== text) run.textContent = text;
  const key = box.dataset.key!;
  if (clocks.get(key)?.text !== text) clocks.set(key, { text, since: performance.now() });
}

/** A pulsing dot in step with every other, however lately it was made. */
export function pulse(): HTMLElement {
  const dot = document.createElement("span");
  dot.className = "pulse";
  dot.style.animationDelay = `-${Math.round(performance.now() % PULSE_MS)}ms`;
  return dot;
}

/** Puts every line on the page where its clock says. Called each frame, and at once after the page is
 * drawn again, so a new line is never painted out of place. */
export function placeTickers(): void {
  const now = performance.now();
  const boxes = [...document.querySelectorAll<HTMLElement>(".ticker")];
  // Every width is read before anything is moved, so the layout is worked out once.
  const over = boxes.map((box) => (box.firstElementChild as HTMLElement).scrollWidth - box.clientWidth);
  const seen = new Set<string>();
  boxes.forEach((box, index) => {
    const key = box.dataset.key!;
    seen.add(key);
    const overflow = over[index] > 1 ? over[index] : 0;
    const clock = clocks.get(key);
    const raw = still.matches || !clock ? 0 : tickerOffset((now - clock.since) / 1000, overflow);
    // Whole device pixels, so the letters do not shimmer as they move, never past the line's end.
    const offset = Math.floor(raw * devicePixelRatio) / devicePixelRatio;
    const run = box.firstElementChild as HTMLElement;
    const transform = offset ? `translateX(${-offset}px)` : "";
    if (run.style.transform !== transform) run.style.transform = transform;
    box.classList.toggle("cut-start", offset > 0.5);
    box.classList.toggle("cut-end", overflow - offset > 0.5);
  });
  for (const key of clocks.keys()) if (!seen.has(key)) clocks.delete(key);
}

function frame(): void {
  placeTickers();
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
