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
  message: "Reading your message",
};

export function exchange(text) {
  const reply = el("div", { className: "reply" });
  const words = el("span", {}, "Looking through your documents");
  const extra = el("span", {});
  const passages = el("div", { className: "passages", "aria-hidden": "true" });
  const clock = el("span", { className: "clock", "aria-hidden": "true" });
  const status = el("div", { className: "status" }, el("p", {}, words, extra, clock), passages);
  reply.append(status);
  const node = el("article", { className: "turn" }, el("h2", { className: `said${text.length > 180 ? " long" : ""}` }, text), reply);
  const since = Date.now();
  const tick = setInterval(() => { const s = Math.floor((Date.now() - since) / 1000); if (s > 3) clock.textContent = `${s} s`; }, 1000);
  const clear = () => { clearInterval(tick); status.remove(); };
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
  const whole = place.quote.replace(/\s+/g, " ").trim();
  return el(onclick ? "button" : "div", { type: onclick ? "button" : null, className: `passage ${ink(place.document)}${chosen ? " chosen" : ""}`, onclick },
    el("span", { className: "where" }, el("span", { className: "mark" }, ...label(place)), el("span", { className: "title" }, place.heading ?? "")),
    el("span", { className: "words" }, el("span", {}, whole.length > 220 ? `${whole.slice(0, 220)}…` : whole)));
}

const label = (place) => [docs.length > 1 && el("i", {}, letter(place.document)), `p. ${place.page}`].filter(Boolean);
const inside = (node) => (node.lastElementChild?.classList.contains("status") ? node.children[node.children.length - 2] : node.lastElementChild);

// The state of one check, in words and as a sign. The colour only repeats it.
const CHECKS = { passed: "Fine", waiting: "Too early", open: "To check" };
const SUBJECT = /^([^:.]{2,44}):\s+(?=\S)/;

function draw(reply, part, live) {
  const last = inside(reply);
  const { kind } = part;
  if (kind === "bullet") {
    const list = last?.tagName === "UL" && !last.className ? last : reply.appendChild(el("ul"));
    const subject = part.text.match(SUBJECT);
    const item = el("li", {}, subject && el("b", {}, `${subject[1]}: `));
    write(item, subject ? part.text.slice(subject[0].length) : part.text, part.sources, live);
    list.append(item);
  } else if (CHECKS[kind]) {
    const list = last?.className === "checks" ? last : reply.appendChild(el("ul", { className: "checks" }));
    const words = el("div", {});
    write(words, part.text, part.sources, live);
    list.append(el("li", { className: kind }, el("span", { className: "sign" }, CHECKS[kind], el("span", { className: "sr" }, ": ")), words));
  } else if (kind === "columns" || kind === "row") {
    const table = last?.className === "sheet" ? last.firstChild : reply.appendChild(el("div", { className: "sheet", tabIndex: 0, role: "region", "aria-label": "Table" }, el("table"))).firstChild;
    const line = row(part, live);
    (kind === "columns" ? table.createTHead() : table.tBodies[0] ?? table.createTBody()).append(line);
    if (line.querySelector(".why")) table.classList.add("steps");
    // A heading stands above its figures on the same side.
    line.querySelectorAll("td.n").forEach((cell) => table.tHead?.rows[0].cells[cell.cellIndex]?.classList.add("n"));
  } else if (kind === "run" && last?.tagName === "P") {
    last.append(" ");
    write(last, part.text, part.sources, live);
  } else if (kind === "split") {
    reply.append(split(part));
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
    const button = el("button", {
      type: "button", className: `mark ${ink(place.document)}`, "aria-label": `Source: ${named(place.document)}, page ${place.page}`,
      onclick: (event) => { clearTimeout(timer); peek(place, button, event.detail === 0); },
    }, ...label(place));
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
    const subject = !head && n === 0 && text.match(SUBJECT); // a step: its name, and the reason below
    const words = el("span", {}, subject ? text[subject[0].length].toUpperCase() + text.slice(subject[0].length + 1) : text);
    const place = subject ? cell.appendChild(el("span", { className: "why" })) : cell;
    if (subject) cell.prepend(el("b", {}, subject[1]), el("span", { className: "sr" }, ": "));
    place.append(words, ...marks(part.cells.length ? part.cells[n - 1] ?? [] : n === 0 ? part.sources : [], words));
    return cell;
  }));
  return line;
}

