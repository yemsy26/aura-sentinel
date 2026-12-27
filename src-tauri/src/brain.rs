//! Los «cerebros»: qué servidor de modelos responde y el encendido de Basalt, que no tiene aplicación propia.
//! Aura solo apaga el Basalt que ella encendió: va en un trabajo de Windows que se cierra con la app.

pub mod install;

use crate::agent::{basalt_rows, MissionLock, BASALT, SERVERS};
use crate::ide::output;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::Duration;
use tauri::{AppHandle, Manager};
use tokio::process::{Child, Command};
use tokio::sync::Mutex;

const CUBLAS: [&str; 2] = ["cublas64_13.dll", "cublasLt64_13.dll"];

struct Running {
    child: Child,
    #[cfg(windows)]
    _job: job::Job,
}

#[derive(Default)]
struct Slot {
    running: Option<Running>,
    /// Por qué se cerró solo el último Basalt encendido.
    failure: Option<String>,
}

static SLOT: Mutex<Slot> = Mutex::const_new(Slot { running: None, failure: None });

fn config_dir(app: &AppHandle) -> Result<PathBuf, String> {
    app.path().app_config_dir().map_err(|e| e.to_string())
}

fn saved_file(app: &AppHandle) -> Value {
    config_dir(app)
        .ok()
        .and_then(|dir| std::fs::read_to_string(dir.join("cerebro.json")).ok())
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .unwrap_or_default()
}

/// La casilla «Encender Basalt al abrir Aura»: encendida de fábrica, hasta que alguien la apague.
fn auto_on(value: &Value) -> bool {
    value["auto"] != false
}

/// Lo que se guarda en cerebro.json. Sin `auto` se conserva la casilla que hubiera.
fn settings(previous: &Value, carpeta: &str, modelo: &str, usa: &str, auto: Option<bool>) -> Value {
    let auto = auto.unwrap_or_else(|| auto_on(previous));
    json!({"carpeta": carpeta.trim(), "modelo": modelo.trim(), "usa": usa, "auto": auto})
}

/// Los números del nombre de la carpeta, para ordenar por versión: como texto, «v0.11.0» va antes que «v0.7.2».
fn version_of(dir: &Path) -> Vec<u32> {
    let name = dir.file_name().unwrap_or_default().to_string_lossy();
    name.split(|c: char| !c.is_ascii_digit()).filter_map(|n| n.parse().ok()).collect()
}

/// Una instalación de Basalt hecha en la carpeta de siempre (`Basalt` en la del usuario), con su modelo: la carpeta del
/// programa (la versión más nueva, sin contar una instalación de Aura a medias) y el archivo `.basalt`, el probado de
/// preferencia. Vacío lo que no encuentre.
fn detect(home: &Path) -> (String, String) {
    let root = home.join("Basalt");
    let has_exe = |dir: &Path| dir.join("bin").join("basalt.exe").is_file();
    let mut versions: Vec<PathBuf> = std::fs::read_dir(&root)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_dir() && p.file_name().is_some_and(|n| n.to_string_lossy().starts_with("basalt-v")) && has_exe(p))
        .filter(|p| !p.join(install::MARK).exists())
        .collect();
    versions.sort_by_key(|p| version_of(p));
    let carpeta = versions.pop().or_else(|| has_exe(&root).then(|| root.clone()));
    let models_in = |dir: &Path| -> Vec<PathBuf> {
        let mut found: Vec<PathBuf> = std::fs::read_dir(dir).into_iter().flatten().flatten().map(|e| e.path())
            .filter(|p| p.is_file() && is_basalt(p)).collect();
        found.sort();
        found
    };
    let mut models = models_in(&root.join("modelos"));
    models.extend(models_in(&root));
    let preferred = models.iter().find(|p| p.file_name().is_some_and(|n| n == install::MODEL)).or(models.first());
    let text = |p: Option<PathBuf>| p.map(|p| p.to_string_lossy().into_owned()).unwrap_or_default();
    (text(carpeta), text(preferred.cloned()))
}

