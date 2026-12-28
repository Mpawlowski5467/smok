#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod attention;

use std::{
    collections::HashMap,
    io::{BufRead, BufReader, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicUsize, Ordering},
        Arc, Mutex,
    },
    time::{Duration, Instant},
};
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    webview::{DownloadEvent, NewWindowResponse},
    Manager, WebviewBuilder, WebviewUrl, WindowBuilder,
};

type Server = Arc<Mutex<Option<Child>>>;
type Reply = Arc<Mutex<ChildStdin>>;

#[derive(Clone)]
struct Workspace {
    label: String,
    title: String,
    server: Server,
}

struct Host {
    workspaces: Mutex<HashMap<String, Workspace>>,
    active: Mutex<Option<String>>,
    waiting: Mutex<attention::Waiting>,
    launching: Mutex<()>,
    quitting: Mutex<()>,
    stopping: AtomicBool,
    next: AtomicUsize,
    options: Vec<String>,
}

type SharedHost = Arc<Host>;

// Stopping waits this long in total, across every project server, before it
// force-kills whatever is left.
const STOP_GRACE: Duration = Duration::from_secs(3);
const STOP_POLL: Duration = Duration::from_millis(25);

// Each sidecar leads its own process group (see launch_workspace), so one signal
// reaches the server together with the processes it started in that group.
#[cfg(unix)]
fn signal_group(child: &mut Child, signal: libc::c_int) {
    let id = child.id() as libc::pid_t;
    // A group id stays valid while any member is alive, even once its leader has
    // been reaped.
    let delivered = id > 1 && unsafe { libc::killpg(id, signal) } == 0;
    // No such group: signal the process alone, and only while it is unreaped so
    // the id cannot belong to anything else.
    if !delivered && matches!(child.try_wait(), Ok(None)) {
        unsafe {
            libc::kill(id, signal);
        }
    }
}

// Finished means the server has exited and, on Unix, its group is empty.
fn finished(child: &mut Child) -> bool {
    if matches!(child.try_wait(), Ok(None)) {
        return false;
    }
    #[cfg(unix)]
    {
        let id = child.id() as libc::pid_t;
        if id > 1 && unsafe { libc::killpg(id, 0) } == 0 {
            return false;
        }
    }
    true
}

// Ask every server to exit, share one grace period between them, then force-kill
// the groups that remain. Blocks the caller for at most about STOP_GRACE.
fn stop_children(mut children: Vec<Child>) {
    for child in &mut children {
        #[cfg(unix)]
        signal_group(child, libc::SIGTERM);
        #[cfg(not(unix))]
        let _ = child.kill();
    }
    let deadline = Instant::now() + STOP_GRACE;
    loop {
        children.retain_mut(|child| !finished(child));
        if children.is_empty() || Instant::now() >= deadline {
            break;
        }
        std::thread::sleep(STOP_POLL);
    }
    for mut child in children {
        #[cfg(unix)]
        signal_group(&mut child, libc::SIGKILL);
        #[cfg(not(unix))]
        let _ = child.kill();
        // Reap off-thread: a killed process is collected at once, and one that
        // cannot be collected must not hold up the caller.
        std::thread::spawn(move || {
            let _ = child.wait();
        });
    }
}

fn stop(server: &Server) {
    // Release the lock before waiting so the watcher thread is not held up.
    let child = server.lock().unwrap().take();
    if let Some(child) = child {
        stop_children(vec![child]);
    }
}

fn stop_all(host: &SharedHost) {
    // One shutdown at a time. A second caller, such as the exit event arriving
    // while Quit is still stopping servers, waits for the first and then finds
    // nothing left to stop.
    let _quitting = host
        .quitting
        .lock()
        .unwrap_or_else(|error| error.into_inner());
    // Include sidecars that are still starting. Never wait for the launch lock
    // here: the launcher may be waiting on the native main thread we're on.
    let workspaces: Vec<_> = {
        let mut entries = host.workspaces.lock().unwrap();
        host.stopping.store(true, Ordering::Release);
        entries.drain().map(|(_, value)| value).collect()
    };
    let children = workspaces
        .into_iter()
        .filter_map(|workspace| workspace.server.lock().unwrap().take())
        .collect();
    stop_children(children);
}

// Quit from the tray menu: hide the window at once and stop the servers off the
// main thread, so the UI never waits for them. The exit event that follows finds
// nothing left to stop.
fn quit_app(app: &tauri::AppHandle, host: &SharedHost) {
    if let Some(window) = app.get_window("main") {
        let _ = window.hide();
    }
    let app = app.clone();
    let host = host.clone();
    std::thread::spawn(move || {
        stop_all(&host);
        app.exit(0);
    });
}

