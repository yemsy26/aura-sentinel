//! Instalar Basalt desde Aura: programa, entorno de Python, cuBLAS y el modelo probado.
//! Todo con versión fija y comprobada; lo que ya está no se toca y las descargas continúan donde quedaron.

use super::{find_cublas, free_gib, get_hardware, save_brain_settings, CUBLAS};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::ffi::OsString;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use std::time::Duration;
use tauri::{AppHandle, Emitter};
use tokio::io::AsyncWriteExt;
use tokio::process::Command;

/// Un archivo de Internet con tamaño y huella fijos.
#[derive(Clone, Copy)]
struct Download<'a> {
    url: &'a str,
    sha256: &'a str,
    bytes: u64,
}

#[derive(Clone, Copy)]
struct Sources<'a> {
    program: Download<'a>,
    uv: Download<'a>,
    model: Download<'a>,
}

const VERSION: &str = "basalt-v0.7.2-ada.6";
pub(crate) const MODEL: &str = "Qwen4-35B-A3B-NVFP4.basalt";
/// Mientras esté, la carpeta es una instalación de Aura a medias; sin ella, Aura no la toca.
const MARK: &str = ".aura-instalando";
const CUBLAS_PACKAGE: &str = "nvidia-cublas==13.0.2.14";
const CUBLAS_BYTES: u64 = 401_887_280;
/// Lo que ocupan el programa, su entorno y cuBLAS una vez instalados, con margen.
const PROGRAM_ROOM: u64 = 2 << 30;
const SOURCES: Sources<'static> = Sources {
    program: Download {
        url: "https://github.com/KurrynDev13/Basalt-Ada/releases/download/v0.7.2-ada.6/basalt-v0.7.2-ada.6-windows-x64.zip",
        sha256: "f0082df7796e458280b07cbfa24f9bcc9cbfa02319e357852e00ba5a03be5fee",
        bytes: 67_791_104,
    },
    // La misma versión de uv que usa `instalar.bat` del motor.
    uv: Download {
        url: "https://github.com/astral-sh/uv/releases/download/0.13.0/uv-x86_64-pc-windows-msvc.zip",
        sha256: "088962f9e7b7bd9ea740c04c650b2a21c8928c345bd99ac24350dc924dba656c",
        bytes: 15_722_003,
    },
    model: Download {
        url: "https://huggingface.co/jesdga/Qwen4-35B-A3B-Basalt/resolve/fde27ca96fb02865c677d689a453ae23e826ddfb/Qwen4-35B-A3B-NVFP4.basalt",
        sha256: "09bc931b1a7b8e2544fcc2b9d8c567f72e778fd4b4cbad0d7c21f7a74e3d07c0",
        bytes: 34_384_266_513,
    },
};

static CANCEL: AtomicBool = AtomicBool::new(false);
static BUSY: AtomicBool = AtomicBool::new(false);
const CANCELLED: &str = "Instalación cancelada: lo descargado se conserva y continúa la próxima vez.";

/// Paso, bytes hechos y bytes totales (0 si no se sabe).
type Progress<'a> = &'a (dyn Fn(&str, u64, u64) + Send + Sync);

/// Del equipo: dónde buscar uv y cuBLAS.
struct Machine {
    path_var: OsString,
    program_files: PathBuf,
    home: PathBuf,
    local_app_data: PathBuf,
}

impl Machine {
    fn this() -> Machine {
        let var = |name: &str| std::env::var_os(name).unwrap_or_default();
        Machine {
            path_var: var("PATH"),
            program_files: var("ProgramFiles").into(),
            home: var("USERPROFILE").into(),
            local_app_data: var("LOCALAPPDATA").into(),
        }
    }
}

fn check_cancel(cancel: &AtomicBool) -> Result<(), String> {
    if cancel.load(SeqCst) { Err(CANCELLED.into()) } else { Ok(()) }
}

fn length(path: &Path) -> u64 {
    std::fs::metadata(path).map(|m| m.len()).unwrap_or(0)
}

fn part_of(dest: &Path) -> PathBuf {
    let mut name = dest.as_os_str().to_owned();
    name.push(".part");
    name.into()
}