/// Carpeta de Basalt y modelo guardados o, sin ellos, los de la instalación que ya haya; y el cerebro elegido
/// («lm» o «basalt»; vacío si nunca eligió).
fn saved(app: &AppHandle) -> (String, String, String) {
    let value = saved_file(app);
    let text = |key: &str| value[key].as_str().unwrap_or_default().to_string();
    let (mut carpeta, mut modelo) = (text("carpeta"), text("modelo"));
    if carpeta.is_empty() || modelo.is_empty() {
        let (found_carpeta, found_modelo) = app.path().home_dir().map(|home| detect(&home)).unwrap_or_default();
        if carpeta.is_empty() {
            carpeta = found_carpeta;
        }
        if modelo.is_empty() {
            modelo = found_modelo;
        }
    }
    (carpeta, modelo, text("usa"))
}

/// El cerebro que se usa. Sin elección guardada: Basalt si el equipo lo admite o ya hay uno instalado; si no,
/// LM Studio o Bionic.
fn chosen(usa: &str, carpeta: &str, fits: bool) -> String {
    let basalt = usa == "basalt" || (usa.is_empty() && (fits || !carpeta.is_empty()));
    if basalt { "basalt" } else { "lm" }.into()
}

#[tauri::command]
pub fn save_brain_settings(app: AppHandle, carpeta: String, modelo: String, usa: String, auto: Option<bool>) -> Result<(), String> {
    let dir = config_dir(&app)?;
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let value = settings(&saved_file(&app), &carpeta, &modelo, &usa, auto);
    std::fs::write(dir.join("cerebro.json"), value.to_string()).map_err(|e| e.to_string())
}

fn client() -> Result<reqwest::Client, String> {
    reqwest::Client::builder().timeout(Duration::from_millis(1500)).build().map_err(|e| e.to_string())
}

async fn get_json(client: &reqwest::Client, url: String) -> Option<Value> {
    client.get(url).send().await.ok()?.json().await.ok()
}

/// Bionic o LM Studio, si responde, y el modelo que tenga cargado.
async fn lm_server(client: &reqwest::Client) -> Option<(&'static str, Option<String>)> {
    // A la vez: en Windows un puerto cerrado tarda en contestar y en fila se notaba.
    let ask = |base: &str| get_json(client, format!("{base}/api/v1/models"));
    let (bionic, studio) = tokio::join!(ask(SERVERS[0]), ask(SERVERS[1]));
    let (name, body) = bionic.map(|b| ("Bionic", b)).or_else(|| studio.map(|b| ("LM Studio", b)))?;
    Some((name, loaded_model(&body)))
}

fn loaded_model(body: &Value) -> Option<String> {
    body["models"].as_array()?.iter().find_map(|model| {
        let loaded = model["loaded_instances"].as_array().is_some_and(|i| !i.is_empty());
        (loaded && model["type"] == "llm").then(|| model["key"].as_str().unwrap_or("un modelo").to_string())
    })
}

/// Lo que dice `/health`: Basalt contesta antes de terminar de cargar los pesos. `None`: no es Basalt.
fn health_state(body: &Value) -> Option<&'static str> {
    if body["service"] != "basalt" {
        return None;
    }
    let loading = body["status"] != "ok" || body["loading"] == true;
    Some(if loading { "starting" } else { "ready" })
}

#[tauri::command]
pub async fn get_brain_status(app: AppHandle) -> Result<Value, String> {
    let client = client()?;
    let (lm, health) = tokio::join!(lm_server(&client), get_json(&client, format!("{BASALT}/health")));
    // El nombre con el que Basalt sirve el modelo que tiene en memoria: la interfaz lo elige al quedar listo.
    let seen = health.as_ref().and_then(health_state);
    let served = match seen {
        Some("ready") => get_json(&client, format!("{BASALT}/v1/models")).await,
        _ => None,
    };
    let served = served.and_then(|body| served_model(&body));
    let mut slot = SLOT.lock().await;
    if let Some(Ok(Some(status))) = slot.running.as_mut().map(|r| r.child.try_wait()) {
        let tail = config_dir(&app).map(|dir| log_tail(&dir.join("basalt").join("servidor.log"))).unwrap_or_default();
        slot.failure = Some(format!("Basalt se cerró ({status}).\n{tail}"));
        slot.running = None;
    }
    let mine = slot.running.is_some();
    let (carpeta, modelo, usa) = saved(&app);
    let fits = hardware().await.problem.is_none();
    Ok(json!({
        "lm": lm.map(|(name, _)| name),
        "basalt": seen.unwrap_or(if mine { "starting" } else { "off" }),
        "percent": health.as_ref().and_then(|h| h["percent"].as_f64()),
        "mine": mine,
        "basaltModel": served,
        "error": slot.failure,
        "carpeta": carpeta,
        "modelo": modelo,
        "usa": chosen(&usa, &carpeta, fits),
        "elegido": !usa.is_empty(),
        "auto": auto_on(&saved_file(&app)),
    }))
}

