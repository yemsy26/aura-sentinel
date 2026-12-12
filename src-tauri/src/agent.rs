//! Motor de las misiones: Agente Local (agente para Bionic/LM Studio). Aura ejecuta
//! `python -m agente <carpeta> --json` y traduce su protocolo a los eventos que escucha la interfaz:
//! `agent-event` (el evento tal cual), `agent-step`, `file-updated` y `agent-ask-user`. Una sesión por carpeta y modelo conserva la
//! conversación entre mensajes.
//!
//! Protocolo (una línea JSON por mensaje): Aura envía `{"tipo":"tarea","texto":...,"revisar_plan":bool,"modo":...}` y, tras un evento
//! `confirmar`, `{"tipo":"respuesta","si":bool}`. El agente emite `listo`, `paso`, `archivos`, `nota`,
//! `aviso`, `progreso`, `error`, `confirmar` y, al acabar cada orden, `fin`. Las órdenes rápidas
//! (verificar, revisar, procesos, restaurar...) usan la misma sesión con `agent_order`.

use serde::Serialize;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::OnceLock;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{mpsc, Mutex};

pub(crate) const SERVERS: [&str; 2] = ["http://127.0.0.1:1235", "http://127.0.0.1:1234"]; // Bionic, LM Studio
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

// ── Estado de la misión ─────────────────────────────────────────────────────

static RUNNING: AtomicBool = AtomicBool::new(false);
static CANCELLED: AtomicBool = AtomicBool::new(false);
/// Lo que el usuario escribe mientras corre una tarea y aún no se ha mandado al motor; `None` si no hay tarea.
static INDICATIONS: std::sync::Mutex<Option<Vec<String>>> = std::sync::Mutex::new(None);

#[tauri::command]
pub fn send_indication(text: String) -> bool {
    let text = text.trim();
    match INDICATIONS.lock().unwrap_or_else(|e| e.into_inner()).as_mut() {
        Some(queue) if !text.is_empty() => {
            queue.push(text.to_string());
            true
        }
        _ => false,
    }
}

fn has_indications() -> bool {
    INDICATIONS.lock().unwrap_or_else(|e| e.into_inner()).as_ref().is_some_and(|q| !q.is_empty())
}

fn take_indications() -> Vec<String> {
    INDICATIONS.lock().unwrap_or_else(|e| e.into_inner()).as_mut().map(std::mem::take).unwrap_or_default()
}

/// Una sola misión a la vez; se libera al soltarse.
pub(crate) struct MissionLock;

impl MissionLock {
    pub(crate) fn try_lock() -> Option<Self> {
        (!RUNNING.swap(true, Ordering::SeqCst)).then_some(MissionLock)
    }
}

impl Drop for MissionLock {
    fn drop(&mut self) {
        RUNNING.store(false, Ordering::SeqCst);
    }
}

pub fn is_agent_cancelled() -> bool {
    CANCELLED.load(Ordering::SeqCst)
}

#[tauri::command]
pub fn cancel_agent_mission() -> bool {
    CANCELLED.store(true, Ordering::SeqCst);
    true
}

#[derive(Serialize, Clone)]
struct AgentEvent {
    step: u32,
    message: String,
    status: String,
}

pub fn emit_event(app: &AppHandle, step: u32, message: &str, status: &str) {
    let event = AgentEvent { step, message: message.to_string(), status: status.to_string() };
    let _ = app.emit("agent-step", event);
}

fn finish(status: &str, text: &str) -> String {
    json!({"status": status, "respuesta_conversacional": text}).to_string()
}

/// El `estado` del evento `fin` del motor, tal como lo pinta la interfaz.
fn mission_status(estado: &str) -> &'static str {
    match estado {
        "error" => "ERROR",
        "incompleta" => "INCOMPLETE",
        _ => "FINISH",
    }
}

// ── Instalación de Agente Local ─────────────────────────────────────────────

fn settings_path(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|dir| dir.join("motor.json"))
}

/// Hay código de Agente Local (puede faltar su entorno de Python).
pub fn has_engine(dir: &Path) -> bool {
    dir.join("agente").join("__main__.py").is_file()
}

/// Código y entorno listos para ejecutar `python -m agente`.
pub fn is_installation(dir: &Path) -> bool {
    has_engine(dir) && dir.join(".venv").join("Scripts").join("python.exe").is_file()
}

/// Dónde puede estar el motor, por orden: `motor/` del repositorio (se busca hacia arriba desde la carpeta de
/// trabajo y desde el ejecutable: sirve con `tauri dev`, start.bat y las carpetas target), `motor/` dentro de la
/// app instalada y `%USERPROFILE%\AgenteLocal` (instalaciones antiguas).
fn engine_candidates(app: &AppHandle) -> Vec<PathBuf> {
    let starts =
        [std::env::current_dir().ok(), std::env::current_exe().ok().and_then(|e| e.parent().map(Path::to_path_buf))];
    let mut found: Vec<PathBuf> = starts
        .into_iter()
        .flatten()
        .flat_map(|start| start.ancestors().take(6).map(|a| a.join("motor")).collect::<Vec<_>>())
        .collect();
    if let Ok(resources) = app.path().resource_dir() {
        found.push(resources.join("motor"));
    }
    if let Some(home) = std::env::var_os("USERPROFILE").map(PathBuf::from) {
        found.push(home.join("AgenteLocal"));
    }
    found
}

/// La primera instalación lista o, si ninguna lo está, el primer motor sin instalar (para ofrecer instalarlo).
fn default_installation(app: &AppHandle) -> Option<PathBuf> {
    let candidates = engine_candidates(app);
    let installed = candidates.iter().find(|dir| is_installation(dir));
    installed.or_else(|| candidates.iter().find(|dir| has_engine(dir))).cloned()
}

/// Carpeta de Agente Local: `AGENTE_LOCAL_DIR`, la guardada en motor.json o la ubicación por defecto.
pub fn installation_dir(app: &AppHandle) -> String {
    if let Ok(dir) = std::env::var("AGENTE_LOCAL_DIR") {
        return dir;
    }
    settings_path(app)
        .and_then(|path| std::fs::read_to_string(path).ok())
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .and_then(|value| value["carpeta"].as_str().map(str::to_string))
        .filter(|dir| !dir.is_empty())
        .or_else(|| default_installation(app).map(|dir| dir.to_string_lossy().into_owned()))
        .unwrap_or_default()
}

