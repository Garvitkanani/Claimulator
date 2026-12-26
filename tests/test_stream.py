"""The answer stream over a real local server, with a stand-in for the model."""

import json
import socket
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
import uvicorn
from tests.helpers import pdf, policy_pdf, sample

from claimulator.config import Settings
from claimulator.experience.api import create_app
from claimulator.progress import Stopped
from claimulator.reasoning.runtime import ModelError, Reply

WRITTEN = "Words of the model"
MORE = "Another sentence of it"
INVENTED = "The fee is Rs. 987,654"  # no document says so


class SlowModel:
    """Picks the first sentence and writes slowly, as the real model does."""

    model_path = "installed"

    def __init__(self):
        self.pause = 0.0
        self.stopped_after = None
        self.fails = False

    def start(self):
        pass

    def ask(self, system, user, schema, *_, progress, on_text=None, **__):
        if self.fails:
            raise ModelError("The language model stopped.")
        text = json.dumps({"evidence": [1], "answer": WRITTEN})
        if "parts" in schema["properties"]:
            good = {"sources": [1], "kind": "text", "text": WRITTEN}
            bad = {"sources": [1], "kind": "text", "text": INVENTED}
            text = json.dumps({"parts": [good, bad, {**good, "text": MORE}]})
        if "meaning" in schema["properties"]:
            text = json.dumps({"meaning": WRITTEN, "correct": "yes"})
        started = time.monotonic()
        for end in range(1, len(text) + 1):
            time.sleep(self.pause)
            try:
                progress.check()
            except Stopped:
                self.stopped_after = time.monotonic() - started
                raise
            if on_text:
                on_text(text[:end])
        return Reply(text, True, 0, 0.0)


@pytest.fixture(scope="module")
def talk(tmp_path_factory):
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]  # a free one, so that an open app does not disturb the test
    model = SlowModel()
    settings = Settings(home=tmp_path_factory.mktemp("home"), port=port)
    app = create_app(settings, "key", model)
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="critical"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "The test server did not start."
        time.sleep(0.02)
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}", follow_redirects=True, timeout=20
    ) as web:
        web.get("/start", params={"k": "key"})

        def chat_about(data):
            reply = web.post("/api/documents", files={"file": ("p.pdf", data)}).text
            key = json.loads(reply.splitlines()[-1])["document"]["id"]
            return web.post("/api/chats", json={"documents": [key]}).json()["id"]

        chat, other = chat_about(policy_pdf()), chat_about(pdf(sample("job_offer")))

        @contextmanager
        def ask(text, chat=chat):
            url = f"/api/chats/{chat}/messages"
            with web.stream("POST", url, json={"text": text}) as reply:
                yield (json.loads(line) for line in reply.iter_lines())

        ask.model, ask.web, ask.chat, ask.other = model, web, chat, other
        yield ask
    server.should_exit = True


def said(line):
    return " ".join(part["text"] for part in line["reply"]["parts"])


def test_an_answer_is_shown_only_after_all_checks(talk):
    talk.model.pause = 0
    with talk("What is the limit for cataract?") as lines:
        lines = list(lines)
    kinds = [line["type"] for line in lines]
    assert kinds.index("looking") < kinds.index("picked") < kinds.index("final")
    assert kinds[-1] == "final"
    assert said(lines[-1]) == WRITTEN
    assert WRITTEN not in json.dumps(lines[:-1])


def test_a_longer_text_comes_part_by_part_and_a_refused_part_never(talk):
    talk.model.pause = 0
    with talk("Summarise it", talk.other) as lines:
        lines = list(lines)
    parts = [line["part"]["text"] for line in lines if line["type"] == "part"]
    assert parts == [WRITTEN, MORE]
    assert INVENTED not in json.dumps(lines)
    final = lines[-1]["reply"]
    assert [part["text"] for part in final["parts"]] == parts
    assert any("left out one line" in note for note in final["notes"])


def test_leaving_the_page_stops_the_work_and_the_next_question_starts_at_once(talk):
    talk.model.pause = 0.1
    with talk("What is the limit for cataract?") as lines:
        next(line for line in lines if line.get("stage") == "reading")
    time.sleep(0.6)
    assert talk.model.stopped_after is not None
    assert talk.model.stopped_after < 0.6
    talk.model.pause = 0
    with talk("When is hernia covered?") as lines:
        assert list(lines)[-1]["type"] == "final"


def test_a_failed_model_still_leaves_the_clauses(talk):
    talk.model.fails = True
    with talk("What is the limit for cataract?") as lines:
        last = list(lines)[-1]
    talk.model.fails = False
    assert last["type"] == "final"
    assert any(part["sources"] for part in last["reply"]["parts"])
    assert WRITTEN not in said(last)


def test_the_trace_explains_an_answer_and_stays_with_the_chat(talk):
    steps = talk.web.get(f"/api/chats/{talk.chat}/trace").json()[0]["steps"]
    assert [s["step"] for s in steps] == ["searched", "asked", "checked", "reviewed"]
    assert talk.web.get("/api/chats/unknown/trace").status_code == 404
