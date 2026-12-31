//! Patchbay native desktop shell (Tauri v2 + Rust).
//!
//! Responsibilities:
//! 1. Locate the Patchbay repository (`PATCHBAY_ROOT` or walking up to `hcb.py`).
//! 2. Spawn and supervise `python hcb.py room ui --host 127.0.0.1 --port <free>
//!    --no-open` on a random loopback port (hidden console window on Windows).
//! 3. Navigate the main webview to the local room console once `/api/rooms` is ready.
//! 4. Provide a native tray icon: show / reload / quit, left click restores the window,
//!    closing the window hides it to the tray, and quitting kills + reaps the Python child.

use std::ffi::OsString;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Manager, RunEvent, WindowEvent};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

/// Windows `CREATE_NO_WINDOW` process creation flag: hide the console window of
/// the background Python server.
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// How deep to walk up from the executable / cwd when looking for `hcb.py`.
const REPO_SEARCH_DEPTH: usize = 8;
/// How long to wait for the local room UI server to answer `/api/rooms`.
const SERVER_READY_TIMEOUT: Duration = Duration::from_secs(25);

/// Managed Tauri state holding the supervised Python server child process.
pub struct ServerState {
    pub child: Mutex<Option<Child>>,
    pub port: u16,
}

/// Returns the Python interpreter to launch (`PATCHBAY_PYTHON` overrides `python`).
pub fn python_binary() -> String {
    std::env::var("PATCHBAY_PYTHON")
        .ok()
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| "python".to_string())
}

/// Locates `hcb.py` directly under `root` and verifies it is a regular file.
pub fn find_hcb_script(root: &Path) -> Option<PathBuf> {
    let script = root.join("hcb.py");
    if script.is_file() {
        Some(script)
    } else {
        None
    }
}

/// A directory counts as the Patchbay repo root when it contains both `hcb.py`
/// and `native/room_ui.py`.
pub fn is_repo_root(dir: &Path) -> bool {
    find_hcb_script(dir).is_some() && dir.join("native").join("room_ui.py").is_file()
}

/// Walks upward from `start` (inclusive) up to `max_depth` parents looking for
/// the Patchbay repository root.
pub fn find_repo_root(start: &Path, max_depth: usize) -> Option<PathBuf> {
    let mut current = Some(start);
    for _ in 0..=max_depth {
        let dir = current?;
        if is_repo_root(dir) {
            return Some(dir.to_path_buf());
        }
        current = dir.parent();
    }
    None
}

/// Pure repo-root resolution used by [`resolve_repo_root`] and unit tests.
/// An explicit `env_root` (from `PATCHBAY_ROOT`) wins and must be valid;
/// otherwise the first matching ancestor of `starts` is returned.
pub fn resolve_repo_root_from(env_root: Option<PathBuf>, starts: &[PathBuf]) -> Result<PathBuf, String> {
    if let Some(root) = env_root {
        if is_repo_root(&root) {
            return Ok(std::fs::canonicalize(&root).unwrap_or(root));
        }
        return Err(format!(
            "PATCHBAY_ROOT 未指向 Patchbay 仓库（缺少 hcb.py 或 native/room_ui.py）: {}",
            root.display()
        ));
    }
    for start in starts {
        if let Some(root) = find_repo_root(start, REPO_SEARCH_DEPTH) {
            return Ok(root);
        }
    }
    Err("未能定位 Patchbay 仓库，请设置环境变量 PATCHBAY_ROOT 指向含 hcb.py 的目录".to_string())
}

/// Resolves the Patchbay repository from `PATCHBAY_ROOT`, the executable
/// directory, or the current working directory.
pub fn resolve_repo_root() -> Result<PathBuf, String> {
    let env_root = std::env::var_os("PATCHBAY_ROOT").map(PathBuf::from);
    let mut starts: Vec<PathBuf> = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            starts.push(parent.to_path_buf());
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    resolve_repo_root_from(env_root, &starts)
}