fn installation(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = installation_dir(app);
    if is_installation(Path::new(&dir)) {
        Ok(PathBuf::from(dir))
    } else if has_engine(Path::new(&dir)) {
        Err(format!(
            "Agente Local está en '{dir}' pero falta instalarlo (su entorno de Python). Abre Configuración → Motor → \
             Instalar motor, o ejecuta setup.ps1 (o {dir}\\instalar.bat)."
        ))
    } else {
        Err(format!(
            "No encuentro Agente Local en '{dir}'. Debe contener .venv\\Scripts\\python.exe y agente\\__main__.py \
             (ejecuta instalar.bat allí) o indica su carpeta en la configuración."
        ))
    }
}

#[tauri::command]
pub fn get_agent_settings(app: AppHandle) -> Value {
    let dir = installation_dir(&app);
    let path = Path::new(&dir);
    json!({"carpeta": dir, "instalado": is_installation(path), "motor": has_engine(path),
        "dependencias": is_installation(path) && requirements_changed(path)})
}

/// Las dependencias que pide el motor ya no son las que se instalaron (`instalar.bat` deja la copia en su .venv).
/// Una instalación anterior a esa copia se da por al día y la estrena aquí.
fn requirements_changed(dir: &Path) -> bool {
    let Ok(wanted) = std::fs::read_to_string(dir.join("requisitos.txt")) else { return false };
    let copy = dir.join(".venv").join("requisitos.instalados.txt");
    match std::fs::read_to_string(&copy) {
        Ok(installed) => installed.replace('\r', "") != wanted.replace('\r', ""),
        Err(_) => {
            let _ = std::fs::write(&copy, wanted);
            false
        }
    }
}

/// Cierra el agente si está ocioso, para que el instalador pueda sustituir sus archivos. Con una misión en curso, no.
pub(crate) async fn stop_idle_session() -> Result<(), String> {
    let mut slot = session().try_lock().map_err(|_| "Hay una misión en curso: actualiza cuando termine.")?;
    if let Some(old) = slot.take() {
        stop(old).await;
    }
    Ok(())
}

/// Abre en una consola visible el instalador del motor (crea su .venv, instala dependencias, pasa sus pruebas y
/// lo registra en Bionic/LM Studio). Termina con una pausa para que el usuario lea el resultado.
#[tauri::command]
pub fn install_engine(app: AppHandle) -> Result<String, String> {
    let dir = installation_dir(&app);
    if !has_engine(Path::new(&dir)) {
        return Err(format!("No hay código de Agente Local en '{dir}'."));
    }
    std::process::Command::new("cmd")
        .args(["/C", "start", "Instalar Agente Local", "/D", &dir, "instalar.bat"])
        .spawn()
        .map_err(|e| format!("No pude abrir el instalador: {e}"))?;
    Ok(dir)
}

/// `python -m agente.complementos <args> --json` en la instalación del motor: catálogo de motores complementarios
/// con su estado (o el resultado de desactivar uno).
async fn run_addons(app: &AppHandle, args: &[&str]) -> Result<Value, String> {
    let dir = installation(app)?;
    let mut command = Command::new(dir.join(".venv").join("Scripts").join("python.exe"));
    command.current_dir(&dir).env("PYTHONUTF8", "1").args(["-m", "agente.complementos"]).args(args).arg("--json");
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let output = command.output().await.map_err(|e| format!("No pude consultar los motores complementarios: {e}"))?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).trim().to_string());
    }
    serde_json::from_slice(&output.stdout)
        .map_err(|e| format!("Respuesta no válida de los motores complementarios: {e}"))
}

fn valid_addon(id: &str) -> Result<(), String> {
    let ok = !id.is_empty() && id.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-');
    if ok {
        Ok(())
    } else {
        Err("Identificador de motor complementario no válido.".into())
    }
}

#[tauri::command]
pub async fn get_addons(app: AppHandle) -> Result<Value, String> {
    run_addons(&app, &["listar"]).await
}

/// Al abrir Aura: pone los complementos instalados en la versión que fija este motor, sin esperar a una misión.
#[tauri::command]
pub async fn update_addons(app: AppHandle) -> Result<Value, String> {
    run_addons(&app, &["actualizar"]).await
}

/// Abre en una consola visible la activación (descarga la versión publicada o compila desde el repositorio).
#[tauri::command]
pub fn activate_addon(app: AppHandle, id: String) -> Result<(), String> {
    valid_addon(&id)?;
    let dir = installation(&app)?;
    std::process::Command::new("cmd")
        .args(["/C", "start", "Activar motor complementario", "/D"])
        .arg(&dir)
        .args([".venv\\Scripts\\python.exe", "-m", "agente.complementos", "activar", &id, "--pausa"])
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("No pude abrir la activación: {e}"))
}

#[tauri::command]
pub async fn deactivate_addon(app: AppHandle, id: String) -> Result<Value, String> {
    valid_addon(&id)?;
    run_addons(&app, &["desactivar", &id]).await
}

/// Abre en el navegador el repositorio del motor (solo los de GitHub que lista el catálogo).
#[tauri::command]
pub async fn open_addon_repo(app: AppHandle, id: String) -> Result<(), String> {
    let list = run_addons(&app, &["listar"]).await?;
    let repo = list
        .as_array()
        .and_then(|items| items.iter().find(|item| item["id"] == id.as_str()))
        .and_then(|item| item["repo"].as_str())
        .filter(|repo| repo.starts_with("https://github.com/"))
        .ok_or("Ese motor complementario no tiene repositorio en GitHub.")?
        .to_string();
    std::process::Command::new("rundll32")
        .args(["url.dll,FileProtocolHandler", &repo])
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// `python -m agente.extensiones <acción> [nombre]` (con datos por stdin): los servidores MCP y skills del usuario.
/// Contesta siempre con el estado completo.
async fn run_extensions(app: &AppHandle, args: &[&str], stdin: Option<String>) -> Result<Value, String> {
    let dir = installation(app)?;
    let mut command = Command::new(dir.join(".venv").join("Scripts").join("python.exe"));
    command.current_dir(&dir).env("PYTHONUTF8", "1").args(["-m", "agente.extensiones"]).args(args).arg("--json");
    command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let mut child = command.spawn().map_err(|e| format!("No pude consultar los MCP y skills: {e}"))?;
    if let Some(mut pipe) = child.stdin.take() {
        if let Some(text) = stdin {
            pipe.write_all(text.as_bytes()).await.map_err(|e| e.to_string())?;
        }
    }
    let output = child.wait_with_output().await.map_err(|e| e.to_string())?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).trim().to_string());
    }
    serde_json::from_slice(&output.stdout).map_err(|e| format!("Respuesta no válida de los MCP y skills: {e}"))
}

