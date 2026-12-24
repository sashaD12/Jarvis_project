import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import {
  Activity,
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
    };
  } catch {
    return { muted: true };
  }
}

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
  const [question, ask] = useState(null);
  const [levels, display] = useState(bars.map(() => 0));
  const end = useRef(null);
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
    invoke("control", { msg: { ...data, kind } }).catch((e) =>
      log("error", String(e)),
    );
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
        case "options":
          persist({ silence: p.silence, device: p.device });
          configure((old) => ({ ...old, ...p }));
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
          if (p.kind === "error") edit(false);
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
    const refresh = () => invoke("devices").then(inputs).catch((e) => log("error", String(e)));
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  }, [settings]);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [history, settings]);
  useEffect(() => {
    if (question) dialog.current?.showModal();
  }, [question]);
  useEffect(() => {
    if (!options.check || !privacy || state !== "muted") return;
    if (probe.current === "initial") {
      probe.current = "disconnecting";
      send("check_disconnect");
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
  const change = (patch) =>
    send("options", {
      voice: options.voice,
      wake: options.wake,
      device: options.device,
      silence: options.silence,
      ...patch,
    });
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
            className={"orb " + (privacy ? "muted" : state)}
            style={{ "--energy": listening ? levels.at(-1) : 0 }}
          >
            <div>{privacy ? <MicOff /> : <AudioLines />}</div>
          </div>
          <h1>
            {state === "offline" || state === "starting" ? labels[state] : privacy
              ? labels.muted
              : listening && mic?.ok === false
                ? "Немає мікрофона"
                : listening && !mic
                  ? "Підключаю мікрофон"
                  : labels[state]}
          </h1>
          <small>
            {listening && mic?.ok === false ? mic.text : options.vad || "Аудіо"}{" "}
            · 16 kHz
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
            <span>Модель</span>
            {options.model || "—"}
          </div>
          {options.training && (
            <p className="notice">Навчальні записи зберігаються локально</p>
          )}
        </section>
        <section className="side">
          <div className="heading">
            {settings ? "Налаштування сеансу" : "Розмова"}
            <button
              title={settings ? "Закрити" : "Очистити журнал панелі"}
              onClick={() => (settings ? edit(false) : update([]))}
            >
              {settings ? <X /> : <Trash2 />}
            </button>
          </div>
          {settings ? (
            <fieldset disabled={!["muted", "listening"].includes(state)}>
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
                Озвучувати відповіді
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={!!options.wake}
                  onChange={() => change({ wake: !options.wake })}
                />{" "}
                Вимагати слово активації
              </label>
              <small>
                Мікрофон і пауза зберігаються локально. Голос і слово активації діють до виходу.
              </small>
            </fieldset>
          ) : (
            <div className="log">
              {!history.length && (
                <div className="empty">
                  <Mic />
                  <b>Поставте запитання</b>
                  <p>«Котра зараз година?»</p>
                </div>
              )}
              {history.map(({ kind, text, time }, i) => (
                <div className={kind} key={i}>
                  <b>{roles[kind]}</b>
                  <time>{time}</time>
                  <p>{text}</p>
                </div>
              ))}
              <div ref={end} />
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
        <button disabled={state !== "speaking"} onClick={() => send("stop")}>
          <Square />
          Стоп голос
        </button>
      </footer>
      {question && (
        <dialog ref={dialog} onCancel={() => answer(false)}>
          <b>{question.title === "Write file" ? "Запис файлу" : "Підтвердження дії"}</b>
          <p style={{ overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>{question.text}</p>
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
