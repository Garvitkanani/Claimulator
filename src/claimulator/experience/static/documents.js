// The documents of the chat: adding, reading, the tray in the message box, and the page itself.
import { api, el, lines, request } from "./app.js";

const $ = (id) => document.getElementById(id);
export const docs = []; // in the order of the chat; the place gives the letter and the colour
const seen = new Set(); // what stands in the tray already, so that only new entries move
const waiting = new Map(); // files that are being read, or could not be
let changed = () => {};

export const letter = (id) => "ABCDEFGHIJKL"[docs.findIndex((d) => d.id === id)] ?? "";
export const ink = (id) => `ink-${Math.max(0, docs.findIndex((d) => d.id === id)) % 6}`;
export const named = (id) => docs.find((d) => d.id === id)?.name ?? "a removed document";
export const reading = () => [...waiting.values()].filter((w) => w.job).map((w) => w.job);
export const readingName = () => [...waiting.values()].find((w) => w.job)?.name;

export function useDocuments(list, onChange) {
  docs.splice(0, docs.length, ...list);
  if (onChange) changed = onChange;
  drawTray();
}

// Each PDF is a document of its own. Photos dropped together are the pages of one.
export function addFiles(files) {
  const all = [...files];
  const photos = all.filter((f) => f.type.startsWith("image/"));
  const pdfs = all.filter((f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
  for (const file of pdfs) read([file]);
  if (photos.length) read(photos);
  for (const file of all.filter((f) => !photos.includes(f) && !pdfs.includes(f))) {
    waiting.set(Symbol(), { name: file.name, error: "I can read PDFs and photos. Save this one as a PDF first." });
  }
  drawTray();
}

function read(files, password = "", key = Symbol()) {
  const entry = { name: files[0].name + (files.length > 1 ? ` and ${files.length - 1} more` : ""), files, stop: new AbortController(), state: "Opening" };
  waiting.set(key, entry);
  entry.job = (async () => {
    const body = new FormData();
    for (const file of files) body.append("file", file);
    body.append("password", password);
    try {
      const reply = await request("/documents", { method: "POST", body, signal: entry.stop.signal });
      for await (const line of lines(reply)) {
        if (line.type === "reading") {
          entry.done = line.what === "page" ? (line.done / line.total) * 88 : 88 + (line.done / line.total) * 10;
          entry.state = line.what === "page" ? `Reading page ${line.done} of ${line.total}` : "Almost ready";
          drawTray();
        } else if (line.type === "error") {
          throw Object.assign(new Error(line.locked && password ? "That password does not open it. Try again." : line.error), { locked: line.locked });
        } else if (line.type === "ready") {
          waiting.delete(key);
          await changed([...docs, line.document]);
          return;
        }
      }
      throw new Error("Reading was cut off. Try again.");
    } catch (error) {
      if (error.name === "AbortError") waiting.delete(key);
      else Object.assign(entry, { job: null, error: error.message, locked: error.locked, key });
      drawTray();
    }
  })();
  drawTray();
  api("/model/start", { method: "POST" }).catch(() => {}); // it loads while the file is read
}

const isNew = (key) => (seen.has(key) ? "" : (seen.add(key), " new"));

function drawTray() {
  const nodes = docs.map((doc) => el("li", {}, el("button", {
    type: "button", className: `doc ${ink(doc.id)}${isNew(doc.id)}`, onclick: (event) => aboutDocument(doc, event.currentTarget),
  }, el("span", { className: "letter", "aria-hidden": "true" }, letter(doc.id)), el("span", { className: "what" },
    el("span", { className: "title" }, doc.name), el("span", { className: "state" }, plural(doc.pages, "page") + (doc.problem ? ", not saved" : ""))))));
  let next = docs.length;
  for (const [key, entry] of waiting) {
    const tone = `ink-${next++ % 6}`;
    const close = el("button", { type: "button", className: "x", "aria-label": `Remove ${entry.name}`, onclick: () => { entry.stop?.abort(); waiting.delete(key); drawTray(); } }, "×");
    const box = el("div", { className: `doc ${tone}${entry.error ? " failed" : ""}${isNew(key)}` },
      el("span", { className: "what" }, el("span", { className: "title" }, entry.name), el("span", { className: "state", role: "status" }, entry.error ?? entry.state)));
    if (entry.locked) {
      const field = el("input", { type: "password", autocomplete: "off", placeholder: "PDF password", "aria-label": `Password for ${entry.name}` });
      field.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); field.blur(); read(entry.files, field.value, key); } });
      box.append(field);
    } else if (entry.error && entry.files) {
      box.append(el("button", { type: "button", className: "quiet", onclick: () => read(entry.files, "", key) }, "Try again"));
    }
    box.append(close);
    if (!entry.error) box.style.setProperty("--done", `${entry.done ?? 2}%`);
    nodes.push(el("li", {}, box));
  }
  const typed = document.activeElement?.type === "password" ? document.activeElement : null;
  if (typed && nodes.length) return; // do not take the password field away while somebody types
  $("tray").replaceChildren(...nodes);
}