#[tauri::command]
pub async fn get_extensions(app: AppHandle) -> Result<Value, String> {
    run_extensions(&app, &["listar"], None).await
}

const EXTENSION_ACTIONS: [&str; 6] =
    ["mcp-activar", "mcp-desactivar", "mcp-quitar", "skill-activar", "skill-desactivar", "skill-quitar"];

/// Activar, desactivar o quitar un servidor MCP o un skill por su nombre.
#[tauri::command]
pub async fn extension_action(app: AppHandle, action: String, name: String) -> Result<Value, String> {
    let name_ok = !name.is_empty()
        && name.len() <= 40
        && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-' || c == '.');
    if !EXTENSION_ACTIONS.contains(&action.as_str()) || !name_ok {
        return Err("Acción o nombre no válidos.".into());
    }
    run_extensions(&app, &[&action, &name], None).await
}

/// Un servidor MCP es un programa que se ejecutará en este equipo: la interfaz pide confirmación con la orden completa antes.
#[tauri::command]
pub async fn add_mcp_server(app: AppHandle, server: Value) -> Result<Value, String> {
    run_extensions(&app, &["mcp-agregar"], Some(server.to_string())).await
}

/// «siempre» (se ofrece en toda misión) o «auto» (solo cuando la tarea lo pide).
#[tauri::command]
pub async fn set_mcp_mode(app: AppHandle, name: String, mode: String) -> Result<Value, String> {
    let name_ok = !name.is_empty()
        && name.len() <= 40
        && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-' || c == '.');
    if !name_ok || !["siempre", "auto"].contains(&mode.as_str()) {
        return Err("Modo o nombre no válidos.".into());
    }
    run_extensions(&app, &["mcp-modo", &name], Some(json!({"modo": mode}).to_string())).await
}

#[tauri::command]
pub async fn add_skill(app: AppHandle, name: String, text: String) -> Result<Value, String> {
    run_extensions(&app, &["skill-agregar"], Some(json!({"nombre": name, "texto": text}).to_string())).await
}

#[tauri::command]
pub async fn save_agent_settings(app: AppHandle, carpeta: String) -> Result<Value, String> {
    if !has_engine(Path::new(&carpeta)) {
        return Err(format!("'{carpeta}' no contiene Agente Local (falta agente\\__main__.py)."));
    }
    let path = settings_path(&app).ok_or("No hay carpeta de configuración de la app.")?;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    std::fs::write(&path, json!({"carpeta": carpeta}).to_string()).map_err(|e| e.to_string())?;
    // El próximo mensaje arranca con la nueva instalación; con una misión en curso no se espera.
    if let Ok(mut slot) = session().try_lock() {
        if let Some(old) = slot.take() {
            stop(old).await;
        }
    }
    Ok(get_agent_settings(app))
}

// ── Modelos ─────────────────────────────────────────────────────────────────

/// Servidor Basalt, opcional: no tiene /api/v1/models y sus modelos cargan solos con el primer pedido.
pub(crate) const BASALT: &str = "http://127.0.0.1:8088";

/// Los modelos de Basalt, con la forma de los de Bionic. Vacío si no está o lo que escucha no es Basalt.
pub(crate) fn basalt_rows(body: &Value) -> Vec<Value> {
    body["data"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["owned_by"] == "basalt")
        .filter(|row| !matches!(row["status"]["value"].as_str(), Some("failed" | "starting")))
        .map(|row| json!({"type": "llm", "key": row["id"], "loaded_instances": [{}]}))
        .collect()
}

/// Modelos LLM de Bionic o LM Studio y de Basalt; los cargados primero.
pub async fn list_models() -> Result<Vec<String>, String> {
    let client = reqwest::Client::builder().timeout(Duration::from_secs(4)).build().map_err(|e| e.to_string())?;
    let mut found: Option<Vec<Value>> = None;
    for base in SERVERS {
        let Ok(response) = client.get(format!("{base}/api/v1/models")).send().await else {
            continue;
        };
        let Ok(body) = response.json::<Value>().await else {
            continue;
        };
        found = Some(body["models"].as_array().cloned().unwrap_or_default());
        break;
    }
    if let Ok(response) = client.get(format!("{BASALT}/v1/models")).timeout(Duration::from_millis(700)).send().await {
        if let Ok(body) = response.json::<Value>().await {
            let rows = basalt_rows(&body);
            if !rows.is_empty() {
                found.get_or_insert_default().extend(rows);
            }
        }
    }
    match found {
        Some(models) => Ok(model_keys(&json!({ "models": models }))),
        None => Err("No responde Bionic (:1235) ni LM Studio (:1234). Abre Bionic para usar Agente Local.".into()),
    }
}

#[tauri::command]
pub async fn get_models() -> Result<Vec<String>, String> {
    list_models().await
}

/// El que el motor descarga por defecto (motor/agente/config.py): sin ninguno cargado, va el primero en vez del primero
/// de Bionic, que podía ser uno que no cabe en el equipo. No es un candado: se puede elegir cualquiera.
const RECOMMENDED_MODEL: &str = "qwen3.6-35b-a3b";

fn model_keys(body: &Value) -> Vec<String> {
    let mut models: Vec<(bool, String)> = body["models"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|model| model["type"] == "llm")
        .filter_map(|model| {
            let loaded = model["loaded_instances"].as_array().is_some_and(|i| !i.is_empty());
            Some((loaded, model["key"].as_str()?.to_string()))
        })
        .collect();
    models.sort_by_key(|(loaded, key)| (!loaded, key != RECOMMENDED_MODEL));
    models.into_iter().map(|(_, key)| key).collect()
}

