// Draws one question and its reply. Every piece of text is a text node, so a document or the model
// can never bring in markup.
import { el } from "./app.js";
import { docs, ink, letter, named, peek } from "./documents.js";

const STAGES = {
  starting: "Starting up. The first answer takes a few seconds longer",
  waiting: "Finishing something else first",
  reading: "Reading the passages",
  writing: "Writing",
  checking: "Checking the answer against the source",
  again: "That did not hold up. Trying once more",
  calculating: "Working out the figures",
  comparing: "Comparing",
  bill: "Reading the bill",
};

export function exchange(text) {
  const reply = el("div", { className: "reply" });
  const words = el("span", {}, "Looking through your documents");
  const extra = el("span", {});
  const passages = el("div", { className: "passages", "aria-hidden": "true" });
  const status = el("div", { className: "status" }, el("p", {}, words, extra), passages);
  reply.append(status);
  const node = el("article", { className: "turn" }, el("h2", { className: `said${text.length > 180 ? " long" : ""}` }, text), reply);
  const clear = () => status.remove();
  let shown = 0;
  return {
    node,
    wait: (text, skip) => {
      words.textContent = text;
      extra.replaceChildren(...(skip ? [el("button", { type: "button", className: "quiet", onclick: skip }, "Answer without it")] : []));
    },
    begin: () => { words.textContent = "Looking through your documents"; extra.replaceChildren(); },
    stage: (stage) => { words.textContent = STAGES[stage] ?? `Reading ${stage}`; },
    // The passages that are read. Later only the sentences that the answer rests on, marked.
    looking: (found, chosen) => passages.replaceChildren(...found.slice(0, 3).map((p) => passage(p, chosen))),
    part: (part) => { shown++; status.remove(); draw(reply, part, true); reply.append(status); },
    finish: (data, onReply, live = true) => {
      clear();
      if (!shown) for (const part of data.parts) draw(reply, part, live);
      after(reply, data, onReply);
    },
    fail: (words, again) => {
      clear();
      reply.append(el("p", { role: "alert", className: words === "Stopped." ? "small" : "trouble" }, words), again && el("div", { className: "replies" }, el("button", { type: "button", onclick: again }, "Ask again")));
    },
  };
}

// A passage of the document as a slip of paper: the letter of its document, the page, and the words.
function passage(place, chosen, onclick) {
  const [first, second] = label(place).split(" ");
  const whole = place.quote.replace(/\s+/g, " ").trim();
  return el(onclick ? "button" : "div", { type: onclick ? "button" : null, className: `passage ${ink(place.document)}${chosen ? " chosen" : ""}`, onclick },
    el("span", { className: "where" }, el("span", { className: "mark" }, el("i", {}, first), second), el("span", { className: "title" }, place.heading ?? "")),
    el("span", { className: "words" }, el("span", {}, whole.length > 220 ? `${whole.slice(0, 220)}…` : whole)));
}

const label = (place) => (docs.length > 1 ? `${letter(place.document)} ${place.page}` : `p. ${place.page}`);
const inside = (node) => (node.lastElementChild?.classList.contains("status") ? node.children[node.children.length - 2] : node.lastElementChild);

function draw(reply, part, live) {
  const last = inside(reply);
  const { kind } = part;
  if (kind === "bullet") {
    const list = last?.tagName === "UL" && !last.className ? last : reply.appendChild(el("ul"));
    const subject = part.text.match(/^([^:.]{2,44}):\s+(?=\S)/);
    const item = el("li", {}, subject && el("b", {}, `${subject[1]}: `));
    write(item, subject ? part.text.slice(subject[0].length) : part.text, part.sources, live);
    list.append(item);
  } else if (kind === "columns" || kind === "row") {
    const table = last?.className === "sheet" ? last.firstChild : reply.appendChild(el("div", { className: "sheet", tabIndex: 0, role: "region", "aria-label": "Table" }, el("table"))).firstChild;
    const line = row(part, live);
    table.append(line);
    // A heading stands above its figures on the same side.
    line.querySelectorAll("td.n").forEach((cell) => table.tHead?.rows[0].cells[cell.cellIndex]?.classList.add("n"));
  } else if (kind === "run" && last?.tagName === "P") {
    last.append(" ");
    write(last, part.text, part.sources, live);
  } else if (kind === "split") {
    reply.append(split(part.text));
  } else {
    const [tag, className] = { heading: ["h3", ""], quote: ["blockquote", part.sources[0] ? ink(part.sources[0].document) : ""], verdict: ["p", `verdict ${TONE[part.text] ?? "maybe"}`], ask: ["p", "question"] }[kind] ?? ["p", ""];
    const node = reply.appendChild(el(tag, { className }));
    write(node, part.text, kind === "heading" ? [] : part.sources, live);
  }
}

const TONE = { Yes: "yes", No: "no" };

// The words come in one after the other, each a moment later. Then the marks of their sources.
function write(node, text, sources, live) {
  const words = el("span", {});
  const [, first, last] = text.match(/^([^]*?)(\S*\s*)$/);
  const word = (piece, n) => {
    if (!live || !piece.trim()) return piece;
    const one = el("span", { className: "word" }, piece);
    one.style.animationDelay = `${Math.min(n * 9, 900)}ms`;
    return one;
  };
  const pieces = first.split(/(\s+)/);
  words.append(...pieces.map(word));
  words.append(el("span", { className: "tail" }, word(last, pieces.length), ...marks(sources, words))); // a mark never starts a line
  node.append(words);
}