// A bill as one bar. The part of the insurer has the colour of its policy. What is still open is
// striped, so a range is never drawn as a promise.
function split({ text, sources }) {
  const [low, high, bill] = text.split(" | ").map(Number);
  const percent = (paise) => Math.max(paise > 0 ? 1 : 0, Math.min(paise < bill ? 99 : 100, Math.round((paise / bill) * 100)));
  const [least, most] = [percent(low), percent(high)]; // the other shares follow, so that all add up to 100
  const range = (a, b, show) => (a === b ? [show(a)] : [show(a), " to ", show(b)]);
  const amount = (paise) => el("span", {}, `₹${Math.floor(paise / 100).toLocaleString("en-IN")}`, paise % 100 > 0 && el("small", {}, `.${String(paise % 100).padStart(2, "0")}`));
  const parts = [["pays", "Paid either way", low, least], ["unsure", "Not certain yet", high - low, most - least], ["yours", "Yours either way", bill - high, 100 - most]].filter(([, , paise]) => paise > 0);
  const said = (paise) => amount(paise).textContent;
  const bar = el("div", { className: "bar", role: "img", "aria-label": `The bill of ${said(bill)}. ${parts.map(([kind, name, paise, share]) => `${high > low ? name : { pays: "Insurer pays", yours: "You pay" }[kind]}: ${said(paise)}, ${share}%`).join(". ")}` },
    ...parts.map(([kind, name, paise, share]) => {
      const piece = el("span", { className: kind, title: `${said(paise)}, ${share}% of the bill` }, share > 9 && (kind === "unsure" ? el("b", {}, `${share}%`) : `${share}%`));
      piece.style.flexGrow = paise / bill;
      return piece;
    }));
  const side = (kind, name, a, b, from, to, places) => {
    const words = el("span", {}, name);
    return el("div", {}, el("p", { className: `key ${kind}` }, words, ...marks(places, words)), el("p", { className: "amount" }, ...range(a, b, amount)),
      el("p", { className: "share" }, ...range(from, to, (n) => `${n}%`), " of the bill"));
  };
  return el("div", { className: `split ${ink(sources[0]?.document)}` },
    el("div", { className: "sides" }, side("pays", "Insurer pays", low, high, least, most, sources), side("yours", "You pay", bill - high, bill - low, 100 - most, 100 - least, [])),
    bar,
    high > low && el("ul", { className: "legend" }, ...parts.map(([kind, name, paise]) => el("li", { className: `key ${kind}` }, `${name}: `, amount(paise)))));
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
  const paper = el("button", { type: "button", onclick: () => print(node, reply, data) }, icon(PAPER), "Print");
  const copy = el("button", { type: "button", onclick: async () => {
    await navigator.clipboard.writeText(plain(data));
    copy.textContent = "Copied";
    setTimeout(() => { copy.replaceChildren(icon(COPY), "Copy"); }, 1500);
  } }, icon(COPY), "Copy");
  (node ?? reply).append(el("div", { className: "tools" }, copy, paper));
}

// One question on paper, for the hospital desk. The marks cannot be pressed there, so the lines of the
// documents follow in full.
function print(node, reply, data) {
  const places = new Map(data.parts.flatMap((part) => [...part.sources, ...part.cells.flat()]).filter((p) => p.document).map((p) => [`${p.document} ${p.page} ${p.quote}`, p]));
  const day = new Date().toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
  const paper = el("section", { className: "paper" },
    places.size > 0 && el("h3", {}, "What the documents say"),
    ...[...places.values()].map((p) => el("div", {}, el("b", {}, docs.length > 1 && `${letter(p.document)}: `, `${named(p.document)}, page ${p.page}`), el("blockquote", {}, p.quote.replace(/\s+/g, " ").trim()))),
    el("p", { className: "small" }, `Printed from Claimulator on ${day}. Answers can be wrong. The insurer decides.`));
  // "No" says little on its own, so the questions that led to it stand above it.
  const before = el("div", { className: "before" });
  for (let turn = node.previousElementSibling; turn?.querySelector(".question"); turn = turn.previousElementSibling) {
    before.prepend(el("p", {}, turn.querySelector(".said").textContent), el("p", {}, turn.querySelector(".question").textContent));
  }
  node.prepend(before);
  reply.append(paper);
  node.classList.add("printing");
  addEventListener("afterprint", () => { before.remove(); paper.remove(); node.classList.remove("printing"); }, { once: true });
  window.print();
}

const PAPER = "M6 7V3.5h8V7M6 14H3.5V7h13v7H14M6 11.5h8v5H6z";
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
  (n === 0 ? "" : p.kind === "run" ? " " : ["bullet", "row", ...Object.keys(CHECKS)].includes(p.kind) ? "\n" : "\n\n")
  + (p.kind === "bullet" ? `- ${p.text}` : CHECKS[p.kind] ? `- ${CHECKS[p.kind]}: ${p.text}` : ["row", "columns"].includes(p.kind) ? p.text.replaceAll(" | ", "\t") : p.text)).join("");