// Native UI calls stay on the main thread. Every project retains its own webview
// and loopback origin, so switching preserves drafts, scroll and running work.
fn activate_workspace(
    app: &tauri::AppHandle,
    host: &SharedHost,
    workspace: &Workspace,
) -> Result<(), String> {
    let window = app.get_window("main").ok_or("Smok window is unavailable")?;
    let webview = app
        .get_webview(&workspace.label)
        .ok_or("Project view is unavailable")?;
    webview.show().map_err(|error| error.to_string())?;
    for other in window.webviews() {
        if other.label() != workspace.label {
            let _ = other.hide();
        }
    }
    *host.active.lock().unwrap() = Some(workspace.label.clone());
    let _ = window.set_title(&workspace.title);
    let _ = window.show();
    let _ = window.unminimize();
    let _ = window.set_focus();
    let _ = webview.set_focus();
    Ok(())
}

fn show_current(app: &tauri::AppHandle, host: &SharedHost, projects: bool) {
    let active = host.active.lock().unwrap().clone();
    if let Some(webview) = active.as_ref().and_then(|label| app.get_webview(label)) {
        if let Some(window) = app.get_window("main") {
            let _ = window.show();
            let _ = window.unminimize();
            let _ = window.set_focus();
        }
        let _ = webview.set_focus();
        if projects {
            let _ = webview.eval("window.dispatchEvent(new Event('smok:open-projects'))");
        }
    } else {
        open_hub(app, host);
    }
}

fn reply(stream: &Reply, id: &str, result: Result<serde_json::Value, String>) {
    let value = match result {
        Ok(value) => serde_json::json!({"id": id, "result": value}),
        Err(error) => serde_json::json!({"id": id, "error": error}),
    };
    let mut stream = stream.lock().unwrap();
    let _ = serde_json::to_writer(&mut *stream, &value);
    let _ = stream.write_all(b"\n");
    let _ = stream.flush();
}

fn show_failure(app: &tauri::AppHandle, host: &SharedHost, title: &str, message: String) {
    // A launch interrupted by quitting is not a failure worth a dialog.
    if host.stopping.load(Ordering::Acquire) {
        return;
    }
    let title = title.to_string();
    let _ = app.run_on_main_thread(move || {
        let dialog = rfd::AsyncMessageDialog::new()
            .set_title(title)
            .set_description(message)
            .set_level(rfd::MessageLevel::Error)
            .show();
        tauri::async_runtime::spawn(async move {
            dialog.await;
        });
    });
}

fn host_event(
    app: tauri::AppHandle,
    host: SharedHost,
    label: String,
    stream: Reply,
    value: serde_json::Value,
) {
    let Some(id) = value["id"]
        .as_str()
        .filter(|id| id.len() <= 64)
        .map(str::to_owned)
    else {
        return;
    };
    match value["event"].as_str() {
        Some("open_project") => {
            let Some(path) = value["workspace"]
                .as_str()
                .filter(|path| path.len() <= 4096)
                .map(PathBuf::from)
            else {
                reply(&stream, &id, Err("Choose a valid project folder.".into()));
                return;
            };
            std::thread::spawn(move || {
                let result = launch_workspace(&app, &host, Some(path))
                    .map(|_| serde_json::json!({"opened": true, "mode": "current"}));
                reply(&stream, &id, result);
            });
        }
        Some("choose_directory") => {
            let title = if value["purpose"] == "parent" {
                "Choose where to create your project"
            } else {
                "Open a project folder"
            };
            let handle = app.clone();
            let _ = app.run_on_main_thread(move || {
                let mut dialog = rfd::AsyncFileDialog::new().set_title(title);
                if let Some(window) = handle.get_window("main") {
                    dialog = dialog.set_parent(&window);
                }
                tauri::async_runtime::spawn(async move {
                    let selected = dialog
                        .pick_folder()
                        .await
                        .map(|file| file.path().to_string_lossy().to_string());
                    reply(&stream, &id, Ok(serde_json::json!({"path": selected})));
                });
            });
        }
        // News, so there is nothing to reply.
        Some("attention") => {
            attention::update(&app, &host, &label, attention::requests(&value));
        }
        _ => reply(&stream, &id, Err("Unsupported desktop action.".into())),
    }
}

