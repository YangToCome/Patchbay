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

/// Candidate Python binaries in preference order.
///
/// POSIX systems prefer `python3` and fall back to `python`; Windows uses
/// `python` (the `py` launcher is intentionally not assumed).
pub fn python_binary_candidates() -> &'static [&'static str] {
    #[cfg(windows)]
    {
        &["python"]
    }
    #[cfg(not(windows))]
    {
        &["python3", "python"]
    }
}

/// Picks the first Python candidate found on `PATH`; falls back to `python`.
pub fn pick_python_from_path(path_var: Option<&std::ffi::OsStr>) -> String {
    let candidates = python_binary_candidates();
    if let Some(paths) = path_var {
        for candidate in candidates {
            for dir in std::env::split_paths(paths) {
                if dir.join(candidate).is_file() {
                    return (*candidate).to_string();
                }
            }
        }
    }
    "python".to_string()
}

/// Returns the Python interpreter to launch (`PATCHBAY_PYTHON` overrides the probe).
pub fn python_binary() -> String {
    std::env::var("PATCHBAY_PYTHON")
        .ok()
        .map(|value| value.trim().to_string())
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| pick_python_from_path(std::env::var_os("PATH").as_deref()))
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

/// Pure home-directory selection accepting both `USERPROFILE` and `HOME`.
/// Windows prefers `USERPROFILE`; macOS / Linux prefer `HOME`.
pub fn home_dir_from(
    userprofile: Option<OsString>,
    home: Option<OsString>,
) -> Option<PathBuf> {
    #[cfg(windows)]
    let candidates = [userprofile, home];
    #[cfg(not(windows))]
    let candidates = [home, userprofile];
    candidates
        .into_iter()
        .filter_map(|value| value.filter(|v| !v.is_empty()))
        .next()
        .map(PathBuf::from)
}

/// Returns the current user's home directory (`USERPROFILE` / `HOME`).
pub fn home_dir() -> Option<PathBuf> {
    home_dir_from(
        std::env::var_os("USERPROFILE"),
        std::env::var_os("HOME"),
    )
}

/// Directory that holds Patchbay's per-user data (`HCB_HOME` or `~/.hcb`).
pub fn hcb_home_dir() -> Option<PathBuf> {
    if let Some(home) = std::env::var_os("HCB_HOME") {
        if !home.is_empty() {
            return Some(PathBuf::from(home));
        }
    }
    home_dir().map(|home| home.join(".hcb"))
}

/// Path of the shared desktop locator file: `~/.hcb/desktop.json`.
pub fn desktop_config_path() -> Option<PathBuf> {
    hcb_home_dir().map(|dir| dir.join("desktop.json"))
}

/// Reads `repoRoot` from a desktop.json file. Missing/corrupt files yield None.
pub fn read_desktop_repo_root(config_path: &Path) -> Option<PathBuf> {
    let text = std::fs::read_to_string(config_path).ok()?;
    let value: serde_json::Value = serde_json::from_str(&text).ok()?;
    let root = value.get("repoRoot")?.as_str()?.trim();
    if root.is_empty() {
        return None;
    }
    Some(PathBuf::from(root))
}

/// Persists `repoRoot` into desktop.json, preserving any other keys.
pub fn write_desktop_repo_root(config_path: &Path, repo_root: &Path) -> std::io::Result<()> {
    if let Some(parent) = config_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let mut object = std::fs::read_to_string(config_path)
        .ok()
        .and_then(|text| serde_json::from_str::<serde_json::Value>(&text).ok())
        .and_then(|value| value.as_object().cloned())
        .unwrap_or_default();
    object.insert(
        "repoRoot".to_string(),
        serde_json::Value::String(repo_root.to_string_lossy().into_owned()),
    );
    let body = serde_json::to_string_pretty(&serde_json::Value::Object(object))
        .unwrap_or_else(|_| "{}".to_string());
    let tmp = config_path.with_extension("json.tmp");
    std::fs::write(&tmp, format!("{body}\n"))?;
    std::fs::rename(&tmp, config_path)
}

/// Best-effort persistence of the current repo root for installed clients.
pub fn remember_repo_root(repo_root: &Path) {
    if let Some(path) = desktop_config_path() {
        let _ = write_desktop_repo_root(&path, repo_root);
    }
}

