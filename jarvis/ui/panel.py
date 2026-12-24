import tkinter as tk
from queue import Empty, SimpleQueue
from collections.abc import Callable
from tkinter import scrolledtext

from jarvis.ui.state import AppState


class AssistantPanel:
    def __init__(
        self,
        state: AppState,
        on_toggle_privacy: Callable[[], None],
        on_quit: Callable[[], None],
        on_stop_speech: Callable[[], None],
    ) -> None:
        self._state = state
        self._toggle_privacy = on_toggle_privacy
        self._on_quit = on_quit
        self._events: SimpleQueue[Callable[[], None]] = SimpleQueue()
        self._on_stop_speech = on_stop_speech
        self._root: tk.Tk | None = None
        self._status_var: tk.StringVar | None = None
        self._log: scrolledtext.ScrolledText | None = None

    def confirm(self, title: str, message: str) -> bool:
        if self._root is None:
            return False
        from tkinter import messagebox

        return messagebox.askyesno(title, message, parent=self._root, default="no")

    def append_line(self, prefix: str, text: str) -> None:
        if self._log is None:
            return
        self._log.insert(tk.END, f"{prefix}{text}\n")
        self._log.see(tk.END)

    def post(self, callback: Callable[[], None]) -> None:
        self._events.put(callback)

    def show(self) -> None:
        if self._root is not None:
            self._root.deiconify()
            self._root.lift()

    def _dispatch(self) -> None:
        root = self._root
        if root is None:
            return
        while self._state.running:
            try:
                callback = self._events.get_nowait()
            except Empty:
                root.after(50, self._dispatch)
                return
            callback()
        root.destroy()

    def _stop_speech(self) -> None:
        self._on_stop_speech()
        self._state.set_status("Зупинив відповідь")
        self.append_line("• ", "Зупинив голосову відповідь")

    def _refresh_status(self) -> None:
        if self._status_var is None:
            return
        with self._state.lock:
            state = self._state.listen_state.value
            line = self._state.status_line
            if self._state.privacy_muted:
                state, line = "idle", "Не слухаю (приватність)"
        self._status_var.set(f"{state} · {line}")
        if self._root is not None:
            self._root.after(400, self._refresh_status)

    def run(self, on_ready: Callable[[], None]) -> None:
        root = tk.Tk()
        self._root = root
        root.title("Jarvis")
        root.geometry("480x360")
        root.configure(bg="#000010")

        self._status_var = tk.StringVar(value="idle · Готовий")
        status = tk.Label(
            root,
            textvariable=self._status_var,
            fg="#00FFCC",
            bg="#000010",
            anchor="w",
        )
        status.pack(fill=tk.X, padx=8, pady=6)

        self._log = scrolledtext.ScrolledText(
            root,
            height=14,
            wrap=tk.WORD,
            fg="#E0FFF8",
            bg="#050518",
            insertbackground="#00FFCC",
        )
        self._log.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)

        bar = tk.Frame(root, bg="#000010")
        bar.pack(fill=tk.X, padx=8, pady=8)

        tk.Button(
            bar,
            text="Приватність",
            command=self._toggle_privacy,
            bg="#101028",
            fg="#00FFCC",
        ).pack(side=tk.LEFT, padx=4)
        tk.Button(
            bar,
            text="Стоп голос",
            command=self._stop_speech,
            bg="#101028",
            fg="#00FFCC",
        ).pack(side=tk.LEFT, padx=4)

        self._refresh_status()
        root.protocol("WM_DELETE_WINDOW", self._on_quit)
        root.after(0, self._dispatch)
        root.after(0, on_ready)
        root.mainloop()
