"""Follow one turn of a chat: tell the page, remember the steps, and end the work when asked."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class Stopped(Exception):
    """The person pressed Stop or left the page."""


@dataclass(slots=True)
class Progress:
    """Travels through all steps of one turn. Without a page to tell, it only takes notes.

    The notes can hold the person's words. They stay in memory and must never go to a log or a file.
    """

    show: Callable[[str, Any], None] = lambda kind, data: None
    stop: threading.Event = field(default_factory=threading.Event)
    steps: list[dict[str, Any]] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)

    def check(self) -> None:
        """Every long step calls this often, so that Stop works within a moment."""
        if self.stop.is_set():
            raise Stopped

    def tell(self, kind: str, data: Any = None) -> None:
        """Show something to the person now. Words of the model only after they passed the checks."""
        self.check()
        self.show(kind, data)

    def note(self, step: str, **facts: Any) -> None:
        """Remember what happened, so that an answer can be explained later."""
        ms = round((time.monotonic() - self.started) * 1000)
        self.steps.append({"ms": ms, "step": step, **facts})
