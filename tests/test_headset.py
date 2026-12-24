import asyncio
import socket
import ssl
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import pytest
import requests

from jarvis import net
from jarvis.agent import chat
from jarvis.audio.streaming import Segmenter
from jarvis.host.executor import HostContext
from jarvis.remote import SERVER_NAME, ollama, server
from jarvis.remote import __main__ as headset_main
from jarvis.remote.pair import create_pair, settings


def test_headset_does_not_grant_host_access_or_cloud_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    agent = chat.ConversationAgent(HostContext(), headset=True)
    assert {item["function"]["name"] for item in agent._tools} == {"get_time", "get_weather"}
    with (
        patch.object(chat, "_ollama_chat") as model,
        patch.object(chat, "_openai_chat") as cloud,
        patch.object(chat, "execute_tool") as execute,
    ):
        for name in ("read_file", "get_clipboard", "run_project_tests", "open_program", "shutdown_pc"):
            model.return_value = {"tool_calls": [{"function": {"name": name, "arguments": {}}}]}
            agent.handle_user_text("test")
        execute.assert_not_called()
        model.side_effect = ConnectionError
        assert agent.handle_user_text("offline").error
        cloud.assert_not_called()


def test_headset_wake_word_and_no_training() -> None:
    voice = server.Voice()
    assert "Джарвис" in voice.whisper["hotwords"]
    voice.words = ["джарвис", "jarvis"]
    voice.agent.handle_user_text = Mock(return_value=chat.TurnResult("OK"))
    with patch.object(server, "recognize", side_effect=[
        "джарвисный", "Привет", TimeoutError, "Jarvis, котра година?",
    ]) as stt:
        assert not voice.hear(b"x")
        assert not voice.hear(b"y")
        assert not voice.hear(b"slow")
        voice.agent.handle_user_text.assert_not_called()
        assert voice.respond(voice.hear(b"z")) == "OK"
        assert stt.call_args.args[1]["save_training"] is False
        voice.agent.handle_user_text.assert_called_once_with("котра година?", voice.cancel.is_set)


@pytest.fixture
def certificates(tmp_path: Path) -> Path:
    create_pair(tmp_path)
    return tmp_path


def client_context(directory: Path, authenticated: bool = True) -> ssl.SSLContext:
    client = ssl.create_default_context(cafile=str(directory / "ca.crt"))
    client.maximum_version = ssl.TLSVersion.TLSv1_2
    if authenticated:
        client.load_cert_chain(directory / "device.crt", directory / "device.key")
    return client


def test_shared_certificates_still_reject_unknown_servers(certificates: Path) -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificates / "server.crt", certificates / "server.key")

    async def exercise() -> None:
        listener = await asyncio.start_server(Mock(), "127.0.0.1", 0, ssl=context)
        async with listener:
            url = f"https://127.0.0.1:{listener.sockets[0].getsockname()[1]}/"
            with pytest.raises(requests.exceptions.SSLError, match="CERTIFICATE_VERIFY_FAILED"):
                await asyncio.to_thread(net.get, url, timeout=5)

    asyncio.run(asyncio.wait_for(exercise(), 20))
    shared = net._context()
    assert shared is net._context() and shared.check_hostname and shared.verify_mode == ssl.CERT_REQUIRED


def test_credentials_reuse_requires_explicit_action(certificates: Path) -> None:
    original = (certificates / "device.key").read_bytes()
    with pytest.raises(FileExistsError):
        create_pair(certificates)
    assert original == (certificates / "device.key").read_bytes()


@pytest.mark.parametrize("field,bad", [
    ("host", "http://example.net"), ("peer", "invalid"), ("port", 0),
    ("password", "123"), ("ssid", "ї" * 17),
])
def test_pairing_settings(field: str, bad: object) -> None:
    cfg = dict(host="example.net", port=9443, peer="AA:BB:1C:22:33:44", password="test1234", ssid="Тест")
    values = settings(**cfg)
    assert values["peer"] == bytes.fromhex("aabb1c223344")
    assert values["ssid"] == "Тест".encode("utf8")
    assert values["port"] == (9443).to_bytes(2, "little")
    cfg[field] = bad
    with pytest.raises(ValueError):
        settings(**cfg)


def test_tls_requires_the_paired_device(certificates: Path) -> None:
    async def exercise() -> None:
        service = server.HeadsetServer()
        listener = await asyncio.start_server(
            service.connect, "127.0.0.1", 0, ssl=server.server_context(certificates)
        )
        async with listener:
            with pytest.raises((ConnectionError, ssl.SSLError)):
                await asyncio.open_connection(
                    "127.0.0.1", listener.sockets[0].getsockname()[1],
                    ssl=client_context(certificates, authenticated=False), server_hostname=SERVER_NAME,
                )
            assert not service.active

    asyncio.run(asyncio.wait_for(exercise(), 6))


