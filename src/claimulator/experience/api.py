"""The local web API. Only this computer and only our own page may use it."""

import asyncio
import contextlib
import json
import secrets
import sys
import threading
import traceback
import uuid
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import asdict
from importlib.resources import files
from typing import Annotated, Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartParser

from claimulator.config import Settings
from claimulator.conversation.assistant import Chat, starters
from claimulator.conversation.library import Doc, Library, remembered
from claimulator.conversation.session import Turn
from claimulator.documents.model import DocumentError
from claimulator.documents.reader import MAX_BYTES, PasswordNeeded, render_page
from claimulator.knowledge.clauses import Kind
from claimulator.knowledge.nature import Nature
from claimulator.knowledge.terms import Evidence
from claimulator.progress import Progress, Stopped
from claimulator.reasoning.answer import Part
from claimulator.reasoning.runtime import LocalModel, ModelError
from claimulator.storage.vault import Vault, VaultError

COOKIE = "claimulator"
MAX_CHATS = 8
MAX_DOCUMENTS = 12  # in one chat
MAX_UPLOAD = MAX_BYTES + 100_000
MAX_REQUEST = 100_000  # bytes, for everything but an upload
FAULT = "Something went wrong. Please try again."
STATIC = files("claimulator.experience") / "static"
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self';"
    " img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none';"
    " frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=4000)


class Chosen(BaseModel):
    """The documents of a chat, in the order in which they were added."""

    model_config = ConfigDict(extra="forbid")

    documents: list[Annotated[str, Field(max_length=40)]] = Field(max_length=MAX_DOCUMENTS)