/// Allocates a random free loopback TCP port by binding `127.0.0.1:0`.
pub fn free_loopback_port() -> std::io::Result<u16> {
    let listener = TcpListener::bind(("127.0.0.1", 0))?;
    let port = listener.local_addr()?.port();
    drop(listener);
    Ok(port)
}

/// Builds the Python server arguments (pure, unit-testable).
pub fn server_args(root: &Path, port: u16) -> Vec<OsString> {
    let script = find_hcb_script(root).unwrap_or_else(|| root.join("hcb.py"));
    vec![
        script.into_os_string(),
        OsString::from("room"),
        OsString::from("ui"),
        OsString::from("--host"),
        OsString::from("127.0.0.1"),
        OsString::from("--port"),
        OsString::from(port.to_string()),
        OsString::from("--no-open"),
    ]
}

/// Builds the background server command with hidden console window on Windows.
pub fn build_server_command(root: &Path, port: u16) -> Command {
    let mut command = Command::new(python_binary());
    command
        .args(server_args(root, port))
        .current_dir(root)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .env("PYTHONUNBUFFERED", "1");
    #[cfg(windows)]
    {
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command
}

/// Performs a minimal HTTP/1.1 GET against `127.0.0.1:port` and returns true
/// only when the response status line is `200`.
pub fn probe_http_ok(port: u16, path: &str, timeout: Duration) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = match TcpStream::connect_timeout(&addr, timeout) {
        Ok(stream) => stream,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(timeout));
    let _ = stream.set_write_timeout(Some(timeout));
    let request = format!(
        "GET {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n",
        path, port
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut buffer = [0u8; 64];
    let read = match stream.read(&mut buffer) {
        Ok(n) => n,
        Err(_) => return false,
    };
    let head = String::from_utf8_lossy(&buffer[..read]);
    head.starts_with("HTTP/1.1 200") || head.starts_with("HTTP/1.0 200")
}

/// Polls `/api/rooms` until it returns HTTP 200 or `timeout` elapses.
pub fn wait_for_http_ready(port: u16, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    loop {
        if probe_http_ok(port, "/api/rooms", Duration::from_millis(700)) {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(120));
    }
}

/// Kills and reaps the supervised child process. Idempotent: subsequent calls
/// return `None`. Returns the exit status from `wait()` for observability.
pub fn stop_server(state: &ServerState) -> Option<std::process::ExitStatus> {
    let mut guard = match state.child.lock() {
        Ok(guard) => guard,
        Err(poisoned) => poisoned.into_inner(),
    };
    let mut child = guard.take()?;
    let _ = child.kill();
    child.wait().ok()
}

fn show_main_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn reload_main_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
        let _ = window.eval("window.location.reload()");
    }
}

/// Navigates the main window to the local room console after the server is ready.
fn spawn_ready_navigator(app: tauri::AppHandle, port: u16) {
    std::thread::spawn(move || {
        let ready = wait_for_http_ready(port, SERVER_READY_TIMEOUT);
        let url = format!("http://127.0.0.1:{}/", port);
        let app_for_main = app.clone();
        let _ = app.run_on_main_thread(move || {
            let Some(window) = app_for_main.get_webview_window("main") else {
                return;
            };
            if ready {
                match tauri::Url::parse(&url) {
                    Ok(parsed) => {
                        if window.navigate(parsed).is_err() {
                            let _ = window.eval(&format!("window.location.href = '{}'", url));
                        }
                    }
                    Err(_) => {
                        let _ = window.eval(&format!("window.location.href = '{}'", url));
                    }
                }
            } else {
                let _ = window.eval(
                    "var s=document.getElementById('status');\
                     if(s){s.textContent='启动本机服务超时，请检查 Python 环境（PATCHBAY_PYTHON）后从托盘重新加载';s.className='status err';}",
                );
            }
        });
    });
}