/// Con varios modelos registrados, el que está en memoria; si ninguno lo está, el primero.
fn served_model(body: &Value) -> Option<Value> {
    let loaded = body["data"].as_array().into_iter().flatten()
        .find(|row| row["owned_by"] == "basalt" && row["status"]["value"] == "loaded");
    loaded.map(|row| row["id"].clone()).or_else(|| basalt_rows(body).first().map(|row| row["key"].clone()))
}

fn log_tail(path: &Path) -> String {
    let text = String::from_utf8_lossy(&std::fs::read(path).unwrap_or_default()).into_owned();
    let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
    lines[lines.len().saturating_sub(8)..].join("\n")
}

/// Carpeta con las DLL de cuBLAS 13: la de Basalt, el PATH o el CUDA Toolkit (la versión más nueva).
fn find_cublas(basalt: &Path, path_var: &std::ffi::OsStr, program_files: &Path) -> Option<PathBuf> {
    let toolkit = program_files.join("NVIDIA GPU Computing Toolkit").join("CUDA");
    let mut versions: Vec<PathBuf> = std::fs::read_dir(toolkit)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().starts_with("v13"))
        .map(|e| e.path().join("bin").join("x64"))
        .collect();
    versions.sort();
    versions.reverse();
    std::iter::once(basalt.join("bin"))
        .chain(std::env::split_paths(path_var))
        .chain(versions)
        .find(|dir| CUBLAS.iter().all(|dll| dir.join(dll).is_file()))
}

/// La configuración probada con GPU. El borrador especulativo y la visión solo se han probado con Qwen4.
fn entry(model: &Path) -> Value {
    let alias = model.file_stem().unwrap_or_default().to_string_lossy().to_lowercase();
    let mut entry = json!({"model": model.to_string_lossy(), "alias": alias, "kv": "int8", "max-context": 65536});
    if alias.starts_with("qwen4") {
        entry["vision"] = json!("dynamic");
        entry["drafter"] = json!("dflash2");
        entry["spec"] = json!(8);
        // La memoria de la conversación se aparta entera al arrancar (unos 0,8 GiB para 65536): si crece a media misión
        // y la tarjeta ya no tiene sitio, Basalt la corta («the KV pool had no room», 12-27 a los 70 pasos).
        entry["kv-pool"] = json!("full");
    }
    entry
}

/// Registra el modelo elegido y los demás `.basalt` de su carpeta, para cambiar entre ellos desde el selector.
/// Basalt carga uno a la vez y al arrancar el primero de la lista: el elegido.
fn config(model: &Path) -> Value {
    let mut others: Vec<PathBuf> = model
        .parent()
        .and_then(|dir| std::fs::read_dir(dir).ok())
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_file() && is_basalt(p) && p.file_name() != model.file_name())
        .collect();
    others.sort();
    let models: Vec<Value> = std::iter::once(model).chain(others.iter().map(PathBuf::as_path)).map(entry).collect();
    json!({
        "version": 2,
        "models": models,
        "engine": {"resident-experts": true, "ple-io": "direct", "vram-reserve-mib": 700},
        "server": {"host": "127.0.0.1", "port": 8088, "request-lines": true},
    })
}

fn is_basalt(path: &Path) -> bool {
    path.extension().is_some_and(|e| e.eq_ignore_ascii_case("basalt"))
}

fn check_files(carpeta: &str, modelo: &str) -> Result<(PathBuf, PathBuf), String> {
    let exe = Path::new(carpeta).join("bin").join("basalt.exe");
    if carpeta.is_empty() || !exe.is_file() {
        return Err("Elige la carpeta de Basalt: debe contener bin\\basalt.exe.".into());
    }
    let model = PathBuf::from(modelo);
    if !model.is_file() || !is_basalt(&model) {
        return Err("Elige el archivo del modelo (.basalt).".into());
    }
    Ok((exe, model))
}