def create_app(settings: Settings, token: str, model: LocalModel | None = None) -> FastAPI:
    app = FastAPI(title="Claimulator", docs_url=None, redoc_url=None, openapi_url=None)
    # By default an upload over 1 MB goes to a temporary file. Bills must never touch the disk.
    MultiPartParser.spool_max_size = MAX_UPLOAD
    library = Library(Vault(settings.data_dir), settings.models_dir)
    engine = model or LocalModel(settings)
    chats: OrderedDict[str, Chat] = OrderedDict()
    lock = threading.Lock()  # guards chats
    session = secrets.token_urlsafe(32)  # not the start key, which may stay in browser history
    unused = [token]
    hosts = {f"127.0.0.1:{settings.port}", f"localhost:{settings.port}"}

    def installed() -> LocalModel | None:
        return engine if engine.model_path else None

    @app.middleware("http")
    async def only_our_page(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Stop other web pages and other programs from reaching the person's documents."""
        origin = request.headers.get("origin")
        has_body = request.method in ("POST", "PUT")
        if request.headers.get("host") not in hosts:
            return JSONResponse({"error": "Wrong address."}, 403)
        if origin and origin not in {f"http://{host}" for host in hosts}:
            return JSONResponse({"error": "Wrong page."}, 403)
        length = request.headers.get("content-length", "")
        upload = request.url.path == "/api/documents"
        if has_body and "transfer-encoding" in request.headers:
            return JSONResponse({"error": "The size of the upload is missing."}, 411)
        if length and (
            not length.isdecimal() or int(length) > (MAX_UPLOAD if upload else MAX_REQUEST)
        ):
            what = "The file is larger than 40 MB." if upload else "This message is too long."
            return JSONResponse({"error": what}, 413)
        if request.url.path != "/start":
            cookie = request.cookies.get(COOKIE, "")
            if not secrets.compare_digest(cookie.encode(), session.encode()):
                return JSONResponse({"error": "Open Claimulator from its own window."}, 401)
        try:
            response = await call_next(request)
        except Exception as error:
            _report(error)
            response = JSONResponse({"error": FAULT}, 500)
        response.headers.update(HEADERS)
        return response

    async def plain_error(request: Request, error: Exception) -> Response:
        return JSONResponse({"error": str(error)}, 422)

    for expected in (DocumentError, ModelError, VaultError):
        app.add_exception_handler(expected, plain_error)

    @app.exception_handler(RequestValidationError)
    async def not_understood(request: Request, error: RequestValidationError) -> Response:
        """Without this, the reply would repeat what was sent, in words for a developer."""
        faults = {(fault["loc"][-1], fault["type"]) for fault in error.errors()}
        text = "The page and the app do not fit together. Load the page again."
        if ("text", "string_too_long") in faults:
            text = "This message is too long. Send it in parts of at most 4,000 characters."
        if ("documents", "too_long") in faults:
            text = f"A chat can hold {MAX_DOCUMENTS} documents. Take one out first."
        return JSONResponse({"error": text}, 422)

    def tidy() -> None:
        """Forget documents that no chat uses. A few stay, because a new one joins its chat later."""
        with lock:
            library.release({doc.id for chat in chats.values() for doc in chat.docs}, MAX_DOCUMENTS)

    @app.get("/start")
    def start(request: Request, k: str = "") -> Response:
        """The start key works once. A page that is already signed in may open it again."""
        signed_in = secrets.compare_digest(
            request.cookies.get(COOKIE, "").encode(), session.encode()
        )
        with lock:
            if not signed_in:
                if not unused or not secrets.compare_digest(k.encode(), unused[0].encode()):
                    raise HTTPException(401, "This link was used already. Start Claimulator again.")
                unused.clear()
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, session, httponly=True, samesite="strict")
        return response

    @app.get("/")
    def home() -> Response:
        return FileResponse(str(STATIC / "index.html"))

    @app.get("/static/{name}")
    def static(name: Literal["app.js", "documents.js", "reply.js", "style.css"]) -> Response:
        return FileResponse(str(STATIC / name))

    @app.get("/api/state")
    def state() -> dict[str, Any]:
        return {"saved": library.saved(), "model": installed() is not None}

    # --- Documents ----------------------------------------------------------------------------

    @app.post("/api/documents")
    async def add_document(
        file: Annotated[list[UploadFile], File()], password: Annotated[str, Form()] = ""
    ) -> StreamingResponse:
        """Read one PDF, or photos that belong together. One JSON object for each line: "reading"
        says how far it is, and "ready" or "error" comes last."""
        data = [await item.read() for item in file]
        name = file[0].filename or ""

        def work(send: Send, stop: threading.Event) -> None:
            def step(what: str, done: int, total: int) -> None:
                if stop.is_set():
                    raise Stopped
                send({"type": "reading", "what": what, "done": done, "total": total})

            try:
                doc = library.add(data, name, password, step)
                tidy()
                send({"type": "ready", "document": show_document(doc)})
            except PasswordNeeded as error:
                send({"type": "error", "error": str(error), "locked": True})

        return _lines(work)

    @app.delete("/api/documents/{document}")
    def delete_document(document: str) -> dict[str, bool]:
        library.delete(document)
        with lock:
            using = [chat for chat in chats.values() if any(d.id == document for d in chat.docs)]
        for chat in using:
            chat.use([doc for doc in chat.docs if doc.id != document])
        return {"ok": True}

    @app.post("/api/documents/{document}/keep")
    def keep_document(document: str) -> dict[str, Any]:
        return show_document(library.keep(document))

    @app.delete("/api/documents/{document}/facts")
    def forget_facts(document: str) -> dict[str, Any]:
        """Forget what the person told us about themselves, such as the sum insured."""
        doc = library.get(document)
        library.set_profile(document, dict.fromkeys(doc.profile))
        with lock:
            using = [chat for chat in chats.values() if any(d.id == document for d in chat.docs)]
        for chat in using:
            chat.forget()
        return show_document(doc)

    @app.get("/api/documents/{document}/pages/{number}")
    def page(document: str, number: int, width: int = 1100) -> Response:
        opened = library.get(document)
        if not 1 <= number <= len(opened.document.pages):
            raise HTTPException(404)
        pdf, password = library.pdf(document)
        image = render_page(pdf, number, min(max(width, 200), 1800), password)
        return Response(image, media_type="image/jpeg")

    # --- Chats --------------------------------------------------------------------------------

    @app.post("/api/chats")
    def new_chat(chosen: Chosen) -> dict[str, Any]:
        docs = [library.get(document) for document in dict.fromkeys(chosen.documents)]
        key = uuid.uuid4().hex
        with lock:
            chats[key] = Chat(docs, installed(), library.embedder, library.set_profile)
            chat = chats[key]
            while len(chats) > MAX_CHATS:
                chats.popitem(last=False)
        tidy()
        return show_chat(key, chat)

    def _chat(key: str) -> Chat:
        with lock:
            if key not in chats:
                raise HTTPException(404, "This chat has ended. Start a new one.")
            chats.move_to_end(key)  # the chat that nobody used for longest goes first
            return chats[key]

    @app.get("/api/chats/{chat}")
    def get_chat(chat: str) -> dict[str, Any]:
        """The whole chat again, after the page was loaded anew."""
        return show_chat(chat, _chat(chat))

    @app.put("/api/chats/{chat}/documents")
    def choose_documents(chat: str, chosen: Chosen) -> dict[str, Any]:
        current = _chat(chat)
        current.use([library.get(document) for document in dict.fromkeys(chosen.documents)])
        tidy()
        return show_chat(chat, current)

    @app.post("/api/chats/{chat}/messages")
    async def say(chat: str, message: Message) -> StreamingResponse:
        """Answer with one JSON object for each line.

        "stage", "looking" and "picked" say what happens, and where in the documents. "part" is a piece of a longer text that has passed
        the checks. The last line is "final" or "error", and "final" holds the whole reply.
        """
        current = _chat(chat)
        if not message.text.strip():
            raise HTTPException(422, "Write a message first.")

        def work(send: Send, stop: threading.Event) -> None:
            docs: dict[str, Doc] = {}

            def show(kind: str, data: Any) -> None:
                if kind == "part":
                    send({"type": kind, "part": show_part(data, docs)})
                elif kind in ("looking", "picked"):
                    send({"type": kind, "places": [show_place(e, docs) for e in data]})
                else:
                    send({"type": kind, "stage": data})

            while not current.lock.acquire(timeout=0.2):  # a second window uses the same chat
                if stop.is_set():
                    raise Stopped
            try:
                docs.update((doc.id, doc) for doc in current.docs)
                turn = current.say(message.text, Progress(show, stop))
            finally:
                current.lock.release()
            send({"type": "final", "reply": show_turn(turn, docs)})

        return _lines(work)

    @app.get("/api/chats/{chat}/trace")
    def trace(chat: str) -> list[dict[str, Any]]:
        """How the last answers came about, for a developer. Kept in memory only."""
        return list(_chat(chat).traces)

    @app.post("/api/model/start")
    def start_model() -> dict[str, bool]:
        """Load the model while the person still types. A failure shows with the first question."""

        def load() -> None:
            with contextlib.suppress(ModelError):
                engine.start()

        if installed():
            threading.Thread(target=load, daemon=True).start()
        return {"ok": True}

    return app


