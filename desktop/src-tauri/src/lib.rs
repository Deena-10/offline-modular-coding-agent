use std::collections::BTreeMap;
use std::env;
use std::ffi::c_void;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::ptr;
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use rand::rngs::OsRng;
use rand::RngCore;
use serde::Serialize;
use tauri::{Manager, RunEvent, WindowEvent};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

#[cfg(target_os = "windows")]
use std::os::windows::io::AsRawHandle;
#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[cfg(target_os = "windows")]
mod win_job {
    use super::*;

    type Handle = *mut c_void;
    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: u32 = 9;
    const JOB_OBJECT_LIMIT_ACTIVE_PROCESS: u32 = 0x0000_0008;
    const JOB_OBJECT_LIMIT_PROCESS_MEMORY: u32 = 0x0000_0100;
    const JOB_OBJECT_LIMIT_JOB_MEMORY: u32 = 0x0000_0200;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x0000_2000;

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    pub struct JobObjectBasicLimitInformation {
        pub per_process_user_time_limit: i64,
        pub per_job_user_time_limit: i64,
        pub limit_flags: u32,
        pub minimum_working_set_size: usize,
        pub maximum_working_set_size: usize,
        pub active_process_limit: u32,
        pub affinity: usize,
        pub priority_class: u32,
        pub scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    pub struct IoCounters {
        pub read_operation_count: u64,
        pub write_operation_count: u64,
        pub other_operation_count: u64,
        pub read_transfer_count: u64,
        pub write_transfer_count: u64,
        pub other_transfer_count: u64,
    }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    pub struct JobObjectExtendedLimitInformation {
        pub basic_limit_information: JobObjectBasicLimitInformation,
        pub io_info: IoCounters,
        pub process_memory_limit: usize,
        pub job_memory_limit: usize,
        pub peak_process_memory_used: usize,
        pub peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(lp_job_attributes: *const c_void, lp_name: *const u16) -> Handle;
        fn SetInformationJobObject(
            h_job: Handle,
            job_object_information_class: u32,
            lp_job_object_information: *const c_void,
            cb_job_object_information_length: u32,
        ) -> i32;
        fn AssignProcessToJobObject(h_job: Handle, h_process: Handle) -> i32;
        fn CloseHandle(h_object: Handle) -> i32;
    }

    pub struct JobObject {
        handle: Handle,
    }

    // Raw Win32 HANDLE guarded by BackendProcess lifecycle and closed once on Drop.
    unsafe impl Send for JobObject {}
    unsafe impl Sync for JobObject {}

    impl JobObject {
        pub fn new_limited(
            active_process_limit: u32,
            process_memory_bytes: usize,
            job_memory_bytes: usize,
        ) -> Result<Self, String> {
            unsafe {
                let handle = CreateJobObjectW(ptr::null(), ptr::null());
                if handle.is_null() {
                    return Err(format!(
                        "CreateJobObjectW failed: {}",
                        std::io::Error::last_os_error()
                    ));
                }
                let mut info = JobObjectExtendedLimitInformation::default();
                info.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                    | JOB_OBJECT_LIMIT_PROCESS_MEMORY
                    | JOB_OBJECT_LIMIT_JOB_MEMORY;
                info.basic_limit_information.active_process_limit = active_process_limit;
                info.process_memory_limit = process_memory_bytes;
                info.job_memory_limit = job_memory_bytes;

                let ok = SetInformationJobObject(
                    handle,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    (&info as *const JobObjectExtendedLimitInformation).cast::<c_void>(),
                    std::mem::size_of::<JobObjectExtendedLimitInformation>() as u32,
                );
                if ok == 0 {
                    let err = std::io::Error::last_os_error();
                    let _ = CloseHandle(handle);
                    return Err(format!("SetInformationJobObject failed: {err}"));
                }
                Ok(Self { handle })
            }
        }

        pub fn assign_child(&self, child: &Child) -> Result<(), String> {
            unsafe {
                let proc_handle = child.as_raw_handle() as Handle;
                let ok = AssignProcessToJobObject(self.handle, proc_handle);
                if ok == 0 {
                    return Err(format!(
                        "AssignProcessToJobObject failed: {}",
                        std::io::Error::last_os_error()
                    ));
                }
                Ok(())
            }
        }
    }

    impl Drop for JobObject {
        fn drop(&mut self) {
            if !self.handle.is_null() {
                unsafe {
                    let _ = CloseHandle(self.handle);
                }
                self.handle = ptr::null_mut();
            }
        }
    }
}

pub fn build_backend_env_allowlist(
    parent_env: &BTreeMap<String, String>,
    repo_root: Option<&Path>,
    token: &str,
) -> Result<BTreeMap<String, String>, String> {
    let mut env_out = BTreeMap::new();
    for (k, v) in parent_env {
        if k.eq_ignore_ascii_case("PATH") {
            env_out.insert("PATH".to_string(), v.clone());
        } else if k.eq_ignore_ascii_case("SYSTEMROOT") {
            env_out.insert("SystemRoot".to_string(), v.clone());
        }
    }

    let runtime_tmp = if let Some(repo) = repo_root {
        repo.join(".test_workspaces").join("runtime_tmp")
    } else {
        env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|d| d.join("runtime_tmp")))
            .ok_or_else(|| "Unable to determine project runtime TEMP folder.".to_string())?
    };
    fs::create_dir_all(&runtime_tmp)
        .map_err(|e| format!("Failed creating runtime_tmp {}: {e}", runtime_tmp.display()))?;
    let tmp_str = strip_windows_verbatim(&runtime_tmp).to_string_lossy().into_owned();
    env_out.insert("TEMP".to_string(), tmp_str.clone());
    env_out.insert("TMP".to_string(), tmp_str);
    env_out.insert("LOCALCODE_UI_TOKEN".to_string(), token.to_string());
    env_out.insert("LOCALCODE_DESKTOP_MODE".to_string(), "1".to_string());
    env_out.insert("PYTHONUNBUFFERED".to_string(), "1".to_string());
    Ok(env_out)
}

