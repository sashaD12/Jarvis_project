import threading
from functools import partial

from dotenv import load_dotenv

from jarvis.agent.chat import ConversationAgent
from jarvis.audio.capture import reset_calibration, warmup_whisper
from jarvis.audio.stt import listen_once
from jarvis.audio.tts import SpeechSynthesizer
from jarvis.host.executor import CONFIRM_TIMEOUT_SEC, HostContext
from jarvis.paths import PROJECT_ROOT
from jarvis.ui.panel import AssistantPanel
from jarvis.ui.state import AppState, ListenState
from jarvis.ui.tray import TrayController

class JarvisApp:
    def __init__(self) -> None:
        load_dotenv(PROJECT_ROOT / ".env")
        self.state = AppState()
        self.tts = SpeechSynthesizer()
        self._closed = threading.Event()
        self._cancelled = threading.Event()
        self._panel = AssistantPanel(
            state=self.state,
            on_toggle_privacy=self._toggle_privacy,
            on_quit=self._quit,
            on_stop_speech=self.tts.stop,
        )
        self._host = HostContext(confirm=self._confirm)
        self.agent = ConversationAgent(self._host)
        self.tray = TrayController(
            on_show_panel=partial(self._panel.post, self._panel.show),
            on_toggle_privacy=self._toggle_privacy,
            on_quit=self._quit,
        )
        self._listen_thread: threading.Thread | None = None

    def _confirm(self, title: str, message: str) -> bool:
        cancelled = self._cancelled
        done = threading.Event()
        accepted = False

        def ask() -> None:
            nonlocal accepted
            try:
                if not cancelled.is_set() and not done.is_set():
                    accepted = self._panel.confirm(title, message)
            finally:
                done.set()

        self._panel.post(ask)
        for _ in range(CONFIRM_TIMEOUT_SEC * 10):
            if done.wait(0.1):
                return accepted and not cancelled.is_set()
            if cancelled.is_set():
                return False
        done.set()
        return False

    def _toggle_privacy(self) -> None:
        with self.state.lock:
            self.state.privacy_muted = not self.state.privacy_muted
            muted = self.state.privacy_muted
            if muted:
                self._cancelled.set()
                self.tts.stop()
            else:
                self._cancelled = threading.Event()
        line = "Не слухаю (приватність)" if muted else "Слухаю знову"
        self.state.set_status(line)
        self._panel.post(partial(self._panel.append_line, "• ", line))

    def _quit(self) -> None:
        with self.state.lock:
            self.state.running = False
            self._cancelled.set()
            self._closed.set()
        self.tts.stop()

    def _listen_loop(self) -> None:
        while not self._closed.is_set():
            with self.state.lock:
                cancelled = self._cancelled
            if cancelled.is_set():
                self.state.set_listen_state(ListenState.IDLE)
                self._closed.wait(0.25)
                continue
            self.state.set_listen_state(ListenState.LISTENING)
            self.state.set_status("Слухаю…")
            try:
                text = listen_once(should_stop=cancelled.is_set)
            except Exception as error:
                if not cancelled.is_set():
                    self.state.set_listen_state(ListenState.IDLE)
                    self.state.set_status(f"Мікрофон або STT: {error}")
                    cancelled.wait(3)
                continue
            cleaned = (text or "").strip()
            if not cleaned or cancelled.is_set():
                continue
            self._panel.post(partial(self._panel.append_line, "Ти: ", cleaned))
            self.state.set_listen_state(ListenState.THINKING)
            self.state.set_status("Обробляю…")
            try:
                turn = self.agent.handle_user_text(cleaned, cancelled.is_set)
            except Exception as error:
                self._panel.post(partial(self._panel.append_line, "Помилка асистента: ", str(error)))
                continue
            if cancelled.is_set():
                continue
            self._panel.post(partial(self._panel.append_line, "Jarvis: ", turn.reply))
            if turn.local_only:
                continue
            self.state.set_listen_state(ListenState.SPEAKING)
            self.state.set_status("Відповідаю…")
            try:
                self.tts.speak(turn.reply, cancelled)
            except Exception as error:
                self._panel.post(partial(self._panel.append_line, "Не вдалося озвучити: ", str(error)))

    def _prepare_audio(self) -> None:
        reset_calibration()
        try:
            warmup_whisper()
        except Exception as error:
            self._panel.post(partial(self._panel.append_line, "Whisper: ", str(error)))

    def _start(self) -> None:
        self.tray.start()
        threading.Thread(target=self._prepare_audio, daemon=True).start()
        self._listen_thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._listen_thread.start()

    def run(self) -> None:
        try:
            self._panel.run(self._start)
        finally:
            self._quit()
            self.tray.stop()
            if self._listen_thread is not None:
                self._listen_thread.join(timeout=1)


def main() -> None:
    JarvisApp().run()
