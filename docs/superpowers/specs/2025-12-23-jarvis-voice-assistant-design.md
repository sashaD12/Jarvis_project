# Jarvis voice assistant — design spec

## Goal

Windows desktop voice assistant: natural conversation, always-on listening (VAD), local LLM with optional cloud fallback, spoken replies, PC actions via tools.

## Interaction

- Tray icon + compact panel (status, transcript, mute/privacy, quit).
- Always-on microphone loop; no wake word required for v0.1 conversational mode.
- Assistant responds with TTS (Ukrainian preferred).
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

- `config/settings.json`, `config/commands.json`, `.env` for LLM and optional cloud.

## Phases after v0.1

v0.2 files/notes, v0.3 coding helper, v1 stability, roadmap calendar/email.