#[derive(Serialize)]
pub struct BackendHttpResponse {
    pub status: u16,
    pub body: String,
}

struct BackendProcess {
    port: u16,
    token: String,
    child: Mutex<Option<Child>>,
    #[cfg(target_os = "windows")]
    _job: Mutex<Option<win_job::JobObject>>,
}

impl BackendProcess {
    fn spawn() -> Result<Self, String> {
        let token = generate_hex_token();
        let repo_root = find_repo_root();
        let python_exe = env::var_os("LOCALCODE_PYTHON")
            .map(PathBuf::from)
            .filter(|p| p.is_file())
            .or_else(|| {
                repo_root
                    .as_ref()
                    .map(|r| r.join(".venv").join("Scripts").join("python.exe"))
                    .filter(|p| p.is_file())
            })
            .or_else(|| {
                env::current_exe().ok().and_then(|exe| {
                    exe.ancestors()
                        .map(|a| a.join(".venv").join("Scripts").join("python.exe"))
                        .find(|p| p.is_file())
                })
            })
            .unwrap_or_else(|| PathBuf::from("python"));

        let parent_env: BTreeMap<String, String> = env::vars().collect();
        let allowlisted_env =
            build_backend_env_allowlist(&parent_env, repo_root.as_deref(), &token)?;

        #[cfg(target_os = "windows")]
        let job = win_job::JobObject::new_limited(
            16,                     // max active child processes inside job
            1024 * 1024 * 1024,     // 1 GiB per-process cap
            2 * 1024 * 1024 * 1024, // 2 GiB total job memory cap
        )?;

        let mut cmd = Command::new(&python_exe);
        cmd.env_clear()
            .envs(allowlisted_env)
            .args(["-m", "localcode.cli", "ui", "--desktop", "--port", "0"])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        #[cfg(target_os = "windows")]
        {
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Failed to start Python backend ({}): {e}", python_exe.display()))?;

        #[cfg(target_os = "windows")]
        if let Err(err) = job.assign_child(&child) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(err);
        }

        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "Failed to capture backend stdout".to_string())?;
        let stderr = child.stderr.take();

        if let Some(err_stream) = stderr {
            thread::spawn(move || {
                let reader = BufReader::new(err_stream);
                for line in reader.lines().map_while(Result::ok) {
                    eprintln!("[localcode-backend] {line}");
                }
            });
        }

