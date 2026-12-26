"""What happens when the disk, the database or its key fail. Nothing saved before may be lost."""

import json
import time

import pytest
from tests.helpers import pdf, policy_pdf, sample

from claimulator.conversation.library import Library
from claimulator.storage import vault as module
from claimulator.storage.vault import Vault, VaultError


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path)


@pytest.fixture
def full_disk(monkeypatch):
    """The database may not grow by a single page, as on a full disk."""
    real = module.sqlcipher.connect

    class Full(module.sqlcipher.Connection):
        def execute(self, statement, *values):
            if statement.startswith("INSERT"):
                pages = super().execute("PRAGMA page_count").fetchone()[0]
                super().execute(f"PRAGMA max_page_count = {pages}")
            return super().execute(statement, *values)

    def switch(on):
        options = {"factory": Full} if on else {}
        monkeypatch.setattr(module.sqlcipher, "connect", lambda *a, **k: real(*a, **k, **options))

    return switch


def test_a_locked_database_is_reported_and_works_again_later(vault, monkeypatch):
    monkeypatch.setattr(module, "LOCK_SECONDS", 0.1)
    key = vault.add({"info": b"1"})
    with vault._open() as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(VaultError, match="another window"):
            vault.put(key, "info", b"2")
    vault.put(key, "info", b"3")
    assert vault.get(key, "info") == b"3"


@pytest.mark.parametrize("damage", [lambda raw: b"x" * len(raw), lambda raw: raw[: len(raw) // 2]])
def test_a_damaged_database_is_reported_and_never_replaced(vault, tmp_path, damage):
    vault.add({"info": b"1" * 9000})
    path = tmp_path / "policies.db"
    broken = damage(path.read_bytes())
    path.write_bytes(broken)
    with pytest.raises(VaultError, match="damaged"):
        Vault(tmp_path).saved()
    assert path.read_bytes() == broken


@pytest.mark.parametrize("raw", [b"", b"not base64!", b"AAAA"])
def test_a_damaged_key_is_reported_and_never_replaced(vault, tmp_path, raw):
    (tmp_path / "key.bin").write_bytes(raw)
    with pytest.raises(VaultError):
        Vault(tmp_path)
    assert (tmp_path / "key.bin").read_bytes() == raw


def test_a_folder_that_cannot_be_used_is_reported(tmp_path):
    (tmp_path / "data").write_text("a file stands in the way")
    with pytest.raises(VaultError, match="folder"):
        Vault(tmp_path / "data")


def test_a_full_disk_changes_nothing_that_was_saved(vault, full_disk):
    key = vault.add({"info": b"old"})
    big = json.dumps([time.monotonic() * n for n in range(20_000)]).encode()
    full_disk(True)
    with pytest.raises(VaultError, match="could not be saved"):
        vault.add({"info": b"new", "pdf": big})
    with pytest.raises(VaultError, match="could not be saved"):
        vault.put(key, "info", big)
    full_disk(False)
    assert [entry.id for entry in vault.saved()] == [key]
    assert vault.get(key, "info") == b"old"


def test_a_crash_in_the_middle_of_saving_leaves_no_half_document(vault, tmp_path, monkeypatch):
    real = Vault._write

    def crash(db, policy, key, name, data):
        if name == "second":
            raise KeyboardInterrupt
        real(db, policy, key, name, data)

    monkeypatch.setattr(Vault, "_write", staticmethod(crash))
    with pytest.raises(KeyboardInterrupt):
        vault.add({"first": b"1", "second": b"2"})
    assert Vault(tmp_path).saved() == []


def test_a_policy_that_cannot_be_saved_can_still_be_asked_about(vault, tmp_path, full_disk):
    library = Library(vault, tmp_path)
    full_disk(True)
    doc = library.add([policy_pdf()])
    assert not doc.kept
    assert "could not be saved" in doc.problem
    assert library.get(doc.id) is doc
    assert library.pdf(doc.id)[0].startswith(b"%PDF")
    full_disk(False)
    assert library.keep(doc.id).kept  # "Keep" tries again
    assert not doc.problem
    assert [entry["id"] for entry in library.saved()] == [doc.id]


def test_one_damaged_document_does_not_hide_the_others(vault, tmp_path):
    library = Library(vault, tmp_path)
    files = [pdf(sample(name)) for name in ("job_offer", "loan_letter")]
    good, bad = (library.keep(library.add([file]).id).id for file in files)
    with vault._open() as db:
        db.execute("UPDATE content SET data = zeroblob(50) WHERE policy = ?", (bad,))
    fresh = Library(vault, tmp_path)
    names = {entry["id"]: entry["name"] for entry in fresh.saved()}
    assert names[bad] == "A damaged document"
    assert fresh.get(good).name == names[good]
    with pytest.raises(VaultError, match="damaged"):
        fresh.get(bad)
    assert fresh.add([files[1]]).id != bad  # "Please add the file again" must work
    fresh.delete(bad)
    assert [entry["id"] for entry in fresh.saved()] == [good]


def test_a_document_stays_open_when_it_could_not_be_deleted(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "LOCK_SECONDS", 0.1)
    library = Library(vault, tmp_path)
    policy, letter = library.add([policy_pdf()]), library.add([pdf(sample("job_offer"))])
    with vault._open() as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(VaultError):
            library.delete(policy.id)
        library.delete(letter.id)  # it was never saved, so it needs no database
    assert library.get(policy.id) is policy
    library.delete(policy.id)
    assert library.saved() == []


def test_an_update_that_was_interrupted_starts_again(vault, tmp_path, monkeypatch):
    """A new version reads saved files again. It may be closed in the middle of that."""
    saved = Library(vault, tmp_path).add([policy_pdf()]).id
    info = vault.get_json(saved, "info")
    vault.put_json(saved, "info", info | {"reading": 1})
    real = Vault.put

    def crash(self, policy, name, data):
        if name == "info":
            raise KeyboardInterrupt
        real(self, policy, name, data)

    monkeypatch.setattr(Vault, "put", crash)
    with pytest.raises(KeyboardInterrupt):
        Library(vault, tmp_path).get(saved)
    monkeypatch.setattr(Vault, "put", real)
    assert vault.get_json(saved, "info")["reading"] == 1
    assert Library(vault, tmp_path).get(saved).verified
    assert vault.get_json(saved, "info") == info


def test_a_file_is_read_while_the_database_is_locked(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "LOCK_SECONDS", 0.1)
    library = Library(vault, tmp_path)
    with vault._open() as other:
        other.execute("BEGIN EXCLUSIVE")
        assert library.add([pdf(sample("hospital_bill"))]).document.pages
        assert library.add([policy_pdf()]).problem  # read, but not saved
