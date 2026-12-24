import asyncio
import os
import threading

import av
import edge_tts
import pygame

from jarvis.config.loader import load_settings


class SpeechSynthesizer:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_requested = threading.Event()

    def stop(self) -> None:
        self._stop_requested.set()

    def _voice_settings(self) -> tuple[str, str]:
        settings = load_settings()
        assistant = settings.get("assistant")
        voice = os.environ.get("EDGE_TTS_VOICE", "").strip() or "en-US-EmmaMultilingualNeural"
        rate = -3
        if isinstance(assistant, dict):
            configured = assistant.get("tts_voice")
            if isinstance(configured, str) and configured.strip():
                voice = configured.strip()
            speed = assistant.get("tts_rate_percent")
            if type(speed) is int:
                rate = max(-50, min(50, speed))
        return voice, f"{rate:+d}%"

    async def _synthesize(self, text: str, audio: asyncio.Queue[bytes]) -> None:
        voice, rate = self._voice_settings()
        communicate = edge_tts.Communicate(text, voice, rate=rate)
        decoder = av.CodecContext.create("mp3", "r")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
        pending = bytearray()

        def decode(data: bytes | None) -> None:
            for packet in decoder.parse(data):
                for frame in decoder.decode(packet):
                    for output in resampler.resample(frame):
                        pending.extend(output.to_ndarray().tobytes())
                        if len(pending) >= 5760:
                            audio.put_nowait(bytes(pending))
                            pending.clear()

        async with asyncio.timeout(30):
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    decode(chunk["data"])
        decode(None)
        if pending:
            audio.put_nowait(bytes(pending))

    async def _play(self, text: str) -> None:
        audio: asyncio.Queue[bytes] = asyncio.Queue()
        channel = pygame.mixer.Channel(0)
        played = False
        try:
            async with asyncio.TaskGroup() as group:
                task = group.create_task(self._synthesize(text, audio))
                while not self._stop_requested.is_set():
                    if not audio.empty() and channel.get_queue() is None:
                        channel.queue(pygame.mixer.Sound(buffer=audio.get_nowait()))
                        played = True
                    elif task.done() and audio.empty() and not channel.get_busy():
                        return
                    await asyncio.sleep(0.01)
                task.cancel()
        finally:
            channel.stop()
            if played:
                delay = load_settings()["assistant"].get("post_tts_mute_ms", 350)
                await asyncio.sleep(min(5000, max(0, int(delay))) / 1000)

    def speak(self, text: str, cancelled: threading.Event | None = None) -> None:
        line = text.strip()
        if not line:
            return
        with self._lock:
            self._stop_requested.clear()
            if cancelled is not None and cancelled.is_set():
                return
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=24000, size=-16, channels=1, allowedchanges=0)
            try:
                asyncio.run(self._play(line))
            except ExceptionGroup as errors:
                if isinstance(errors.exceptions[0], TimeoutError):
                    raise RuntimeError("Edge TTS не відповідає. Перевірте мережу.") from errors
                raise RuntimeError(f"Edge TTS недоступний: {errors.exceptions[0]}") from errors