        let (tx, rx) = mpsc::channel::<Result<u16, String>>();
        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            let mut announced = false;
            for line in reader.lines().map_while(Result::ok) {
                if !announced {
                    if let Some(url) = line.strip_prefix("LOCALCODE_UI_URL=") {
                        if let Some(port_str) = url.trim().rsplit(':').next() {
                            if let Ok(port) = port_str.parse::<u16>() {
                                let _ = tx.send(Ok(port));
                                announced = true;
                                continue;
                            }
                        }
                    }
                }
            }
            if !announced {
                let _ = tx.send(Err(
                    "Python backend exited before announcing LOCALCODE_UI_URL.".to_string(),
                ));
            }
        });

        let port = match rx.recv_timeout(Duration::from_secs(15)) {
            Ok(Ok(p)) => p,
            Ok(Err(msg)) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(msg);
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("Timed out waiting 15s for Python backend startup.".to_string());
            }
        };

        // Startup self-check: wait for /api/health before showing the window.
        let health_deadline = Instant::now() + Duration::from_secs(12);
        let mut health_ok = false;
        let mut last_health_err = String::new();
        while Instant::now() < health_deadline {
            match loopback_http_request(port, &token, "GET", "/api/health?probe=false", None) {
                Ok(resp) if resp.status == 200 => {
                    health_ok = true;
                    break;
                }
                Ok(resp) => {
                    last_health_err = format!("HTTP {}: {}", resp.status, resp.body);
                }
                Err(err) => {
                    last_health_err = err;
                }
            }
            thread::sleep(Duration::from_millis(100));
        }
        if !health_ok {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!(
                "Backend startup self-check (/api/health) failed: {last_health_err}"
            ));
        }

        Ok(Self {
            port,
            token,
            child: Mutex::new(Some(child)),
            #[cfg(target_os = "windows")]
            _job: Mutex::new(Some(job)),
        })
    }

    fn request(
        &self,
        method: &str,
        path: &str,
        body: Option<&str>,
    ) -> Result<BackendHttpResponse, String> {
        loopback_http_request(self.port, &self.token, method, path, body)
    }

    fn is_job_running(&self) -> bool {
        if let Ok(resp) = self.request("GET", "/api/job", None) {
            if resp.status == 200 {
                if let Ok(val) = serde_json::from_str::<serde_json::Value>(&resp.body) {
                    return val.get("running").and_then(|v| v.as_bool()).unwrap_or(false);
                }
            }
        }
        false
    }

    fn stop_job_and_wait(&self, max_wait: Duration) {
        let _ = self.request("POST", "/api/run/stop", Some("{}"));
        let deadline = Instant::now() + max_wait;
        while Instant::now() < deadline {
            if !self.is_job_running() {
                break;
            }
            thread::sleep(Duration::from_millis(120));
        }
    }

    fn shutdown(&self) {
        let _ = self.request("POST", "/api/grant/revoke", Some("{}"));
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
        #[cfg(target_os = "windows")]
        if let Ok(mut job_guard) = self._job.lock() {
            // Closing kill-on-close JobObject guarantees any lingering descendants terminate too.
            let _ = job_guard.take();
        }
    }
}

