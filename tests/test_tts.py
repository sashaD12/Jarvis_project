import asyncio
from unittest.mock import Mock, patch

from jarvis.audio.tts import SpeechSynthesizer


def test_playback_starts_before_download_finishes() -> None:
    synth = SpeechSynthesizer()
    channel = Mock()
    channel.get_queue.return_value = None
    channel.get_busy.return_value = False

    async def exercise() -> None:
        first_play = asyncio.Event()
        channel.queue.side_effect = lambda sound: first_play.set()

        async def stream(text: str, audio: asyncio.Queue[bytes]) -> None:
            audio.put_nowait(b"first")
            await asyncio.wait_for(first_play.wait(), timeout=2)
            audio.put_nowait(b"last")

        with patch.object(synth, "_synthesize", stream):
            await synth._play("test")

    with (
        patch("pygame.mixer.Channel", return_value=channel),
        patch("pygame.mixer.Sound", side_effect=lambda buffer: buffer),
    ):
        asyncio.run(exercise())
    assert [call.args[0] for call in channel.queue.call_args_list] == [b"first", b"last"]
    channel.stop.assert_called_once()


def test_stop_cancels_pending_download() -> None:
    synth = SpeechSynthesizer()
    channel = Mock()
    cancelled = False

    async def stream(text: str, audio: asyncio.Queue[bytes]) -> None:
        nonlocal cancelled
        synth.stop()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled = True

    with (
        patch("pygame.mixer.Channel", return_value=channel),
        patch.object(synth, "_synthesize", stream),
    ):
        asyncio.run(asyncio.wait_for(synth._play("test"), timeout=2))
    assert cancelled
    channel.queue.assert_not_called()
    channel.stop.assert_called_once()