/// Prueba si un modelo sirve para el agente (python -m agente --probar-modelo): lo carga si hace falta, le pide crear
/// un archivo con una herramienta y terminar, y dice si es apto, apto con límites o no apto, y por qué.
#[tauri::command]
pub async fn probe_model(app: AppHandle, model: String) -> Result<Value, String> {
    let Some(_lock) = MissionLock::try_lock() else {
        return Err("Hay una misión en curso: espera a que termine para probar un modelo.".into());
    };
    let dir = installation(&app)?;
    // Probar otro modelo descarga el de la sesión abierta: la próxima misión arranca un motor nuevo.
    if let Some(old) = session().lock().await.take() {
        stop(old).await;
    }
    let mut command = Command::new(dir.join(".venv").join("Scripts").join("python.exe"));
    command
        .args(["-m", "agente", "--probar-modelo", &model])
        .current_dir(&dir)
        .env("PYTHONUTF8", "1")
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let output = tokio::time::timeout(Duration::from_secs(900), command.output())
        .await
        .map_err(|_| "La prueba tardó más de 15 minutos (¿el modelo no cabe en el equipo?).".to_string())?
        .map_err(|e| format!("No pude iniciar Agente Local: {e}"))?;
    let text = String::from_utf8_lossy(&output.stdout);
    probe_result(&text).ok_or_else(|| {
        let last = text.lines().rev().find(|l| !l.trim().is_empty()).unwrap_or("sin salida");
        format!("La prueba no devolvió resultado: {last}")
    })
}

/// La última línea JSON con veredicto (antes van los avisos de la carga).
fn probe_result(stdout: &str) -> Option<Value> {
    stdout
        .lines()
        .rev()
        .find_map(|line| serde_json::from_str::<Value>(line.trim()).ok().filter(|v| v.get("veredicto").is_some()))
}

// ── Misiones pendientes (plan de Agente Local con pasos sin marcar) ─────────

/// El mismo criterio que `seguimiento` (motor/agente/en_curso.py): si difieren, la app añade el perfil a un «ok, sigue»
/// y rehace la base de «Ver cambios» en mitad de la tarea.
fn is_resume(text: &str) -> bool {
    const ONE_WORD: &str = "conti sigu segu retom reanud termin finaliz";
    const FILLER: &str = "ok okey vale bien bueno si ya ahora entonces por favor porfa y";
    const VERBS: &str = "continua continue continuar continuemos continuamos continuen sigue siga sigamos sigan \
        seguimos seguir segui retoma retome retomar retomemos retomamos reanuda reanude reanudar reanudemos reanudamos \
        termina termine terminar terminemos terminamos finaliza finalizar finalice finalicemos finalizamos";
    let plain: String = text.to_lowercase().chars().map(|c| match c {
        'á' => 'a', 'é' => 'e', 'í' => 'i', 'ó' => 'o', 'ú' => 'u', other => other,
    }).collect();
    let mut words = plain.split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).peekable();
    let Some(&first) = words.peek() else { return false };
    // Una sola palabra no puede ser un encargo nuevo: así también valen las erratas («contiua»).
    if words.clone().count() == 1 && (first == "resume" || ONE_WORD.split(' ').any(|stem| first.starts_with(stem))) {
        return true;
    }
    let Some(verb) = words.find(|w| !FILLER.split(' ').any(|f| f == *w)) else { return false };
    VERBS.split_whitespace().filter_map(|form| verb.strip_prefix(form)).any(|rest| {
        let rest = ["me", "nos", "se"].iter().find_map(|p| rest.strip_prefix(p)).unwrap_or(rest);
        ["", "lo", "la", "los", "las", "le"].contains(&rest)
    })
}

/// Misión a medio hacer en la carpeta: el plan tiene pasos sin marcar. El objetivo es la última
/// petición del usuario en el registro del agente (no un "continúa").
pub fn pending_mission(workspace: &Path) -> Option<Value> {
    let plan = std::fs::read_to_string(workspace.join(".agente").join("plan.md")).ok()?;
    let steps: Vec<&str> = plan.lines().filter(|line| line.starts_with("- [")).collect();
    let done = steps.iter().filter(|line| line.starts_with("- [x]")).count();
    if steps.is_empty() || done == steps.len() {
        return None;
    }
    let log = std::fs::read_to_string(workspace.join(".agente").join("registro.log")).unwrap_or_default();
    let objective = log
        .lines()
        .rev()
        .filter_map(|line| line.split_once("] USUARIO: ").map(|(_, text)| text.trim()))
        .find(|text| !is_resume(text))
        .map_or_else(|| plan_step_text(steps[done]).to_string(), str::to_string);
    Some(json!({"objective": objective, "workspace": workspace.to_string_lossy(), "step": done,
                "role": format!("{done}/{} pasos", steps.len())}))
}

#[tauri::command]
pub fn get_pending_mission(workspace_path: Option<String>) -> Option<Value> {
    pending_mission(Path::new(&workspace_path.filter(|w| !w.is_empty())?))
}

#[tauri::command]
pub fn dismiss_pending_mission(workspace_path: String) -> Result<(), String> {
    let dir = Path::new(&workspace_path).join(".agente");
    std::fs::rename(dir.join("plan.md"), dir.join("plan_descartado.md")).map_err(|e| e.to_string())
}

// ── Sesión con el proceso del agente ────────────────────────────────────────

struct Session {
    workspace: String,
    model: String,
    child: Child,
    stdin: ChildStdin,
    events: mpsc::UnboundedReceiver<Value>,
}

fn session() -> &'static Mutex<Option<Session>> {
    static SESSION: OnceLock<Mutex<Option<Session>>> = OnceLock::new();
    SESSION.get_or_init(|| Mutex::new(None))
}

fn log_path() -> PathBuf {
    std::env::temp_dir().join("aura_agente_local.log")
}

fn log_tail() -> String {
    let text = std::fs::read_to_string(log_path()).unwrap_or_default();
    let start = text.char_indices().rev().nth(1500).map_or(0, |(i, _)| i);
    text[start..].trim().to_string()
}

async fn spawn(dir: &Path, workspace: &str, model: &str) -> Result<Session, String> {
    let python = dir.join(".venv").join("Scripts").join("python.exe");
    let log = std::fs::File::create(log_path()).map_err(|e| e.to_string())?;
    let mut command = Command::new(&python);
    command.args(["-m", "agente", workspace, "--json"]);
    if !model.is_empty() {
        command.args(["--modelo", model]);
    }
    command
        .current_dir(dir)
        .env("PYTHONUTF8", "1")
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(log))
        .kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let mut child = command.spawn().map_err(|e| format!("No pude iniciar Agente Local ({}): {e}", python.display()))?;
    let stdin = child.stdin.take().ok_or("Agente Local sin entrada estándar")?;
    let stdout = child.stdout.take().ok_or("Agente Local sin salida estándar")?;
    let (sender, events) = mpsc::unbounded_channel();
    tokio::spawn(async move {
        let mut lines = BufReader::new(stdout).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            if let Ok(event) = serde_json::from_str::<Value>(&line) {
                if sender.send(event).is_err() {
                    break;
                }
            }
        } // al cerrarse la salida, el canal se cierra y recv() devuelve None
    });
    Ok(Session { workspace: workspace.into(), model: model.into(), child, stdin, events })
}