impl Drop for BackendProcess {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn generate_hex_token() -> String {
    let mut bytes = [0u8; 32];
    OsRng.fill_bytes(&mut bytes);
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn decode_chunked(raw: &[u8]) -> Result<Vec<u8>, String> {
    let mut pos = 0usize;
    let mut out = Vec::new();
    while pos < raw.len() {
        let crlf = raw[pos..]
            .windows(2)
            .position(|w| w == b"\r\n")
            .ok_or_else(|| "Malformed chunked HTTP response".to_string())?;
        let size_line = std::str::from_utf8(&raw[pos..pos + crlf])
            .map_err(|_| "Invalid UTF-8 in chunk header".to_string())?;
        let size_hex = size_line.split(';').next().unwrap_or("").trim();
        let chunk_len = usize::from_str_radix(size_hex, 16)
            .map_err(|_| format!("Invalid chunk length {size_hex:?}"))?;
        pos += crlf + 2;
        if chunk_len == 0 {
            break;
        }
        if pos + chunk_len > raw.len() {
            return Err("Truncated chunked HTTP response".to_string());
        }
        out.extend_from_slice(&raw[pos..pos + chunk_len]);
        pos += chunk_len + 2;
    }
    Ok(out)
}

fn loopback_http_request(
    port: u16,
    token: &str,
    method: &str,
    path: &str,
    body: Option<&str>,
) -> Result<BackendHttpResponse, String> {
    let clean_method = method.trim().to_ascii_uppercase();
    if !matches!(clean_method.as_str(), "GET" | "POST" | "DELETE") {
        return Err(format!("Unsupported HTTP method: {clean_method}"));
    }
    if !path.starts_with('/') || path.contains('\r') || path.contains('\n') {
        return Err("Invalid API path".to_string());
    }

    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(5))
        .map_err(|e| format!("Failed connecting to local backend: {e}"))?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(120)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(10)));

    let payload = body.unwrap_or("");
    let raw_req = format!(
        "{clean_method} {path} HTTP/1.1\r\n\
         Host: 127.0.0.1:{port}\r\n\
         Origin: http://127.0.0.1:{port}\r\n\
         X-Localcode-Token: {token}\r\n\
         Content-Type: application/json\r\n\
         Content-Length: {}\r\n\
         Connection: close\r\n\r\n\
         {payload}",
        payload.len()
    );
    stream
        .write_all(raw_req.as_bytes())
        .map_err(|e| format!("Write error to backend: {e}"))?;

    let mut raw_resp = Vec::new();
    stream
        .read_to_end(&mut raw_resp)
        .map_err(|e| format!("Read error from backend: {e}"))?;

    let hdr_end = raw_resp
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .ok_or_else(|| "Malformed HTTP response from backend".to_string())?;
    let hdr_text = String::from_utf8_lossy(&raw_resp[..hdr_end]);
    let mut lines = hdr_text.split("\r\n");
    let status_line = lines.next().unwrap_or("");
    let status: u16 = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse::<u16>().ok())
        .ok_or_else(|| format!("Invalid HTTP status line: {status_line}"))?;

    let mut is_chunked = false;
    for hdr in lines {
        if let Some((k, v)) = hdr.split_once(':') {
            if k.trim().eq_ignore_ascii_case("transfer-encoding")
                && v.to_ascii_lowercase().contains("chunked")
            {
                is_chunked = true;
            }
        }
    }

    let body_bytes = &raw_resp[hdr_end + 4..];
    let decoded = if is_chunked {
        decode_chunked(body_bytes)?
    } else {
        body_bytes.to_vec()
    };

    Ok(BackendHttpResponse {
        status,
        body: String::from_utf8_lossy(&decoded).into_owned(),
    })
}

fn strip_windows_verbatim(path: &Path) -> PathBuf {
    let s = path.to_string_lossy();
    if let Some(rest) = s.strip_prefix(r"\\?\") {
        PathBuf::from(rest)
    } else {
        path.to_path_buf()
    }
}

fn norm_cmp(path: &Path) -> String {
    strip_windows_verbatim(path)
        .to_string_lossy()
        .replace('/', "\\")
        .trim_end_matches('\\')
        .to_ascii_lowercase()
}

fn is_same_or_inside(candidate: &Path, protected: &Path) -> bool {
    let c = norm_cmp(candidate);
    let p = norm_cmp(protected);
    if c.is_empty() || p.is_empty() {
        return false;
    }
    c == p || c.starts_with(&format!("{p}\\"))
}

fn find_repo_root() -> Option<PathBuf> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    for ancestor in manifest_dir.ancestors() {
        if ancestor.join("pyproject.toml").is_file() && ancestor.join("src").join("localcode").is_dir() {
            return Some(strip_windows_verbatim(
                &fs::canonicalize(ancestor).unwrap_or_else(|_| ancestor.to_path_buf()),
            ));
        }
    }
    None
}

