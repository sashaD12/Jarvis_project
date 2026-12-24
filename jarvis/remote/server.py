"""A single paired headset, with half-duplex PCM over mutually authenticated TLS."""
import asyncio
import logging
import ssl
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import av
import numpy as np

from jarvis.agent.chat import ConversationAgent
from jarvis.audio.capture import _assistant_options, recognize
from jarvis.audio.streaming import Segmenter, Silero, rms_score
from jarvis.audio.text_util import after_wake_word
from jarvis.audio.tts import SpeechSynthesizer
from jarvis.config.loader import get_whisper_settings, load_settings
from jarvis.host.executor import HostContext
from jarvis.remote import PAIR_DIR

log = logging.getLogger("headset")
RATES = (8000, 16000)
HEARTBEAT_SEC = 3
ANSWER_SEC = 120
SPEECH_STALL_SEC = 20
LEAD_SEC = 0.25  # The board buffers 320 ms at 16 kHz.


async def in_thread[T](function: Callable[..., T], *args: object) -> T:
    """asyncio.to_thread for calls that may hang. Ctrl+C does not wait for a daemon thread."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[T] = loop.create_future()

    def finish(result: T | None, error: Exception | None) -> None:
        if done.done():
            return
        if error is not None:
            done.set_exception(error)
        else:
            done.set_result(result)

    def run() -> None:
        try:
            outcome = function(*args), None
        except Exception as error:
            outcome = None, error
        try:
            loop.call_soon_threadsafe(finish, *outcome)
        except RuntimeError:
            pass  # The server has already stopped.

    threading.Thread(target=run, daemon=True).start()
    return await done


def upsample(pcm: bytes) -> bytes:
    """Convert a complete phrase from 8 to 16 kHz without mirrored high frequencies."""
    frame = av.AudioFrame.from_ndarray(
        np.frombuffer(pcm, dtype="<i2").reshape(1, -1), format="s16", layout="mono"
    )
    frame.sample_rate = 8000
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    return b"".join(
        part.to_ndarray().tobytes() for item in (frame, None) for part in resampler.resample(item)
    )


def error_tone(rate: int) -> bytes:
    """Two short falling notes. They need neither the network nor a model."""
    t = np.arange(rate * 3 // 20) / rate
    fade = np.minimum(1, np.minimum(t, t[::-1]) * 100)
    return b"".join(
        (6000 * fade * np.sin(2 * np.pi * hz * t)).astype("<i2").tobytes() for hz in (520, 390)
    )


def server_context(directory: Path = PAIR_DIR) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(directory / "server.crt", directory / "server.key")
    context.load_verify_locations(cafile=str(directory / "ca.crt"))
    context.verify_mode = ssl.CERT_REQUIRED
    return context


class Voice:
    def __init__(self) -> None:
        config = load_settings()
        self.settings = config["assistant"]
        self.options = {**_assistant_options(), "save_training": False}
        self.whisper = get_whisper_settings()
        self.agent = ConversationAgent(HostContext(), headset=True)
        self.tts = SpeechSynthesizer()
        headset = config["headset"]
        self.words = headset["wake_words"] if headset["require_wake_word"] else []
        if headset["require_wake_word"] and (
            not isinstance(self.words, list) or not self.words
            or not all(isinstance(w, str) and w.strip() for w in self.words)
        ):
            raise ValueError("Проверьте headset.wake_words")
        # Without this hint Whisper often writes the name as Джервис or Жарвис.
        self.whisper["hotwords"] = ", ".join(word.strip().capitalize() for word in self.words)
        self.cancel = threading.Event()

    def segmenter(self) -> Segmenter:
        try:
            score = Silero()
            self.whisper["stream_vad_confirmed"] = True
        except Exception:
            log.warning("Silero недоступен, используется RMS")
            score = rms_score(int(self.settings.get("speech_rms_threshold", 550)))
            self.whisper["stream_vad_confirmed"] = False
        return Segmenter(
            score, float(self.settings.get("vad_silence_sec", 1)),
            float(self.settings.get("vad_min_sec", 0.18)),
            float(self.whisper.get("max_record_sec", 20)),
            float(self.settings.get("vad_threshold", 0.5)),
        )

    def hear(self, pcm: bytes) -> str:
        """Return the request in a phrase, or nothing if it was not meant for Jarvis."""
        try:
            text = recognize(pcm, self.options, self.whisper, self.cancel.is_set)
        except TimeoutError:
            log.warning("Whisper не успел распознать фразу. Продолжаю слушать.")
            return ""
        return after_wake_word(text, self.words) if self.words else text

    def respond(self, text: str) -> str:
        cancel = self.cancel  # Every turn has its own event, so a late answer stays cancelled.
        log.info("Запрос принят")
        result = self.agent.handle_user_text(text, cancel.is_set)
        if cancel.is_set():
            return ""
        if result.error:
            log.warning("Нет ответа от модели: %s", result.reply)
            return "Модель сейчас недоступна. Попробуй позже или проверь сервер."
        return "" if result.local_only else result.reply[:1200]


class Session:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                 rate: int, *, echo: bool = False) -> None:
        self.reader = reader
        self.writer = writer
        self.rate = rate
        self.echo = echo
        self.size = rate * 2 * 32 // 1000  # 32 ms of signed PCM16 LE mono
        self.voice = Voice()
        self.deadline = 0.0

    async def send(self, data: bytes) -> None:
        self.writer.write(data)
        await asyncio.wait_for(self.writer.drain(), 5)

    async def frame(self) -> bytes:
        async with asyncio.timeout(10):
            kind = await self.reader.readexactly(1)
            if kind == b"S":
                frame = bytes(self.size)
            elif kind == b"M":
                frame = await self.reader.readexactly(self.size)
            else:
                raise ValueError("Expected microphone frame")
        if self.rate == 8000:
            # Repeat each sample once to provide exactly 512 samples per VAD frame.
            # Whisper gets a clean conversion of the original samples.
            frame = np.frombuffer(frame, dtype="<i2").repeat(2).tobytes()
        return frame

    async def capture(self) -> bytes | str | None:
        """Keep listening while phrases are checked, so background speech never hides a request.

        Return the request, the phrase itself in echo mode, or None if recognition failed.
        """
        segment = self.voice.segmenter()
        self.voice.cancel = threading.Event()
        phrases: deque[bytes] = deque(maxlen=2)  # Slow recognition skips the oldest phrases.
        checking: asyncio.Task[str] | None = None
        request: bytes | str | None = None
        await self.send(b"L")
        try:
            while True:
                pcm = segment.push(await self.frame())
                if pcm:
                    if self.rate == 8000:
                        pcm = upsample(np.frombuffer(pcm, dtype="<i2")[::2].tobytes())
                    if self.echo:
                        request = pcm
                        break
                    phrases.append(pcm)
                if checking and checking.done():
                    try:
                        request = checking.result()
                    except Exception as error:
                        log.warning("Ошибка распознавания (%s)", type(error).__name__)
                        request = None
                        break
                    if request:
                        break
                    checking = None
                if phrases and checking is None:
                    checking = asyncio.create_task(in_thread(self.voice.hear, phrases.popleft()))
        finally:
            if checking and not checking.done():
                self.voice.cancel.set()
                checking.cancel()
        await self.pause()
        return request

    async def pause(self) -> None:
        """Stop the microphone and discard audio already in flight. A is the barrier between turns."""
        await self.send(b"P")
        async with asyncio.timeout(5):
            for _ in range(160):
                kind = await self.reader.readexactly(1)
                if kind == b"A":
                    return
                if kind == b"S":
                    continue
                if kind != b"M":
                    break
                await self.reader.readexactly(self.size)
        raise ValueError("Missing pause acknowledgement")

    async def output(self, request: bytes | str | None) -> AsyncIterator[bytes]:
        if request is None:
            yield error_tone(self.rate)
            return
        if isinstance(request, bytes):
            # capture() always outputs 16 kHz.
            samples = np.frombuffer(request, dtype="<i2")[:3 * 16000]
            yield samples[::16000 // self.rate].tobytes()
            return
        try:
            async with asyncio.timeout(ANSWER_SEC):
                response = await in_thread(self.voice.respond, request)
        except TimeoutError:
            self.voice.cancel.set()
            log.warning("Модель не успела ответить")
            response = "Не успела ответить. Попробуй спросить ещё раз."
        if not response:
            return
        for attempt in (1, 2):
            started = False
            speech = self.voice.tts.stream_pcm(response, self.rate)
            try:
                while True:
                    async with asyncio.timeout(SPEECH_STALL_SEC):
                        chunk = await anext(speech, None)
                    if chunk is None:
                        return
                    started = True
                    yield chunk
            except TimeoutError:
                raise
            except Exception as error:
                # Edge sometimes closes a new connection before sending any audio.
                if started or attempt == 2:
                    raise
                log.warning("Озвучение не началось (%s), пробую ещё раз", type(error).__name__)

    async def play(self, chunk: bytes) -> None:
        loop = asyncio.get_running_loop()
        for offset in range(0, len(chunk), self.size):
            part = chunk[offset:offset + self.size]
            # Allow a small lead, never send an entire sentence to the ESP32 at once.
            await asyncio.sleep(max(0, self.deadline - loop.time() - LEAD_SEC))
            await self.send(b"B" + len(part).to_bytes(2, "big") + part)
            self.deadline = max(self.deadline, loop.time()) + len(part) / (2 * self.rate)

    async def answer(self, request: bytes | str | None) -> None:
        self.deadline = 0.0
        try:
            async for chunk in self.output(request):
                await self.play(chunk)
        except Exception as error:
            if self.writer.is_closing():
                raise
            log.warning("Ошибка ответа (%s)", type(error).__name__)
            await self.play(error_tone(self.rate))

    async def turn(self, request: bytes | str | None) -> None:
        self.voice.cancel = threading.Event()
        task = asyncio.create_task(self.answer(request))
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=HEARTBEAT_SEC)
                if self.reader.at_eof():
                    raise ConnectionError("Disconnected")
                if not task.done():
                    # Release the session if mobile data vanishes without a TCP close.
                    await self.send(b".")
                    if await asyncio.wait_for(self.reader.readexactly(1), 6) != b".":
                        raise ValueError("Missing heartbeat")
            await task
        finally:
            if not task.done():
                self.voice.cancel.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await self.send(b"E")
        if await asyncio.wait_for(self.reader.readexactly(1), 8) != b"D":
            raise ValueError("Missing drain acknowledgement")

    async def run(self) -> None:
        try:
            while True:
                await self.turn(await self.capture())
        finally:
            self.voice.cancel.set()


class HeadsetServer:
    def __init__(self, *, echo: bool = False) -> None:
        self.active = False
        self.echo = echo

    async def connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.active:
            writer.close()
            return
        self.active = True
        try:
            hello = await asyncio.wait_for(reader.readexactly(5), 5)
            rate = hello[4] * 1000
            if hello[:4] != b"JRV1" or rate not in RATES:
                return
            log.info("Гарнитура подключена (%s Гц)", rate)
            await Session(reader, writer, rate, echo=self.echo).run()
        except (asyncio.IncompleteReadError, ConnectionError, TimeoutError, ssl.SSLError):
            log.info("Связь прервана, жду подключения")
        except Exception as error:
            log.warning("Ошибка сеанса (%s)", type(error).__name__)
        finally:
            self.active = False
            writer.close()