fn setup_tray(app: &tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let show_item = MenuItem::with_id(app, "tray-show", "显示主窗口", true, None::<&str>)?;
    let reload_item = MenuItem::with_id(app, "tray-reload", "重新加载", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "tray-quit", "退出 Patchbay", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show_item, &reload_item, &quit_item])?;
    let icon = Image::from_bytes(include_bytes!("../icons/icon.png"))?;
    TrayIconBuilder::with_id("patchbay-tray")
        .icon(icon)
        .tooltip("Patchbay — 多智能体协作控制台")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "tray-show" => show_main_window(app),
            "tray-reload" => reload_main_window(app),
            "tray-quit" => {
                if let Some(state) = app.try_state::<ServerState>() {
                    stop_server(state.inner());
                }
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main_window(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

fn boxed_err(message: String) -> Box<dyn std::error::Error> {
    message.into()
}

/// Entry point called from `main.rs`.
pub fn run() {
    let context = tauri::generate_context!();
    let app = tauri::Builder::default()
        .setup(|app| {
            let root = resolve_repo_root().map_err(boxed_err)?;
            let port = free_loopback_port()
                .map_err(|err| boxed_err(format!("无法分配本机回环端口: {err}")))?;
            let child = build_server_command(&root, port)
                .spawn()
                .map_err(|err| {
                    boxed_err(format!(
                        "无法启动 Python 群聊总线（python={}，root={}）: {err}",
                        python_binary(),
                        root.display()
                    ))
                })?;
            app.manage(ServerState {
                child: Mutex::new(Some(child)),
                port,
            });
            if let Err(err) = setup_tray(app) {
                if let Some(state) = app.try_state::<ServerState>() {
                    stop_server(state.inner());
                }
                return Err(err);
            }
            spawn_ready_navigator(app.handle().clone(), port);
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" {
                    // Hide to tray instead of quitting so the background bus keeps running.
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(context)
        .expect("failed to build Patchbay desktop shell");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<ServerState>() {
                stop_server(state.inner());
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    struct TempDir {
        path: PathBuf,
    }

    impl TempDir {
        fn new(tag: &str) -> TempDir {
            let id = COUNTER.fetch_add(1, Ordering::SeqCst);
            let path = std::env::temp_dir().join(format!(
                "patchbay-desktop-{}-{}-{}",
                std::process::id(),
                tag,
                id
            ));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir_all(&path).expect("create temp dir");
            TempDir { path }
        }

        fn write(&self, rel: &str) {
            let target = self.path.join(rel);
            if let Some(parent) = target.parent() {
                std::fs::create_dir_all(parent).expect("create parent");
            }
            std::fs::write(target, b"# fixture\n").expect("write fixture");
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.path);
        }
    }

    #[test]
    fn find_repo_root_locates_hcb_py_from_nested_build_dirs() {
        let repo = TempDir::new("repo");
        repo.write("hcb.py");
        repo.write("native/room_ui.py");
        let nested = repo.path.join("desktop/src-tauri/target/release");
        std::fs::create_dir_all(&nested).expect("nested dir");
        let found = find_repo_root(&nested, 8).expect("repo root");
        assert_eq!(
            std::fs::canonicalize(found).unwrap(),
            std::fs::canonicalize(&repo.path).unwrap()
        );
    }

    #[test]
    fn find_repo_root_requires_hcb_and_room_ui() {
        let partial = TempDir::new("partial");
        partial.write("hcb.py");
        assert!(find_repo_root(&partial.path, 4).is_none());
        assert!(find_hcb_script(&partial.path).is_some());

        let empty = TempDir::new("empty");
        assert!(find_hcb_script(&empty.path).is_none());
        assert!(!is_repo_root(&empty.path));
    }

    #[test]
    fn resolve_repo_root_prefers_env_override_and_validates_it() {
        let env_repo = TempDir::new("envrepo");
        env_repo.write("hcb.py");
        env_repo.write("native/room_ui.py");
        let start = TempDir::new("start");
        let found = resolve_repo_root_from(Some(env_repo.path.clone()), &[start.path.clone()])
            .expect("env root");
        assert_eq!(
            std::fs::canonicalize(found).unwrap(),
            std::fs::canonicalize(&env_repo.path).unwrap()
        );

        let bad = TempDir::new("bad");
        let err = resolve_repo_root_from(Some(bad.path.clone()), &[]).unwrap_err();
        assert!(err.contains("PATCHBAY_ROOT"), "unexpected error: {err}");

        let walk = TempDir::new("walk");
        walk.write("hcb.py");
        walk.write("native/room_ui.py");
        let nested = walk.path.join("desktop/src-tauri");
        std::fs::create_dir_all(&nested).expect("nested dir");
        let found2 = resolve_repo_root_from(None, &[nested]).expect("walk root");
        assert_eq!(
            std::fs::canonicalize(found2).unwrap(),
            std::fs::canonicalize(&walk.path).unwrap()
        );

        let nowhere = TempDir::new("nowhere");
        let err2 = resolve_repo_root_from(None, &[nowhere.path.clone()]).unwrap_err();
        assert!(err2.contains("PATCHBAY_ROOT"), "unexpected error: {err2}");
    }

    #[test]
    fn free_loopback_port_is_nonzero_and_bindable() {
        let port = free_loopback_port().expect("allocate port");
        assert_ne!(port, 0);
        let listener = TcpListener::bind(("127.0.0.1", port)).expect("rebind allocated port");
        assert_eq!(listener.local_addr().unwrap().port(), port);
    }

    #[test]
    fn server_args_point_to_hcb_py_room_ui_without_open() {
        let root = PathBuf::from("patchbay-fixture-root");
        let args: Vec<String> = server_args(&root, 43210)
            .into_iter()
            .map(|arg| arg.to_string_lossy().into_owned())
            .collect();
        assert_eq!(args[0], root.join("hcb.py").to_string_lossy());
        let expected = [
            "room", "ui", "--host", "127.0.0.1", "--port", "43210", "--no-open",
        ]
        .map(String::from);
        assert_eq!(&args[1..], &expected[..]);

        let command = build_server_command(&root, 43210);
        assert_eq!(
            command.get_program(),
            std::ffi::OsStr::new(&python_binary())
        );
        let got: Vec<String> = command
            .get_args()
            .map(|arg| arg.to_string_lossy().into_owned())
            .collect();
        assert_eq!(got, args);
    }

    #[test]
    fn probe_http_ok_reads_loopback_status_line() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).expect("bind fake server");
        let port = listener.local_addr().unwrap().port();
        let handle = std::thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut buf = [0u8; 512];
                let _ = stream.read(&mut buf);
                let _ = stream.write_all(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}",
                );
            }
        });
        assert!(probe_http_ok(port, "/api/rooms", Duration::from_secs(2)));
        handle.join().unwrap();

        let listener2 = TcpListener::bind(("127.0.0.1", 0)).expect("bind second fake server");
        let port2 = listener2.local_addr().unwrap().port();
        let handle2 = std::thread::spawn(move || {
            if let Ok((mut stream, _)) = listener2.accept() {
                let mut buf = [0u8; 512];
                let _ = stream.read(&mut buf);
                let _ = stream.write_all(
                    b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                );
            }
        });
        assert!(!probe_http_ok(port2, "/api/rooms", Duration::from_secs(2)));
        handle2.join().unwrap();
    }

    #[test]
    fn wait_for_http_ready_times_out_when_nothing_listens() {
        let port = free_loopback_port().expect("allocate port");
        let started = Instant::now();
        assert!(!wait_for_http_ready(port, Duration::from_millis(220)));
        assert!(started.elapsed() >= Duration::from_millis(150));
    }

    #[test]
    fn stop_server_kills_and_reaps_child_process() {
        let spawned = Command::new(python_binary())
            .args(["-c", "import time; time.sleep(30)"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn();
        let Ok(child) = spawned else {
            // Python is optional for `cargo test`; skip when unavailable.
            return;
        };
        let state = ServerState {
            child: Mutex::new(Some(child)),
            port: 0,
        };
        let status = stop_server(&state);
        assert!(status.is_some(), "child must be reaped with an exit status");
        assert!(state.child.lock().unwrap().is_none(), "child slot must be cleared");
        assert!(stop_server(&state).is_none(), "second stop must be a no-op");
    }
}