async fn matches_sha(path: &Path, expected: &str, label: &str, progress: Progress<'_>, cancel: &AtomicBool) -> Result<bool, String> {
    let total = length(path);
    let mut file = std::fs::File::open(path).map_err(|e| format!("No pude leer {}: {e}", path.display()))?;
    let mut hash = Sha256::new();
    let mut buffer = vec![0u8; 8 << 20];
    let mut done = 0;
    loop {
        check_cancel(cancel)?;
        let read = tokio::task::block_in_place(|| file.read(&mut buffer)).map_err(|e| e.to_string())?;
        if read == 0 {
            break;
        }
        tokio::task::block_in_place(|| hash.update(&buffer[..read]));
        done += read as u64;
        progress(&format!("Comprobando {label}"), done, total);
    }
    Ok(format!("{:x}", hash.finalize()) == expected)
}

/// Deja en `dest` el archivo comprobado: si ya está no lo baja, y si quedó a medias continúa.
async fn fetch(source: Download<'_>, dest: &Path, label: &str, progress: Progress<'_>, cancel: &AtomicBool) -> Result<(), String> {
    if dest.is_file() {
        if matches_sha(dest, source.sha256, label, progress, cancel).await? {
            return Ok(());
        }
        return Err(format!("{} ya existe y no es el archivo esperado: muévelo o bórralo y repite.", dest.display()));
    }
    let part = part_of(dest);
    let mut have = length(&part);
    if have > source.bytes {
        have = 0;
    }
    if have < source.bytes {
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(30))
            .read_timeout(Duration::from_secs(60))
            .user_agent("AuraSentinel")
            .build()
            .map_err(|e| e.to_string())?;
        let mut request = client.get(source.url);
        if have > 0 {
            request = request.header("Range", format!("bytes={have}-"));
        }
        let failed = |e: reqwest::Error| format!("No pude descargar {label}: {e}. Repite y continúa donde quedó.");
        let mut response = request.send().await.map_err(failed)?.error_for_status().map_err(failed)?;
        // Un servidor que ignora `Range` manda el archivo entero: se empieza de cero.
        if response.status() != reqwest::StatusCode::PARTIAL_CONTENT {
            have = 0;
        }
        let mut file = tokio::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .append(have > 0)
            .truncate(have == 0)
            .open(&part)
            .await
            .map_err(|e| format!("No pude escribir {}: {e}", part.display()))?;
        let mut shown = 0;
        loop {
            let chunk = response.chunk().await;
            let cancelled = check_cancel(cancel);
            let Ok(Some(chunk)) = chunk else {
                file.flush().await.map_err(|e| e.to_string())?;
                chunk.map_err(failed)?;
                break;
            };
            file.write_all(&chunk).await.map_err(|e| format!("No pude escribir {}: {e}", part.display()))?;
            have += chunk.len() as u64;
            if cancelled.is_err() {
                file.flush().await.map_err(|e| e.to_string())?;
                return cancelled;
            }
            if have - shown >= 4 << 20 || have == source.bytes {
                shown = have;
                progress(&format!("Descargando {label}"), have, source.bytes);
            }
        }
        if have < source.bytes {
            return Err(format!("La descarga de {label} se cortó: repite y continúa donde quedó."));
        }
    }
    if !matches_sha(&part, source.sha256, label, progress, cancel).await? {
        let _ = std::fs::remove_file(&part);
        return Err(format!("{label}: lo descargado no coincide con su SHA-256 y lo he descartado."));
    }
    std::fs::rename(&part, dest).map_err(|e| format!("No pude guardar {}: {e}", dest.display()))
}

/// Ejecuta un programa sin ventana; al cancelar lo cierra.
async fn run(program: &Path, args: &[&str], dir: &Path, cancel: &AtomicBool) -> Result<(), String> {
    check_cancel(cancel)?;
    let mut command = Command::new(program);
    command.args(args).current_dir(dir).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped()).kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(0x0800_0000);
    let name = program.file_name().unwrap_or_default().to_string_lossy().into_owned();
    let child = command.spawn().map_err(|e| format!("No pude iniciar {name}: {e}"))?;
    let finished = child.wait_with_output();
    tokio::pin!(finished);
    loop {
        tokio::select! {
            output = &mut finished => {
                let output = output.map_err(|e| e.to_string())?;
                if output.status.success() {
                    return Ok(());
                }
                let text = String::from_utf8_lossy(&output.stderr);
                let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
                return Err(format!("{name} falló:\n{}", lines[lines.len().saturating_sub(8)..].join("\n")));
            }
            () = tokio::time::sleep(Duration::from_millis(300)) => check_cancel(cancel)?,
        }
    }
}