// --- Menus -------------------------------------------------------------------------------------

let opener = null;

function show(menu, anchor) {
  opener?.removeAttribute("aria-expanded");
  opener = anchor;
  anchor.setAttribute("aria-expanded", "true");
  menu.showPopover({ source: anchor });
  const at = anchor.getBoundingClientRect();
  const { offsetWidth: w, offsetHeight: h } = menu;
  menu.style.left = `${Math.max(12, Math.min(at.left, document.body.clientWidth - w - 12))}px`;
  const above = at.top - h - 8;
  const below = at.bottom + 8;
  menu.style.top = `${above > 8 && (menu.id === "menu" || below + h > innerHeight - 8) ? above : Math.min(below, Math.max(8, innerHeight - h - 8))}px`;
}

for (const id of ["peek", "menu"]) $(id).addEventListener("toggle", (event) => { if (event.newState === "closed" && !document.querySelector(":popover-open")) opener?.removeAttribute("aria-expanded"); });
addEventListener("scroll", () => $("peek").matches(":popover-open") && $("peek").hidePopover(), { passive: true });

function aboutDocument(doc, anchor) {
  const menu = $("menu");
  const facts = [plural(doc.pages, "page") + (doc.scanned ? ", scanned. A digit may be misread, so check important ones." : "")];
  if (doc.nature === "policy") facts.push(doc.checked ? "I know this policy. Its main rules were found word for word in your file." : "I have no checked rules for this policy, so check the source of each answer.");
  if (doc.problem) facts.push(doc.problem);
  facts.push(doc.kept ? "Saved on this laptop, encrypted." : doc.may_keep ? "Not saved. It is gone when you close the app." : "Bills are never saved. It is gone when you close the app.");
  const act = async (work) => {
    try { await work(); menu.hidePopover(); } catch (error) { menu.append(el("p", { className: "facts", role: "alert" }, error.message)); }
  };
  const swap = (fresh) => changed(docs.map((d) => (d.id === doc.id ? fresh : d)));
  const others = () => docs.filter((d) => d.id !== doc.id);
  const remove = el("button", { type: "button", className: "danger", onclick: () => {
    if (!remove.dataset.sure) { remove.dataset.sure = "yes"; remove.textContent = "Press again to delete it for good"; return; }
    act(async () => { await api(`/documents/${doc.id}`, { method: "DELETE" }); await changed(others()); });
  } }, "Delete from this laptop");
  menu.replaceChildren(...[
    el("div", { className: "facts" }, el("b", {}, doc.name), ...facts.map((f) => el("span", {}, f)),
      ...doc.remembered.map((r) => el("span", { className: "remembered" }, r))),
    el("button", { type: "button", onclick: () => { menu.hidePopover(); openPage(doc.id, 1, []); } }, "Open the document"),
    doc.remembered.length && el("button", { type: "button", onclick: () => act(async () => swap(await api(`/documents/${doc.id}/facts`, { method: "DELETE" }))) }, "Forget these figures"),
    !doc.kept && doc.may_keep && el("button", { type: "button", onclick: () => act(async () => swap(await api(`/documents/${doc.id}/keep`, { method: "POST" }))) }, "Keep it on this laptop"),
    el("button", { type: "button", onclick: () => act(async () => {
      if (!doc.kept) await api(`/documents/${doc.id}`, { method: "DELETE" });
      await changed(others());
    }) }, doc.kept ? "Take out of this chat" : "Remove it"),
    doc.kept && remove,
  ].filter(Boolean));
  show(menu, anchor);
}

export async function addMenu(anchor) {
  const { saved } = await api("/state");
  const free = saved.filter((s) => !docs.some((d) => d.id === s.id));
  if (!free.length) return $("files").click();
  const menu = $("menu");
  menu.replaceChildren(
    el("button", { type: "button", onclick: () => { menu.hidePopover(); $("files").click(); } }, "Choose files…"),
    el("div", { className: "saved" }, el("p", {}, "Saved on this laptop"), ...free.map((s) =>
      el("button", { type: "button", onclick: (event) => { event.currentTarget.textContent = "Opening…"; changed([...docs, s]).then(() => menu.hidePopover()); } }, s.name))));
  show(menu, anchor);
}