/// Detiene el agente. Lo que lanzó (servidores en segundo plano, el comando en curso) va en sus trabajos de Windows
/// (motor/agente/procesos.py) y Windows lo cierra al morir el motor. Sin `taskkill /T`: decidía por el número del
/// proceso padre, que Windows reutiliza, y podía cerrar consolas y programas del usuario.
async fn stop(mut session: Session) {
    let _ = session.child.kill().await;
}

async fn send(session: &mut Session, order: Value) -> Result<(), String> {
    let line = format!("{order}\n");
    session.stdin.write_all(line.as_bytes()).await.map_err(|e| e.to_string())?;
    session.stdin.flush().await.map_err(|e| e.to_string())
}

enum Next {
    Event(Value),
    Indications,
    Cancelled,
    Closed,
}

async fn next(session: &mut Session) -> Next {
    loop {
        tokio::select! {
            event = session.events.recv() => return event.map_or(Next::Closed, Next::Event),
            _ = tokio::time::sleep(Duration::from_millis(250)) => {
                if is_agent_cancelled() {
                    return Next::Cancelled;
                }
                if has_indications() {
                    return Next::Indications;
                }
            }
        }
    }
}

// ── Traducción de eventos ───────────────────────────────────────────────────

pub(crate) fn step_status(tool: &str, error: bool) -> &'static str {
    match tool {
        _ if error => "ERROR",
        "verificar" | "revisar" | "ver_pantalla" => "VALIDATING",
        "plan" | "paso_hecho" => "DECISION",
        "terminar" | "escribir" | "editar" | "crear_bat" | "restaurar" | "ejecutar" | "git" => "SUCCESS",
        _ => "ACTION",
    }
}

/// Texto del paso con las marcas que la telemetría de la interfaz ya reconoce.
pub(crate) fn step_message(event: &Value, workspace: &str) -> String {
    let text = |key: &str| event[key].as_str().unwrap_or_default();
    let tool = text("herramienta");
    let plan_items: Vec<&str> = text("plan").lines().filter(|line| line.starts_with("- [")).collect();
    if tool == "plan" && !plan_items.is_empty() {
        let phases: Vec<String> = plan_items
            .iter()
            .enumerate()
            .map(|(i, line)| format!("Fase {}: {}", i + 1, plan_step_text(line)))
            .collect();
        return format!("Plan generado: {}", phases.join(" | "));
    }
    let error = event["error"].as_bool().unwrap_or(false);
    if tool == "paso_hecho" && !error {
        let done = plan_items.iter().filter(|line| line.starts_with("- [x]")).count();
        if done > 0 {
            return format!("[FASE {done} COMPLETADA] {}", text("resultado"));
        }
    }
    let detail = short_path(text("detalle"), workspace);
    let result = text("resultado");
    let arrow = if result.is_empty() { String::new() } else { format!(" → {result}") };
    // En un error, la primera línea concreta del informe dice qué falla ("- texto cortado ...").
    let reason = if error {
        text("salida")
            .lines()
            .skip(1)
            .map(str::trim)
            .find(|line| line.starts_with("- "))
            .map(|line| format!(" · {}", line.trim_start_matches("- ")))
            .unwrap_or_default()
    } else {
        String::new()
    };
    format!("[{}] {detail}{arrow}{reason}", tool.to_uppercase()).replace("]  →", "] →")
}

fn plan_step_text(line: &str) -> &str {
    let rest = line.get(5..).unwrap_or_default().trim_start(); // tras "- [ ]" o "- [x]"
    let rest = rest.split_once(". ").filter(|(n, _)| n.chars().all(|c| c.is_ascii_digit())).map_or(rest, |(_, t)| t);
    rest.split(" — ").next().unwrap_or(rest)
}

fn short_path<'a>(text: &'a str, workspace: &str) -> &'a str {
    text.strip_prefix(workspace).map_or(text, |rest| rest.trim_start_matches(['\\', '/']))
}

/// Ruta absoluta con los separadores de Windows, igual que las pestañas abiertas del editor.
pub(crate) fn workspace_file(workspace: &str, file: &str) -> PathBuf {
    Path::new(workspace).join(file).components().collect()
}

fn forward(app: &AppHandle, workspace: &str, event: &Value, step: &mut u32) {
    let _ = app.emit("agent-event", event); // la interfaz pinta tarjetas con el evento completo
    let text = |key: &str| event[key].as_str().unwrap_or_default().to_string();
    match event["tipo"].as_str().unwrap_or_default() {
        "paso" => {
            *step = event["paso"].as_u64().unwrap_or(*step as u64) as u32;
            let status = step_status(&text("herramienta"), event["error"].as_bool().unwrap_or(false));
            emit_event(app, *step, &step_message(event, workspace), status);
        }
        "archivos" => {
            for file in event["rutas"].as_array().into_iter().flatten().filter_map(Value::as_str) {
                let path = workspace_file(workspace, file);
                let _ = app.emit("file-updated", json!({"path": path.to_string_lossy()}));
            }
        }
        "nota" => emit_event(app, *step, text("texto").trim_start_matches("· "), "PLANNING"),
        "aviso" => emit_event(app, *step, &text("texto"), "WARNING"),
        "error" => emit_event(app, *step, &text("texto"), "ERROR"),
        _ => {} // progreso: la interfaz ya muestra el paso en curso
    }
}

async fn confirm(app: &AppHandle, session: &mut Session, command: &str, reason: &str) -> Result<(), String> {
    // El motor dice por qué pide permiso (destructivo, o conectarse/publicar fuera del equipo).
    let reason = if reason.is_empty() { "ejecutar un comando potencialmente destructivo" } else { reason };
    let answer = crate::ask_user::ask_user_async(
        app,
        format!("El agente quiere {reason}:\n{command}"),
        vec!["Permitir".into(), "Bloquear".into()],
        "Agente Local".into(),
    )
    .await
    .unwrap_or_default();
    send(session, json!({"tipo": "respuesta", "si": answer == "Permitir"})).await
}

