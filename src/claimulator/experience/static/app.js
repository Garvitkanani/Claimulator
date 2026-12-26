// The chat: one message box, one thread. Everything else follows from what is typed or dropped.
import { addFiles, addMenu, docs, reading, readingName, useDocuments } from "./documents.js";
import { exchange } from "./reply.js";

const $ = (id) => document.getElementById(id);
let chat = null; // the id of this chat on the local server
let busy = null; // stops the running answer

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === null || value === undefined) continue;
    if (key in node && !key.startsWith("aria-")) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined && child !== false && child !== 0 && child !== ""));
  return node;
}

export async function request(path, { json, ...options } = {}) {
  if (json !== undefined) Object.assign(options, { body: JSON.stringify(json), headers: { "Content-Type": "application/json" } });
  let reply;
  try {
    reply = await fetch(`/api${path}`, options);
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error("Claimulator is not running any more. Start it again.");
  }
  if (!reply.ok) {
    const { error, detail } = await reply.json().catch(() => ({}));
    throw Object.assign(new Error(error ?? (typeof detail === "string" ? detail : "Something went wrong. Please try again.")), { status: reply.status });
  }
  return reply;
}

export const api = async (path, options) => (await request(path, options)).json();

export async function* lines(reply) {
  const reader = reply.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    const parts = (rest + value).split("\n");
    rest = parts.pop();
    for (const part of parts) yield JSON.parse(part);
  }
}

// --- Chat --------------------------------------------------------------------------------------

function take(state) {
  chat = state.id;
  sessionStorage.setItem("chat", chat);
  useDocuments(state.documents, changeDocuments);
  const fresh = !$("thread").childElementCount;
  document.body.classList.toggle("blank", fresh);
  $("headline").replaceChildren(...(docs.length ? ["What do you want to ", el("em", {}, "know"), "?"] : ["Ask your documents ", el("em", {}, "anything")]));
  document.body.classList.toggle("has-documents", docs.length > 0);
  $("lead").hidden = docs.length > 0;
  $("starters").replaceChildren(...(fresh ? state.starters : []).map((text) => el("button", { type: "button", onclick: () => send(text) }, text)));
  if (fresh && docs.every((doc) => doc.nature === "bill")) offerSaved();
  $("message").placeholder = docs.length ? "Ask, or drop another file" : "Ask, or drop a file here";
}

// Somebody who comes back finds their documents without a search. A bill alone says little, so the
// saved policy is offered beside it too.
async function offerSaved() {
  const before = [...docs];
  const { saved } = await api("/state");
  if (docs.length !== before.length || !saved.length || !document.body.classList.contains("blank")) return;
  $("starters").prepend(el("p", { className: "small" }, before.length ? "Add a document saved on this laptop" : "Saved on this laptop"), ...saved.slice(0, before.length ? 3 : 5).map((doc) =>
    el("button", { type: "button", onclick: (event) => { event.currentTarget.textContent = `Opening ${doc.name}`; changeDocuments([...before, doc]).then(() => $("message").focus()); } }, doc.name)));
  if (before.length) $("starters").querySelectorAll("button")[Math.min(saved.length, 3)]?.before(el("p", { className: "small" }, "Or ask about the bill"));
}

async function changeDocuments(list) {
  const documents = list.map((doc) => doc.id);
  try {
    take(await api(`/chats/${chat}/documents`, { method: "PUT", json: { documents } }));
  } catch (error) {
    if (error.status !== 404) throw error;
    take(await api("/chats", { method: "POST", json: { documents } }));
  }
}

async function start(documents = []) {
  $("thread").replaceChildren();
  take(await api("/chats", { method: "POST", json: { documents } }));
  $("message").focus();
}

async function open() {
  const before = sessionStorage.getItem("chat");
  if (!before) return start();
  try {
    const state = await api(`/chats/${before}`);
    useDocuments(state.documents, changeDocuments);
    for (const [n, { text, reply }] of state.messages.entries()) {
      const turn = exchange(text);
      $("thread").append(turn.node);
      turn.finish(reply, n === state.messages.length - 1 ? send : null, false);
    }
    take(state);
    scrollTo({ top: document.body.scrollHeight, behavior: "instant" });
    $("message").focus({ preventScroll: true });
  } catch { await start(); }
}