// --- Sources -----------------------------------------------------------------------------------

const picture = (place, page = place.page) => `/api/documents/${place.document}/pages/${page}?width=1500`;

function leaf(place, page, onload) {
  const box = el("div", { className: `leaf ${ink(place.document)}` });
  const image = el("img", { alt: `Page ${page} of ${named(place.document)}. The source is marked.`, src: picture(place, page) });
  image.addEventListener("load", () => onload?.(box, image));
  box.append(image, ...place.boxes.filter((b) => b.page === page).map((b) => {
    const mark = el("i");
    const percent = (v) => `${(v * 100).toFixed(3)}%`;
    // The content policy allows styles that are set through this object, and no others.
    Object.assign(mark.style, { left: percent(b.x0 - 0.004), top: percent(b.y0 - 0.002), width: percent(b.x1 - b.x0 + 0.008), height: percent(b.y1 - b.y0 + 0.004) });
    return mark;
  }));
  return box;
}

// A cut-out of the real page, just large enough for the marked lines.
function crop(place) {
  const frame = el("div", { className: "crop" });
  const boxes = place.boxes.filter((b) => b.page === place.page);
  if (!boxes.length) return null;
  const edge = (key, pick) => pick(...boxes.map((b) => b[key]));
  const [x0, x1, y0, y1] = [edge("x0", Math.min), edge("x1", Math.max), edge("y0", Math.min), edge("y1", Math.max)];
  frame.append(leaf(place, place.page, (box, image) => {
    if (!frame.isConnected) return;
    place.anchor && show($("peek"), place.anchor); // a scroll may have closed it, and hidden it has no width
    const width = frame.clientWidth;
    const zoom = Math.max(1, Math.min(1.9, 0.94 / (x1 - x0)));
    const [w, h] = [width * zoom, (width * zoom * image.naturalHeight) / image.naturalWidth];
    const tall = Math.max(96, Math.min(270, (y1 - y0) * h + 56));
    const left = Math.max(width - w, Math.min(0, width / 2 - ((x0 + x1) / 2) * w));
    const top = Math.max(tall - h, Math.min(0, (y1 - y0) * h + 56 > tall ? 20 - y0 * h : tall / 2 - ((y0 + y1) / 2) * h));
    frame.style.height = `${tall}px`;
    Object.assign(box.style, { width: `${w}px`, left: `${left}px`, top: `${top}px` });
    place.anchor && show($("peek"), place.anchor);
  }));
  return frame;
}

// With the keyboard the focus goes into the cut-out. Escape brings it back to the mark.
export function peek(place, anchor, enter = false) {
  const flags = place.marks ?? [];
  const cut = crop({ ...place, anchor });
  const words = el("blockquote", { className: cut ? "sr" : "" }, place.quote);
  $("peek").className = ink(place.document);
  $("peek").replaceChildren(...[cut, el("div", { className: "about" },
    el("div", { className: "from" }, el("b", {}, `${named(place.document)}, page ${place.page}`),
      cut && el("button", { type: "button", className: "open", onclick: () => { $("peek").hidePopover(); openPage(place.document, place.page, place.boxes); } }, "Open page")),
    place.heading && el("span", { className: "small" }, place.heading.slice(0, 90)),
    ...flags.map((flag) => el("span", { className: "flag" }, flag)), words)].filter(Boolean));
  show($("peek"), anchor);
  if (enter) $("peek").querySelector(".open")?.focus();
}

export function openPage(id, page, boxes) {
  const doc = docs.find((d) => d.id === id);
  if (!doc) return;
  const dialog = $("page");
  const go = (to) => openPage(id, to, boxes);
  const at = dialog.contains(document.activeElement) ? document.activeElement.ariaLabel : null;
  dialog.replaceChildren(
    el("div", { className: "bar-top" }, el("p", { role: "status" }, el("span", { className: "title" }, doc.name), el("span", {}, `page ${page} of ${doc.pages}`)),
      el("button", { type: "button", "aria-label": "Page before", disabled: page <= 1, onclick: () => go(page - 1) }, "←"),
      el("button", { type: "button", "aria-label": "Next page", disabled: page >= doc.pages, onclick: () => go(page + 1) }, "→"),
      el("button", { type: "button", onclick: () => dialog.close() }, "Close")),
    leaf({ document: id, page, boxes }, page, (box) => box.querySelector("i")?.scrollIntoView({ block: "center", behavior: "instant" })));
  if (!dialog.open) dialog.showModal();
  if (at) (dialog.querySelector(`[aria-label="${at}"]:enabled`) ?? dialog.querySelector("button:last-child")).focus(); // it was drawn anew
  dialog.scrollTop = 0;
}

export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