fn system_tar() -> PathBuf {
    PathBuf::from(std::env::var_os("SystemRoot").unwrap_or_default()).join("System32").join("tar.exe")
}

fn installed_uv(root: &Path, machine: &Machine) -> Option<PathBuf> {
    let home = &machine.home;
    std::env::split_paths(&machine.path_var)
        .map(|dir| dir.join("uv.exe"))
        .chain([
            home.join(".local\\bin\\uv.exe"),
            home.join(".cargo\\bin\\uv.exe"),
            machine.local_app_data.join("Microsoft\\WinGet\\Links\\uv.exe"),
            home.join("scoop\\shims\\uv.exe"),
            root.join(".herramientas").join("uv.exe"),
        ])
        .find(|path| path.is_file())
}

/// Descarga un zip comprobado y lo abre en una carpeta vacía propia.
async fn fetch_zip(source: Download<'_>, root: &Path, name: &str, label: &str, progress: Progress<'_>, cancel: &AtomicBool) -> Result<PathBuf, String> {
    let downloads = root.join(".descargas");
    let out = downloads.join(name);
    let zip = downloads.join(format!("{name}.zip"));
    std::fs::create_dir_all(&downloads).map_err(|e| format!("No pude crear {}: {e}", downloads.display()))?;
    fetch(source, &zip, label, progress, cancel).await?;
    if out.exists() {
        std::fs::remove_dir_all(&out).map_err(|e| e.to_string())?;
    }
    std::fs::create_dir_all(&out).map_err(|e| e.to_string())?;
    let (from, to) = (zip.to_string_lossy().into_owned(), out.to_string_lossy().into_owned());
    run(&system_tar(), &["-xf", &from, "-C", &to], &downloads, cancel).await?;
    std::fs::remove_file(&zip).map_err(|e| e.to_string())?;
    Ok(out)
}

/// La carpeta abierta del zip, o su única subcarpeta, la que tenga `file`.
fn folder_with(dir: &Path, file: &str) -> Option<PathBuf> {
    let inside = std::fs::read_dir(dir).ok()?.flatten().map(|e| e.path());
    std::iter::once(dir.to_path_buf()).chain(inside).find(|d| d.join(file).is_file())
}

/// Programa, entorno de Python y cuBLAS. Una instalación completa que ya existiera queda como estaba.
async fn install_program(root: &Path, sources: Sources<'_>, machine: &Machine, progress: Progress<'_>, cancel: &AtomicBool) -> Result<PathBuf, String> {
    let target = root.join(VERSION);
    let exe = target.join("bin").join("basalt.exe");
    if exe.is_file() && !target.join(MARK).exists() {
        return Ok(target);
    }
    if !exe.is_file() {
        if std::fs::read_dir(&target).is_ok_and(|mut d| d.next().is_some()) {
            return Err(format!("{} existe pero no tiene bin\\basalt.exe: muévela y repite.", target.display()));
        }
        let out = fetch_zip(sources.program, root, "programa", "Basalt", progress, cancel).await?;
        let found = folder_with(&out, "bin\\basalt.exe").ok_or("El paquete de Basalt no trae bin\\basalt.exe.")?;
        std::fs::write(found.join(MARK), "").map_err(|e| e.to_string())?;
        let _ = std::fs::remove_dir(&target);
        std::fs::rename(&found, &target).map_err(|e| format!("No pude crear {}: {e}", target.display()))?;
    }
    let uv = match installed_uv(root, machine) {
        Some(uv) => uv,
        None => {
            let out = fetch_zip(sources.uv, root, "uv", "uv", progress, cancel).await?;
            let found = folder_with(&out, "uv.exe").ok_or("El paquete de uv no trae uv.exe.")?;
            let tools = root.join(".herramientas");
            std::fs::create_dir_all(&tools).map_err(|e| e.to_string())?;
            std::fs::rename(found.join("uv.exe"), tools.join("uv.exe")).map_err(|e| e.to_string())?;
            tools.join("uv.exe")
        }
    };
    let python = target.join(".venv").join("Scripts").join("python.exe");
    let interpreter = python.to_string_lossy().into_owned();
    progress("Preparando Python 3.12", 0, 0);
    if !python.is_file() {
        run(&uv, &["venv", ".venv", "--python", "3.12", "-q"], &target, cancel).await?;
    }
    run(&uv, &["pip", "install", "--python", &interpreter, "-q", "-r", "requirements.txt"], &target, cancel).await?;
    if find_cublas(&target, &machine.path_var, &machine.program_files).is_none() {
        progress("Descargando cuBLAS 13 de NVIDIA (402 MB)", 0, 0);
        run(&uv, &["pip", "install", "--python", &interpreter, "-q", "--no-deps", CUBLAS_PACKAGE], &target, cancel).await?;
        let nvidia = target.join(".venv").join("Lib").join("site-packages").join("nvidia");
        for dll in CUBLAS {
            let from = find_file(&nvidia, dll).ok_or(format!("El paquete de cuBLAS no trae {dll}."))?;
            std::fs::copy(from, target.join("bin").join(dll)).map_err(|e| e.to_string())?;
        }
    }
    std::fs::remove_file(target.join(MARK)).map_err(|e| e.to_string())?;
    let _ = std::fs::remove_dir_all(root.join(".descargas"));
    Ok(target)
}

