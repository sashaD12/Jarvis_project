import argparse
import asyncio
import ctypes
import logging
import os
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

from jarvis.config.loader import load_settings
from jarvis.paths import PROJECT_ROOT
from jarvis.remote import PAIR_DIR, SERVER_NAME

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from jarvis.audio.capture import warmup_whisper
from jarvis.remote.ollama import model_service
from jarvis.remote.server import HeadsetServer, Voice, in_thread, server_context


LISTENER_CHECK_SEC = 2


async def check(directory: Path = PAIR_DIR) -> None:
    server = await asyncio.start_server(
        HeadsetServer().connect, "127.0.0.1", 0, ssl=server_context(directory)
    )
    async with server, asyncio.timeout(25):
        client = ssl.create_default_context(cafile=str(directory / "ca.crt"))
        client.load_cert_chain(directory / "device.crt", directory / "device.key")
        client.maximum_version = ssl.TLSVersion.TLSv1_2
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", port, ssl=client, server_hostname=SERVER_NAME
        )
        try:
            writer.write(b"JRV1\x10")
            await writer.drain()
            if await reader.readexactly(1) != b"L":
                raise RuntimeError("Сервер не готов к приёму звука")
        finally:
            writer.close()
            await writer.wait_closed()


@contextmanager
def keep_awake() -> Iterator[None]:
    """An open connection does not stop Windows from sleeping. The display may still turn off."""
    if os.name != "nt":
        yield
        return
    set_state = ctypes.windll.kernel32.SetThreadExecutionState
    set_state(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    try:
        yield
    finally:
        set_state(0x80000000)


async def serve(service: HeadsetServer, host: str, port: int, context: ssl.SSLContext) -> None:
    """On Windows a burst of reset connections closes the listening socket without an error."""
    async def listen() -> asyncio.Server:
        return await asyncio.start_server(
            service.connect, host, port, ssl=context, ssl_handshake_timeout=8, limit=8192, backlog=8,
        )

    server = await listen()
    logging.info("Сервер Jarvis готов, TCP %d. Ожидаю свою гарнитуру. Ctrl+C — выход.", port)
    try:
        while True:
            await asyncio.sleep(LISTENER_CHECK_SEC)
            if server.sockets and all(sock.fileno() != -1 for sock in server.sockets):
                continue
            server.close()
            try:
                server = await listen()
                logging.warning("Приём подключений восстановлен")
            except OSError as error:
                logging.warning("Порт %d пока недоступен (%s)", port, type(error).__name__)
    finally:
        server.close()


async def run(*, echo: bool = False) -> None:
    port = load_settings()["headset"]["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise SystemExit("Проверьте headset.port")
    context = server_context()
    if echo:
        logging.info("Тест эха. В гарнитуру вернутся первые 3 секунды фразы без распознавания.")
    else:
        logging.info("Загружаю локальный Whisper")
        await in_thread(warmup_whisper)
    # Load the speech detector and check the settings now, not while a headset is waiting.
    await in_thread(lambda: Voice().segmenter())
    with keep_awake():
        await serve(HeadsetServer(echo=echo), "0.0.0.0", port, context)


def main() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    parser = argparse.ArgumentParser(description="Jarvis ESP32 voice server")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="тест пары на localhost")
    mode.add_argument("--echo", action="store_true", help="проверка гарнитуры без модели")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    paired = (PAIR_DIR / "server.key").is_file()
    if not paired and not args.check:
        raise SystemExit(r"Сначала запустите firmware\headset\idf.bat pair")
    try:
        if args.echo:
            asyncio.run(run(echo=True))
            return
        with model_service():
            if not args.check:
                asyncio.run(run())
                return
            if paired:
                asyncio.run(check())
                print("OK: локальное соединение и сертификаты платы и сервера.")
            else:
                from jarvis.remote.pair import create_pair

                with TemporaryDirectory() as tmp:
                    create_pair(Path(tmp))
                    asyncio.run(check(Path(tmp)))
                print("OK: тестовая пара на localhost. Плата ещё не привязана.")
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, asyncio.IncompleteReadError) as error:
        raise SystemExit(f"Не удалось запустить Jarvis: {error}") from None


if __name__ == "__main__":
    main()