pub fn validate_selected_folder_with_repo(
    raw_path: &str,
    repo_root: Option<&Path>,
) -> Result<String, String> {
    let trimmed = raw_path.trim();
    if trimmed.is_empty() {
        return Err("Folder path must not be empty.".to_string());
    }
    let canonical = fs::canonicalize(trimmed)
        .map_err(|e| format!("Cannot access folder {trimmed:?}: {e}"))?;
    let clean = strip_windows_verbatim(&canonical);
    if !clean.is_dir() {
        return Err(format!("Selected path is not a directory: {}", clean.display()));
    }

    // 1. Refuse drive roots (e.g. C:\, D:\)
    if clean.parent().is_none() || clean.components().count() <= 2 && clean.to_string_lossy().ends_with('\\') {
        return Err(format!(
            "Refused dangerous folder: drive root {} cannot be granted.",
            clean.display()
        ));
    }

    // 2. Refuse user home directory itself
    let home_raw = env::var_os("USERPROFILE").or_else(|| env::var_os("HOME"));
    if let Some(ref h) = home_raw {
        let home_canon = strip_windows_verbatim(
            &fs::canonicalize(h).unwrap_or_else(|_| PathBuf::from(h)),
        );
        if norm_cmp(&clean) == norm_cmp(&home_canon) {
            return Err(format!(
                "Refused dangerous folder: your user home directory ({}) itself cannot be granted.",
                home_canon.display()
            ));
        }
    }

    // 3. Refuse anything inside localcode repository
    if let Some(repo) = repo_root {
        if is_same_or_inside(&clean, repo) {
            return Err(format!(
                "Refused dangerous folder: {} is inside the localcode repository.",
                clean.display()
            ));
        }
    }

    // 4. Refuse Windows, Program Files, ProgramData, AppData (exact or nested)
    let mut protected_dirs: Vec<(&str, PathBuf)> = vec![
        ("C:\\Windows", PathBuf::from(r"C:\Windows")),
        ("Program Files", PathBuf::from(r"C:\Program Files")),
        ("Program Files (x86)", PathBuf::from(r"C:\Program Files (x86)")),
        ("ProgramData", PathBuf::from(r"C:\ProgramData")),
    ];
    for (label, var) in [
        ("C:\\Windows", "WINDIR"),
        ("C:\\Windows", "SystemRoot"),
        ("Program Files", "ProgramFiles"),
        ("Program Files (x86)", "ProgramFiles(x86)"),
        ("ProgramW6432", "ProgramW6432"),
        ("ProgramData", "ProgramData"),
    ] {
        if let Some(val) = env::var_os(var) {
            protected_dirs.push((label, PathBuf::from(val)));
        }
    }
    if let Some(ref h) = home_raw {
        protected_dirs.push(("AppData", PathBuf::from(h).join("AppData")));
    }
    for var in ["APPDATA", "LOCALAPPDATA"] {
        if let Some(val) = env::var_os(var) {
            let p = PathBuf::from(val);
            if p.parent().is_some_and(|par| par.file_name().is_some_and(|n| n.eq_ignore_ascii_case("appdata"))) {
                protected_dirs.push(("AppData", p.parent().unwrap().to_path_buf()));
            } else {
                protected_dirs.push(("AppData", p));
            }
        }
    }

    for (label, prot) in protected_dirs {
        let prot_canon = strip_windows_verbatim(&fs::canonicalize(&prot).unwrap_or(prot));
        if is_same_or_inside(&clean, &prot_canon) {
            return Err(format!(
                "Refused dangerous folder: {} is inside protected directory {label}.",
                clean.display()
            ));
        }
    }

    Ok(clean.to_string_lossy().into_owned())
}

#[tauri::command]
async fn backend_request(
    state: tauri::State<'_, Arc<BackendProcess>>,
    method: String,
    path: String,
    body: Option<String>,
) -> Result<BackendHttpResponse, String> {
    let backend = Arc::clone(state.inner());
    tauri::async_runtime::spawn_blocking(move || backend.request(&method, &path, body.as_deref()))
        .await
        .map_err(|e| format!("Backend task join error: {e}"))?
}

#[tauri::command]
fn validate_selected_folder(path: String) -> Result<String, String> {
    let repo = find_repo_root();
    validate_selected_folder_with_repo(&path, repo.as_deref())
}

