import { stillness } from "./dom";

/** A row that scrolls sideways, a screenful at a time by its two arrows, which show only when it overflows.
 * Returns what to call after the row's items change. */
export function carousel(row: HTMLElement, arrows: HTMLElement) {
  const [back, forward] = arrows.querySelectorAll("button");
  // The first item in view, the distance between items, and where that put the row at its present width.
  let first = 0, step = 1, held = 0, width = 0;
  let turning = false;
  const end = () => row.scrollWidth - row.clientWidth;
  const gap = () => parseFloat(getComputedStyle(row).columnGap);

  function show() {
    arrows.hidden = end() < 2;
    back.disabled = row.scrollLeft < 2;
    forward.disabled = row.scrollLeft > end() - 2;
  }

  // Item widths follow the page, so hold the same first item in place.
  function hold() {
    if (!row.clientWidth || !row.firstElementChild) return;
    step = row.firstElementChild.getBoundingClientRect().width + gap();
    row.scrollLeft = first * step;
    held = row.scrollLeft;
    width = row.clientWidth;
    show();
  }

  function turn(direction: number) {
    const style = getComputedStyle(row);
    const inside = row.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const visible = Math.max(1, Math.floor((inside + gap() + 1) / step));
    const from = Math.round(turning ? first : row.scrollLeft / step);
    first = Math.min(Math.max(0, from + direction * visible), end() / step);
    turning = Math.abs(first * step - row.scrollLeft) >= 1;
    row.scrollTo({ left: first * step, behavior: stillness.matches ? "instant" : "smooth" });
  }

  new ResizeObserver(hold).observe(row);
  row.addEventListener("scroll", () => {
    // Only the operator's own scrolling changes the first item, not the row adjusting to a new width.
    if (!turning && row.clientWidth === width && Math.abs(row.scrollLeft - held) >= 1) {
      held = row.scrollLeft;
      first = held / step;
    }
    show();
  });
  row.addEventListener("scrollend", () => {
    if (!turning) return;
    turning = false;
    held = row.scrollLeft;
    if (Math.abs(held - first * step) >= 1) first = held / step;
  });
  back.onclick = () => turn(-1);
  forward.onclick = () => turn(1);

  return () => {
    hold();
    // With fewer items, the row may end before the one it held. A hidden row has no end to measure.
    if (row.clientWidth) first = Math.min(first, end() / step);
  };
}
