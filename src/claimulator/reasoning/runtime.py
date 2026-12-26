"""Start, use and stop the local language model.

The model runs in its own `llama-server` process. Ending that process is the only reliable way to
give the graphics memory back. The server listens on this computer only, needs a random key, and
is told not to write prompts to disk.
"""

import contextlib
import ctypes
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from claimulator.config import Settings
from claimulator.progress import Progress

IDLE_SECONDS = 600  # the graphics memory is freed after ten quiet minutes
DEAF_SECONDS = 3  # a model that sends nothing for so long after Stop is ended
NOT_STARTED = "The language model did not start. Close other heavy apps and try again."


class ModelError(Exception):
    """The language model is missing or failed. The message is written for the person."""


class ModelStopped(ModelError):
    """The process ended in the middle of an answer."""


@dataclass(frozen=True, slots=True)
class Reply:
    text: str
    finished: bool  # False when the answer was cut off at the token limit
    prompt_tokens: int
    seconds: float
    reused_tokens: int = 0  # part of the prompt that the server still had from before


class LocalModel:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._process: subprocess.Popen[bytes] | None = None
        self._client: httpx.Client | None = None
        self._job: Any = None
        self._lock = threading.RLock()  # one request at a time; there is one graphics card
        self._last_used = 0.0
        self._heard = 0.0  # when the model last sent something

    @property
    def model_path(self) -> Path | None:
        """The configured model, or another installed one."""
        files = sorted(self._settings.models_dir.glob("*.gguf"), key=lambda f: -f.stat().st_size)
        wanted = self._settings.llm.lower()
        return next((f for f in files if f.name.lower().startswith(wanted)), None) or next(
            iter(files), None
        )

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self.stop()
            model = self.model_path
            server = self._server()
            if model is None or server is None:
                raise ModelError("The language model is not installed. Run: claimulator setup")
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            key = secrets.token_urlsafe(32)
            command = [
                str(server), "-m", str(model), "--host", "127.0.0.1", "--port", str(port),
                "-c", str(self._settings.context_tokens), "-np", "2", "-kvu", *self._device(server),
                "--cache-ram", "0", "--offline", "--no-ui", "--no-slots",
                "--reasoning", "off", "--log-disable",
            ]  # fmt: skip
            # The key goes through the environment, because other programs can read command lines.
            try:
                self._process = subprocess.Popen(
                    command,
                    env={**os.environ, "LLAMA_API_KEY": key},
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as error:  # damaged, or held back by a virus scanner
                raise ModelError(NOT_STARTED) from error
            self._job = _end_with_us(self._process)
            self._client = httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={"Authorization": f"Bearer {key}"},
                timeout=httpx.Timeout(self._settings.llm_request_timeout_s, connect=5),
                trust_env=False,  # never send a prompt through a system proxy
            )
            self._wait_until_ready()
            self._last_used = time.monotonic()
            threading.Thread(target=self._stop_when_idle, daemon=True).start()

    def stop(self) -> None:
        if process := self._process:  # before the lock, which an answer may hold for minutes
            process.kill()
        with self._lock:
            if self._client:
                self._client.close()
                self._client = None
            if self._process:
                self._process.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):  # slow when memory is short
                    self._process.wait(10)
            self._process = None

    def ask(
        self,
        system: str,
        user: str,
        schema: dict[str, Any] | None = None,
        max_tokens: int = 700,
        *,
        slot: int = 0,
        progress: Progress | None = None,
        on_text: Callable[[str], None] = lambda text: None,
    ) -> Reply:
        """One complete answer. With `schema`, the text is JSON of that shape.

        The server keeps the last prompt of each slot and reads only what differs from it. Prompts
        that start differently therefore belong in different slots. `on_text` gets the text so far.
        If the model process has died, for example after the laptop slept, it is started once more.
        """
        progress = progress or Progress()
        try:
            return self._ask(system, user, schema, max_tokens, slot, progress, on_text)
        except ModelStopped:
            progress.check()  # the app may be closing
            return self._ask(system, user, schema, max_tokens, slot, progress, on_text)

    @contextmanager
    def _alone(self, progress: Progress) -> Iterator[None]:
        """Wait for the model, but give up as soon as the person does."""
        if not self._lock.acquire(blocking=False):
            progress.tell("stage", "waiting" if self.running else "starting")
            while not self._lock.acquire(timeout=0.2):
                progress.check()
        try:
            yield
        finally:
            self._lock.release()

    def _ask(
        self,
        system: str,
        user: str,
        schema: dict[str, Any] | None,
        max_tokens: int,
        slot: int,
        progress: Progress,
        on_text: Callable[[str], None],
    ) -> Reply:
        started = time.monotonic()
        parts: list[str] = []
        finished = False
        prompt_tokens = reused = 0
        # Leaving the loop early closes the connection, and the server then stops at once.
        with closing(self._stream(system, user, schema, max_tokens, slot, progress)) as events:
            for event in events:
                progress.check()
                choice = (event.get("choices") or [{}])[0]
                if piece := choice.get("delta", {}).get("content"):
                    parts.append(piece)
                    on_text("".join(parts))
                finished = finished or choice.get("finish_reason") == "stop"
                prompt_tokens = event.get("usage", {}).get("prompt_tokens", prompt_tokens)
                reused = event.get("timings", {}).get("cache_n", reused)
        return Reply("".join(parts), finished, prompt_tokens, time.monotonic() - started, reused)

    def _stream(
        self,
        system: str,
        user: str,
        schema: dict[str, Any] | None,
        max_tokens: int,
        slot: int,
        progress: Progress,
    ) -> Generator[dict[str, Any]]:
        body: dict[str, Any] = {
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "seed": 7,
            "stream": True,
            "stream_options": {"include_usage": True},
            "id_slot": slot,
            "cache_prompt": True,
            "return_progress": True,  # events while the prompt is read, so that Stop works there too
        }
        if schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": schema},
            }
        with self._alone(progress):
            if not self.running:
                progress.tell("stage", "starting")
                self.start()
            if self._client is None or self._process is None:
                raise ModelError("The language model is not running.")
            answered = threading.Event()
            self._heard = time.monotonic()
            watch = (self._process, progress.stop, answered)
            threading.Thread(target=self._end_if_deaf, args=watch, daemon=True).start()
            try:
                with self._client.stream("POST", "/v1/chat/completions", json=body) as response:
                    if response.status_code != 200:
                        response.read()
                        raise ModelError("The language model could not answer this.")
                    for line in response.iter_lines():
                        self._heard = time.monotonic()
                        if line.startswith("data: ") and line != "data: [DONE]":
                            event = json.loads(line[6:])
                            if not isinstance(event, dict) or "error" in event:
                                raise ModelError("The language model could not answer this.")
                            yield event
            except httpx.TimeoutException as error:  # asking again would only wait as long again
                self.stop()
                raise ModelError(
                    "The language model does not respond. Please ask again."
                ) from error
            except httpx.HTTPError as error:
                self.stop()
                raise ModelStopped("The language model stopped. Please try again.") from error
            except ValueError as error:
                raise ModelError("The language model could not answer this.") from error
            finally:
                answered.set()
                self._last_used = time.monotonic()

    def _end_if_deaf(
        self, process: subprocess.Popen[bytes], stop: threading.Event, answered: threading.Event
    ) -> None:
        """Stop is heard between two lines. A model that hangs sends none, so Stop ends it."""
        while not answered.wait(0.5):
            if stop.is_set() and time.monotonic() - self._heard > DEAF_SECONDS:
                process.kill()
                return

    def _server(self) -> Path | None:
        path = self._settings.runtime_dir / "vulkan" / "llama-server.exe"
        return path if path.exists() else None

    def _device(self, server: Path) -> list[str]:
        """Use a separate graphics card when there is one. Otherwise use the processor."""
        try:
            listing = subprocess.run(
                [str(server), "--list-devices"],
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ModelError(NOT_STARTED) from error
        devices = re.findall(r"^\s+(\w+): (.+) \((\d+) MiB, (\d+) MiB free\)", listing.stdout, re.M)
        cards = [d for d in devices if not re.search(r"intel|iris|uhd|radeon\(tm\)", d[1], re.I)]
        if not cards:
            return ["-dev", "none", "-ngl", "0"]
        name = max(cards, key=lambda d: int(d[3]))[0]
        # `--fit` moves layers to the processor if the card is short of memory, instead of failing.
        return ["-dev", name, "--fit", "on", "--fit-target", "256", "-fa", "on"]

    def _wait_until_ready(self) -> None:
        if self._client is None or self._process is None:
            return
        deadline = time.monotonic() + self._settings.llm_start_timeout_s
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                break
            try:
                if self._client.get("/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        self.stop()
        raise ModelError(NOT_STARTED)

    def _stop_when_idle(self) -> None:
        process = self._process
        while self._process is process and self.running:
            time.sleep(15)
            with self._lock:
                if self._process is process and time.monotonic() - self._last_used > IDLE_SECONDS:
                    self.stop()


def _end_with_us(process: subprocess.Popen[bytes]) -> Any:
    """Tie the process to ours, so that it cannot outlive a crash and keep the graphics memory."""
    if sys.platform != "win32":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    kernel.SetInformationJobObject.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
    ]  # fmt: skip
    kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    job = kernel.CreateJobObjectW(None, None)
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION is 144 bytes on 64-bit Windows. LimitFlags is at byte 16.
    limits = (ctypes.c_ubyte * 144)()
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # end the process when the job closes
    kernel.SetInformationJobObject(job, 9, limits, 144)
    kernel.AssignProcessToJobObject(job, int(process._handle))  # type: ignore[attr-defined]
    return job  # Windows closes this handle when our process ends
