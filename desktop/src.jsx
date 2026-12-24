import React, { memo, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import {
  Activity,
  ArrowUp,
  AudioLines,
  Mic,
  MicOff,
  PanelBottomClose,
  Pin,
  Power,
  Settings2,
  Square,
  Trash2,
  X,
} from "lucide-react";
import "./style.css";

const labels = {
  starting: "Підключаюсь",
  listening: "Слухаю",
  recognizing: "Розпізнаю",
  thinking: "Обмірковую",
  speaking: "Відповідаю",
  muted: "Мікрофон вимкнено",
  busy: "Завершую запит",
  error: "Помилка",
  offline: "Сервіс зупинено",
};
const roles = { user: "Ви", assistant: "Jarvis", error: "Система" };
const bars = Array.from({ length: 45 }, (_, i) => i);

const storageKey = "jarvis.session";
function readSession() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || "{}");
    return {
      muted: saved.muted === true,
      pinned: saved.pinned === true,
      device: typeof saved.device === "string" ? saved.device : undefined,
      silence: saved.silence,
      voice: typeof saved.voice === "boolean" ? saved.voice : undefined,
      wake: typeof saved.wake === "boolean" ? saved.wake : undefined,
    };
  } catch {
    return { muted: true };
  }
}

const ChatLog = memo(function ChatLog({ history, privacy }) {
  const latest = useRef(null);
  useEffect(() => {
    latest.current?.scrollIntoView({ block: "nearest" });
  }, [history]);
  return (
    <div className="log" role="log" aria-label="Розмова з Jarvis">
      {!history.length && (
        <div className="empty">
          {privacy ? <MicOff /> : <Mic />}
          <b>Поставте запитання</b>
          <p>
            {privacy ? "Напишіть повідомлення нижче" : "«Котра зараз година?»"}
          </p>
        </div>
      )}
      {history.map(({ kind, text, time }, i) => (
        <div
          className={kind}
          key={i}
          ref={i === history.length - 1 ? latest : null}
        >
          <b>{roles[kind]}</b>
          <time>{time}</time>
          <p>{text}</p>
        </div>
      ))}
    </div>
  );
});