/// Pregunta del agente (herramienta `preguntar`): opciones y respuesta libre en la interfaz.
async fn answer_question(app: &AppHandle, session: &mut Session, event: &Value) -> Result<(), String> {
    let question = event["pregunta"].as_str().unwrap_or_default().to_string();
    let options = event["opciones"]
        .as_array()
        .map(|o| o.iter().filter_map(|x| x.as_str().map(str::to_string)).collect())
        .unwrap_or_default();
    let asked = crate::ask_user::ask_user_async(app, question, options, "pregunta".into()).await;
    match answer_order(asked, is_agent_cancelled())? {
        Some(order) => send(session, order).await,
        None => Ok(()), // sin respuesta: el bucle ve la cancelación y cierra el motor
    }
}

/// Lo que se envía al motor tras una pregunta. Al cancelar no se le manda nada: una respuesta vacía le haría seguir.
fn answer_order(asked: Result<String, String>, cancelled: bool) -> Result<Option<Value>, String> {
    match asked {
        Ok(answer) => Ok(Some(json!({"tipo": "respuesta", "texto": answer}))),
        Err(_) if cancelled => Ok(None),
        Err(error) => Err(error),
    }
}

/// Preferencias del perfil local, para que el agente las conozca desde el primer mensaje.
fn with_profile(app: &AppHandle, workspace: &str, message: String) -> String {
    let snapshot = crate::user_profile::load(app, Some(workspace)).unwrap_or_default();
    let context = crate::user_profile::prompt_context(&snapshot);
    if context.trim().is_empty() {
        message
    } else {
        format!("{message}\n\n(Perfil del usuario, tenlo en cuenta: {})", context.trim())
    }
}

// ── Misión y órdenes ────────────────────────────────────────────────────────

