// Markdown, styled while it is written and formatted where it is read.

import { OverType } from "overtype";
import { el } from "./dom";

const editors = new Set<OverType>();

/** A text box that styles its Markdown. OverType draws the text behind a real textarea, `input`. */
export function editor(id: string) {
  const box = el("div", "", "editor");
  const [made] = new OverType(box, {
    placeholder: "", padding: "12px 16px", spellcheck: true,
    // OverType turns these off. Phones have them in other text boxes.
    textareaProps: { id, autocapitalize: "sentences", autocorrect: "on" },
  });
  editors.add(made);
  return { box, input: made.textarea, redraw: () => made.updatePreview() };
}

/** Each editor listens to the document until it is destroyed. */
export function releaseEditors() {
  for (const made of editors) {
    if (made.element.isConnected) continue;
    editors.delete(made);
    made.destroy();
  }
}

const TAGS = new Set("A BLOCKQUOTE CODE DEL DIV EM H1 H2 H3 H4 H5 H6 INPUT LI OL PRE SPAN STRONG UL".split(" "));
const ATTRIBUTES = new Set(["class", "checked", "href", "start", "type"]);

/** Agents write some of this text, and a script in it could answer their own permission requests. The parser
 *  escapes it. This keeps only what the parser is known to make, in case it misses something. */
export function formatted(text: string) {
  const box = el("div", "", "markdown");
  const { body } = new DOMParser().parseFromString(OverType.MarkdownParser.parse(text, -1, false, undefined, true), "text/html");
  for (const node of body.querySelectorAll("*")) {
    if (!TAGS.has(node.tagName)) {
      node.remove();
      continue;
    }
    for (const { name } of [...node.attributes]) if (!ATTRIBUTES.has(name)) node.removeAttribute(name);
    if (node.tagName === "INPUT") node.setAttribute("disabled", "");
    // The parser puts a nested item's indentation in its text. Move the bullet too.
    const indent = node.tagName === "LI" && node.firstChild instanceof Text ? /^\u00a0+/.exec(node.firstChild.data)?.[0].length : 0;
    if (indent) {
      (node.firstChild as Text).deleteData(0, indent);
      (node as HTMLElement).style.marginLeft = indent * .6 + "em";
    }
    if (node.tagName !== "A") continue;
    // Any other link would leave the board, and one to "#words" would replace its key.
    if (/^(https?:\/\/|mailto:)/i.test(node.getAttribute("href") ?? "")) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    } else node.removeAttribute("href");
  }
  box.append(...body.childNodes);
  return box;
}
