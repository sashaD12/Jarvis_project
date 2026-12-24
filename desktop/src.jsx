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
  offline: "Сервіс зупинено",
};
const roles = { user: "Ви", assistant: "Jarvis", error: "Система" };
const bars = Array.from({ length: 45 }, (_, i) => i);

function App() {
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
          mute(p.muted);
          ask(null);
          break;
        case "settings":
        case "options":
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
          phase("offline");
          ask(null);
          log("error", "Перевірте Python 3.13, залежності та settings.json.");
          break;
        default:
          if (roles[p.kind]) log(p.kind, p.text);
      }
    })
      .then((unlisten) => {
        off = unlisten;
        return invoke("start");
      })
      .then(inputs)
      .catch((e) => {
        phase("offline");
        log("error", String(e));
      });
    return () => off?.();
  }, []);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [history, settings]);
  useEffect(() => {
    if (question) dialog.current?.showModal();
  }, [question]);
  useEffect(() => {
    if (options.check && privacy && state === "muted") send("checked");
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
        <small>VOICE ASSISTANT</small>
        <span />
        <button
          title="Поверх інших вікон"
          aria-pressed={pinned}
          onClick={() => {
            send("pin", { value: !pinned });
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
            {privacy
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
                Зміни діють до виходу. Файл settings.json залишається без змін.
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
