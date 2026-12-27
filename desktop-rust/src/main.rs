#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde_json::{json, Value};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};
use std::{env, fs, thread};
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder};
use tao::window::{Theme, WindowBuilder};
use wry::{WebContext, WebViewBuilder};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

// In the portable build this binary lives in desktop/. The launcher, lock,
// database migrations, and verified updater stay in the existing backend.
fn home() -> Result<PathBuf> {
    for dir in env::current_exe()?.ancestors().skip(1).take(6) {
        if dir.join("CET-Practice.exe").is_file() || dir.join("packaging/launcher.py").is_file() {
            return Ok(dir.to_owned());
        }
    }
    Err("找不到英语研习室主目录。".into())
}

struct Server(Child);
impl Drop for Server {
    fn drop(&mut self) {
        // Close our private pipe. A server already in use before startup doesn't own it.
        drop(self.0.stdin.take());
        for _ in 0..120 {
            if matches!(self.0.try_wait(), Ok(Some(_))) {
                return;
            }
            thread::sleep(Duration::from_millis(100));
        }
        // Never terminate a process by reading a PID from the data directory.
    }
}

fn start(home: &Path, smoke: bool) -> Result<(Server, u16)> {
    let exe = home.join("CET-Practice.exe");
    let mut cmd = if exe.exists() {
        Command::new(exe)
    } else {
        let mut python = Command::new(home.join("backend/venv/Scripts/python.exe"));
        python.arg(home.join("packaging/launcher.py"));
        python
    };
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    if smoke || home.join("STUDY_DEMO").is_file() {
        cmd.env("CET_AUTO_MERGE", "0");
    }
    let mut server = Server(
        cmd.current_dir(home)
            .args(["--no-browser", "--desktop-pipe"])
            .env("PYTHONUTF8", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?,
    );
    let pipe = server.0.stdout.take().ok_or("无法连接启动器")?;
    let (tx, rx) = std::sync::mpsc::channel();
    thread::spawn(move || {
        for line in BufReader::new(pipe)
            .lines()
            .map_while(std::result::Result::ok)
        {
            if let Some(port) = line
                .strip_prefix("CET_READY ")
                .and_then(|s| s.parse::<u16>().ok())
            {
                let _ = tx.send(port);
                break;
            }
        }
    });
    let port = rx
        .recv_timeout(Duration::from_secs(55))
        .map_err(|_| "本机服务未启动，请检查 Python 环境与 seed/cet6.db。")?;
    Ok((server, port))
}

fn open_link(url: &str, origin: &str) -> bool {
    (url.starts_with("https://") || url.starts_with(&format!("{origin}/api/")))
        && !url.chars().any(char::is_control)
        && open::that_detached(url).is_ok()
}

fn open_folder(value: &str) -> bool {
    let path = Path::new(value);
    // Do not open file handlers, UNC paths or shell commands from the web page.
    let bytes = value.as_bytes();
    bytes.len() > 2
        && bytes[1] == b':'
        && bytes[0].is_ascii_alphabetic()
        && path.is_absolute()
        && path.is_dir()
        && open::that_detached(path).is_ok()
}

fn main() {
    if let Err(e) = run() {
        if env::args().any(|arg| arg == "--smoke-test") {
            if let Some(file) = env::var_os("CET_SMOKE_OUT") {
                let _ = fs::write(file, json!({"error":e.to_string()}).to_string());
            }
        } else {
            rfd::MessageDialog::new()
                .set_title("英语研习室")
                .set_description(e.to_string())
                .show();
        }
        std::process::exit(1);
    }
}

fn run() -> Result<()> {
    let home = home()?;
    let smoke = env::args().any(|a| a == "--smoke-test");
    if smoke && env::var_os("CET_PRACTICE_USER_DIR").is_none() {
        return Err("测试需要独立数据目录".into());
    }
    let (server, port) = start(&home, smoke)?;
    let mut server = Some(server);
    let origin = format!("http://127.0.0.1:{port}");
    let event_loop = EventLoopBuilder::<Value>::with_user_event().build();
    let proxy = event_loop.create_proxy();
    let mut builder = WindowBuilder::new()
        .with_title("英语研习室")
        .with_visible(false)
        .with_decorations(false)
        .with_background_color((245, 244, 239, 255))
        .with_inner_size(tao::dpi::LogicalSize::new(1310., 860.))
        .with_min_inner_size(tao::dpi::LogicalSize::new(720., 520.));
    #[cfg(target_os = "windows")]
    {
        use tao::dpi::PhysicalSize;
        use tao::platform::windows::{IconExtWindows, WindowBuilderExtWindows};
        use tao::window::Icon;
        let small_icon = Icon::from_resource(1, Some(PhysicalSize::new(32, 32)))
            .or_else(|_| Icon::from_resource(1, None))
            .ok();
        let big_icon = Icon::from_resource(1, Some(PhysicalSize::new(256, 256)))
            .or_else(|_| Icon::from_resource(1, None))
            .ok();
        builder = builder
            .with_window_icon(small_icon)
            .with_taskbar_icon(big_icon);
    }
    let window = builder.build(&event_loop)?;
    let mut profile = WebContext::new(Some(
        env::var_os("CET_PRACTICE_USER_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| home.clone())
            .join("data/webview2"),
    ));
    let allowed = format!("{origin}/");
    let external = origin.clone();
    let mut init = include_str!("bridge.js").replace("__ORIGIN__", &origin);
    if smoke {
        init.push_str(";\n");
        init.push_str(include_str!("smoke.js"));
    }
    let demo = home.join("STUDY_DEMO").is_file();
    if demo {
        init.push_str(";\nwindow.cetPreview = true; localStorage.setItem('cet.autoCheck','off');");
    }
    let start_page = if demo || env::args().any(|a| a == "--coach") {
        "#/coach"
    } else {
        ""
    };
    let webview_builder = WebViewBuilder::new_with_web_context(&mut profile)
        .with_url(format!("{origin}/{start_page}"))
        .with_background_color((245, 244, 239, 255))
        .with_initialization_script(init)
        .with_navigation_handler(move |url| url.starts_with(&allowed))
        .with_new_window_req_handler(move |url, _| {
            open_link(&url, &external);
            wry::NewWindowResponse::Deny
        })
        .with_ipc_handler(move |r| {
            if r.body().len() <= 8192 {
                if let Ok(msg) = serde_json::from_str::<Value>(r.body()) {
                    let _ = proxy.send_event(msg);
                }
            }
        });
    #[cfg(target_os = "windows")]
    let webview_builder = {
        use wry::{ScrollBarStyle, WebViewBuilderExtWindows};
        webview_builder.with_scroll_bar_style(ScrollBarStyle::FluentOverlay)
    };
    let webview = webview_builder.build(&window)?;
    let mut deadline = if smoke {
        Some(Instant::now() + Duration::from_secs(28))
    } else {
        None
    };
    let mut shown = smoke;
    let mut reveal_deadline = if smoke {
        None
    } else {
        Some(Instant::now() + Duration::from_millis(800))
    };
    let mut last_maximized = window.is_maximized();
    let mut closing = false;
    event_loop.run(move |ev, _, flow| {
        let mut close = false;
        let now = Instant::now();
        let mut exit = deadline.is_some_and(|t| now >= t);
        if !shown && reveal_deadline.is_some_and(|t| now >= t) {
            shown = true;
            reveal_deadline = None;
            window.set_visible(true);
            window.set_focus();
        }
        match ev {
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => close = true,
            Event::WindowEvent {
                event: WindowEvent::Resized(_),
                ..
            } => {
                let is_max = window.is_maximized();
                if is_max != last_maximized {
                    last_maximized = is_max;
                    let _ = webview.evaluate_script(&format!(
                        "window.__cetWinState?.({{\"maximized\":{is_max}}})"
                    ));
                }
            }
            Event::UserEvent(msg) => {
                let data = &msg["data"];
                match msg["op"].as_str().unwrap_or("") {
                    "smoke" if smoke => {
                        if let Some(file) = env::var_os("CET_SMOKE_OUT") {
                            let _ = fs::write(file, data.to_string());
                        }
                        close = true;
                    }
                    "ready" => {
                        if !shown {
                            shown = true;
                            reveal_deadline = None;
                            window.set_visible(true);
                            window.set_focus();
                        }
                    }
                    "theme" => {
                        let dark = data == "dark";
                        let bg = if dark {
                            (13, 15, 20, 255)
                        } else {
                            (245, 244, 239, 255)
                        };
                        window.set_theme(Some(if dark { Theme::Dark } else { Theme::Light }));
                        window.set_background_color(Some(bg));
                        let _ = webview.set_background_color(bg);
                        #[cfg(target_os = "windows")]
                        {
                            use wry::WebViewExtWindows;
                            let _ = webview.set_theme(if dark {
                                wry::Theme::Dark
                            } else {
                                wry::Theme::Light
                            });
                        }
                    }
                    "minimize" => window.set_minimized(true),
                    "toggle_maximize" => {
                        let next = !window.is_maximized();
                        window.set_maximized(next);
                        last_maximized = next;
                        let _ = webview.evaluate_script(&format!(
                            "window.__cetWinState?.({{\"maximized\":{next}}})"
                        ));
                    }
                    "window_state" => {
                        let is_max = window.is_maximized();
                        last_maximized = is_max;
                        if let Some(n) = data["id"].as_u64() {
                            let _ = webview.evaluate_script(&format!(
                                "window.__cetReply({n},{{\"maximized\":{is_max}}})"
                            ));
                        }
                    }
                    "close" => close = true,
                    "flushed" if closing => exit = true,
                    op @ ("pick" | "external" | "open") => {
                        let s = data["value"].as_str().unwrap_or("");
                        let reply = match op {
                            "pick" => json!(rfd::FileDialog::new().set_title(s).pick_folder()),
                            "open" => json!({"ok":open_folder(s)}),
                            _ => json!(open_link(s, &origin)),
                        };
                        if let Some(n) = data["id"].as_u64() {
                            let _ =
                                webview.evaluate_script(&format!("window.__cetReply({n},{reply})"));
                        }
                    }
                    _ => {}
                }
            }
            Event::LoopDestroyed => {
                drop(server.take());
                return;
            }
            _ => {}
        }
        if close && !closing {
            closing = true;
            deadline = Some(Instant::now() + Duration::from_secs(6));
            let _ = webview.evaluate_script("window.__cetFlush?.()");
        }
        let next_wake = match (deadline, reveal_deadline) {
            (Some(a), Some(b)) => Some(a.min(b)),
            (a, b) => a.or(b),
        };
        *flow = if exit {
            ControlFlow::Exit
        } else {
            next_wake
                .map(ControlFlow::WaitUntil)
                .unwrap_or(ControlFlow::Wait)
        };
    });
}