function marks(sources, words) {
  const pages = new Map();
  for (const place of sources) {
    const key = `${place.document} ${place.page}`;
    const same = pages.get(key);
    pages.set(key, same ? { ...same, boxes: [...same.boxes, ...place.boxes], quote: `${same.quote}\n${place.quote}`, marks: [...new Set([...(same.marks ?? []), ...(place.marks ?? [])])] } : place);
  }
  return [...pages.values()].map((place) => {
    if (!place.document) return el("span", { className: "small" }, " (source removed)");
    const text = label(place).split(" ");
    const button = el("button", {
      type: "button", className: `mark ${ink(place.document)}`, "aria-label": `Source: ${named(place.document)}, page ${place.page}`,
      onclick: () => { clearTimeout(timer); peek(place, button); },
    }, el("i", {}, text[0]), text[1]);
    const light = (on) => { words.className = on ? `lit ${ink(place.document)}` : ""; };
    let timer;
    button.addEventListener("pointerenter", (event) => { light(true); if (event.pointerType === "mouse") timer = setTimeout(() => peek(place, button), 260); });
    button.addEventListener("pointerleave", () => { light(false); clearTimeout(timer); });
    button.addEventListener("focus", () => light(true));
    button.addEventListener("blur", () => light(false));
    return button;
  });
}

const FIGURE = /^(?:−\s?)?[₹$€£]?\s?[\d,.]+%?(?:\s(?:to|-)\s[₹$€£]?[\d,.]+%?)?$|^none$/;

function row(part, live) {
  const head = part.kind === "columns";
  const cells = part.text.split(/\s\|\s|^\|\s|\s\|$/);
  const line = el("tr", { className: live ? "fresh" : "" }, ...cells.map((text, n) => {
    const figure = n > 0 && FIGURE.test(text.trim());
    const cell = el(head || n === 0 ? "th" : "td", { scope: head ? "col" : n === 0 ? "row" : null, className: figure ? "n" : "" });
    const words = el("span", {}, text);
    cell.append(words, ...marks(part.cells.length ? part.cells[n - 1] ?? [] : n === 0 ? part.sources : [], words));
    return cell;
  }));
  return head ? el("thead", {}, line) : el("tbody", {}, line);
}

function split(text) {
  const [low, high, bill] = text.split(" | ").map(Number);
  const rupees = (paise) => `₹${(paise / 100).toLocaleString("en-IN", { minimumFractionDigits: paise % 100 ? 2 : 0 })}`;
  const bar = el("div", { className: "bar", role: "img", "aria-label": `The policy pays ${rupees(low)}${high > low ? ` to ${rupees(high)}` : ""} of ${rupees(bill)}` });
  for (const [name, share] of [["pays", low], ["open", high - low]]) {
    const piece = el("span", { className: name });
    piece.style.width = `${(share / bill) * 100}%`;
    bar.append(piece);
  }
  const range = (a, b) => (a === b ? rupees(a) : `${rupees(a)} – ${rupees(b)}`);
  const side = (name, amount) => el("span", {}, el("span", {}, name), el("b", {}, amount));
  return el("div", { className: "split" }, el("p", { "aria-hidden": "true" }, side("The policy pays", range(low, high)), side("You pay", range(bill - high, bill - low))), bar);
}

function after(reply, data, onReply) {
  const node = reply.closest(".turn");
  // A plain answer shows its proof at once. Lists and tables have their marks beside each line.
  if (data.parts.every((part) => ["text", "run"].includes(part.kind))) {
    const places = data.parts.flatMap((part) => part.sources).filter((place) => place.document);
    if (places.length && places.length < 7) {
      reply.append(el("div", { className: "passages", role: "group", "aria-label": "The lines behind this answer" },
        ...places.slice(0, 3).map((place) => { const slip = passage(place, true, () => peek(place, slip)); return slip; })));
    }
  }
  if (data.caution) reply.append(el("p", { className: "caution" }, data.caution));
  if (data.working.length) reply.append(el("ul", { className: "working", "aria-label": "How I worked this out" }, ...data.working.map((w) => el("li", {}, w))));
  if (data.notes.length) reply.append(el("div", { className: "notes" }, ...data.notes.map((note) => el("p", {}, note))));
  if (onReply && data.suggestions.length) {
    reply.append(el("div", { className: "replies" }, ...data.suggestions.map((text) => el("button", { type: "button", onclick: () => onReply(text) }, text))));
  }
  const copy = el("button", { type: "button", onclick: async () => {
    await navigator.clipboard.writeText(plain(data));
    copy.textContent = "Copied";
    setTimeout(() => { copy.replaceChildren(icon(COPY), "Copy"); }, 1500);
  } }, icon(COPY), "Copy");
  (node ?? reply).append(el("div", { className: "tools" }, copy));
}

const COPY = "M7 7V3.5h9.5V13H13M3.5 7H13v9.5H3.5z";
function icon(path) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  const line = document.createElementNS(NS, "path");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("aria-hidden", "true");
  line.setAttribute("d", path);
  svg.append(line);
  return svg;
}

const plain = (data) => data.parts.filter((p) => p.kind !== "split").map((p, n) =>
  (n === 0 ? "" : p.kind === "run" ? " " : ["bullet", "row"].includes(p.kind) ? "\n" : "\n\n")
  + (p.kind === "bullet" ? `- ${p.text}` : ["row", "columns"].includes(p.kind) ? p.text.replaceAll(" | ", "\t") : p.text)).join("");
