import threading
from dataclasses import dataclass, field
from enum import Enum


class ListenState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"


@dataclass
class AppState:
    running: bool = True
    privacy_muted: bool = False
    listen_state: ListenState = ListenState.IDLE
    status_line: str = "Готовий"
    lock: threading.Lock = field(default_factory=threading.Lock)

    def set_status(self, line: str) -> None:
        with self.lock:
            self.status_line = line

    def set_listen_state(self, state: ListenState) -> None:
        with self.lock:
            self.listen_state = state