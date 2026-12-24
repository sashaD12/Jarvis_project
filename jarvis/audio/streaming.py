import audioop
from collections import deque
from collections.abc import Callable

import numpy as np

FRAME = 512
RATE = 16000


class Silero:
    def __init__(self) -> None:
        from faster_whisper.vad import get_vad_model

        self.session = get_vad_model().session
        if {entry.name for entry in self.session.get_inputs()} != {"input", "h", "c"}:
            raise RuntimeError("Потрібен Silero VAD v6")
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros_like(self.h)
        self.context = np.zeros(64, dtype=np.float32)

    def __call__(self, frame: bytes) -> float:
        samples = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768
        data = np.concatenate((self.context, samples)).reshape(1, -1)
        output, self.h, self.c = self.session.run(None, {"input": data, "h": self.h, "c": self.c})
        self.context = samples[-64:]
        return float(output.item())


class Segmenter:
    def __init__(
        self, score: Callable[[bytes], float], silence: float, minimum: float,
        maximum: float, threshold: float = 0.5,
    ) -> None:
        self.score = score
        self.threshold = threshold
        self.silence = max(0.3, silence) * RATE
        self.minimum = max(0.1, minimum) * RATE
        self.maximum = min(120, max(1, maximum)) * RATE
        self.previous: deque[bytes] = deque(maxlen=16)
        self.frames: list[bytes] = []
        self.quiet = self.voiced = 0

    def reset(self) -> None:
        self.previous.clear()
        self.frames.clear()
        self.quiet = self.voiced = 0

    def push(self, frame: bytes) -> bytes | None:
        if len(frame) != FRAME * 2:
            raise ValueError("Очікую 512 семплів PCM16")
        threshold = self.threshold
        if self.frames and self.quiet == 0:
            threshold = max(self.threshold * 0.5, self.threshold - 0.15)
        if self.score(frame) >= threshold:
            if not self.frames:
                self.frames.extend(self.previous)
                self.previous.clear()
            self.voiced += FRAME
            self.quiet = 0
        elif not self.frames:
            self.previous.append(frame)
            return None
        else:
            self.quiet += FRAME
        self.frames.append(frame)
        if self.quiet < self.silence and len(self.frames) * FRAME < self.maximum:
            return None
        audio = b"".join(self.frames) if self.voiced >= self.minimum else None
        self.frames.clear()
        self.quiet = self.voiced = 0
        return audio


def rms_score(threshold: int) -> Callable[[bytes], float]:
    return lambda frame: float(audioop.rms(frame, 2) >= threshold)