pub fn run() {
    let backend = Arc::new(
        BackendProcess::spawn().expect("Failed to start LocalCode Python backend"),
    );
    let backend_for_events = Arc::clone(&backend);

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(Arc::clone(&backend))
        .invoke_handler(tauri::generate_handler![
            backend_request,
            validate_selected_folder,
        ])
        .on_window_event(move |window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let state = window.state::<Arc<BackendProcess>>();
                if state.is_job_running() {
                    api.prevent_close();
                    let win_clone = window.clone();
                    let backend_clone = Arc::clone(state.inner());
                    window
                        .app_handle()
                        .dialog()
                        .message("A module build job is currently running.\n\nStop the job and close LocalCode?")
                        .title("Confirm Exit")
                        .kind(MessageDialogKind::Warning)
                        .buttons(MessageDialogButtons::OkCancelCustom(
                            "Stop & Close".to_string(),
                            "Keep Running".to_string(),
                        ))
                        .show(move |confirmed| {
                            if confirmed {
                                thread::spawn(move || {
                                    backend_clone.stop_job_and_wait(Duration::from_secs(3));
                                    backend_clone.shutdown();
                                    let _ = win_clone.destroy();
                                });
                            }
                        });
                } else {
                    state.shutdown();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building Tauri application");

    app.run(move |_app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            backend_for_events.shutdown();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refuses_dangerous_folders_and_repo() {
        let repo = find_repo_root();
        assert!(validate_selected_folder_with_repo(r"C:\", repo.as_deref()).is_err());
        assert!(validate_selected_folder_with_repo(r"C:\Windows", repo.as_deref()).is_err());
        assert!(validate_selected_folder_with_repo(r"C:\Program Files", repo.as_deref()).is_err());
        if let Some(home) = env::var_os("USERPROFILE") {
            let home_str = home.to_string_lossy().into_owned();
            assert!(validate_selected_folder_with_repo(&home_str, repo.as_deref()).is_err());
            let appdata = PathBuf::from(&home).join("AppData");
            if appdata.exists() {
                assert!(
                    validate_selected_folder_with_repo(&appdata.to_string_lossy(), repo.as_deref())
                        .is_err()
                );
            }
        }
        if let Some(r) = &repo {
            assert!(validate_selected_folder_with_repo(&r.to_string_lossy(), repo.as_deref()).is_err());
        }
    }

    #[test]
    fn rejects_crlf_injection_and_bad_method_in_loopback_client() {
        assert!(loopback_http_request(9999, "tok", "TRACE", "/api/project", None).is_err());
        assert!(loopback_http_request(9999, "tok", "GET", "/api/project\r\nX-Evil: 1", None).is_err());
    }

    #[test]
    fn generates_distinct_64_char_hex_tokens() {
        let t1 = generate_hex_token();
        let t2 = generate_hex_token();
        assert_eq!(t1.len(), 64);
        assert_ne!(t1, t2);
        assert!(t1.chars().all(|c| c.is_ascii_hexdigit()));
    }

    #[test]
    fn env_allowlist_strips_secrets_and_confines_temp() {
        let repo = find_repo_root().expect("repo root should be discoverable");
        let mut parent = BTreeMap::new();
        parent.insert("PATH".to_string(), r"C:\Windows\System32".to_string());
        parent.insert("SystemRoot".to_string(), r"C:\Windows".to_string());
        parent.insert("OPENAI_API_KEY".to_string(), "sk-secret-value".to_string());
        parent.insert("AWS_SECRET_ACCESS_KEY".to_string(), "aws-secret".to_string());
        parent.insert("GITHUB_TOKEN".to_string(), "ghp_secret123".to_string());
        parent.insert("TEMP".to_string(), r"C:\Users\victim\AppData\Local\Temp".to_string());

        let filtered = build_backend_env_allowlist(&parent, Some(&repo), "tok-123").unwrap();
        assert!(!filtered.contains_key("OPENAI_API_KEY"));
        assert!(!filtered.contains_key("AWS_SECRET_ACCESS_KEY"));
        assert!(!filtered.contains_key("GITHUB_TOKEN"));
        assert_eq!(filtered.get("SystemRoot").map(String::as_str), Some(r"C:\Windows"));
        assert_eq!(filtered.get("LOCALCODE_UI_TOKEN").map(String::as_str), Some("tok-123"));
        let temp_val = filtered.get("TEMP").unwrap();
        assert!(temp_val.contains(".test_workspaces"));
        let _ = fs::remove_dir_all(repo.join(".test_workspaces").join("runtime_tmp"));
    }

    #[cfg(all(target_os = "windows", target_pointer_width = "64"))]
    #[test]
    fn windows_job_object_layout_and_creation() {
        assert_eq!(
            std::mem::size_of::<win_job::JobObjectExtendedLimitInformation>(),
            144
        );
        let job = win_job::JobObject::new_limited(16, 1024 * 1024 * 1024, 2 * 1024 * 1024 * 1024);
        assert!(job.is_ok(), "Expected Windows JobObject creation to succeed");
    }
}