fn find_file(dir: &Path, name: &str) -> Option<PathBuf> {
    std::fs::read_dir(dir).ok()?.flatten().map(|e| e.path()).find_map(|path| {
        if path.is_dir() {
            find_file(&path, name)
        } else {
            path.file_name().is_some_and(|f| f.eq_ignore_ascii_case(name)).then_some(path)
        }
    })
}

async fn install(root: &Path, sources: Sources<'_>, machine: &Machine, progress: Progress<'_>, cancel: &AtomicBool) -> Result<(PathBuf, PathBuf), String> {
    let program = install_program(root, sources, machine, progress, cancel).await?;
    let models = root.join("modelos");
    std::fs::create_dir_all(&models).map_err(|e| format!("No pude crear {}: {e}", models.display()))?;
    let model = models.join(MODEL);
    fetch(sources.model, &model, "el modelo", progress, cancel).await?;
    Ok((program, model))
}

/// La carpeta elegida o, sin elección, `Basalt` dentro de la del usuario.
fn destination(chosen: &str, home: &Path) -> Result<PathBuf, String> {
    let chosen = chosen.trim();
    let root = if chosen.is_empty() { home.join("Basalt") } else { PathBuf::from(chosen) };
    if root.is_absolute() { Ok(root) } else { Err("Indica la carpeta completa donde instalar.".into()) }
}

fn missing_redistributable(system32: &Path) -> bool {
    ["vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"].iter().any(|dll| !system32.join(dll).is_file())
}

fn needs_redistributable() -> bool {
    missing_redistributable(&PathBuf::from(std::env::var_os("SystemRoot").unwrap_or_default()).join("System32"))
}

/// Qué falta por instalar y cuánto ocupa. El modelo se da por hecho por su tamaño; al instalar se comprueba.
fn plan(root: &Path, machine: &Machine) -> Value {
    let target = root.join(VERSION);
    let program = target.join("bin").join("basalt.exe").is_file() && !target.join(MARK).exists();
    let model = root.join("modelos").join(MODEL);
    let has_model = length(&model) == SOURCES.model.bytes;
    let cublas = program || find_cublas(&target, &machine.path_var, &machine.program_files).is_some();
    let piece = |name: &str, bytes: u64, source: &str, done: bool| json!({"nombre": name, "bytes": bytes, "origen": source, "hecho": done});
    let remaining = if has_model { 0 } else { SOURCES.model.bytes.saturating_sub(length(&part_of(&model))) };
    let needed = remaining + if program { 0 } else { PROGRAM_ROOM };
    json!({
        "destino": root.to_string_lossy(),
        "piezas": [
            piece("Basalt ada.6", SOURCES.program.bytes, "GitHub de Basalt-Ada", program),
            piece("uv, Python 3.12 y dependencias", 0, "Astral y PyPI; Python solo si falta", program),
            piece("cuBLAS 13", CUBLAS_BYTES, "NVIDIA en PyPI", cublas),
            piece("Modelo Qwen4 35B NVFP4", SOURCES.model.bytes, "Hugging Face (jesdga)", has_model),
        ],
        "necesarioBytes": needed,
        "libreGib": free_gib(root),
        "faltaVcredist": needs_redistributable(),
    })
}