/// Pure repo-root resolution: explicit `PATCHBAY_ROOT` wins and must be valid;
/// then `repoRoot` from `~/.hcb/desktop.json`; then ancestors of `starts`.
pub fn resolve_repo_root_with(
    env_root: Option<PathBuf>,
    config_root: Option<PathBuf>,
    starts: &[PathBuf],
) -> Result<PathBuf, String> {
    if let Some(root) = env_root {
        if is_repo_root(&root) {
            return Ok(std::fs::canonicalize(&root).unwrap_or(root));
        }
        return Err(format!(
            "PATCHBAY_ROOT 未指向 Patchbay 仓库（缺少 hcb.py 或 native/room_ui.py）: {}",
            root.display()
        ));
    }
    if let Some(root) = config_root {
        if is_repo_root(&root) {
            return Ok(std::fs::canonicalize(&root).unwrap_or(root));
        }
    }
    for start in starts {
        if let Some(root) = find_repo_root(start, REPO_SEARCH_DEPTH) {
            return Ok(root);
        }
    }
    Err("未能定位 Patchbay 仓库，请设置环境变量 PATCHBAY_ROOT 指向含 hcb.py 的目录，或运行一次 hcb room ui 生成 ~/.hcb/desktop.json".to_string())
}

/// Backwards-compatible helper for tests that do not involve desktop.json.
pub fn resolve_repo_root_from(env_root: Option<PathBuf>, starts: &[PathBuf]) -> Result<PathBuf, String> {
    resolve_repo_root_with(env_root, None, starts)
}

