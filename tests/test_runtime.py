"""What happens when the model process fails. A small script stands in for `llama-server`."""

import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from claimulator.config import Settings
from claimulator.progress import Progress, Stopped
from claimulator.reasoning import runtime
from claimulator.reasoning.runtime import LocalModel, ModelError

FAKE = Path(__file__).with_name("fake_server.py")
PYTHON = getattr(sys, "_base_executable", sys.executable)  # without the launcher of the venv


@pytest.fixture
def started(monkeypatch):
    """Every process that a test started, and the way in which the next one behaves."""
    real = subprocess.Popen
    processes = []

    def popen(command, **options):
        port = command[command.index("--port") + 1]
        processes.append(real([PYTHON, str(FAKE), port, popen.mode], **options))
        return processes[-1]

    popen.mode = "good"
    popen.processes = processes
    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setattr(LocalModel, "_device", lambda self, server: [])
    yield popen
    for process in processes:
        process.kill()
        process.wait(5)


@pytest.fixture
def home(tmp_path):
    for name in ("models/qwen3.5-4b.gguf", "runtime/vulkan/llama-server.exe"):
        (tmp_path / name).parent.mkdir(parents=True)
        (tmp_path / name).touch()
    return tmp_path


@pytest.fixture
def model(home, started):
    local = LocalModel(Settings(home=home, llm_start_timeout_s=10, llm_request_timeout_s=10))
    yield local
    local.stop()


def test_a_whole_answer(model):
    heard = []
    reply = model.ask("system", "good question", on_text=heard.append)
    assert (reply.text, reply.finished, reply.prompt_tokens, reply.reused_tokens) == (
        "Hello", True, 7, 3,
    )  # fmt: skip
    assert heard == ["Hel", "Hello"]


@pytest.mark.parametrize("fault", ["http-500", "not-json", "error-event"])
def test_a_bad_reply_gives_one_sentence_and_the_next_question_works(model, started, fault):
    with pytest.raises(ModelError, match="could not answer this"):
        model.ask("system", fault)
    assert model.ask("system", "good").text == "Hello"
    assert len(started.processes) == 1  # it was not the process that failed


def test_a_process_that_dies_is_started_once_more(model, started):
    with pytest.raises(ModelError, match="stopped"):
        model.ask("system", "dies")
    assert len(started.processes) == 2
    assert not model.running
    assert model.ask("system", "good").text == "Hello"


def test_a_silent_model_is_given_up_and_not_asked_again(home, started):
    model = LocalModel(Settings(home=home, llm_start_timeout_s=10, llm_request_timeout_s=1))
    with pytest.raises(ModelError, match="does not respond"):
        model.ask("system", "silent")
    assert len(started.processes) == 1
    assert started.processes[0].wait(5) is not None
    assert model.ask("system", "good").text == "Hello"
    model.stop()


def test_stop_works_while_the_model_is_silent(model, monkeypatch):
    monkeypatch.setattr(runtime, "DEAF_SECONDS", 0.2)
    progress = Progress()
    threading.Timer(0.5, progress.stop.set).start()
    model.start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        model.ask("system", "silent", progress=progress)
    assert time.monotonic() - began < 4
    assert model.ask("system", "good").text == "Hello"


@pytest.mark.parametrize("fault", ["never-ready", "exits"])
def test_a_model_that_does_not_start_is_reported_and_leaves_nothing_behind(home, started, fault):
    model = LocalModel(Settings(home=home, llm_start_timeout_s=1))
    started.mode = fault
    with pytest.raises(ModelError, match="did not start"):
        model.ask("system", "good")
    assert started.processes[0].wait(5) is not None
    started.mode = "good"
    slower = LocalModel(Settings(home=home, llm_start_timeout_s=10))
    assert slower.ask("system", "good").text == "Hello"
    slower.stop()


def test_a_port_that_is_taken_is_reported_and_the_next_try_works(model, monkeypatch):
    """Between choosing a free port and using it, another program can take it."""
    real = LocalModel._device
    taken = []

    def take(self, server):  # it runs after the port was chosen
        listener = socket.socket()
        listener.bind(("127.0.0.1", ports[-1]))
        listener.listen()
        taken.append(listener)
        return []

    ports = []
    name = socket.socket.getsockname
    monkeypatch.setattr(
        socket.socket, "getsockname", lambda s: (ports.append(name(s)[1]), name(s))[1]
    )
    monkeypatch.setattr(LocalModel, "_device", take)
    with pytest.raises(ModelError, match="did not start"):
        model.ask("system", "good")
    taken[0].close()
    monkeypatch.setattr(LocalModel, "_device", real)
    assert model.ask("system", "good").text == "Hello"


def test_a_missing_or_damaged_installation_says_so(tmp_path, home):
    with pytest.raises(ModelError, match="claimulator setup"):
        LocalModel(Settings(home=tmp_path / "empty")).start()
    with pytest.raises(ModelError, match="did not start"):  # an empty file is no program
        LocalModel(Settings(home=home)).start()


def test_closing_the_app_ends_the_model_in_the_middle_of_an_answer(model, started):
    failed = []

    def ask():
        try:
            model.ask("system", "silent", progress=progress)
        except (ModelError, Stopped) as error:
            failed.append(error)

    progress = Progress()
    model.start()
    thread = threading.Thread(target=ask)
    thread.start()
    time.sleep(0.5)
    progress.stop.set()  # the server does this when it closes the connection
    began = time.monotonic()
    model.stop()
    thread.join(5)
    assert time.monotonic() - began < 3
    assert failed
    assert len(started.processes) == 1
    assert started.processes[0].wait(5) is not None


def test_a_crash_of_the_app_ends_the_model_too():
    """Windows ends the model when our process disappears without a word."""
    code = f"""
        import subprocess, sys, time
        from claimulator.reasoning.runtime import _end_with_us
        child = subprocess.Popen([{PYTHON!r}, "-c", "import time; time.sleep(60)"])
        job = _end_with_us(child)
        print(child.pid, flush=True)
        time.sleep(60)
    """
    app = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code)], stdout=subprocess.PIPE, text=True
    )
    pid = int(app.stdout.readline())
    assert _alive(pid)
    app.kill()
    app.communicate()
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(pid)


def _alive(pid: int) -> bool:
    listed = subprocess.run(["tasklist", "/fi", f"pid eq {pid}"], capture_output=True, text=True)  # noqa: S607
    return str(pid) in listed.stdout
