import { type Attachment, clock, videoMark } from "./board";
import { carousel } from "./carousel";
import { button, el } from "./dom";

export type Clip = Attachment & { id: number };

const mediaURLs = new Map<number, string>();

export function releaseRecordings() {
  for (const url of mediaURLs.values()) URL.revokeObjectURL(url);
  mediaURLs.clear();
}

/** A player for a task's recordings, with their timestamps. The one on the page is kept while its
 * recordings are the same, so a refresh does not interrupt it. */
export function recordings(clips: Clip[], load: (id: number) => Promise<Blob>) {
  const ids = clips.map(c => c.id).join(",");
  const existing = document.querySelector<HTMLElement>(".recordings");
  if (existing?.dataset.ids === ids) return existing;
  const box = el("div", "", "recordings");
  box.dataset.ids = ids;
  const viewer = el("div", "", "viewer"), video = el("video"), marks = el("div", "", "marks");
  video.controls = true;
  video.playsInline = true;
  video.preload = "metadata";
  viewer.append(video);
  const name = (clip: Clip) => clip.name.replace(/\.\w+$/, "");
  const heading = el("h3", clips.length > 1 ? "Recordings" : name(clips[0]));
  const row = el("div", "", "clips");
  box.append(viewer, heading);
  if (clips.length > 1) {
    heading.append(el("i", String(clips.length)));
    row.append(...clips.map(clip => {
      const item = button(name(clip), "clip", () => void selectClip(clip));
      item.title = clip.name;
      return item;
    }));
    const arrows = document.querySelector("#needs .arrows")!.cloneNode(true) as HTMLElement;
    heading.append(arrows);
    carousel(row, arrows);
    box.append(row);
  }
  box.append(marks);

  let selected: Clip | undefined;
  let seek = 0;
  function follow() {
    let current: HTMLElement | undefined;
    for (const mark of marks.querySelectorAll<HTMLElement>(".mark")) {
      mark.classList.remove("current");
      if (Number(mark.dataset.seconds) <= video.currentTime + .05) current = mark;
    }
    if (!current) return;
    current.classList.add("current");
    if (current.offsetTop < marks.scrollTop) marks.scrollTop = current.offsetTop;
    const below = current.offsetTop + current.offsetHeight - marks.clientHeight;
    if (below > marks.scrollTop) marks.scrollTop = below;
  }
  video.onloadedmetadata = () => { video.currentTime = seek; };
  video.ontimeupdate = video.onseeked = follow;

  async function selectClip(clip: Clip, seconds = 0) {
    seek = seconds;
    if (selected === clip) {
      if (video.readyState) video.currentTime = seconds;
      return;
    }
    selected = clip;
    video.pause();
    video.removeAttribute("src");
    video.load();
    video.setAttribute("aria-label", clip.name);
    viewer.replaceChildren(video);
    [...row.children].forEach((item, i) => item.setAttribute("aria-pressed", String(clips[i] === clip)));
    marks.replaceChildren(...(clip.marks ?? []).map(mark => {
      const cue = videoMark(mark);
      if (!cue) return el("p", mark);
      const line = button("", "mark", () => {
        void selectClip(clip, cue.seconds);
        viewer.scrollIntoView({ block: "nearest" });
      });
      line.append(el("span", clock(cue.seconds)), el("span", cue.text));
      line.dataset.seconds = String(cue.seconds);
      return line;
    }));
    marks.scrollTop = 0;
    try {
      let url = mediaURLs.get(clip.id);
      if (!url) {
        const blob = await load(clip.id);
        if (!box.isConnected || selected !== clip) return;
        url = URL.createObjectURL(blob);
        mediaURLs.set(clip.id, url);
      }
      video.src = url;
    } catch (error) {
      if (!box.isConnected || selected !== clip) return;
      selected = undefined;
      viewer.replaceChildren(el("p", (error as Error).message, "error"));
    }
  }
  void selectClip(clips[0]);
  return box;
}
