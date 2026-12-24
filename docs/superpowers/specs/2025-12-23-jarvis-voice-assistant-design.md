# Jarvis voice assistant — design spec

## Goal

Windows desktop voice assistant: natural conversation, always-on listening (VAD), local LLM with optional cloud fallback, spoken replies, PC actions via tools.

## Interaction

- Tray icon + compact panel (status, transcript, mute/privacy, quit).
- Always-on microphone loop; no wake word required for v0.1 conversational mode.
- Assistant responds with TTS (Ukrainian preferred).
- Dangerous actions (shutdown) require UI confirmation.

## Architecture (approach A)

- **Audio:** faster-whisper (legacy capture from `archive/riat-tkinter` via path bootstrap).
- **Agent:** Ollama chat with JSON tools; optional OpenAI-compatible cloud if local fails.
- **Host:** Tool executor wrapping legacy `backend_actions` + `program_finder`.
- **UI:** `pystray` + Tkinter panel.

## v0.1 tools

`get_time`, `get_weather`, `open_url`, `youtube_search`, `open_program`, `shutdown_pc` (confirmed).

## Config

- `config/settings.json`, `config/commands.json`, `.env` for LLM and optional cloud.

## Phases after v0.1

v0.2 files/notes, v0.3 coding helper, v1 stability, roadmap calendar/email.