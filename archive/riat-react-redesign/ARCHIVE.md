# Archive: R.I.A.T. React redesign

Заморожений snapshot редизайну з коміту `a4f0c89` («новий дезайн»).

## Що це

Повна заміна Tkinter UI на:

- **Desktop:** pywebview (нативне вікно)
- **UI:** React + Vite + TypeScript + Tailwind
- **API:** FastAPI + WebSocket на localhost
- **Тема:** R.I.A.T. tactical (`#000010` / `#00FFCC`)

Екрани: Boot → Menu (новини) → Jarvis → Cipher → Map (Leaflet).

## Статус

Це **архів**, не активна версія.

Активний проєкт Jarvis знаходиться в корені репозиторію, див. [README](../../README.md). Він не використовує код з архіву. Tkinter-версія — у `archive/riat-tkinter/`.

## Як запустити цей архів окремо

1. Скопіюй цю папку в інше місце (або працюй прямо тут, не змішуючи з коренем).
2. Python-залежності:

```bash
py -3.13 -m pip install -r requirements.txt
```

3. Збірка UI:

```bash
cd frontend
npm install
npm run build
cd ..
```

4. Запуск desktop-вікна:

```bash
py -3.13 Start_Jarvis_Program.py
```

Або `Start_Jarvis.bat` з цієї папки.

## Примітки

- Потрібні Python 3.13+, Node.js (для збірки UI), WebView2.
- Мікрофон і OS-дії (відкриття програм, shutdown) лишаються на Python-бекенді.
- `frontend/node_modules` і свіжий `dist` у snapshot можуть бути відсутні — їх треба зібрати командами вище.