#[tauri::command]
pub async fn start_basalt(app: AppHandle) -> Result<(), String> {
    let Some(_lock) = MissionLock::try_lock() else {
        return Err("Hay una misión en curso: enciende Basalt cuando termine.".into());
    };
    let (carpeta, modelo, _) = saved(&app);
    let (exe, model) = check_files(&carpeta, &modelo)?;
    let path_var = std::env::var_os("PATH").unwrap_or_default();
    let program_files = PathBuf::from(std::env::var_os("ProgramFiles").unwrap_or_default());
    let cublas = find_cublas(Path::new(&carpeta), &path_var, &program_files)
        .ok_or("No encuentro cuBLAS 13 (cublas64_13.dll). Instala el CUDA Toolkit 13 o copia sus DLL en bin\\ de Basalt.")?;
    let mut slot = SLOT.lock().await;
    let client = client()?;
    if slot.running.is_some() || get_json(&client, format!("{BASALT}/health")).await.is_some() {
        return Err("Ya hay algo encendido en el puerto 8088.".into());
    }
    if let Some((name, Some(loaded))) = lm_server(&client).await {
        return Err(format!("{name} tiene cargado {loaded}: descárgalo allí antes, no caben los dos en la GPU."));
    }
    let dir = config_dir(&app)?.join("basalt");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let file = dir.join("config.json");
    std::fs::write(&file, config(&model).to_string()).map_err(|e| e.to_string())?;
    let log = std::fs::File::create(dir.join("servidor.log")).map_err(|e| e.to_string())?;
    let path = std::env::join_paths(std::iter::once(cublas).chain(std::env::split_paths(&path_var)))
        .map_err(|e| e.to_string())?;
    let mut command = Command::new(exe);
    command
        .args(["serve", "--config"])
        .arg(&file)
        .current_dir(&carpeta)
        .env("PATH", path)
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::null())
        .stdout(log.try_clone().map_err(|e| e.to_string())?)
        .stderr(log)
        .kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(0x0800_0000); // sin ventana de consola
    let child = command.spawn().map_err(|e| format!("No pude iniciar Basalt: {e}"))?;
    #[cfg(windows)]
    let running = {
        let job = job::Job::holding(&child).map_err(|e| format!("No pude iniciar Basalt: {e}"))?;
        Running { child, _job: job }
    };
    #[cfg(not(windows))]
    let running = Running { child };
    *slot = Slot { running: Some(running), failure: None };
    Ok(())
}

#[tauri::command]
pub async fn stop_basalt() -> Result<(), String> {
    let Some(_lock) = MissionLock::try_lock() else {
        return Err("Hay una misión en curso: apaga Basalt cuando termine.".into());
    };
    let mut slot = SLOT.lock().await;
    slot.failure = None;
    let Some(mut running) = slot.running.take() else {
        return Err("Aura no encendió este Basalt: ciérralo donde lo abriste.".into());
    };
    let _ = running.child.kill().await;
    Ok(()) // al soltar el trabajo, Windows cierra el resto de procesos de Basalt
}

/// Nombre, VRAM en MiB y `compute_cap` de la primera GPU, tal como los da nvidia-smi.
fn parse_card(csv: &str) -> Option<(String, u64, String)> {
    let mut fields = csv.lines().next()?.split(',').map(str::trim);
    let (name, vram, cap) = (fields.next()?, fields.next()?.parse().ok()?, fields.next()?);
    Some((name.into(), vram, cap.into()))
}

/// Por qué Basalt-Ada no sirve en este equipo. `None`: sirve.
fn basalt_problem(card: Option<&(String, u64, String)>, ram_gib: f64) -> Option<String> {
    let Some((name, vram, cap)) = card else { return Some("No detecto una GPU NVIDIA.".into()) };
    if cap != "8.9" {
        Some(format!("{name} no es una RTX 40, la única serie para la que está hecho Basalt-Ada."))
    } else if *vram < 8000 {
        Some(format!("La GPU tiene {vram} MiB de VRAM y hacen falta 8 GB."))
    } else if ram_gib < 31.0 {
        Some(format!("El equipo tiene {ram_gib:.0} GB de RAM y hacen falta 32."))
    } else {
        None
    }
}