#[tauri::command]
pub fn basalt_install_plan(carpeta: String) -> Result<Value, String> {
    let machine = Machine::this();
    Ok(plan(&destination(&carpeta, &machine.home)?, &machine))
}

struct Busy;

impl Drop for Busy {
    fn drop(&mut self) {
        BUSY.store(false, SeqCst);
    }
}

#[tauri::command]
pub async fn install_basalt(app: AppHandle, carpeta: String) -> Result<Value, String> {
    if BUSY.swap(true, SeqCst) {
        return Err("Ya hay una instalación en curso.".into());
    }
    let _busy = Busy;
    CANCEL.store(false, SeqCst);
    if let Some(problem) = get_hardware(app.clone()).await?["basaltProblem"].as_str() {
        return Err(problem.to_string());
    }
    let machine = Machine::this();
    let root = destination(&carpeta, &machine.home)?;
    std::fs::create_dir_all(&root).map_err(|e| format!("No pude crear {}: {e}", root.display()))?;
    let needed = plan(&root, &machine)["necesarioBytes"].as_u64().unwrap_or(0);
    let gib = |bytes: u64| bytes as f64 / 1_073_741_824.0;
    if let Some(free) = free_gib(&root) {
        if free < gib(needed) + 1.0 {
            return Err(format!("Faltan {:.0} GB libres para instalar y hay {free:.0}.", gib(needed) + 1.0));
        }
    }
    let emitter = app.clone();
    let progress = move |step: &str, done: u64, total: u64| {
        let _ = emitter.emit("basalt-install", json!({"paso": step, "hecho": done, "total": total}));
    };
    let installed = install(&root, SOURCES, &machine, &progress, &CANCEL).await;
    progress("", 0, 0); // fin, haya ido bien o mal
    let (program, model) = installed?;
    let (program, model) = (program.to_string_lossy().into_owned(), model.to_string_lossy().into_owned());
    save_brain_settings(app, program.clone(), model.clone(), "basalt".into(), None)?;
    Ok(json!({"carpeta": program, "modelo": model, "faltaVcredist": needs_redistributable()}))
}