@pytest.mark.parametrize("rate", [8000, 16000])
def test_headset_round_trip(certificates: Path, rate: int) -> None:
    """Real TLS and VAD framing. No microphone, cloud, model, DAC or speech generation."""
    width = rate * 2 * 32 // 1000
    speech = b"\x12\x34" * (width // 2)
    quiet = bytes(width)
    reply = bytes(width * 2 + 100)

    async def stream(self, text: str, hz: int):
        assert text == "OK" and hz == rate
        yield reply

    async def exercise() -> None:
        service = server.HeadsetServer()
        listener = await asyncio.start_server(
            service.connect, "127.0.0.1", 0, ssl=server.server_context(certificates)
        )
        async with listener:
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", listener.sockets[0].getsockname()[1], ssl=client_context(certificates),
                server_hostname=SERVER_NAME,
            )
            writer.write(b"JRV1" + bytes([rate // 1000]))
            assert await reader.readexactly(1) == b"L"
            writer.write((b"M" + speech) * 5 + (b"M" + quiet) * 2 + b"S" * 8)

            async def keep_listening() -> None:
                while True:
                    writer.write(b"S")
                    await asyncio.sleep(0.005)

            microphone = asyncio.create_task(keep_listening())
            assert await reader.readexactly(1) == b"P"
            microphone.cancel()
            # In-flight microphone frames do not become part of the next phrase.
            writer.write(b"M" + speech + b"SSA")
            received = bytearray()
            while (kind := await reader.readexactly(1)) != b"E":
                if kind == b".":
                    writer.write(b".")
                    continue
                assert kind == b"B"
                n = int.from_bytes(await reader.readexactly(2), "big")
                assert 0 < n <= width
                received.extend(await reader.readexactly(n))
            assert received == reply
            writer.write(b"D")
            assert await reader.readexactly(1) == b"L"
            writer.write(b"?")
            assert await reader.read(1) == b""
            writer.close()
            await writer.wait_closed()
            assert not service.active

    with (
        patch.object(server.Voice, "segmenter", side_effect=lambda: Segmenter(
            lambda frame: float(frame[0] == 0x12), 0.32, 0.1, 5
        )),
        patch.object(server.Voice, "hear", return_value="request") as hear,
        patch.object(server.Voice, "respond", return_value="OK") as respond,
        patch.object(server.SpeechSynthesizer, "stream_pcm", stream),
    ):
        asyncio.run(asyncio.wait_for(exercise(), 8))
        respond.assert_called_once_with("request")
        hear.assert_called_once()
        phrase = hear.call_args.args[0]
        if rate == 16000:
            assert phrase == b"\x12\x34" * 512 * 5 + bytes(1024 * 10)
        else:
            assert len(phrase) == 1024 * 15 and phrase[4000:4002] == b"\x12\x34"


def listening_session(hear) -> tuple[server.Session, asyncio.StreamReader, list[bytes]]:
    """A session whose board acknowledges P and never touches a network or a model."""
    reader = asyncio.StreamReader()
    session = server.Session(reader, Mock(), 16000)
    sent: list[bytes] = []

    async def send(data: bytes) -> None:
        sent.append(data)
        if data == b"P":
            reader.feed_data(b"A")

    session.send = send
    session.voice.hear = hear
    session.voice.segmenter = lambda: Segmenter(lambda frame: float(frame[0] == 0x12), 0.32, 0.1, 5)
    return session, reader, sent


def spoken(mark: int) -> bytes:
    return (b"M" + bytes([0x12, mark]) * 512) * 5 + b"S" * 10


def test_request_during_background_speech_is_not_lost() -> None:
    async def exercise() -> None:
        release, heard = threading.Event(), []

        def hear(pcm: bytes) -> str:
            heard.append(pcm[1])
            if len(heard) == 1:
                assert release.wait(5)
                return ""  # Someone else was talking.
            return "время"

        session, reader, sent = listening_session(hear)

        async def microphone() -> None:
            reader.feed_data(spoken(1) + spoken(2))
            while True:
                await asyncio.sleep(0.005)
                if heard and not reader._buffer:
                    release.set()  # The second phrase arrived while the first was being checked.
                reader.feed_data(b"S")

        task = asyncio.create_task(microphone())
        assert await asyncio.wait_for(session.capture(), 5) == "время"
        task.cancel()
        assert heard == [1, 2] and sent == [b"L", b"P"]

    asyncio.run(exercise())


def test_broken_recognition_is_audible() -> None:
    async def exercise() -> None:
        session, reader, _ = listening_session(Mock(side_effect=["", RuntimeError("CUDA")]))

        async def microphone() -> None:
            reader.feed_data(spoken(1) + spoken(2))
            while True:
                await asyncio.sleep(0.005)
                reader.feed_data(b"S")

        task = asyncio.create_task(microphone())
        request = await asyncio.wait_for(session.capture(), 5)
        task.cancel()
        assert request is None
        assert [chunk async for chunk in session.output(request)] == [server.error_tone(16000)]

    asyncio.run(exercise())


def test_8khz_speech_gets_no_mirrored_frequencies() -> None:
    tone = (8000 * np.sin(2 * np.pi * 1000 * np.arange(8000) / 8000)).astype("<i2")

    def false_high(pcm: bytes) -> float:
        power = np.abs(np.fft.rfft(np.frombuffer(pcm, dtype="<i2").astype(float))) ** 2
        return power[len(power) // 2 + 100:].sum() / power.sum()

    clean = server.upsample(tone.tobytes())
    assert len(clean) == 4 * tone.size
    assert false_high(clean) < 1e-4 < 1e-2 < false_high(tone.repeat(2).tobytes())


def test_disconnect_cancels_pending_response() -> None:
    async def exercise() -> None:
        reader = asyncio.StreamReader()
        writer = Mock()
        session = server.Session(reader, writer, 16000)
        waiting = asyncio.Event()

        async def stalled(_audio: bytes) -> None:
            await waiting.wait()

        session.answer = stalled
        task = asyncio.create_task(session.turn("x"))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert session.voice.cancel.is_set()
        writer.write.assert_not_called()

    asyncio.run(exercise())


@pytest.mark.parametrize("rate", [8000, 16000])
def test_echo_is_bounded_and_does_not_call_models(rate: int) -> None:
    async def exercise() -> None:
        session = server.Session(asyncio.StreamReader(), Mock(), rate, echo=True)
        session.voice.respond = Mock()
        session.voice.tts.stream_pcm = Mock()
        source = b"\x01\x02\x01\x02\x03\x04\x03\x04" * 16000
        output = b"".join([chunk async for chunk in session.output(source)])
        assert len(output) == 3 * rate * 2
        assert output[:4] == (source[:4] if rate == 16000 else b"\x01\x02\x03\x04")
        session.voice.respond.assert_not_called()
        session.voice.tts.stream_pcm.assert_not_called()

    asyncio.run(exercise())


def collect(session: server.Session) -> bytearray:
    """Record speaker packets without a network or real-time pacing."""
    played = bytearray()

    async def send(data: bytes) -> None:
        assert data[:1] == b"B" and int.from_bytes(data[1:3], "big") == len(data) - 3
        played.extend(data[3:])

    session.send = send
    session.writer.is_closing.return_value = False
    return played


def test_timed_out_answer_cannot_change_a_later_turn() -> None:
    """The slow worker outlives its turn, but sees its own cancelled event."""
    release, finished = threading.Event(), threading.Event()

    async def exercise() -> None:
        session = server.Session(asyncio.StreamReader(), Mock(), 16000)
        collect(session)
        spoken = []

        async def stream(text: str, hz: int):
            spoken.append(text)
            yield bytes(64)

        def ask(text: str, cancelled) -> chat.TurnResult:
            if text == "slow":
                release.wait(5)
                assert cancelled()
                finished.set()
            assert text == "slow" or not cancelled()
            return chat.TurnResult(f"reply to {text}")

        session.voice.tts.stream_pcm = stream
        session.voice.agent.handle_user_text = ask
        for text, limit in (("slow", 0.05), ("next", 5)):
            session.voice.cancel = threading.Event()
            with patch.object(server, "ANSWER_SEC", limit):
                await session.answer(text)
        release.set()
        assert await asyncio.to_thread(finished.wait, 5)
        assert len(spoken) == 2 and "Не успела" in spoken[0] and spoken[1] == "reply to next"

    asyncio.run(exercise())


@pytest.mark.parametrize("failures", [1, 2])
def test_speech_is_retried_once_then_signals_an_error(failures: int) -> None:
    async def exercise() -> None:
        session = server.Session(asyncio.StreamReader(), Mock(), 8000)
        played = collect(session)
        calls = []

        async def stream(text: str, hz: int):
            calls.append(text)
            if len(calls) <= failures:
                raise ConnectionError("Edge")
            yield bytes(64)

        session.voice.respond = Mock(return_value="OK")
        session.voice.tts.stream_pcm = stream
        await asyncio.wait_for(session.answer("x"), 5)
        assert calls == ["OK", "OK"]
        assert played == (bytes(64) if failures == 1 else server.error_tone(8000))

    asyncio.run(exercise())


def test_stuck_request_does_not_delay_shutdown() -> None:
    release = threading.Event()

    async def exercise() -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(server.in_thread(release.wait, 10), 0.05)
        with pytest.raises(ValueError):
            await server.in_thread(int, "x")
        assert await server.in_thread(int, "7") == 7

    started = time.monotonic()
    try:
        asyncio.run(exercise())
        assert time.monotonic() - started < 3
    finally:
        release.set()


def test_listener_recovers_after_windows_closes_it() -> None:
    async def exercise() -> None:
        servers = []
        original = asyncio.start_server

        async def start(*args: object, **kwargs: object) -> asyncio.Server:
            if len(servers) == 1 and not kwargs.pop("retried", False) and not failed:
                failed.append(True)
                raise OSError("busy")  # A failed attempt must not end the loop.
            servers.append(await original(args[0], args[1], port))
            return servers[-1]

        failed: list[bool] = []
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with (
            patch.object(headset_main, "LISTENER_CHECK_SEC", 0.02),
            patch.object(headset_main.asyncio, "start_server", start),
        ):
            task = asyncio.create_task(headset_main.serve(Mock(), "127.0.0.1", port, None))
            async with asyncio.timeout(5):
                while not servers:
                    await asyncio.sleep(0.01)
                servers[0].sockets[0]._sock.close()
                while len(servers) < 2:
                    await asyncio.sleep(0.01)
            assert failed and servers[1].sockets[0].fileno() != -1
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            assert not servers[1].sockets

    asyncio.run(exercise())


def test_heartbeat_releases_disconnected_headset() -> None:
    async def exercise() -> None:
        reader = asyncio.StreamReader()
        writer = Mock()
        session = server.Session(reader, writer, 16000)

        async def stalled(_pcm: bytes) -> None:
            await asyncio.Event().wait()

        async def disconnect(data: bytes) -> None:
            assert data == b"."
            reader.feed_eof()

        session.answer = stalled
        session.send = disconnect
        with patch.object(server, "HEARTBEAT_SEC", 0.01), pytest.raises(asyncio.IncompleteReadError):
            await asyncio.wait_for(session.turn("x"), 3)
        assert session.voice.cancel.is_set()

    asyncio.run(exercise())


def test_existing_ollama_is_left_running() -> None:
    with (
        patch.object(ollama, "_llm_config", return_value={
            "base_url": "http://127.0.0.1:11434", "model": "mock",
        }),
        patch.object(ollama, "_models", return_value={"mock:latest"}),
        patch.object(ollama.subprocess, "Popen") as spawn,
        ollama.local_model(),
    ):
        spawn.assert_not_called()


def test_slow_ollama_does_not_start_duplicate() -> None:
    with (
        patch.object(ollama, "_llm_config", return_value={"base_url": "http://127.0.0.1:11434"}),
        patch.object(ollama.requests, "get", side_effect=ollama.requests.ReadTimeout),
        patch.object(ollama.subprocess, "Popen") as spawn,
        pytest.raises(RuntimeError, match="список моделей"),
        ollama.local_model(),
    ):
        pytest.fail("Unexpected startup")
    spawn.assert_not_called()


def test_closed_port_means_ollama_is_not_running() -> None:
    """Windows reports a refused loopback connection only after about 2 s."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert ollama._models(f"http://127.0.0.1:{port}") is None


def test_ollama_startup_race_is_not_fatal() -> None:
    with (
        patch.object(ollama, "_llm_config", return_value={
            "base_url": "http://127.0.0.1:11434", "model": "mock",
        }),
        patch.object(ollama, "_models", side_effect=[None, RuntimeError("busy"), {"mock"}]),
        patch.object(ollama.shutil, "which", return_value="ollama.exe"),
        patch.object(ollama.time, "sleep"),
        patch.object(ollama.subprocess, "Popen") as spawn,
    ):
        spawn.return_value.poll.return_value = None
        with ollama.local_model():
            spawn.return_value.terminate.assert_not_called()
        spawn.return_value.terminate.assert_called_once()


def test_own_ollama_is_local_and_stops_on_failure() -> None:
    with (
        patch.object(ollama, "_llm_config", return_value={
            "base_url": "http://127.0.0.1:11434", "model": "mock",
        }),
        patch.object(ollama, "_models", side_effect=[None, {"other"}]),
        patch.object(ollama.shutil, "which", return_value="ollama.exe"),
        patch.object(ollama.time, "sleep"),
        patch.object(ollama.subprocess, "Popen") as spawn,
    ):
        spawn.return_value.poll.return_value = None
        with pytest.raises(RuntimeError, match="LLM_MODEL"), ollama.local_model():
            pytest.fail("Should not serve a missing model")
        assert spawn.call_args.kwargs["env"]["OLLAMA_HOST"] == "127.0.0.1:11434"
        spawn.return_value.terminate.assert_called_once()
