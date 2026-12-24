import threading
from collections.abc import Callable
from PIL import Image, ImageDraw
import pystray


def _build_icon_image() -> Image.Image:
    size = 64
    image = Image.new("RGB", (size, size), "#000010")
    draw = ImageDraw.Draw(image)
    draw.ellipse((8, 8, size - 8, size - 8), outline="#00FFCC", width=3)
    draw.rectangle((22, 28, 42, 36), fill="#00FFCC")
    return image


class TrayController:
    def __init__(
        self,
        on_show_panel: Callable[[], None],
        on_toggle_privacy: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self._on_show_panel = on_show_panel
        self._on_toggle_privacy = on_toggle_privacy
        self._on_quit = on_quit
        self._icon: pystray.Icon | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem("Панель", lambda _icon, _item: self._on_show_panel()),
            pystray.MenuItem("Приватність", lambda _icon, _item: self._on_toggle_privacy()),
            pystray.MenuItem("Вихід", lambda _icon, _item: self._on_quit()),
        )
        self._icon = pystray.Icon("jarvis", _build_icon_image(), "Jarvis", menu)

        def runner() -> None:
            assert self._icon is not None
            self._icon.run()

        self._thread = threading.Thread(target=runner, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._icon is not None:
            self._icon.stop()