fn watch_server(app: tauri::AppHandle, host: SharedHost, key: String, workspace: Workspace) {
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_millis(500));
        {
            let mut guard = workspace.server.lock().unwrap();
            let Some(child) = guard.as_mut() else {
                return;
            };
            if child.try_wait().ok().flatten().is_none() {
                continue;
            }
            guard.take();
        }
        if host.stopping.load(Ordering::Acquire) {
            return;
        }
        host.workspaces.lock().unwrap().remove(&key);
        let handle = app.clone();
        let _ = app.run_on_main_thread(move || {
            let Some(window) = handle.get_window("main") else { return; };
            let _ = window.show();
            let _ = window.set_focus();
            let dialog = rfd::AsyncMessageDialog::new().set_parent(&window)
                .set_title(format!("{} stopped", workspace.title))
                .set_description("Its local server stopped. Your other projects are still running. Saved conversations and completed changes remain on disk; review interrupted work before continuing.")
                .set_level(rfd::MessageLevel::Error)
                .set_buttons(rfd::MessageButtons::OkCancelCustom("Reopen project".into(), "Dismiss".into())).show();
            tauri::async_runtime::spawn(async move {
                let choice = dialog.await;
                if host.stopping.load(Ordering::Acquire) { return; }
                let active = {
                    let mut active = host.active.lock().unwrap();
                    if active.as_deref() == Some(&workspace.label) {
                        active.take();
                        true
                    } else {
                        false
                    }
                };
                if let Some(view) = handle.get_webview(&workspace.label) {
                    let _ = view.close();
                }
                if choice == rfd::MessageDialogResult::Ok || choice == rfd::MessageDialogResult::Custom("Reopen project".into()) {
                    std::thread::spawn(move || {
                        let path = if key == "hub" { None } else { Some(PathBuf::from(key)) };
                        if let Err(error) = launch_workspace(&handle, &host, path) {
                            show_failure(&handle, &host, "Smok could not reopen this project", error);
                            if active { open_hub(&handle, &host); }
                        }
                    });
                } else if active {
                    open_hub(&handle, &host);
                }
            });
        });
        return;
    });
}

/// Hand a link to another site to the system browser. This window only ever shows Smok.
fn open_outside(url: &tauri::Url) {
    if !matches!(url.scheme(), "http" | "https") {
        return;
    }
    let mut command = if cfg!(target_os = "macos") {
        Command::new("open")
    } else if cfg!(target_os = "windows") {
        let mut command = Command::new("rundll32");
        command.arg("url.dll,FileProtocolHandler");
        command
    } else {
        Command::new("xdg-open")
    };
    command.arg(url.as_str());
    std::thread::spawn(move || {
        if let Err(error) = command.status() {
            eprintln!("Could not open a link: {error}");
        }
    });
}