def _report(error: Exception) -> None:
    """Name an unknown fault on the screen of the app, for a developer. Its message and the lines of
    a full report could hold words of the person, so only its kind and place are shown."""
    places = [f"{at.name}:{at.lineno}" for at in traceback.extract_tb(error.__traceback__)[-4:]]
    print(f"Fault: {type(error).__name__} in {' > '.join(places)}", file=sys.stderr)


Send = Callable[[dict[str, Any]], None]


def _lines(work: Callable[[Send, threading.Event], None]) -> StreamingResponse:
    """Run slow work in one thread, and send each thing it reports as a line of JSON.

    The work ends when the person presses Stop or closes the page. It stays in one thread, because
    the locks belong to a thread.
    """
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[str | None] = asyncio.Queue()
    stop = threading.Event()

    def send(line: dict[str, Any]) -> None:
        text = json.dumps(line, ensure_ascii=False) + "\n"  # here, so that a fault is reported
        loop.call_soon_threadsafe(lines.put_nowait, text)

    def run() -> None:
        try:
            work(send, stop)
        except Stopped:
            pass
        except (DocumentError, ModelError, VaultError) as error:
            send({"type": "error", "error": str(error)})
        except Exception as error:
            _report(error)
            send({"type": "error", "error": FAULT})
        finally:
            loop.call_soon_threadsafe(lines.put_nowait, None)

    async def stream() -> AsyncIterator[str]:
        job = asyncio.create_task(run_in_threadpool(run))
        try:
            while (line := await lines.get()) is not None:
                yield line
            await job
        finally:
            stop.set()

    return StreamingResponse(stream(), media_type="application/x-ndjson")


# --- What the page gets ---------------------------------------------------------------------------


def show_document(doc: Doc) -> dict[str, Any]:
    return {
        "id": doc.id, "name": doc.name, "nature": doc.nature, "pages": len(doc.document.pages),
        "scanned": doc.document.scanned, "checked": doc.verified, "kept": doc.kept,
        "may_keep": doc.nature is not Nature.BILL, "remembered": remembered(doc.profile),
        "problem": doc.problem,
    }  # fmt: skip


def show_chat(key: str, chat: Chat) -> dict[str, Any]:
    docs = {doc.id: doc for doc in chat.docs}
    return {
        "id": key,
        "documents": [show_document(doc) for doc in chat.docs],
        "starters": starters(chat.docs),
        "messages": [{"text": text, "reply": show_turn(turn, docs)} for text, turn in chat.history],
    }


def show_place(evidence: Evidence, docs: Mapping[str, Doc]) -> dict[str, Any]:
    """A source: where it stands, and boxes to mark it on the page."""
    doc = docs.get(evidence.document)
    if doc is None:  # it was deleted after the answer
        return {"document": "", "page": evidence.page, "quote": evidence.quote, "boxes": []}
    at = bisect_right(doc.clauses, evidence.start, key=lambda c: c.start) - 1
    # Short sections of a plain document share a clause, so its name may be the wrong one there.
    name = doc.clauses[at].name if at >= 0 and doc.clauses[at].kind is not Kind.PLAIN else ""
    return {
        "document": doc.id,
        "page": evidence.page,
        "quote": evidence.quote[:900],
        "heading": name,
        "boxes": [asdict(box) for box in doc.document.locate(evidence.start, evidence.end)],
        "marks": evidence.marks,
    }


def show_part(part: Part, docs: Mapping[str, Doc]) -> dict[str, Any]:
    return {
        "kind": part.kind,
        "text": part.text,
        "sources": [show_place(e, docs) for e in part.sources],
        "cells": [[show_place(e, docs) for e in cell] for cell in part.cells],
    }


def show_turn(turn: Turn, docs: Mapping[str, Doc]) -> dict[str, Any]:
    return {
        "parts": [show_part(part, docs) for part in turn.parts],
        "working": turn.working, "notes": turn.notes, "suggestions": turn.suggestions,
        "caution": turn.caution,
    }  # fmt: skip
