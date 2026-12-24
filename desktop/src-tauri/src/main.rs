#![windows_subsystem = "windows"]

mod audio;

use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    process::{Child, Command, Stdio},
    sync::{
        mpsc::{self, SyncSender},
        Mutex,
    },
    thread,
};
use tauri::{menu::MenuBuilder, tray::TrayIconBuilder, AppHandle, Emitter, Manager};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

struct Worker {
    child: Child,
    input: SyncSender<Value>,
}

impl Drop for Worker {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

type Backend = Mutex<Option<Worker>>;

fn show(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
    }
}

fn send(app: &AppHandle, msg: Value) -> Result<(), String> {
    let state = app.state::<Backend>();
    let guard = state.lock().map_err(|e| e.to_string())?;
    let worker = guard.as_ref().ok_or("Сервіс ще не готовий")?;
    worker
        .input
        .try_send(msg)
        .map_err(|_| "Сервіс не відповідає".into())
}

#[tauri::command]
fn control(app: AppHandle, msg: Value) -> Result<(), String> {
    match msg["kind"].as_str() {
        Some("check_disconnect") if checking() => send(&app, json!({"kind":"quit"})),
        Some("checked") if checking() => {
            app.exit(0);
            Ok(())
        }
        Some("pin") => {
            let window = app.get_webview_window("main").ok_or("Вікно закрите")?;
            window
                .set_always_on_top(msg["value"] == true)
                .map_err(|e| e.to_string())
        }
        Some("mute" | "stop" | "answer" | "options" | "text" | "reset" | "cancel") => {
            send(&app, msg)
        }
        Some("hide") => app
            .get_webview_window("main")
            .ok_or("Вікно закрите")?
            .hide()
            .map_err(|e| e.to_string()),
        Some("quit") => {
            app.exit(0);
            Ok(())
        }
        _ => Err("Невідома команда".into()),
    }
}

fn checking() -> bool {
    std::env::args().any(|arg| arg == "--check")
}

#[tauri::command]
async fn devices() -> Vec<String> {
    audio::devices()
}

#[tauri::command]
async fn start(app: AppHandle, session: Value) -> Result<Vec<String>, String> {
    let state = app.state::<Backend>();
    let mut guard = state.lock().map_err(|e| e.to_string())?;
    guard.take();
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let root = exe
        .ancestors()
        .find(|dir| dir.join("jarvis/desktop.py").is_file())
        .ok_or("Запускайте Jarvis з каталогу проєкту")?;
    let py = Command::new("py.exe")
        .args([
            "-3.13",
            "-X",
            "utf8",
            "-c",
            "import sys; print(sys.executable)",
        ])
        .creation_flags(0x08000000)
        .output()
        .map_err(|e| e.to_string())?;
    if !py.status.success() {
        return Err("Потрібен Python 3.13".into());
    }
    let mut python = Command::new(String::from_utf8_lossy(&py.stdout).trim());
    python
        .args(["-X", "utf8", "-u", "-m", "jarvis.desktop"])
        .current_dir(root);
    if checking() {
        python.arg("--check");
    }
    let mut child = python
        .env("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        .env("HF_HUB_OFFLINE", "1")
        .env("JARVIS_SESSION", session.to_string())
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    let mut stdin = child.stdin.take().unwrap();
    let stdout = child.stdout.take().unwrap();
    let (input, queue) = mpsc::sync_channel::<Value>(32);
    let (states, changes) = mpsc::channel();
    let handle = app.clone();
    let sender = input.clone();
    thread::spawn(move || audio::run(handle, changes, input));
    thread::spawn(move || {
        for msg in queue {
            if writeln!(stdin, "{msg}").is_err() {
                break;
            }
        }
    });
    let handle = app.clone();
    thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            let Ok(msg) = serde_json::from_str::<Value>(&line) else {
                continue;
            };
            if msg["kind"] == "confirm" {
                show(&handle);
            }
            let _ = handle.emit("jarvis", &msg);
            if msg["kind"] == "state" {
                let _ = states.send(msg);
            }
        }
        let _ = handle.emit("jarvis", json!({"kind":"offline"}));
    });
    *guard = Some(Worker {
        child,
        input: sender,
    });
    Ok(audio::devices())
}

fn main() {
    tauri::Builder::default()
        .manage(Backend::default())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .invoke_handler(tauri::generate_handler![start, control, devices])
        .setup(|app| {
            if checking() {
                let handle = app.handle().clone();
                thread::spawn(move || {
                    thread::sleep(std::time::Duration::from_secs(20));
                    handle.exit(2);
                });
            }
            let menu = MenuBuilder::new(app)
                .text("show", "Панель")
                .text("mute", "Приватність")
                .text("stop", "Стоп голос")
                .separator()
                .text("quit", "Вихід")
                .build()?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .menu(&menu)
                .tooltip("Jarvis")
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "show" => show(app),
                    "quit" => app.exit(0),
                    kind => {
                        let _ = send(app, json!({"kind":kind}));
                    }
                })
                .build(app)?;
            if let Err(error) =
                app.global_shortcut()
                    .on_shortcut("Ctrl+Shift+Space", |app, _, event| {
                        if event.state == ShortcutState::Pressed {
                            let _ = send(app, json!({"kind":"mute"}));
                        }
                    })
            {
                eprintln!("{error}");
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("Jarvis desktop")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                if let Ok(mut guard) = app.state::<Backend>().lock() {
                    guard.take();
                }
            }
        });
}
