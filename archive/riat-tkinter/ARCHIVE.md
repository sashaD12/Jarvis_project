# Archive: R.I.A.T. Tkinter

Заморожений snapshot класичного Tkinter-клієнта (грудень 2025).

## Що це

- **UI:** Tkinter (`intro.py` → boot, `Jarvis.py` → меню / Jarvis / cipher / map)
- **Розпізнавання:** faster-whisper + PyAudio
- **Команди:** `modul_jarvis.py`, ключові слова + neural + опційно Ollama

## Статус

Це **архів**, не активна версія. Активний проєкт Jarvis знаходиться в корені репозиторію, див. [README](../../README.md). Він не використовує код з архіву.

## Як запустити цей архів окремо

1. Скопіюй цю папку в інше місце або працюй прямо тут.
2. Залежності:

```bash
py -3.13 -m pip install -r requirements.txt
```

3. Скопіюй `.env.example` у `.env` і заповни ключі.
4. Запуск:

```bat
Start_Jarvis.bat
```

Або `py -3.13 intro.py`.