/// GiB libres del disco que contiene `path` (el de montaje más largo que lo contenga).
fn free_gib(path: &Path) -> Option<f64> {
    let disks = sysinfo::Disks::new_with_refreshed_list();
    let disk = disks.iter().filter(|d| path.starts_with(d.mount_point())).max_by_key(|d| d.mount_point().as_os_str().len())?;
    Some(disk.available_space() as f64 / 1_073_741_824.0)
}

/// La GPU, la RAM y si Basalt sirve en este equipo. Se mide una vez: no cambia mientras Aura está abierta.
struct Machine {
    card: Option<(String, u64, String)>,
    ram_gib: f64,
    problem: Option<String>,
}

async fn hardware() -> &'static Machine {
    static MACHINE: tokio::sync::OnceCell<Machine> = tokio::sync::OnceCell::const_new();
    MACHINE
        .get_or_init(|| async {
            let query = ["--query-gpu=name,memory.total,compute_cap", "--format=csv,noheader,nounits"];
            let card = output("nvidia-smi", &query, &std::env::temp_dir(), 5).await.and_then(|(_, text)| parse_card(&text));
            let mut system = sysinfo::System::new();
            system.refresh_memory();
            let ram_gib = system.total_memory() as f64 / 1_073_741_824.0;
            let problem = basalt_problem(card.as_ref(), ram_gib);
            Machine { card, ram_gib, problem }
        })
        .await
}

#[tauri::command]
pub async fn get_hardware(app: AppHandle) -> Result<Value, String> {
    let Machine { card, ram_gib: ram, problem } = hardware().await;
    // El disco donde está el modelo; sin modelo, el de la configuración de Aura.
    let model = PathBuf::from(saved(&app).1);
    let place = if model.is_file() { model } else { config_dir(&app)? };
    Ok(json!({
        "gpu": card.as_ref().map(|(name, vram, _)| json!({"name": name, "vramGib": *vram as f64 / 1024.0})),
        "ramGib": ram,
        "diskGib": free_gib(&place),
        "disk": place.components().next().map(|c| c.as_os_str().to_string_lossy().into_owned()),
        "basaltProblem": problem,
    }))
}

/// Las únicas direcciones que abre esta pantalla: la interfaz pide una por su nombre.
fn page_url(page: &str) -> Option<String> {
    const MODELS: [&str; 8] = ["Qwen4-35B-A3B", "Qwen3.6-35B-A3B", "Qwen3.8-27B", "Inkling-2-Mini", "Gemma-4",
        "Qwen3.8-Flash-Next", "Hy4-flash", "DeepSeek-V4.1-Flash-1017"];
    match page {
        "lmstudio" => Some("https://lmstudio.ai/download".into()),
        "vcredist" => Some("https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist".into()),
        "basalt" => Some("https://github.com/KurrynDev13/Basalt-Ada/releases/tag/v0.11.0-ada.4".into()),
        repo => MODELS.contains(&repo).then(|| format!("https://huggingface.co/jesdga/{repo}-Basalt")),
    }
}

#[tauri::command]
pub fn open_brain_page(page: String) -> Result<(), String> {
    let url = page_url(&page).ok_or("Página desconocida.")?;
    Command::new("explorer").arg(&url).spawn().map(drop).map_err(|e| format!("No pude abrir {url}: {e}"))
}

/// Trabajo de Windows: al cerrarse su manejador (o morir Aura) se cierra el proceso y todo lo que haya lanzado.
#[cfg(windows)]
mod job {
    use std::io::Error;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    pub struct Job(isize);

    impl Job {
        pub fn holding(child: &tokio::process::Child) -> std::io::Result<Job> {
            let process = child.raw_handle().ok_or_else(|| Error::other("el proceso ya terminó"))?;
            // SAFETY: llamadas de kernel32 con un manejador propio y una estructura del tamaño indicado.
            unsafe {
                let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if handle.is_null() {
                    return Err(Error::last_os_error());
                }
                let job = Job(handle as isize);
                let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let size = std::mem::size_of_val(&limits) as u32;
                let info = std::ptr::from_ref(&limits).cast();
                if SetInformationJobObject(handle, JobObjectExtendedLimitInformation, info, size) == 0
                    || AssignProcessToJobObject(handle, process as HANDLE) == 0
                {
                    return Err(Error::last_os_error());
                }
                Ok(job)
            }
        }
    }