/// Resolves the Patchbay repository from `PATCHBAY_ROOT`, `~/.hcb/desktop.json`
/// (`repoRoot`), the executable directory, or the current working directory.
pub fn resolve_repo_root() -> Result<PathBuf, String> {
    let env_root = std::env::var_os("PATCHBAY_ROOT")
        .filter(|value| !value.is_empty())
        .map(PathBuf::from);
    let config_root = desktop_config_path().and_then(|path| read_desktop_repo_root(&path));
    let mut starts: Vec<PathBuf> = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            starts.push(parent.to_path_buf());
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    resolve_repo_root_with(env_root, config_root, &starts)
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
            remember_repo_root(&root);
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

    fn make_repo(tag: &str) -> TempDir {
        let repo = TempDir::new(tag);
        repo.write("hcb.py");
        repo.write("native/room_ui.py");
        repo
    }

    #[test]
    fn desktop_json_roundtrip_merges_and_heals_corrupt_files() {
        let home = TempDir::new("hcbhome");
        let config = home.path.join("desktop.json");
        assert!(read_desktop_repo_root(&config).is_none());

        let repo = make_repo("jsonrepo");
        write_desktop_repo_root(&config, &repo.path).expect("write desktop.json");
        let loaded = read_desktop_repo_root(&config).expect("read repoRoot");
        assert_eq!(
            std::fs::canonicalize(loaded).unwrap(),
            std::fs::canonicalize(&repo.path).unwrap()
        );

        let raw = std::fs::read_to_string(&config).unwrap();
        let mut value: serde_json::Value = serde_json::from_str(&raw).unwrap();
        value.as_object_mut().unwrap().insert(
            "theme".to_string(),
            serde_json::Value::String("dark".to_string()),
        );
        std::fs::write(&config, serde_json::to_string(&value).unwrap()).unwrap();
        let repo2 = make_repo("jsonrepo2");
        write_desktop_repo_root(&config, &repo2.path).expect("rewrite desktop.json");
        let merged: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&config).unwrap()).unwrap();
        assert_eq!(merged["theme"], "dark");
        assert_eq!(PathBuf::from(merged["repoRoot"].as_str().unwrap()), repo2.path);

        std::fs::write(&config, b"{not json").unwrap();
        assert!(read_desktop_repo_root(&config).is_none());
        write_desktop_repo_root(&config, &repo2.path).expect("heal corrupt file");
        let healed: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&config).unwrap()).unwrap();
        assert_eq!(PathBuf::from(healed["repoRoot"].as_str().unwrap()), repo2.path);
    }

    #[test]
    fn read_desktop_repo_root_rejects_bad_shapes() {
        let dir = TempDir::new("badjson");
        let config = dir.path.join("desktop.json");
        for body in [
            &br#"{"repoRoot": 123}"#[..],
            &br#"{"repoRoot": "   "}"#[..],
            &br#"{"other": "x"}"#[..],
            &b"not json"[..],
        ] {
            std::fs::write(&config, body).unwrap();
            assert!(read_desktop_repo_root(&config).is_none(), "body={:?}", body);
        }
    }

    #[test]
    fn resolve_repo_root_uses_desktop_json_before_upward_probing() {
        let env_repo = make_repo("envrepo");
        let cfg_repo = make_repo("cfgrepo");
        let probe_repo = make_repo("proberepo");
        let nested = probe_repo.path.join("installed/app");
        std::fs::create_dir_all(&nested).unwrap();

        // 1) PATCHBAY_ROOT beats desktop.json and upward probing.
        let found = resolve_repo_root_with(
            Some(env_repo.path.clone()),
            Some(cfg_repo.path.clone()),
            &[nested.clone()],
        )
        .unwrap();
        assert_eq!(
            std::fs::canonicalize(found).unwrap(),
            std::fs::canonicalize(&env_repo.path).unwrap()
        );
        // 2) desktop.json repoRoot beats upward probing.
        let found2 = resolve_repo_root_with(None, Some(cfg_repo.path.clone()), &[nested.clone()])
            .unwrap();
        assert_eq!(
            std::fs::canonicalize(found2).unwrap(),
            std::fs::canonicalize(&cfg_repo.path).unwrap()
        );
        // 3) Stale desktop.json path falls through to upward probing.
        let stale = TempDir::new("stale");
        let found3 = resolve_repo_root_with(None, Some(stale.path.clone()), &[nested.clone()])
            .unwrap();
        assert_eq!(
            std::fs::canonicalize(found3).unwrap(),
            std::fs::canonicalize(&probe_repo.path).unwrap()
        );
        // 4) End-to-end: write desktop.json, read it back, resolve from it only.
        let home = TempDir::new("home");
        let config = home.path.join("desktop.json");
        write_desktop_repo_root(&config, &cfg_repo.path).unwrap();
        let config_root = read_desktop_repo_root(&config);
        let found4 = resolve_repo_root_with(None, config_root, &[]).unwrap();
        assert_eq!(
            std::fs::canonicalize(found4).unwrap(),
            std::fs::canonicalize(&cfg_repo.path).unwrap()
        );
    }
    #[test]
    fn pick_python_from_path_uses_first_candidate_and_falls_back_to_python() {
        let dir = TempDir::new("pythoncandidates");
        let first = python_binary_candidates()[0];
        std::fs::write(dir.path.join(first), b"# fixture\n").expect("write candidate");
        let path = OsString::from(dir.path.as_os_str());
        assert_eq!(pick_python_from_path(Some(path.as_os_str())), first);
        assert_eq!(pick_python_from_path(None), "python");
        let empty = TempDir::new("emptypath");
        let empty_path = OsString::from(empty.path.as_os_str());
        assert_eq!(pick_python_from_path(Some(empty_path.as_os_str())), "python");
    }

    #[cfg(not(windows))]
    #[test]
    fn pick_python_from_path_prefers_python3_even_when_python_is_earlier() {
        let first = TempDir::new("pythononly");
        let second = TempDir::new("python3only");
        std::fs::write(first.path.join("python"), b"# fixture\n").expect("write python");
        std::fs::write(second.path.join("python3"), b"# fixture\n").expect("write python3");
        let mut joined = first.path.clone().into_os_string();
        joined.push(":");
        joined.push(second.path.as_os_str());
        assert_eq!(pick_python_from_path(Some(joined.as_os_str())), "python3");
    }

    #[test]
    fn home_dir_from_accepts_userprofile_and_home() {
        let from_home_only = home_dir_from(None, Some(OsString::from("/home/tester")));
        let from_profile_only =
            home_dir_from(Some(OsString::from("C:\\Users\\tester")), None);
        #[cfg(windows)]
        {
            assert_eq!(
                home_dir_from(
                    Some(OsString::from("C:\\Users\\tester")),
                    Some(OsString::from("/home/other"))
                ),
                Some(PathBuf::from("C:\\Users\\tester"))
            );
            assert_eq!(
                from_home_only,
                Some(PathBuf::from("/home/tester"))
            );
            assert_eq!(
                from_profile_only,
                Some(PathBuf::from("C:\\Users\\tester"))
            );
        }
        #[cfg(not(windows))]
        {
            assert_eq!(
                home_dir_from(
                    Some(OsString::from("C:\\Users\\tester")),
                    Some(OsString::from("/home/tester"))
                ),
                Some(PathBuf::from("/home/tester"))
            );
            assert_eq!(
                home_dir_from(Some(OsString::from("C:\\Users\\tester")), None),
                Some(PathBuf::from("C:\\Users\\tester"))
            );
            assert_eq!(
                home_dir_from(None, None),
                None
            );
        }
    }

}