#[tauri::command]
pub fn cancel_basalt_install() {
    CANCEL.store(true, SeqCst);
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Arc, Mutex};
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    fn folder() -> PathBuf {
        let dir = std::env::temp_dir().join(format!("aura-install-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn sha(bytes: &[u8]) -> String {
        format!("{:x}", Sha256::digest(bytes))
    }

    fn silent(_: &str, _: u64, _: u64) {}

    /// Sirve `body`: la primera vez corta tras `cut` bytes y respeta `Range`. Anota cada `Range` pedido.
    async fn server(body: Vec<u8>, cut: usize) -> (String, Arc<Mutex<Vec<usize>>>) {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/archivo", listener.local_addr().unwrap());
        let asked = Arc::new(Mutex::new(Vec::new()));
        let seen = asked.clone();
        tokio::spawn(async move {
            while let Ok((mut socket, _)) = listener.accept().await {
                let mut request = [0u8; 4096];
                let read = socket.read(&mut request).await.unwrap();
                let text = String::from_utf8_lossy(&request[..read]).to_lowercase();
                let from = text.split("range: bytes=").nth(1).and_then(|r| r.split('-').next()?.parse().ok()).unwrap_or(0);
                let first = seen.lock().unwrap().is_empty();
                seen.lock().unwrap().push(from);
                let status = if from > 0 { "206 Partial Content" } else { "200 OK" };
                let head = format!("HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len() - from);
                let end = if first && cut > 0 { cut } else { body.len() };
                socket.write_all(head.as_bytes()).await.unwrap();
                socket.write_all(&body[from..end]).await.unwrap();
                socket.shutdown().await.unwrap();
            }
        });
        (url, asked)
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn a_cut_download_continues_where_it_was() {
        let body: Vec<u8> = (0..100_000u32).map(|n| (n % 251) as u8).collect();
        let (url, asked) = server(body.clone(), 40_000).await;
        let (hash, dest) = (sha(&body), folder().join("m.basalt"));
        let source = Download { url: &url, sha256: &hash, bytes: body.len() as u64 };
        let cancel = AtomicBool::new(false);
        assert!(fetch(source, &dest, "x", &silent, &cancel).await.unwrap_err().contains("continúa"));
        assert!(!dest.exists());
        fetch(source, &dest, "x", &silent, &cancel).await.unwrap();
        assert_eq!(std::fs::read(&dest).unwrap(), body);
        assert_eq!(*asked.lock().unwrap(), [0, 40_000]);
        // Ya está: no vuelve a pedirlo.
        fetch(source, &dest, "x", &silent, &cancel).await.unwrap();
        assert_eq!(asked.lock().unwrap().len(), 2);
        std::fs::remove_dir_all(dest.parent().unwrap()).unwrap();
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn a_different_sha_is_rejected_and_nothing_stays() {
        let (url, _) = server(b"otra cosa".to_vec(), 0).await;
        let (hash, dest) = (sha(b"la buena!"), folder().join("m.basalt"));
        let source = Download { url: &url, sha256: &hash, bytes: 9 };
        let cancel = AtomicBool::new(false);
        assert!(fetch(source, &dest, "x", &silent, &cancel).await.unwrap_err().contains("SHA-256"));
        assert!(!dest.exists() && !part_of(&dest).exists());
        std::fs::write(&dest, "del usuario").unwrap();
        assert!(fetch(source, &dest, "x", &silent, &cancel).await.unwrap_err().contains("ya existe"));
        assert_eq!(std::fs::read_to_string(&dest).unwrap(), "del usuario");
        std::fs::remove_dir_all(dest.parent().unwrap()).unwrap();
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn an_existing_installation_is_not_touched() {
        let root = folder();
        let bin = root.join(VERSION).join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        std::fs::write(bin.join("basalt.exe"), "").unwrap();
        let none = Download { url: "http://127.0.0.1:1/", sha256: "", bytes: 1 };
        let sources = Sources { program: none, uv: none, model: none };
        let cancel = AtomicBool::new(false);
        let program = install_program(&root, sources, &Machine::this(), &silent, &cancel).await.unwrap();
        assert_eq!(program, root.join(VERSION));
        assert_eq!(std::fs::read_dir(root.join(VERSION)).unwrap().count(), 1);
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn the_plan_asks_only_for_what_is_missing() {
        let root = folder();
        let machine = Machine { path_var: OsString::new(), program_files: root.clone(), home: root.clone(), local_app_data: root.clone() };
        let empty = plan(&root, &machine);
        assert_eq!(empty["necesarioBytes"], json!(SOURCES.model.bytes + PROGRAM_ROOM));
        assert!(empty["piezas"].as_array().unwrap().iter().all(|p| p["hecho"] == false));
        assert_eq!(destination("", &root).unwrap(), root.join("Basalt"));
        assert!(destination("relativa", &root).is_err());
        assert!(missing_redistributable(&root));
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn uv_is_the_one_the_engine_installer_pins() {
        let bat = include_str!("../../../motor/instalar.bat");
        assert!(bat.contains(SOURCES.uv.sha256) && bat.contains("UV_VERSION=0.13.0") && SOURCES.uv.url.contains("/0.13.0/"));
    }

    /// Instalación real en la carpeta de `AURA_INSTALL_ROOT` (descarga de Internet).
    /// `ProgramFiles` y el PATH quedan vacíos para obligar a bajar uv y cuBLAS como en un equipo limpio.
    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "descarga cientos de MB"]
    async fn real_clean_install() {
        let root = PathBuf::from(std::env::var_os("AURA_INSTALL_ROOT").expect("AURA_INSTALL_ROOT"));
        let empty = root.join(".vacio");
        std::fs::create_dir_all(&empty).unwrap();
        let machine = Machine { path_var: OsString::new(), program_files: empty.clone(), home: empty.clone(), local_app_data: empty };
        let shown = Mutex::new(String::new());
        let progress = |step: &str, _: u64, _: u64| {
            let mut last = shown.lock().unwrap();
            if *last != step {
                println!("{step}");
                *last = step.to_string();
            }
        };
        let cancel = AtomicBool::new(false);
        let (program, model) = install(&root, SOURCES, &machine, &progress, &cancel).await.unwrap();
        let config = root.join("config.json");
        std::fs::write(&config, super::super::config(&model).to_string()).unwrap();
        println!("programa={}\nconfig={}", program.display(), config.display());
    }
}