    impl Drop for Job {
        fn drop(&mut self) {
            // SAFETY: el manejador es de este trabajo y se cierra una sola vez.
            unsafe { CloseHandle(self.0 as HANDLE) };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn health_tells_loading_from_ready() {
        assert_eq!(health_state(&json!({"status": "starting", "service": "basalt"})), Some("starting"));
        assert_eq!(health_state(&json!({"status": "ok", "service": "basalt", "loading": true})), Some("starting"));
        assert_eq!(health_state(&json!({"status": "ok", "service": "basalt", "loading": false})), Some("ready"));
        assert_eq!(health_state(&json!({"status": "ok"})), None);
    }

    #[test]
    fn auto_start_is_on_until_unticked_and_survives_other_saves() {
        assert!(auto_on(&Value::Null));
        let on = settings(&Value::Null, "c", "m", "basalt", None);
        assert_eq!(on["auto"], true);
        let off = settings(&on, "c", "m", "basalt", Some(false));
        assert_eq!(off["auto"], false);
        assert!(!auto_on(&off));
        assert_eq!(settings(&off, "c2", "m", "lm", None)["auto"], false);
        assert_eq!(settings(&off, "c", "m", "basalt", Some(true))["auto"], true);
    }

    #[test]
    fn an_existing_installation_is_found_in_the_usual_place() {
        let home = std::env::temp_dir().join(format!("aura-home-{}", uuid::Uuid::new_v4()));
        let root = home.join("Basalt");
        assert_eq!(detect(&home), (String::new(), String::new()));
        for version in ["basalt-v0.7.1-ada.1", "basalt-v0.7.2-ada.6", "basalt-v0.11.0-ada.4", "basalt-v0.12.0-ada.1"] {
            std::fs::create_dir_all(root.join(version).join("bin")).unwrap();
            std::fs::write(root.join(version).join("bin").join("basalt.exe"), "").unwrap();
        }
        // Una actualización de Aura a medias no se elige.
        std::fs::write(root.join("basalt-v0.12.0-ada.1").join(install::MARK), "").unwrap();
        std::fs::create_dir_all(root.join("basalt-v0.9-sin-exe")).unwrap();
        std::fs::create_dir_all(root.join("modelos")).unwrap();
        for name in ["Otro.basalt", "Qwen4-35B-A3B-NVFP4.basalt", "notas.txt"] {
            std::fs::write(root.join("modelos").join(name), "").unwrap();
        }
        let (carpeta, modelo) = detect(&home);
        assert!(carpeta.ends_with("basalt-v0.11.0-ada.4"), "{carpeta}");
        assert!(modelo.ends_with("Qwen4-35B-A3B-NVFP4.basalt"), "{modelo}");
        std::fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn only_a_loaded_llm_blocks_basalt() {
        let body = json!({"models": [
            {"type": "embedding", "key": "e", "loaded_instances": [{}]},
            {"type": "llm", "key": "a", "loaded_instances": []},
        ]});
        assert_eq!(loaded_model(&body), None);
        let body = json!({"models": [{"type": "llm", "key": "b", "loaded_instances": [{}]}]});
        assert_eq!(loaded_model(&body), Some("b".into()));
    }

    #[test]
    fn draft_and_vision_only_for_qwen4() {
        let entry = config(Path::new("C:\\m\\Qwen4-35B-A3B-NVFP4.basalt"))["models"][0].clone();
        assert_eq!(entry["alias"], "qwen4-35b-a3b-nvfp4");
        assert_eq!(entry["drafter"], "dflash2");
        assert_eq!(entry["kv-pool"], "full");
        let entry = config(Path::new("C:\\m\\Otro.basalt"))["models"][0].clone();
        assert!(entry.get("drafter").is_none() && entry.get("vision").is_none() && entry.get("kv-pool").is_none());
    }

    #[test]
    fn the_other_models_of_the_folder_are_registered_after_the_chosen_one() {
        let dir = std::env::temp_dir().join(format!("aura-models-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(dir.join("carpeta.basalt")).unwrap();
        for name in ["Qwen4-A.basalt", "Qwen4-B.basalt", "Otro.BASALT", "notas.txt"] {
            std::fs::write(dir.join(name), "").unwrap();
        }
        let models = config(&dir.join("Qwen4-B.basalt"))["models"].clone();
        let aliases: Vec<&str> = models.as_array().unwrap().iter().filter_map(|m| m["alias"].as_str()).collect();
        assert_eq!(aliases, ["qwen4-b", "otro", "qwen4-a"]);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_served_model_is_the_one_in_memory() {
        let row = |id: &str, status: &str| json!({"id": id, "owned_by": "basalt", "status": {"value": status}});
        let body = json!({"data": [row("a", "unloaded"), row("b", "loaded")]});
        assert_eq!(served_model(&body), Some(json!("b")));
        let body = json!({"data": [row("a", "unloaded"), row("b", "unloaded")]});
        assert_eq!(served_model(&body), Some(json!("a")));
        assert_eq!(served_model(&json!({"data": []})), None);
    }

    #[test]
    fn files_and_cublas_are_checked() {
        let root = std::env::temp_dir().join(format!("aura-brain-{}", uuid::Uuid::new_v4()));
        let basalt = root.join("basalt");
        let kit = root.join("NVIDIA GPU Computing Toolkit").join("CUDA");
        std::fs::create_dir_all(basalt.join("bin")).unwrap();
        assert!(check_files(basalt.to_str().unwrap(), "").unwrap_err().contains("basalt.exe"));
        std::fs::write(basalt.join("bin").join("basalt.exe"), "").unwrap();
        assert!(check_files(basalt.to_str().unwrap(), "x.gguf").unwrap_err().contains(".basalt"));
        assert_eq!(find_cublas(&basalt, "".as_ref(), &root), None);
        for version in ["v13.0", "v13.2"] {
            let dir = kit.join(version).join("bin").join("x64");
            std::fs::create_dir_all(&dir).unwrap();
            CUBLAS.iter().for_each(|dll| std::fs::write(dir.join(dll), "").unwrap());
        }
        assert_eq!(find_cublas(&basalt, "".as_ref(), &root), Some(kit.join("v13.2").join("bin").join("x64")));
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn basalt_fits_only_an_rtx_40_with_8_and_32() {
        let card = parse_card("NVIDIA GeForce RTX 4060 Laptop GPU, 8188, 8.9\n").unwrap();
        assert_eq!(basalt_problem(Some(&card), 31.7), None);
        assert!(basalt_problem(Some(&card), 15.8).unwrap().contains("RAM"));
        assert!(basalt_problem(Some(&("RTX 4050".into(), 6141, "8.9".into())), 31.7).unwrap().contains("VRAM"));
        assert!(basalt_problem(Some(&("RTX 5090".into(), 32607, "12.0".into())), 63.0).unwrap().contains("RTX 40"));
        assert!(basalt_problem(None, 63.0).unwrap().contains("NVIDIA"));
    }

    #[test]
    fn only_known_pages_open_and_the_choice_has_a_default() {
        assert!(page_url("Gemma-4").unwrap().ends_with("jesdga/Gemma-4-Basalt"));
        assert_eq!(page_url("https://example.com"), None);
    }

    #[test]
    fn basalt_is_the_default_when_the_machine_fits_or_it_is_installed() {
        assert_eq!(chosen("", "", true), "basalt");
        assert_eq!(chosen("", "", false), "lm");
        assert_eq!(chosen("", "C:\\b", false), "basalt");
        assert_eq!(chosen("lm", "C:\\b", true), "lm");
        assert_eq!(chosen("basalt", "", false), "basalt");
    }

    #[cfg(windows)]
    #[tokio::test]
    async fn dropping_the_job_closes_the_process() {
        let mut child = Command::new("ping").args(["-n", "30", "127.0.0.1"]).stdout(Stdio::null()).spawn().unwrap();
        drop(job::Job::holding(&child).unwrap());
        tokio::time::timeout(Duration::from_secs(5), child.wait()).await.expect("sigue vivo").unwrap();
    }
}