/// Por qué terminó una orden sin su evento `fin`: estado para la interfaz y texto.
type Halt = (&'static str, String);

/// Modelo pedido si Bionic lo conoce; vacío = el de agente.json.
async fn known_model(model: Option<String>) -> String {
    let model = model.unwrap_or_default();
    let known = list_models().await.unwrap_or_default();
    if known.contains(&model) {
        model
    } else {
        String::new()
    }
}

fn reusable(session: &mut Session, workspace: &str, model: Option<&str>) -> bool {
    session.workspace == workspace
        && model.is_none_or(|m| session.model == m)
        && matches!(session.child.try_wait(), Ok(None))
}

/// Sesión para la carpeta: la abierta si sirve (`model` None = con cualquier modelo) o una nueva
/// esperando su `listo`. Devuelve también si es nueva.
async fn ready_session(
    app: &AppHandle,
    workspace: &str,
    model: Option<&str>,
    previous: Option<Session>,
) -> Result<(Session, bool), Halt> {
    let mut previous = previous;
    if previous.as_mut().is_some_and(|s| reusable(s, workspace, model)) {
        return Ok((previous.unwrap(), false));
    }
    if let Some(old) = previous {
        stop(old).await;
    }
    let dir = installation(app).map_err(|reason| ("ERROR", reason))?;
    emit_event(
        app,
        0,
        "[AGENTE LOCAL] Iniciando el motor (si el modelo no está cargado, tarda un minuto)...",
        "PLANNING",
    );
    let mut fresh = spawn(&dir, workspace, model.unwrap_or_default()).await.map_err(|e| ("ERROR", e))?;
    let mut step = 0;
    loop {
        match next(&mut fresh).await {
            Next::Event(event) if event["tipo"] == "listo" => {
                let _ = app.emit("agent-event", &event);
                let info = format!(
                    "[AGENTE LOCAL] Listo · modelo {} · contexto {} tokens",
                    event["modelo"].as_str().unwrap_or("?"),
                    event["contexto"]
                );
                emit_event(app, 0, &info, "PLANNING");
                return Ok((fresh, true));
            }
            Next::Event(event) if event["tipo"] == "error" => {
                let _ = app.emit("agent-event", &event);
                stop(fresh).await;
                return Err(("ERROR", event["texto"].as_str().unwrap_or("Error al iniciar Agente Local.").to_string()));
            }
            Next::Event(event) => forward(app, workspace, &event, &mut step),
            Next::Indications => {} // se envían cuando empiece la tarea
            Next::Cancelled => {
                stop(fresh).await;
                return Err(("CANCELLED", "Inicio de Agente Local cancelado.".into()));
            }
            Next::Closed => return Err(("ERROR", format!("Agente Local se cerró al iniciar.\n{}", log_tail()))),
        }
    }
}

/// Envía una orden y reenvía sus eventos hasta el `fin`, que devuelve; la sesión vuelve a `slot`.
async fn run_order(
    app: &AppHandle,
    workspace: &str,
    mut current: Session,
    order: Value,
    slot: &mut Option<Session>,
) -> Result<Value, Halt> {
    let is_task = order["tipo"] == "tarea";
    send(&mut current, order).await.map_err(|e| ("ERROR", e))?;
    let mut step = 0;
    loop {
        if is_task {
            for text in take_indications() {
                send(&mut current, json!({"tipo": "indicacion", "texto": text})).await.map_err(|e| ("ERROR", e))?;
            }
        }
        match next(&mut current).await {
            Next::Indications => {}
            Next::Event(event) => match event["tipo"].as_str().unwrap_or_default() {
                "fin" => {
                    let _ = app.emit("agent-event", &event);
                    *slot = Some(current); // la conversación sigue en el próximo mensaje
                    return Ok(event);
                }
                "confirmar" => {
                    let _ = app.emit("agent-event", &event);
                    let command = event["comando"].as_str().unwrap_or_default().to_string();
                    let reason = event["motivo"].as_str().unwrap_or_default().to_string();
                    confirm(app, &mut current, &command, &reason).await.map_err(|e| ("ERROR", e))?;
                }
                "pregunta" => {
                    let _ = app.emit("agent-event", &event);
                    answer_question(app, &mut current, &event).await.map_err(|e| ("ERROR", e))?;
                }
                _ => forward(app, workspace, &event, &mut step),
            },
            Next::Cancelled => {
                stop(current).await;
                return Err((
                    "CANCELLED",
                    "Misión cancelada: detuve el agente y sus procesos. Escribe 'continúa' para retomarla.".into(),
                ));
            }
            Next::Closed => return Err(("ERROR", format!("Agente Local se cerró inesperadamente.\n{}", log_tail()))),
        }
    }
}

/// Ejecuta un mensaje del chat con Agente Local y devuelve la respuesta final en el formato de la interfaz.
#[tauri::command]
pub async fn process_user_prompt(
    user_message: String,
    workspace_path: String,
    model: Option<String>,
    mode: Option<String>,
    app_handle: AppHandle,
) -> Result<String, String> {
    let Some(_lock) = MissionLock::try_lock() else {
        return Ok(finish("FINISH", "⚠️ Ya hay una misión en curso. Espera a que termine o cancélala."));
    };
    CANCELLED.store(false, Ordering::SeqCst);
    *INDICATIONS.lock().unwrap_or_else(|e| e.into_inner()) = Some(Vec::new());
    let mut message = user_message;
    if message.to_lowercase().starts_with("[user]") {
        message = message[6..].trim().to_string(); // historiales pegados por error
    }
    if let Some(idx) = message.find("[SYSTEM]") {
        message.truncate(idx);
    }
    let message = message.trim().to_string();
    // Asistido: el usuario aprueba el plan antes y da los permisos. Autónomo: no se le pregunta nada.
    let review_plan = mode.as_deref() == Some("asistido") && !is_resume(&message);
    if !is_resume(&message) {
        let ws = workspace_path.clone(); // base de "Ver cambios" para esta misión (lee disco: fuera del runtime)
        let _ = tokio::task::spawn_blocking(move || crate::ide::snapshot_workspace(&ws)).await;
    }
    let model = known_model(model).await;
    let mut slot = session().lock().await;
    let result = match ready_session(&app_handle, &workspace_path, Some(&model), slot.take()).await {
        Ok((current, new_session)) => {
            let text = if new_session && !is_resume(&message) {
                with_profile(&app_handle, &workspace_path, message)
            } else {
                message
            };
            run_order(
                &app_handle,
                &workspace_path,
                current,
                json!({"tipo": "tarea", "texto": text, "revisar_plan": review_plan, "modo": mode}),
                &mut slot,
            )
            .await
        }
        Err(halt) => Err(halt),
    };
    let unsent = INDICATIONS.lock().unwrap_or_else(|e| e.into_inner()).take().unwrap_or_default();
    let note = if unsent.is_empty() {
        String::new()
    } else {
        format!("\n\nNo llegué a enviar al agente lo que escribiste: {}", unsent.join(" | "))
    };
    Ok(match result {
        Ok(fin) => {
            let status = mission_status(fin["estado"].as_str().unwrap_or_default());
            finish(status, &format!("{}{note}", fin["respuesta"].as_str().unwrap_or_default()))
        }
        Err((status, text)) => finish(status, &format!("{text}{note}")),
    })
}

const ORDERS: [&str; 8] = ["verificar", "revisar", "plan", "procesos", "detener", "restaurar", "regla", "nuevo"];

/// Órdenes rápidas de la interfaz. Devuelve el evento `fin` (respuesta, uso del contexto y, en
/// `procesos`, la lista estructurada en `datos`).
#[tauri::command]
pub async fn agent_order(order: Value, workspace_path: String, app_handle: AppHandle) -> Result<Value, String> {
    let kind = order["tipo"].as_str().unwrap_or_default().to_string();
    if !ORDERS.contains(&kind.as_str()) {
        return Err(format!("Orden no permitida: {kind}"));
    }
    let Some(_lock) = MissionLock::try_lock() else {
        return Err("El agente está trabajando en una misión; espera a que termine.".into());
    };
    CANCELLED.store(false, Ordering::SeqCst);
    let mut slot = session().lock().await;
    let live = slot.as_mut().is_some_and(|s| reusable(s, &workspace_path, None));
    if !live && matches!(kind.as_str(), "procesos" | "detener" | "nuevo") {
        // Sin sesión no hay procesos ni historial: no se arranca el agente (ni se carga el modelo) para nada.
        let text = if kind == "nuevo" { "Conversación nueva." } else { "No hay procesos del agente en marcha." };
        return Ok(json!({"tipo": "fin", "orden": kind, "estado": "ok", "datos": [], "respuesta": text}));
    }
    let (current, _) =
        ready_session(&app_handle, &workspace_path, None, slot.take()).await.map_err(|(_, text)| text)?;
    run_order(&app_handle, &workspace_path, current, order, &mut slot).await.map_err(|(_, text)| text)
}

/// Reglas del usuario y lecciones aprendidas que el agente aplica en cada tarea.
#[tauri::command]
pub fn get_agent_rules(app: AppHandle) -> Value {
    let dir = PathBuf::from(installation_dir(&app));
    let read = |name: &str| std::fs::read_to_string(dir.join(name)).unwrap_or_default();
    json!({"reglas": read("reglas.md"), "lecciones": read("lecciones.md")})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_cancelled_question_sends_no_answer() {
        assert_eq!(answer_order(Err("cancelada".into()), true), Ok(None));
        assert_eq!(answer_order(Err("sin ventana".into()), false), Err("sin ventana".into()));
        assert_eq!(answer_order(Ok("sí".into()), false), Ok(Some(json!({"tipo": "respuesta", "texto": "sí"}))));
    }

    #[test]
    fn notices_changed_engine_requirements() {
        let dir = std::env::temp_dir().join(format!("aura-requisitos-{}", std::process::id()));
        std::fs::create_dir_all(dir.join(".venv")).unwrap();
        std::fs::write(dir.join("requisitos.txt"), "a==1\r\n").unwrap();
        assert!(!requirements_changed(&dir)); // instalación anterior a la copia: la estrena
        std::fs::write(dir.join("requisitos.txt"), "a==1\n").unwrap();
        assert!(!requirements_changed(&dir));
        std::fs::write(dir.join("requisitos.txt"), "a==2\n").unwrap();
        assert!(requirements_changed(&dir));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn statuses_match_the_interface_palette() {
        assert_eq!(step_status("escribir", false), "SUCCESS");
        assert_eq!(step_status("escribir", true), "ERROR");
        assert_eq!(step_status("verificar", false), "VALIDATING");
        assert_eq!(step_status("ver_pantalla", false), "VALIDATING");
        assert_eq!(step_status("plan", false), "DECISION");
        assert_eq!(step_status("leer", false), "ACTION");
    }

    #[test]
    fn an_unfinished_mission_is_not_reported_as_finished() {
        assert_eq!(mission_status("incompleta"), "INCOMPLETE");
        assert_eq!(mission_status("error"), "ERROR");
        assert_eq!(mission_status("ok"), "FINISH");
        assert_eq!(mission_status(""), "FINISH");
    }

    #[test]
    fn plan_and_completed_steps_feed_the_phase_bar() {
        let plan = "- [x] 1. Crear juego.py — hecho\n- [ ] 2. Tests";
        let event = json!({"herramienta": "plan", "plan": plan, "resultado": "OK"});
        assert_eq!(step_message(&event, "C:\\ws"), "Plan generado: Fase 1: Crear juego.py | Fase 2: Tests");
        let done = json!({"herramienta": "paso_hecho", "plan": plan, "resultado": "Paso 1 hecho"});
        assert_eq!(step_message(&done, "C:\\ws"), "[FASE 1 COMPLETADA] Paso 1 hecho");
        let rejected =
            json!({"herramienta": "paso_hecho", "plan": plan, "error": true, "resultado": "RECHAZADO: falta"});
        assert_eq!(step_message(&rejected, "C:\\ws"), "[PASO_HECHO] → RECHAZADO: falta");
    }

    #[test]
    fn errors_show_the_first_concrete_reason() {
        let event = json!({"herramienta": "ver_pantalla", "detalle": "index.html", "error": true,
            "resultado": "VISUAL: PROBLEMAS en index.html",
            "salida": "VISUAL: PROBLEMAS en index.html\nComprobación automática:\n- texto cortado: 'Puntos'\n- otro"});
        assert_eq!(
            step_message(&event, "C:\\ws"),
            "[VER_PANTALLA] index.html → VISUAL: PROBLEMAS en index.html · texto cortado: 'Puntos'"
        );
    }

    #[test]
    fn paths_are_shortened_and_normalized() {
        let event = json!({"herramienta": "escribir", "detalle": "C:\\ws\\src\\a.py", "resultado": "OK creado"});
        assert_eq!(step_message(&event, "C:\\ws"), "[ESCRIBIR] src\\a.py → OK creado");
        assert_eq!(workspace_file("C:\\ws", "src/a.py"), PathBuf::from("C:\\ws\\src\\a.py"));
        assert_eq!(workspace_file("C:\\ws", "C:\\ws\\b.py"), PathBuf::from("C:\\ws\\b.py"));
    }

    #[test]
    fn loaded_models_come_first() {
        let body = json!({"models": [
            {"type": "llm", "key": "a", "loaded_instances": []},
            {"type": "embedding", "key": "e", "loaded_instances": []},
            {"type": "llm", "key": "b", "loaded_instances": [{"id": "b"}]}
        ]});
        assert_eq!(model_keys(&body), vec!["b", "a"]);
    }

    #[test]
    fn with_none_loaded_the_recommended_goes_first() {
        let body = json!({"models": [
            {"type": "llm", "key": "recursivesi/flint", "loaded_instances": []},
            {"type": "llm", "key": RECOMMENDED_MODEL, "loaded_instances": []},
            {"type": "llm", "key": "otro", "loaded_instances": [{"id": "otro"}]}
        ]});
        assert_eq!(model_keys(&body), vec!["otro", RECOMMENDED_MODEL, "recursivesi/flint"]);
    }

    #[test]
    fn basalt_models_are_listed_as_loaded_and_others_ignored() {
        let body = json!({"data": [
            {"id": "qwen4", "owned_by": "basalt", "status": {"value": "unloaded"}},
            {"id": "roto", "owned_by": "basalt", "status": {"value": "failed"}},
            {"id": "ajeno", "owned_by": "llamacpp"}
        ]});
        assert_eq!(model_keys(&json!({"models": basalt_rows(&body)})), vec!["qwen4"]);
    }

    #[test]
    fn probe_result_is_the_last_json_line_with_a_verdict() {
        let out = "No hay modelo cargado: lo cargo ...\nServidor: x\n{\"tipo\": 1}\n{\"modelo\": \"m\", \"veredicto\": \"apto\"}\n";
        assert_eq!(probe_result(out).unwrap()["veredicto"], "apto");
        assert!(probe_result("Servidor: x\n[OK] cargado\n").is_none());
    }

    // Lo esperado es lo que responde `seguimiento` en motor/agente/en_curso.py a cada frase.
    #[test]
    fn resume_is_recognized_like_the_engine_does() {
        for text in [
            "continúa", "Continua", "ok, sigue", "reanuda", "termina lo que falta", "¡Sí, continúa!",
            "vale sigue con la tarea", "por favor retoma", "continau", "contiua", "sigamos", "termínalo",
            "finalízalo", "ya, síguelo", "resume", "continúa y añade un botón", "Seguir", "finaliza",
        ] {
            assert!(is_resume(text), "{text}");
        }
        for text in [
            "Seguridad: revisa el login", "Terminal de ventas en Python", "continuidad de negocio: haz un informe",
            "resume este documento", "crea una web", "ok", "sí", "arregla el error", "seguimiento de pedidos en una web",
            "",
        ] {
            assert!(!is_resume(text), "{text}");
        }
    }

    #[test]
    fn pending_mission_comes_from_the_agent_plan() {
        let ws = std::env::temp_dir().join(format!("aura_pend_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&ws);
        std::fs::create_dir_all(ws.join(".agente")).unwrap();
        assert!(pending_mission(&ws).is_none());
        std::fs::write(ws.join(".agente").join("plan.md"), "# Plan\n- [x] 1. Crear index.html\n- [ ] 2. Probar\n")
            .unwrap();
        std::fs::write(
            ws.join(".agente").join("registro.log"),
            "[10:00:00] USUARIO: crea un catálogo\n[10:05:00] USUARIO: continúa\n",
        )
        .unwrap();
        let pending = pending_mission(&ws).unwrap();
        assert_eq!(pending["objective"], "crea un catálogo");
        assert_eq!(pending["step"], 1);
        dismiss_pending_mission(ws.to_string_lossy().into_owned()).unwrap();
        assert!(pending_mission(&ws).is_none());
        let _ = std::fs::remove_dir_all(&ws);
    }
}
