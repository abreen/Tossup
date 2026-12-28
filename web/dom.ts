// Small helpers for building the page.

export function byId<T extends HTMLElement = HTMLElement>(id: string) {
  return document.getElementById(id) as T;
}

export function el<K extends keyof HTMLElementTagNameMap>(tag: K, text = "", cls = "") {
  const node = document.createElement(tag);
  node.className = cls;
  node.textContent = text;
  return node;
}

export function button(text: string, cls: string, click: () => void) {
  const node = el("button", text, cls);
  node.type = "button";
  node.onclick = click;
  return node;
}

/** Matches while the operator asks for less motion. */
export const stillness = matchMedia("(prefers-reduced-motion: reduce)");
