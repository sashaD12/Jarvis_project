# Jarvis / R.I.A.T.

Голосовий і текстовий асистент для Windows: Tkinter UI, faster-whisper, шифратор, новини, карта.

## Стек

- **UI:** Tkinter (`intro.py` → boot, `Jarvis.py` → меню / Jarvis / cipher / map)
- **Розпізнавання:** faster-whisper + PyAudio
- **Команди:** `modul_jarvis.py`, ключові слова + neural + опційно Ollama

## Вимоги

- Python 3.13+
- Мікрофон
- Інтернет при першому завантаженні моделі Whisper

## Встановлення

```bash
py -3.13 -m pip install -r requirements.txt
```

```bash
copy .env.example .env
```

```text
NEWS_API_KEY=your_key_from_newsapi.org
WHISPER_MODEL_SIZE=
WHISPER_DEVICE=
```

## Запуск

```bat
Start_Jarvis.bat
```

Або:

```bash
py -3.13 intro.py
```

Boot-екран → Enter → головне меню. Прямо в меню без boot:

```bash
py -3.13 Jarvis.py
```

## Голос / текст

Wake word (за замовчуванням): `атас` — у `settings.json`.

На сторінці Jarvis увімкніть **Start Jarvis: ON** перед командами. Мікрофон і поле «Зчитати» — там же.

## Конфіг

- `settings.json` — wake word, whisper, neural, llm, погода
- `commands.json` — команди та `programs`

## Файли

| Файл | Призначення |
|------|-------------|
| `intro.py` | Boot-екран, вхід у програму |
| `Jarvis.py` | Головне вікно і сторінки |
| `modul_jarvis.py` | Парсер команд |
| `backend_actions.py` | Дії (URL, програми, вимкнення…) |
| `backend_cipher.py` / `backend_news.py` | Шифр і новини |
| `map.py` | Карта (tkintermapview) |
| `microphone_capture.py` | Захоплення з мікрофона |