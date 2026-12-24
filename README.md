# Jarvis — голосовий помічник (v0.1)

Always-on голосовий асистент для Windows: розмова (Ollama + інструменти), дії на ПК, відповідь голосом (Edge TTS).

## Вимоги

- Python 3.13+
- [Ollama](https://ollama.com/) з уже встановленою моделлю (у `.env`: `LLM_MODEL`)
- Мікрофон, інтернет (Whisper перше завантаження, TTS)

## Встановлення

```bash
py -3.13 -m pip install -r requirements.txt
copy .env.example .env
```

Опційно: `OPENAI_API_KEY` у `.env` — fallback, якщо Ollama недоступна.

## Запуск

```bat
Start_Jarvis.bat
```

або `py -3.13 -m jarvis`.

- Іконка в **треї**: панель, приватність, вихід.
- **Панель** показує розмову й помилки озвучення. Закриття вікна завершує Jarvis.
- **Приватність** скидає поточний запис і зупиняє голос. Уже надіслані запити й виконані дії не відкликаються.
- **Стоп голос** перериває синтез або відтворення. Поки Jarvis відповідає, мікрофон не записує.
- Для вимкнення ПК потрібне підтвердження у вікні протягом 120 секунд.

## Конфіг

- `config/settings.json` — whisper, LLM, голос TTS
- `config/commands.json` — whitelist програм для `open_program`
- Логіка пошуку програм — `archive/riat-tkinter/` (legacy host)

## Архіви

Старі UI (Tkinter / React) — у `archive/`.

## Документація

- Спека: `docs/superpowers/specs/2025-12-23-jarvis-voice-assistant-design.md`