function App() {
  const [session] = useState(readSession);
  const checking = useRef(true);
  const probe = useRef("initial");
  const [state, phase] = useState("starting");
  const [privacy, mute] = useState(false);
  const [pinned, pin] = useState(false);
  const [mic, setMic] = useState(null);
  const [options, configure] = useState({});
  const [devices, inputs] = useState([]);
  const [settings, edit] = useState(false);
  const [history, update] = useState([]);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [question, ask] = useState(null);
  const [levels, display] = useState(bars.map(() => 0));
  const dialog = useRef(null);
  const log = (kind, text) =>
    update((old) => [
      ...old.slice(-199),
      {
        kind,
        text,
        time: new Date().toLocaleTimeString("uk-UA", {
          hour: "2-digit",
          minute: "2-digit",
        }),
      },
    ]);
  const send = (kind, data = {}) =>
    invoke("control", { msg: { ...data, kind } }).catch((e) => {
      if (kind === "text") setSending(false);
      log("error", String(e));
    });
  const persist = (patch) => {
    if (checking.current) return;
    Object.assign(session, patch);
    try {
      localStorage.setItem(storageKey, JSON.stringify(session));
    } catch {
      log("error", "Не вдалося зберегти налаштування сеансу.");
    }
  };
  const start = async () => {
    phase("starting");
    setMic(null);
    try {
      inputs(await invoke("start", { session }));
    } catch (e) {
      phase("offline");
      log("error", String(e));
    }
  };
  useEffect(() => {
    let off;
    listen("jarvis", ({ payload: p }) => {
      switch (p.kind) {
        case "state":
          phase(p.state);
          if (p.state === "busy") setSending(false);
          setMic(null);
          display(bars.map(() => 0));
          if (p.vad) configure((old) => ({ ...old, vad: p.vad }));
          break;
        case "privacy":
          persist({ muted: p.muted });
          mute(p.muted);
          ask(null);
          break;
        case "dropped":
          log("error", "Пропущено аудіокадрів за сеанс — " + p.count);
          break;
        case "settings":
          checking.current = p.check;
          if (!p.check && session.pinned) {
            send("pin", { value: true });
            pin(true);
          }
          configure(p);
          break;
        case "options": {
          const { kind, ...changes } = p;
          persist(changes);
          configure((old) => ({ ...old, ...changes }));
          break;
        }
        case "user":
          if (p.typed) {
            setDraft((old) => (old.trim() === p.text ? "" : old));
            setSending(false);
          }
          log("user", p.text);
          break;
        case "cleared":
          update([]);
          if (probe.current === "clearing") {
            probe.current = "disconnecting";
            send("check_disconnect");
          }
          break;
        case "level":
          display((old) => [...old.slice(1), p.value]);
          break;
        case "mic":
          setMic(p);
          break;
        case "confirm":
          edit(false);
          ask(p);
          break;
        case "dismiss":
          ask(null);
          break;
        case "offline":
          edit(false);
          setSending(false);
          phase("offline");
          ask(null);
          if (probe.current === "disconnecting") {
            probe.current = "restarting";
            start();
            break;
          }
          log("error", "Перевірте Python 3.13, залежності та settings.json.");
          break;
        default:
          if (p.kind === "error") {
            edit(false);
            setSending(false);
          }
          if (roles[p.kind]) log(p.kind, p.text);
      }
    })
      .then((unlisten) => {
        off = unlisten;
        return start();
      })
      .catch((e) => {
        phase("offline");
        log("error", String(e));
      });
    return () => off?.();
  }, []);
  useEffect(() => {
    if (!settings) return;
    const refresh = () =>
      invoke("devices")
        .then(inputs)
        .catch((e) => log("error", String(e)));
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  }, [settings]);
  useEffect(() => {
    if (question) dialog.current?.showModal();
  }, [question]);
  useEffect(() => {
    if (!options.check || !privacy || state !== "muted") return;
    if (probe.current === "initial") {
      probe.current = "clearing";
      send("reset");
    } else if (probe.current === "restarting") {
      probe.current = "done";
      send("checked");
    }
  }, [options, privacy, state]);
  const answer = (yes) => {
    send("answer", { id: question.id, yes });
    ask(null);
  };
  const listening = state === "listening" && !privacy;
  const ready =
    !checking.current && !sending && (listening || state === "muted");
  const cancellable = state === "thinking" || state === "recognizing";
  const change = (patch) => send("options", patch);
  const limit = options.maxTextLength;
  const tooLong =
    draft.length > limit &&
    (draft.length > limit * 2 || Array.from(draft).length > limit);
  const canSend = ready && !tooLong && !!draft.trim();
  const submit = () => {
    if (!canSend) return;
    setSending(true);
    send("text", { text: draft });
  };
  return (
    <main className={pinned ? "overlay" : ""}>
      <header>
        <Activity />
        <strong>JARVIS</strong>
        <small>{labels[state]}</small>
        <span />
        <button
          title="Поверх інших вікон"
          aria-pressed={pinned}
          onClick={() => {
            send("pin", { value: !pinned });
            persist({ pinned: !pinned });
            pin(!pinned);
          }}
        >
          <Pin />
        </button>
        <button title="Налаштування" onClick={() => edit(!settings)}>
          <Settings2 />
        </button>
        <button title="Згорнути в трей" onClick={() => send("hide")}>
          <PanelBottomClose />
        </button>
        <button title="Вийти" onClick={() => send("quit")}>
          <Power />
        </button>
      </header>
      <article>
        <section className="monitor">
          <div
            className={"orb " + state}
            style={{ "--energy": listening ? levels.at(-1) : 0 }}
          >
            <div>{privacy ? <MicOff /> : <AudioLines />}</div>
          </div>
          <h1>
            {listening && mic?.ok === false
              ? "Немає мікрофона"
              : listening && !mic
                ? "Підключаю мікрофон"
                : labels[state]}
          </h1>
          <small>
            {state === "offline"
              ? "Потрібне підключення до Python"
              : privacy
                ? "Текстовий чат без озвучення"
                : listening && mic?.ok === false
                  ? mic.text
                  : `${options.vad || "Аудіо"} · 16 kHz`}
          </small>
          {state === "offline" && (
            <button onClick={start}>Перезапустити сервіс</button>
          )}
          <div className="wave">
            {levels.map((v, i) => (
              <i key={i} style={{ height: 3 + v * 53 }} />
            ))}
          </div>
          <div className="spec">
            <span>Розпізнавання</span>Whisper {options.whisper}
          </div>
          <div className="spec">
            <span>{options.provider === "groq" ? "Groq" : "Модель"}</span>
            {options.model || "—"}
          </div>
          {options.provider === "groq" && (
            <p className="notice">
              Запити та історія розмови надсилаються в Groq. Результати
              інструментів (вміст файлів, вивід команд) також можуть туди
              потрапити.
            </p>
          )}
          {options.cloudFallback && (
            <p className="notice">
              Якщо Ollama недоступна, запит, історія та результати
              інструментів можуть потрапити до хмарної моделі.
            </p>
          )}
          {options.training && (
            <p className="notice">Навчальні записи зберігаються локально</p>
          )}
        </section>
        <section className="side">
          <div className="heading">
            {settings ? "Налаштування" : "Розмова"}
            <button
              title={
                settings ? "Закрити" : "Очистити розмову й контекст моделі"
              }
              disabled={
                !settings &&
                (!history.length || (!ready && state !== "offline"))
              }
              onClick={() => {
                if (settings) edit(false);
                else if (state === "offline") update([]);
                else send("reset");
              }}
            >
              {settings ? <X /> : <Trash2 />}
            </button>
          </div>
          {settings ? (
            <fieldset disabled={!ready}>
              <label>
                Мікрофон
                <select
                  value={options.device || ""}
                  onChange={(e) => change({ device: e.target.value })}
                >
                  <option value="">Системний пристрій</option>
                  {[
                    ...new Set([...devices, options.device].filter(Boolean)),
                  ].map((d) => (
                    <option key={d}>{d}</option>
                  ))}
                </select>
              </label>
              <label>
                Пауза наприкінці фрази
                <select
                  value={options.silence}
                  onChange={(e) => change({ silence: Number(e.target.value) })}
                >
                  {[
                    ...new Set(
                      [0.6, 1, 1.5, 2, 2.6, options.silence].filter(Boolean),
                    ),
                  ].map((s) => (
                    <option value={s} key={s}>
                      {s} с
                    </option>
                  ))}
                </select>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={!!options.voice}
                  onChange={() => change({ voice: !options.voice })}
                />{" "}
                Озвучувати відповіді на голосові запити
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={!!options.wake}
                  onChange={() => change({ wake: !options.wake })}
                />{" "}
                Вимагати слово активації{" "}
                {options.wakeWord && `«${options.wakeWord}»`}
              </label>
              <small>
                Зміни зберігаються на цьому комп’ютері. Текстові запити завжди
                без озвучення.
              </small>
            </fieldset>
          ) : (
            <ChatLog history={history} privacy={privacy} />
          )}
          {!settings && (
            <div className="composer">
              <div className="message">
                <textarea
                  rows={1}
                  aria-label="Повідомлення для Jarvis"
                  aria-invalid={tooLong}
                  placeholder="Напишіть Jarvis…"
                  value={draft}
                  readOnly={sending}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (
                      event.key === "Enter" &&
                      !event.shiftKey &&
                      !event.nativeEvent.isComposing
                    ) {
                      event.preventDefault();
                      submit();
                    }
                  }}
                />
                <button
                  className="primary"
                  title="Надіслати без озвучення (Enter)"
                  disabled={!canSend}
                  onClick={submit}
                >
                  <ArrowUp />
                </button>
              </div>
              <small className={tooLong ? "error" : ""}>
                {tooLong
                  ? `Скоротіть повідомлення до ${options.maxTextLength} символів`
                  : "Enter — надіслати · Shift+Enter — новий рядок"}
              </small>
            </div>
          )}
        </section>
      </article>
      <footer>
        <button
          className="primary"
          disabled={["starting", "offline"].includes(state)}
          onClick={() => send("mute")}
        >
          {privacy ? <Mic /> : <MicOff />}
          {privacy ? "Увімкнути мікрофон" : "Приватність"}
        </button>
        <small>Ctrl + Shift + Space</small>
        <span />
        <button
          disabled={!cancellable && state !== "speaking"}
          onClick={() => send(cancellable ? "cancel" : "stop")}
        >
          <Square />
          {cancellable ? "Скасувати запит" : "Стоп голос"}
        </button>
      </footer>
      {question && (
        <dialog ref={dialog} onCancel={() => answer(false)}>
          <b>
            {question.title === "Write file"
              ? "Запис файлу"
              : "Підтвердження дії"}
          </b>
          <p style={{ overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>
            {question.text}
          </p>
          <button autoFocus onClick={() => answer(false)}>
            Скасувати
          </button>
          <button className="error" onClick={() => answer(true)}>
            {question.title === "Write file" ? "Записати файл" : "Вимкнути ПК"}
          </button>
        </dialog>
      )}
    </main>
  );
}
createRoot(document.getElementById("root")).render(<App />);
