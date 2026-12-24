import base64
import json
import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from queue import Queue
from uuid import uuid4

from dotenv import load_dotenv

from jarvis.agent.chat import ConversationAgent
from jarvis.audio.capture import _assistant_options, recognize, warmup_whisper
from jarvis.audio.streaming import Segmenter, Silero, rms_score
from jarvis.audio.text_util import save_training_sample
from jarvis.audio.tts import SpeechSynthesizer
from jarvis.config.loader import get_whisper_settings, load_settings
from jarvis.host.executor import CONFIRM_TIMEOUT_SEC, HostContext
from jarvis.paths import PROJECT_ROOT

_output = sys.stdout
_lock = threading.Lock()
_log = logging.getLogger("jarvis.desktop")
_log.propagate = False


def enable_log() -> None:
    if _log.handlers:
        return
    path = PROJECT_ROOT / "data" / "logs" / "jarvis.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    _log.addHandler(handler)
    _log.setLevel(logging.INFO)


def emit(kind: str, **data: object) -> None:
    if kind in {"state", "error", "privacy"}:
        _log.info("%s %s", kind, data.get("state", data.get("muted", "")))
    with _lock:
        print(json.dumps({"kind": kind, **data}), file=_output, flush=True)


class Desktop:
    def __init__(self) -> None:
        self.queue: Queue[dict[str, object]] = Queue(maxsize=64)
        self.tts = SpeechSynthesizer()
        self.agent = ConversationAgent(HostContext(confirm=self.confirm))
        self.cancel = threading.Event()
        self.answer = threading.Event()
        self.accepted = False
        self.pending = ""
        self.busy = False
        checking = "--check" in sys.argv
        session = json.loads(os.environ.pop("JARVIS_SESSION", "{}"))
        self.muted = checking or session.get("muted") is True
        self.epoch = 0
        self.segment: Segmenter | None = None
        config = load_settings()
        self.options = _assistant_options()
        self.whisper = get_whisper_settings()
        self.settings = config["assistant"]
        if not checking and self.settings.get("log_to_file") is True:
            try:
                enable_log()
            except OSError:
                emit("error", text="Не вдалося відкрити журнал станів.")
        self.silence = float(self.settings.get("vad_silence_sec", 1.0))
        self.voice = True
        self.device = str(self.settings.get("native_input_device") or "")
        if isinstance(session.get("device"), str):
            self.device = session["device"]
        silence = session.get("silence")
        if type(silence) in (int, float) and 0.4 <= silence <= 3:
            self.silence = float(silence)
        self.wake = bool(self.settings.get("require_wake_word", False))
        self.words = [config.get("wake_word", "атас"), *config.get("wake_word_aliases", [])]
        emit("settings", model=os.getenv("LLM_MODEL") or config["llm"]["model"],
             check=checking,
             whisper=self.whisper["model_size"], training=self.options["save_training"],
             silence=self.silence, wake=self.wake, device=self.device, voice=self.voice)

    def listen(self) -> None:
        self.epoch += 1
        self.segment = None
        if self.muted or self.busy:
            emit("state", state="muted" if self.muted else "busy", epoch=self.epoch)
            return
        self.cancel = threading.Event()
        try:
            score = Silero()
            self.whisper["stream_vad_confirmed"] = True
            label = "Silero VAD"
        except Exception as error:
            score = rms_score(int(self.settings.get("speech_rms_threshold", 550)))
            self.whisper["stream_vad_confirmed"] = False
            label = "RMS"
            emit("error", text=f"Silero недоступний, використовую RMS. {error}")
        self.segment = Segmenter(score, self.silence, float(self.settings.get("vad_min_sec", 0.25)),
                                 float(self.whisper.get("max_record_sec", 20)),
                                 float(self.settings.get("vad_threshold", 0.5)))
        emit("state", state="listening", epoch=self.epoch, device=self.device, vad=label)

    def confirm(self, title: str, message: str) -> bool:
        self.answer.clear()
        self.accepted = False
        self.pending = uuid4().hex
        try:
            if self.cancel.is_set():
                return False
            emit("confirm", id=self.pending, title=title, text=message)
            return self.answer.wait(CONFIRM_TIMEOUT_SEC) and self.accepted and not self.cancel.is_set()
        finally:
            self.pending = ""
            emit("dismiss")

    def turn(self, audio: bytes) -> None:
        try:
            transcript = recognize(
                audio, {**self.options, "save_training": False}, self.whisper, self.cancel.is_set
            )
            text = transcript
            if self.wake:
                for word in sorted(self.words, key=len, reverse=True):
                    if word and text.casefold().startswith(word.casefold()):
                        tail = text[len(word):]
                        if not tail or not tail[0].isalnum():
                            text = tail.lstrip(" ,.!?—-")
                            break
                else:
                    return
            if not text or self.cancel.is_set():
                return
            if self.options["save_training"]:
                try:
                    save_training_sample(audio, transcript)
                except OSError as error:
                    emit("error", text=f"Запис не збережено. {error}")
            emit("user", text=text)
            emit("state", state="thinking")
            turn = self.agent.handle_user_text(text, self.cancel.is_set)
            if self.cancel.is_set():
                return
            if turn.error:
                emit("state", state="error")
                emit("error", text=turn.reply)
                return
            emit("assistant", text=turn.reply)
            if self.voice and not turn.local_only:
                emit("state", state="speaking")
                try:
                    self.tts.speak(turn.reply, self.cancel)
                except Exception as error:
                    raise RuntimeError(f"Не вдалося озвучити відповідь. {error}") from error
        except Exception as error:
            if not self.cancel.is_set():
                emit("state", state="error")
                emit("error", text=str(error))
        finally:
            self.queue.put({"kind": "done"})

    def handle(self, msg: dict[str, object]) -> None:
        kind = msg.get("kind")
        if kind == "audio" and msg.get("epoch") == self.epoch and self.segment:
            audio = self.segment.push(base64.b64decode(str(msg["pcm"]), validate=True))
            if audio:
                self.segment = None
                self.busy = True
                emit("state", state="recognizing")
                threading.Thread(target=self.turn, args=(audio,), daemon=True).start()
        elif kind == "mic_reset" and msg.get("epoch") == self.epoch and self.segment:
            self.segment.reset()
        elif kind == "done":
            self.busy = False
            self.listen()
        elif kind == "mute":
            if "--check" in sys.argv:
                return
            self.muted = not self.muted
            self.cancel.set()
            self.answer.set()
            self.tts.stop()
            emit("privacy", muted=self.muted)
            self.listen()
        elif kind == "stop":
            self.tts.stop()
        elif kind == "answer" and self.pending and msg.get("id") == self.pending:
            self.accepted = msg.get("yes") is True
            self.answer.set()
        elif kind == "options" and not self.busy:
            self.voice = msg.get("voice") is True
            self.wake = msg.get("wake") is True
            self.silence = min(3.0, max(0.4, float(str(msg["silence"]))))
            self.device = str(msg.get("device") or "")
            emit("options", voice=self.voice, wake=self.wake, silence=self.silence, device=self.device)
            self.listen()

    def read(self) -> None:
        try:
            for line in sys.stdin:
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    emit("error", text="Пошкоджене повідомлення панелі.")
                    continue
                if isinstance(msg, dict):
                    self.queue.put(msg)
        finally:
            self.queue.put({"kind": "quit"})

    def _warmup(self) -> None:
        try:
            warmup_whisper()
        except Exception as error:
            emit("error", text=f"Whisper: {error}")

    def run(self) -> None:
        threading.Thread(target=self.read, daemon=True).start()
        if not self.muted:
            threading.Thread(target=self._warmup, daemon=True).start()
        emit("privacy", muted=self.muted)
        self.listen()
        while True:
            msg = self.queue.get()
            if msg.get("kind") == "quit":
                self.cancel.set()
                self.answer.set()
                self.tts.stop()
                return
            try:
                self.handle(msg)
            except Exception as error:
                emit("error", text=str(error))
                self.listen()


if __name__ == "__main__":
    sys.stdout = sys.stderr
    load_dotenv(PROJECT_ROOT / ".env")
    Desktop().run()