function look(on) {
  document.body.classList.toggle("busy", on);
  const words = on ? "Stop" : "Send";
  Object.assign($("send"), { title: words, ariaLabel: words });
  typed();
}

async function send(text) {
  if (busy || !text.trim()) return;
  const mine = new AbortController();
  busy = mine;
  look(true);
  document.querySelectorAll(".turn .replies").forEach((node) => node.remove()); // old ready-made replies
  $("starters").replaceChildren();
  document.body.classList.remove("blank");
  const turn = exchange(text);
  $("thread").append(turn.node);
  turn.node.scrollIntoView({ block: "start" });
  try {
    if (reading().length) {
      await Promise.race([Promise.all(reading()), new Promise((go, stop) => {
        turn.wait(`I will answer as soon as I have read ${readingName()}`, docs.length ? go : null);
        mine.signal.onabort = () => stop(new DOMException("", "AbortError"));
      })]);
      turn.begin();
    }
    let done = false;
    const reply = await request(`/chats/${chat}/messages`, { method: "POST", json: { text }, signal: mine.signal });
    for await (const line of lines(reply)) {
      if (line.type === "stage") turn.stage(line.stage);
      else if ((line.type === "looking" || line.type === "picked") && line.places.length) turn.looking(line.places, line.type === "picked");
      else if (line.type === "part") turn.part(line.part);
      else if (line.type === "error") throw new Error(line.error);
      else if (line.type === "final") { done = true; turn.finish(line.reply, send); }
    }
    if (!done) throw new Error("The answer was cut off.");
  } catch (error) {
    turn.fail(error.name === "AbortError" ? "Stopped." : error.message, () => { turn.node.remove(); send(text); });
  } finally {
    if (busy === mine) busy = null;
    look(false);
  }
}

// --- Events ------------------------------------------------------------------------------------

const typed = () => { $("send").disabled = !busy && !$("message").value.trim(); };
$("message").addEventListener("input", typed);
$("message").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  if (!busy) $("composer").requestSubmit();
});
$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  if (busy) return busy.abort();
  const text = $("message").value;
  $("message").value = "";
  send(text);
});
$("add").addEventListener("click", (event) => addMenu(event.currentTarget).catch(() => $("files").click()));
$("files").addEventListener("change", () => { addFiles($("files").files); $("files").value = ""; $("message").focus(); });
$("new").addEventListener("click", () => { busy?.abort(); start(docs.map((doc) => doc.id)); });
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !document.querySelector(":popover-open, dialog[open]")) busy?.abort(); });
document.addEventListener("paste", (event) => { if (event.clipboardData.files.length) { event.preventDefault(); addFiles(event.clipboardData.files); } });

let over = 0; // dragenter and dragleave also come from every child
const files = (event) => event.dataTransfer?.types.includes("Files");
document.addEventListener("dragenter", (event) => { if (files(event)) { over++; $("drop").hidden = false; document.body.classList.add("dropping"); } });
document.addEventListener("dragleave", (event) => { if (files(event) && --over <= 0) { over = 0; $("drop").hidden = true; document.body.classList.remove("dropping"); } });
document.addEventListener("dragover", (event) => { if (files(event)) event.preventDefault(); });
document.addEventListener("drop", (event) => {
  if (!files(event)) return;
  event.preventDefault();
  over = 0;
  $("drop").hidden = true;
  document.body.classList.remove("dropping");
  addFiles(event.dataTransfer.files);
});

// A way back to the end, for somebody who reads further up.
const end = new IntersectionObserver(([seen]) => { $("down").hidden = seen.isIntersecting || document.body.classList.contains("blank"); }, { rootMargin: "0px 0px 60px" });
end.observe($("end"));
$("down").addEventListener("click", () => scrollTo({ top: document.body.scrollHeight }));

typed();
open().catch((error) => { $("lead").hidden = false; $("lead").textContent = error.message; });
