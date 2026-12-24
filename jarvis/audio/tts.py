import asyncio
import os
from io import BytesIO
import threading

import edge_tts
import pygame

from jarvis.bootstrap import install_legacy_host

install_legacy_host()

from config_loader import load_settings


class SpeechSynthesizer:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_requested = threading.Event()

    def stop(self) -> None:
        self._stop_requested.set()

    def _voice(self) -> str:
        settings = load_settings()
        assistant = settings.get("assistant")
        if isinstance(assistant, dict):
            voice = assistant.get("tts_voice")
            if isinstance(voice, str) and voice.strip():
                return voice.strip()
        env_voice = os.environ.get("EDGE_TTS_VOICE", "").strip()
        if env_voice:
            return env_voice
        return "uk-UA-OstapNeural"

    async def _synthesize(self, text: str, audio: BytesIO) -> None:
        communicate = edge_tts.Communicate(text, self._voice())
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio.write(chunk["data"])

    async def _download(self, text: str, audio: BytesIO) -> None:
        async with asyncio.timeout(30):
            async with asyncio.TaskGroup() as group:
                task = group.create_task(self._synthesize(text, audio))
                while not task.done():
                    if self._stop_requested.is_set():
                        task.cancel()
                        return
                    await asyncio.sleep(0.05)

    def speak(self, text: str, cancelled: threading.Event | None = None) -> None:
        line = text.strip()
        if not line:
            return
        with self._lock, BytesIO() as audio:
            self._stop_requested.clear()
            if cancelled is not None and cancelled.is_set():
                return
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            try:
                asyncio.run(self._download(line, audio))
            except TimeoutError as error:
                raise RuntimeError("Edge TTS не відповідає. Перевірте мережу.") from error
            except ExceptionGroup as errors:
                raise RuntimeError(f"Edge TTS недоступний: {errors.exceptions[0]}") from errors
            if self._stop_requested.is_set():
                return
            audio.seek(0)
            pygame.mixer.music.load(audio, "mp3")
            try:
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    if self._stop_requested.wait(0.05):
                        pygame.mixer.music.stop()
                        break
            finally:
                pygame.mixer.music.unload()
