"""Storage, the local API and the rules that hold for the whole code base."""

import ast
import io
import json
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from tests.helpers import document, pdf, photo, policy_pdf, sample

from claimulator.config import Settings
from claimulator.conversation.library import Library
from claimulator.documents.reader import render_page
from claimulator.experience.api import create_app
from claimulator.storage.vault import Vault, VaultError

SOURCE = Path(__file__).parents[1] / "src" / "claimulator"
LAYERS = ["documents", "knowledge", "retrieval", "reasoning", "conversation", "experience"]
SECRET = "Rahul Sharma has diabetes"
TOKEN = "test-token"


def test_layers_import_only_downwards():
    for path in SOURCE.rglob("*.py"):
        layer = path.relative_to(SOURCE).parts[0]
        if layer not in LAYERS:
            continue
        above = LAYERS[LAYERS.index(layer) + 1 :]
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            names += [a.name for a in node.names] if isinstance(node, ast.Import) else []
            for name in names:
                parts = name.split(".")
                assert parts[0] != "claimulator" or len(parts) < 2 or parts[1] not in above, path


def test_only_two_files_can_open_connections():
    """assets.py downloads during setup, and runtime.py talks to our own model process."""
    network = {"httpx", "urllib", "requests", "http", "aiohttp", "ftplib", "smtplib"}
    users = set()
    for path in SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            names += [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if any(name.split(".")[0] in network for name in names):
                users.add(path.name)
    assert users <= {"assets.py", "runtime.py"}


def test_the_page_loads_nothing_from_outside():
    for path in (SOURCE / "experience" / "static").iterdir():
        text = path.read_text("utf-8").replace("http://www.w3.org/2000/svg", "")
        assert "http://" not in text, path
        assert "https://" not in text, path
        assert "innerHTML" not in text, path


def test_saved_policies_are_encrypted_and_can_be_deleted(tmp_path):
    vault = Vault(tmp_path)
    policy_id = vault.add({"document": SECRET.encode(), "profile": b"{}"})
    assert Vault(tmp_path).get(policy_id, "document") == SECRET.encode()
    raw = b"".join(p.read_bytes() for p in tmp_path.iterdir())
    assert SECRET.encode() not in raw
    assert b"SQLite format 3" not in raw
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(tmp_path / "policies.db").execute("SELECT * FROM policy").fetchall()
    vault.delete(policy_id)
    assert vault.saved() == []
    with pytest.raises(VaultError):
        vault.get(policy_id, "document")


def test_a_document_saved_by_an_older_version_is_read_again(tmp_path):
    vault = Vault(tmp_path)
    library = Library(vault, tmp_path)
    saved = library.keep(library.add([pdf("SECTION A. BENEFITS\n1. Room rent up to 5,000")]).id).id
    info = vault.get_json(saved, "info")
    vault.put_json(saved, "info", info | {"reading": 1})
    vault.put_json(saved, "document", document("old and wrong").to_data())
    vault.put_json(saved, "profile", {"copay": 10})
    opened = Library(vault, tmp_path).get(saved)
    assert "5,000" in opened.document.text
    assert opened.profile == {"copay": 10}
    assert vault.get_json(saved, "info") == info


def test_the_same_file_is_saved_once_and_keeps_what_was_said(tmp_path):
    library = Library(Vault(tmp_path), tmp_path)
    first = library.add([policy_pdf()])
    library.set_profile(first.id, {"sum_insured": 50_000_000})
    again = library.add([policy_pdf()])
    assert again.id == first.id and again.profile["sum_insured"] == 50_000_000
    assert len(library.saved()) == 1
    assert library.add([policy_pdf("care_supreme")]).id != first.id


def test_a_lost_key_is_reported_and_never_replaced(tmp_path):
    Vault(tmp_path)
    (tmp_path / "key.bin").unlink()
    with pytest.raises(VaultError):
        Vault(tmp_path)
    assert not (tmp_path / "key.bin").exists()


@pytest.fixture
def web(tmp_path):
    settings = Settings(home=tmp_path)
    app = create_app(settings, TOKEN)
    base = f"http://127.0.0.1:{settings.port}"
    with TestClient(app, base_url=base, follow_redirects=True) as client:
        yield client


@pytest.fixture
def signed_in(web):
    assert web.get("/start", params={"k": TOKEN}).status_code == 200
    return web


def test_strangers_are_refused(web):
    assert web.get("/api/state").status_code == 401
    assert web.get("/start", params={"k": "guess"}).status_code == 401
    assert web.get("/").status_code == 401


def test_other_pages_and_addresses_are_refused(signed_in):
    assert signed_in.get("/api/state").status_code == 200
    assert (
        signed_in.get("/api/state", headers={"origin": "https://evil.example"}).status_code == 403
    )
    assert signed_in.get("/api/state", headers={"origin": "null"}).status_code == 403
    assert signed_in.get("/api/state", headers={"host": "evil.example"}).status_code == 403


def test_the_start_key_works_once(web):
    assert web.get("/start", params={"k": TOKEN}).status_code == 200
    assert web.get("/start", params={"k": TOKEN}).status_code == 200  # same browser
    assert TOKEN not in dict(web.cookies).values()
    web.cookies.clear()
    assert web.get("/start", params={"k": TOKEN}).status_code == 401


def test_pages_can_be_drawn_at_the_same_time():
    data = pdf("\n".join(f"line {n}" for n in range(120)))
    with ThreadPoolExecutor(8) as pool:
        images = list(pool.map(lambda n: render_page(data, 1 + n % 3, 400), range(48)))
    assert all(image[:2] == b"\xff\xd8" for image in images)


def test_a_very_narrow_page_does_not_use_up_memory():
    data = pdf("hello").replace(b"[0 0 595 842]", b"[0 0 1 14000]")
    image = Image.open(io.BytesIO(render_page(data, 1, 1800)))
    assert max(image.size) <= 4000


def test_pages_carry_a_strict_policy(signed_in):
    page = signed_in.get("/")
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    for name in ("app.js", "documents.js", "reply.js", "style.css"):
        assert signed_in.get(f"/static/{name}").status_code == 200
    assert signed_in.get("/static/..%2f..%2fconfig.py").status_code in (404, 422)


def lines(reply):
    assert reply.status_code == 200, reply.text
    return [json.loads(line) for line in reply.text.splitlines()]


def add(web, data, name="p.pdf", **form):
    return lines(web.post("/api/documents", files={"file": (name, data)}, data=form))


def add_ready(web, data, name="p.pdf"):
    last = add(web, data, name)[-1]
    assert last["type"] == "ready", last
    return last["document"]


def new_chat(web, *documents):
    return web.post("/api/chats", json={"documents": [d["id"] for d in documents]}).json()


def say(web, chat, text):
    last = lines(web.post(f"/api/chats/{chat['id']}/messages", json={"text": text}))[-1]
    assert last["type"] == "final", last
    return last["reply"]


def text_of(reply):
    return " ".join(part["text"] for part in reply["parts"])


def test_the_whole_journey(signed_in):
    steps = add(signed_in, policy_pdf())
    assert steps[0]["type"] == "reading"  # the page can show how far it is
    added = steps[-1]["document"]
    assert (added["nature"], added["checked"], added["kept"]) == ("policy", True, True)
    key = added["id"]
    page = signed_in.get(f"/api/documents/{key}/pages/1")
    assert page.headers["content-type"] == "image/jpeg"
    assert signed_in.get(f"/api/documents/{key}/pages/999").status_code == 404

    chat = new_chat(signed_in, added)
    assert chat["starters"]
    reply = say(signed_in, chat, "Is maternity covered?")
    assert reply["parts"][0] == {"kind": "verdict", "text": "No", "sources": [], "cells": []}
    places = [place for part in reply["parts"] for place in part["sources"]]
    assert places[0]["document"] == key
    assert places[0]["boxes"]
    reply = say(
        signed_in, chat, "Calculate a claim for dengue: surgeon 1,00,000, my cover is 5 lakh"
    )
    assert "₹95,000" in text_of(reply)
    assert signed_in.get("/api/state").json()["saved"][0]["id"] == key

    again = signed_in.get(f"/api/chats/{chat['id']}").json()  # the page was loaded anew
    assert again["messages"][0]["text"] == "Is maternity covered?"
    assert again["messages"][1]["reply"] == reply
    assert again["documents"][0]["remembered"] == ["Sum insured: ₹5,00,000"]
    fresh = signed_in.delete(f"/api/documents/{key}/facts").json()
    assert fresh["remembered"] == []

    assert signed_in.delete(f"/api/documents/{key}").json() == {"ok": True}
    assert signed_in.get("/api/state").json()["saved"] == []
    after = signed_in.get(f"/api/chats/{chat['id']}").json()
    assert after["documents"] == []
    assert after["messages"][0]["reply"]["parts"]  # what was said stays
    assert signed_in.get(f"/api/documents/{key}/pages/1").status_code == 422


def test_what_a_schedule_said_stays_forgotten_after_a_restart(tmp_path):
    vault = Vault(tmp_path)
    library = Library(vault, tmp_path)
    schedule = library.add([pdf(sample("policy_schedule"))])
    assert schedule.kept
    assert schedule.profile["sum_insured"] == 50_000_000
    assert Library(vault, tmp_path).get(schedule.id).profile == schedule.profile
    library.set_profile(schedule.id, dict.fromkeys(schedule.profile))
    assert Library(vault, tmp_path).get(schedule.id).profile == {}


def test_bad_files_get_a_plain_message(signed_in):
    last = add(signed_in, b"not a pdf")[-1]
    assert last["type"] == "error"
    assert last["error"]


def test_unknown_chats_and_documents_are_refused(signed_in):
    assert signed_in.get("/api/chats/nothing").status_code == 404
    assert signed_in.post("/api/chats/nothing/messages", json={"text": "hi"}).status_code == 404
    assert signed_in.post("/api/chats", json={"documents": ["nothing"]}).status_code == 422
    assert signed_in.post("/api/chats", json={"documents": [], "admin": 1}).status_code == 422


def test_large_uploads_stay_in_memory(signed_in, monkeypatch):
    rolled = []
    real = tempfile.SpooledTemporaryFile.rollover
    monkeypatch.setattr(
        tempfile.SpooledTemporaryFile, "rollover", lambda self: (rolled.append(1), real(self))[1]
    )
    assert add(signed_in, b"%PDF-1.7 " + b"x" * 3_000_000)[-1]["type"] == "error"
    assert not rolled


def test_too_large_or_unsized_uploads_are_refused(signed_in):
    big = {"content-length": str(60_000_000)}
    assert signed_in.post("/api/documents", headers=big, content=b"x").status_code == 413
    assert signed_in.post("/api/documents", content=iter([b"x"])).status_code == 411


def test_chats_and_bills_are_never_saved(signed_in, tmp_path):
    def on_disk():
        return {p.name: p.read_bytes() for p in (tmp_path / "data").rglob("*") if p.is_file()}

    policy = add_ready(signed_in, policy_pdf())
    before = on_disk()
    assert before
    bill = add_ready(signed_in, pdf(sample("hospital_bill")), "bill.pdf")
    table = [("CITY HOSPITAL", "", "Bill No 48213"), ("Particulars", "", "Amount"),
             ("Surgeon Fee", "", "60,000.00"), ("Total", "", "60,000.00")]  # fmt: skip
    photographed = add_ready(signed_in, photo(table), "bill.png")
    for item in (bill, photographed):
        assert (item["nature"], item["kept"], item["may_keep"]) == ("bill", False, False)
        assert not signed_in.post(f"/api/documents/{item['id']}/keep").json()["kept"]
    chat = new_chat(signed_in, policy, bill)
    say(signed_in, chat, "Is dengue covered?")
    assert "₹1,50,350" in text_of(say(signed_in, chat, "How much of this bill will they pay?"))
    assert on_disk() == before


def test_another_document_is_saved_only_when_the_person_says_so(signed_in, tmp_path):
    letter = add_ready(signed_in, pdf(sample("job_offer")), "job_offer.pdf")
    assert (letter["name"], letter["kept"], letter["may_keep"]) == ("Job offer", False, True)
    assert signed_in.get("/api/state").json()["saved"] == []
    assert signed_in.post(f"/api/documents/{letter['id']}/keep").json()["kept"]
    assert signed_in.get("/api/state").json()["saved"][0]["name"] == "Job offer"
    raw = b"".join(p.read_bytes() for p in (tmp_path / "data").rglob("*") if p.is_file())
    assert b"joining bonus" not in raw
