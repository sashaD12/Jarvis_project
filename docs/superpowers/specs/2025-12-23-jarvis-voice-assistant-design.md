# Jarvis voice assistant — design spec

## Goal

Windows desktop voice assistant: natural conversation, always-on listening (VAD), a local or Groq-hosted LLM, spoken replies, PC actions via tools. An experimental mode extends the conversation to a Bluetooth headset through an ESP32.

This document records the design by release. The sections for V1.1 describe the current state where they differ from earlier ones.

## Interaction

- Tray icon + compact panel (status, transcript, mute/privacy, quit).
- Always-on microphone loop; no wake word required for v0.1 conversational mode. The panel can require one, and the headset requires one by default.
- Assistant responds with TTS in the language of the latest request, using a multilingual voice.
- Dangerous actions (shutdown) require UI confirmation.

## Architecture in v0.1.0

- Rust and Tauri own the desktop window, tray, global shortcut, CPAL input stream and Python child process. React renders the conversation, input level, session controls and confirmation dialog.
- Rust sends mono PCM16 at 16 kHz in 512-sample frames over the child process's standard input. Each JSON line carries a Base64 payload and a capture epoch. Python ignores frames from previous epochs.
- Python runs streaming Silero VAD with a 512 ms pre-roll and a default one-second end pause. RMS is the fallback. Whisper transcribes locally before optional wake-word filtering. The high-pass filter reduces low-frequency noise. Acoustic echo cancellation is still pending.
- The agent uses Ollama with optional OpenAI-compatible fallback on the first request. Tool results return to the same provider. Windows actions live in `jarvis/host/`.
- Capture pauses during recognition, agent processing and Edge TTS playback. Privacy cancels the current turn. Already dispatched network requests and completed actions cannot be recalled.
- Shutdown requires an affirmative answer with the current request ID within 120 seconds.
- The separate Tk mode uses PyAudio and pystray. Neither mode imports the archived applications.

## v0.1 tools

`get_time`, `get_weather`, `open_url`, `youtube_search`, `open_program`, `shutdown_pc` (confirmed).

## Config

- `config/settings.json`, `config/commands.json`, `.env` for the LLM provider, keys and Whisper overrides. Values in `.env` take priority, except for the voice: `assistant.tts_voice` in `settings.json` overrides `EDGE_TTS_VOICE`.

## v0.2.0 additions

The shared Python executor adds workspace file search, open and read operations, local JSON notes and Windows Unicode clipboard access. Local tool results go directly to the UI or text console without a model follow-up or Edge TTS. The original user request still uses the configured provider. See the [v0.2 verification plan](../plans/2025-12-24-jarvis-v0.2.md).

## v0.3.0 coding helper

The shared executor adds `list_dir`, `write_text_file`, `append_text_file`, `replace_in_file`, `run_workspace_command` and `run_project_tests`. File edits require an affirmative UI response tied to the resolved target. Tk uses its existing dialog. Tauri forwards the confirmation title and request ID to React without a Rust protocol change. Text mode cannot approve writes.

Only batches consisting entirely of read-local tools without an explicit explanation request bypass model follow-up. Mixed batches send all tool results to the original provider, including data read locally. The final answer can be spoken. Tool output is untrusted input. If summarization fails, the fallback omits raw file contents and command logs.

Commands run with a validated argument vector, a workspace directory, a timeout and a limit on returned output. Tests and build scripts execute project code with the user's permissions. See the [v0.3 verification plan](../plans/2025-12-24-jarvis-v0.3.md).

## v1.0 stability

Release **1.0.0** focuses on long-running reliability, audio/STT predictability, recovery when the Python child or Ollama fails, session UX, and a formal Windows soak checklist. Feature scope from v0.3 stays frozen. No calendar, email, or IDE integration in v1.0. See the [v1.0 plan](../plans/2025-12-24-jarvis-v1.0.md).

## V1.1 — providers, GPU and headset

**LLM provider.** `LLM_PROVIDER` selects `ollama` (default) or `groq` for the panel, console and headset. Groq uses its OpenAI-compatible API and has no fallback provider. With Ollama, the optional OpenAI-compatible fallback on the first request remains for the panel and console. A Groq response that reports an invalid generated tool call is retried once, because no tool has run at that point.

**HTTPS.** `jarvis/net.py` loads the root certificates once per process and shares them between requests. Certificate and host name checks stay on. Each request opens its own connection, so a stale one cannot hang after sleep or a network change.

**Whisper device.** `whisper.device: auto` tries the NVIDIA GPU with `float16`, after confirming that the CUDA 12 BLAS libraries load. The copy shipped with Ollama is enough. A short warm-up decode verifies the card. Any failure falls back to the CPU with the configured `compute_type`.

**Wake word.** The name must open the phrase. Names of six letters or more tolerate one wrong letter. The headset server also passes its names to Whisper as `hotwords`. A transcript that only repeats names is ignored.

**Headset mode.** `jarvis/remote/` is a separate process for one paired board. It does not run inside the panel.

- The ESP32 firmware in `firmware/headset/` acts as an HFP Audio Gateway and sends mono PCM16 at 8 or 16 kHz in 32 ms frames over TLS 1.2. Both sides present certificates issued by a CA created during pairing. The CA private key is not kept.
- Single-byte commands drive the half-duplex session. The server sends `L` (listen), `P` (pause), `B` (audio), `E` (end of reply) and `.` (heartbeat). The board sends `M` (audio frame), `S` (silent frame), `A` (paused), `D` (played) and `.`.
- The microphone stays on while the server checks a phrase. `P` is sent when a request is accepted, when recognition fails with an error, or after any phrase in `--echo` mode. Phrases without the wake word do not stop the microphone. While one phrase is being recognized, the two newest ones wait in a queue and older ones are dropped.
- 8 kHz audio is resampled once per phrase before Whisper. The board buffers about 0.5 s of microphone audio and 320 ms of speech at 16 kHz.
- The headset agent exposes only `get_time` and `get_weather`, also enforced at execution time. It may run a second tool round, because these tools only read public data. The panel keeps a single round.
- If speech synthesis fails or recognition raises an error, the server plays a locally generated tone. After a Whisper timeout it logs a warning and keeps listening. If the model is unavailable, it says so aloud. A turn that exceeds its time limit is cancelled and cannot change the conversation later.
- The server keeps Windows from idle sleep, and reopens its port if Windows closes the listening socket after a burst of reset connections.

Setup and limits are in the [headset guide](../../headset.md). The mode has been tested with a software emulator, not yet on a physical board.

## Later phases

Calendar, email, and IDE integration remain after v1.0.

## v1.0 — стабільність

React передає параметри localStorage через Tauri до Python перед захопленням аудіо. Закриття stdout переводить панель у offline. Кнопка повторного запуску створює новий процес. У режимі `--check` обидва запуски проходять із вимкненим мікрофоном.

У станах розпізнавання, обробки й озвучення нові аудіокадри не приймаються. Після відтворення діє пауза 350 мс. Після повторного відкриття мікрофона часткова фраза скидається. Для Whisper дозволено одне активне декодування. Після таймауту його результат відкидається. [Параметри аудіо](../../audio-tuning.md).

Підтвердження вимкнення й трьох операцій запису діє 120 секунд. Запис повторно перевіряє ціль після підтвердження. [План перевірки Windows](../plans/2025-12-24-jarvis-v1.0.md).