fn launch_workspace(
    app: &tauri::AppHandle,
    host: &SharedHost,
    workspace: Option<PathBuf>,
) -> Result<(), String> {
    // Serialize only startup, so two open requests cannot create duplicate servers.
    let _launch = host
        .launching
        .lock()
        .map_err(|_| "Project launcher unavailable")?;
    if host.stopping.load(Ordering::Acquire) {
        return Err("Smok is shutting down.".into());
    }
    let workspace = workspace
        .map(|path| {
            path.canonicalize()
                .map_err(|_| "This project folder is unavailable.".to_string())
        })
        .transpose()?;
    if workspace.as_ref().is_some_and(|path| !path.is_dir()) {
        return Err("Choose a project folder.".into());
    }
    let key = workspace
        .as_ref()
        .map(|path| path.to_string_lossy().to_string())
        .unwrap_or_else(|| "hub".into());
    let existing = host.workspaces.lock().unwrap().get(&key).cloned();
    if let Some(existing) = existing {
        if app.get_webview(&existing.label).is_some() {
            let handle = app.clone();
            let show_host = host.clone();
            let (sender, receiver) = std::sync::mpsc::channel();
            app.run_on_main_thread(move || {
                let _ = sender.send(activate_workspace(&handle, &show_host, &existing));
            })
            .map_err(|error| error.to_string())?;
            return receiver
                .recv_timeout(Duration::from_secs(15))
                .map_err(|_| "Project switch timed out".to_string())?;
        }
    }
    let index = host.next.fetch_add(1, Ordering::Relaxed);
    let label = format!("project-{index}");
    let title = workspace
        .as_ref()
        .map(|path| {
            format!(
                "Smok · {}",
                path.file_name().unwrap_or_default().to_string_lossy()
            )
        })
        .unwrap_or_else(|| "Smok · Projects".into());
    let executable = std::env::current_exe()
        .map_err(|error| error.to_string())?
        .parent()
        .ok_or("Missing executable directory")?
        .join("smok-server");
    let executable = if executable.is_file() {
        executable
    } else {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(format!(
            "binaries/smok-server-{}",
            env!("TAURI_ENV_TARGET_TRIPLE")
        ))
    };
    let inherited = std::env::var_os("PATH").unwrap_or_default();
    let mut paths: Vec<_> = std::env::split_paths(&inherited).collect();
    for directory in ["/opt/homebrew/bin", "/usr/local/bin"] {
        let path = PathBuf::from(directory);
        if path.is_dir() && !paths.contains(&path) {
            paths.push(path);
        }
    }
    let mut command = Command::new(executable);
    command
        .args(["--native", "--port", "0", "--parent-pid"])
        .arg(std::process::id().to_string())
        .args(&host.options)
        .env(
            "PATH",
            std::env::join_paths(paths).map_err(|error| error.to_string())?,
        )
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());
    if let Some(path) = &workspace {
        command.arg("--workspace").arg(path);
    }
    // Lead a new process group, so stopping can signal the server together with
    // the processes it starts in that group.
    #[cfg(unix)]
    std::os::unix::process::CommandExt::process_group(&mut command, 0);
    let mut child = command.spawn().map_err(|error| error.to_string())?;
    let stdout = child.stdout.take().ok_or("Server did not provide stdout")?;
    let stdin = Arc::new(Mutex::new(
        child.stdin.take().ok_or("Server did not provide stdin")?,
    ));
    let server: Server = Arc::new(Mutex::new(Some(child)));
    let entry = Workspace {
        label: label.clone(),
        title,
        server: server.clone(),
    };
    {
        let mut entries = host.workspaces.lock().unwrap();
        if host.stopping.load(Ordering::Acquire) {
            drop(entries);
            stop(&server);
            return Err("Smok is shutting down.".into());
        }
        entries.insert(key.clone(), entry.clone());
    }
    let (sender, receiver) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut reader = BufReader::new(stdout);
        let mut line = String::new();
        let result = reader.read_line(&mut line).map(|_| (line, reader));
        let _ = sender.send(result);
    });
    let start = (|| {
        let (line, reader) = receiver
            .recv_timeout(Duration::from_secs(30))
            .map_err(|_| "Project server startup timed out".to_string())?
            .map_err(|error| error.to_string())?;
        if line.len() > 16384 {
            return Err("Invalid server handshake".into());
        }
        let data: serde_json::Value =
            serde_json::from_str(&line).map_err(|_| "Invalid server handshake")?;
        let url: tauri::Url = data["url"]
            .as_str()
            .ok_or("Invalid server handshake")?
            .parse()
            .map_err(|_| "Invalid server address")?;
        if url.scheme() != "http" || url.host_str() != Some("127.0.0.1") || url.port().is_none() {
            return Err("Server must run on loopback".into());
        }
        let origin = url.origin();
        let build_entry = entry.clone();
        let handle = app.clone();
        let build_host = host.clone();
        let (sender, receiver) = std::sync::mpsc::channel();
        app.run_on_main_thread(move || {
            let result = (|| {
                if build_host.stopping.load(Ordering::Acquire) {
                    return Err("Smok is shutting down.".into());
                }
                let window = handle
                    .get_window("main")
                    .ok_or("Smok window is unavailable")?;
                let size = window.inner_size().map_err(|error| error.to_string())?;
                let view = window
                    .add_child(
                        WebviewBuilder::new(&build_entry.label, WebviewUrl::External(url))
                            .auto_resize()
                            .on_navigation(move |target| {
                                let own = target.origin() == origin;
                                if !own {
                                    open_outside(target);
                                }
                                own
                            })
                            // macOS asks above also for a link to a new window; others only here.
                            .on_new_window(|target, _| {
                                open_outside(&target);
                                NewWindowResponse::Deny
                            })
                            // Files the page makes itself go to the Downloads folder. The name
                            // is already set then, and it never belongs to an existing file.
                            .on_download(|_, event| match event {
                                DownloadEvent::Requested { url, .. } => url.scheme() == "blob",
                                _ => true,
                            }),
                        tauri::LogicalPosition::new(0.0, 0.0),
                        size,
                    )
                    .map_err(|error| error.to_string())?;
                if let Err(error) = activate_workspace(&handle, &build_host, &build_entry) {
                    let _ = view.close();
                    return Err(error);
                }
                Ok(())
            })();
            let _ = sender.send(result);
        })
        .map_err(|error| error.to_string())?;
        receiver
            .recv_timeout(Duration::from_secs(15))
            .map_err(|_| "Project view startup timed out")??;
        Ok(reader)
    })();
    let reader = match start {
        Ok(reader) => reader,
        Err(error) => {
            host.workspaces.lock().unwrap().remove(&key);
            stop(&server);
            return Err(error);
        }
    };
    let handle = app.clone();
    let bridge_host = host.clone();
    std::thread::spawn(move || {
        for line in reader.lines().map_while(Result::ok) {
            if line.len() > 16384 {
                continue;
            }
            if let Ok(value) = serde_json::from_str::<serde_json::Value>(&line) {
                host_event(
                    handle.clone(),
                    bridge_host.clone(),
                    label.clone(),
                    stdin.clone(),
                    value,
                );
            }
        }
        // The server ended, and with it whatever waited for an answer.
        attention::update(&handle, &bridge_host, &label, Vec::new());
    });
    watch_server(app.clone(), host.clone(), key, entry);
    Ok(())
}

fn open_hub(app: &tauri::AppHandle, host: &SharedHost) {
    let app = app.clone();
    let host = host.clone();
    std::thread::spawn(move || {
        if let Err(error) = launch_workspace(&app, &host, None) {
            show_failure(&app, &host, "Smok could not open Projects", error);
        }
    });
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let workspace = args
        .iter()
        .position(|arg| arg == "--workspace")
        .and_then(|index| args.get(index + 1))
        .map(PathBuf::from);
    let mut options = Vec::new();
    for flag in ["--model", "--config", "--base-url"] {
        if let Some(value) = args
            .iter()
            .position(|arg| arg == flag)
            .and_then(|index| args.get(index + 1))
        {
            options.extend([flag.to_string(), value.clone()]);
        }
    }
    let host = Arc::new(Host {
        workspaces: Mutex::new(HashMap::new()),
        active: Mutex::new(None),
        waiting: Mutex::new(HashMap::new()),
        launching: Mutex::new(()),
        quitting: Mutex::new(()),
        stopping: AtomicBool::new(false),
        next: AtomicUsize::new(0),
        options,
    });
    let setup_host = host.clone();
    let result = tauri::Builder::default()
        .setup(move |app| {
            let window = WindowBuilder::new(app, "main")
                .title("Smok")
                .inner_size(1440.0, 960.0)
                .min_inner_size(800.0, 600.0)
                .visible(false)
                .build()?;
            let close_window = window.clone();
            window.on_window_event(move |event| {
                if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    let _ = close_window.hide();
                }
            });
            let show = MenuItem::with_id(app, "show", "Show Smok", true, None::<&str>)?;
            let projects = MenuItem::with_id(app, "projects", "Projects", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit Smok", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &projects, &quit])?;
            let menu_host = setup_host.clone();
            TrayIconBuilder::new()
                .icon(app.default_window_icon().ok_or("Missing app icon")?.clone())
                .tooltip("Smok · Coding companion")
                .menu(&menu)
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "show" => show_current(app, &menu_host, false),
                    "projects" => show_current(app, &menu_host, true),
                    "quit" => quit_app(app, &menu_host),
                    _ => {}
                })
                .build(app)?;
            attention::prepare(app.handle(), &setup_host);
            let handle = app.handle().clone();
            let launch_host = setup_host.clone();
            std::thread::spawn(move || {
                if let Err(error) = launch_workspace(&handle, &launch_host, workspace) {
                    show_failure(&handle, &launch_host, "Smok could not start", error);
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!());
    match result {
        Ok(app) => {
            let event_host = host.clone();
            app.run(move |handle, event| {
                #[cfg(target_os = "macos")]
                if matches!(event, tauri::RunEvent::Reopen { .. }) {
                    show_current(handle, &event_host, false);
                }
                if matches!(event, tauri::RunEvent::Exit) {
                    stop_all(&event_host);
                }
            });
        }
        Err(error) => {
            stop_all(&host);
            rfd::MessageDialog::new()
                .set_title("Smok could not start")
                .set_description(error.to_string())
                .set_level(rfd::MessageLevel::Error)
                .show();
        }
    }
    stop_all(&host);
}
