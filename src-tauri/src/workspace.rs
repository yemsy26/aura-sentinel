//! Espacio de trabajo para la interfaz: árbol de archivos, lectura y guardado desde el editor e
//! historial del chat (`.fenix_chat.json`, oculto en Windows).

use ignore::WalkBuilder;
use serde::{Deserialize, Serialize};
use std::path::Path;
use tokio::fs;

#[derive(Serialize, Deserialize, Debug)]
pub struct FileNode {
    pub name: String,
    pub path: String,
    pub parent_path: Option<String>,
    pub is_dir: bool,
}

#[derive(Serialize, Deserialize, Debug, Clone)]
pub struct ChatMessage {
    pub sender: String,
    pub text: String,
    pub timestamp: String,
}

const IGNORED: [&str; 5] = [".git", "node_modules", "__pycache__", ".venv", ".agente"];
const BINARY: [&str; 15] =
    ["pyc", "exe", "dll", "bin", "iso", "png", "jpg", "jpeg", "gif", "ico", "wasm", "pdf", "zip", "tar", "gz"];

/// Marca el archivo como oculto en Windows (el historial no debe ensuciar la carpeta del usuario).
pub(crate) fn hide_file(path: &Path) {
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        let mut wide: Vec<u16> = path.as_os_str().encode_wide().collect();
        wide.push(0);
        extern "system" {
            fn GetFileAttributesW(lpFileName: *const u16) -> u32;
            fn SetFileAttributesW(lpFileName: *const u16, dwFileAttributes: u32) -> i32;
        }
        const INVALID_FILE_ATTRIBUTES: u32 = 0xFFFF_FFFF;
        const FILE_ATTRIBUTE_HIDDEN: u32 = 0x2;
        // SAFETY: `wide` es una ruta UTF-16 terminada en cero que vive durante ambas llamadas.
        unsafe {
            let attr = GetFileAttributesW(wide.as_ptr());
            if attr != INVALID_FILE_ATTRIBUTES && attr & FILE_ATTRIBUTE_HIDDEN == 0 {
                SetFileAttributesW(wide.as_ptr(), attr | FILE_ATTRIBUTE_HIDDEN);
            }
        }
    }
    #[cfg(not(windows))]
    let _ = path;
}

fn is_system_path(path: &Path) -> bool {
    let text = path.to_string_lossy().to_lowercase();
    ["\\windows\\", "/windows/", "\\system32", "/etc/"].iter().any(|p| text.contains(p))
}

/// Recorre la carpeta respetando .gitignore, sin ocultos ni carpetas de herramientas. Las carpetas
/// ilegibles (p. ej. marcadores de OneDrive sin descargar) se omiten en vez de cortar el recorrido.
pub fn walk(path: &Path) -> impl Iterator<Item = ignore::DirEntry> {
    WalkBuilder::new(path)
        .hidden(true)
        .git_ignore(true)
        .filter_entry(|e| {
            let name = e.file_name().to_string_lossy();
            !IGNORED.contains(&name.as_ref()) && !name.ends_with(".pyc")
        })
        .build()
        .filter_map(Result::ok)
}

pub fn workspace_tree(path: &str) -> Vec<FileNode> {
    walk(Path::new(path))
        .map(|entry| FileNode {
            name: entry.file_name().to_string_lossy().into_owned(),
            path: entry.path().to_string_lossy().into_owned(),
            parent_path: entry.path().parent().map(|p| p.to_string_lossy().into_owned()),
            is_dir: entry.file_type().is_some_and(|t| t.is_dir()),
        })
        .collect()
}

#[tauri::command]
pub fn get_current_directory() -> String {
    // El espacio por defecto vive en <proyecto>/workspace, fuera de src-tauri, para que el
    // vigilante de Tauri no reinicie la app cuando el agente crea archivos.
    let current = std::env::current_dir().unwrap_or_else(|_| "C:\\".into());
    let root =
        if current.ends_with("src-tauri") { current.parent().unwrap_or(&current).to_path_buf() } else { current };
    let workspace = root.join("workspace");
    let _ = std::fs::create_dir_all(&workspace);
    workspace.to_string_lossy().into_owned()
}

#[tauri::command]
pub async fn get_workspace_tree(path: String) -> Result<String, String> {
    let nodes = tokio::task::spawn_blocking(move || workspace_tree(&path))
        .await
        .map_err(|e| format!("Error leyendo el espacio de trabajo: {e}"))?;
    serde_json::to_string(&nodes).map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn load_chat_history(workspace_path: String) -> Result<String, String> {
    let file = Path::new(&workspace_path).join(".fenix_chat.json");
    Ok(fs::read_to_string(file).await.unwrap_or_else(|_| "[]".into()))
}

/// Un solo escritor del historial a la vez: la interfaz guarda mensajes sin esperar al anterior.
pub(crate) static CHAT_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

/// Escribe el historial entero o nada: primero a un temporal y luego lo cambia por el bueno.
pub(crate) fn write_chat(file: &Path, text: &str) -> std::io::Result<()> {
    let mut temp = file.as_os_str().to_owned();
    temp.push(".tmp");
    let temp = std::path::PathBuf::from(temp);
    let _ = std::fs::remove_file(&temp); // uno sembrado como enlace no debe desviar la escritura
    std::fs::write(&temp, text)?;
    std::fs::rename(&temp, file)?;
    hide_file(file);
    Ok(())
}

#[tauri::command]
pub async fn save_chat_message(workspace_path: String, message: ChatMessage) -> Result<(), String> {
    let file = Path::new(&workspace_path).join(".fenix_chat.json");
    let _one = CHAT_LOCK.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let mut messages: Vec<ChatMessage> = match std::fs::read_to_string(&file) {
        Ok(text) => match serde_json::from_str(&text) {
            Ok(list) => list,
            Err(_) => {
                // Ilegible: se aparta en vez de pisarlo.
                std::fs::rename(&file, file.with_file_name(".fenix_chat.danado.json"))
                    .map_err(|e| format!("Error guardando chat: {e}"))?;
                Vec::new()
            }
        },
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Vec::new(),
        Err(e) => return Err(format!("Error guardando chat: {e}")),
    };
    messages.push(message);
    let json = serde_json::to_string_pretty(&messages).map_err(|e| e.to_string())?;
    write_chat(&file, &json).map_err(|e| format!("Error guardando chat: {e}"))
}

#[tauri::command]
pub async fn read_file_content(path: String) -> Result<String, String> {
    let file = Path::new(&path);
    let canonical = file.canonicalize().map_err(|_| "El archivo no existe.".to_string())?;
    if is_system_path(&canonical) {
        return Err("[SECURITY_VIOLATION] Acceso a ruta del sistema prohibido.".into());
    }
    let ext = file.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
    if BINARY.contains(&ext.as_str()) {
        return Err("Archivo binario no editable en editor de texto.".into());
    }
    let bytes = fs::read(&canonical).await.map_err(|e| format!("Error al leer archivo: {e}"))?;
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

#[tauri::command]
pub async fn save_file_content(path: String, content: String) -> Result<(), String> {
    let file = Path::new(&path);
    if let Some(parent) = file.parent().and_then(|p| p.canonicalize().ok()) {
        if is_system_path(&parent) {
            return Err("[SECURITY_VIOLATION] Escritura en ruta del sistema prohibida.".into());
        }
    }
    fs::write(file, content).await.map_err(|e| format!("Error al guardar archivo: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tree_skips_tool_folders_and_lists_files() {
        let dir = std::env::temp_dir().join(format!("aura_ws_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("src")).unwrap();
        std::fs::create_dir_all(dir.join(".agente")).unwrap();
        std::fs::write(dir.join("src").join("app.js"), "1").unwrap();
        std::fs::write(dir.join(".agente").join("plan.md"), "x").unwrap();
        let names: Vec<String> = workspace_tree(&dir.to_string_lossy()).into_iter().map(|n| n.name).collect();
        assert!(names.contains(&"app.js".to_string()));
        assert!(!names.iter().any(|n| n == "plan.md"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    fn mensaje(text: &str) -> ChatMessage {
        ChatMessage { sender: "user".into(), text: text.into(), timestamp: "1".into() }
    }

    fn historial(dir: &Path) -> Vec<ChatMessage> {
        let text = std::fs::read_to_string(dir.join(".fenix_chat.json")).unwrap();
        serde_json::from_str(&text).unwrap_or_default()
    }

    #[test]
    fn simultaneous_saves_keep_every_message() {
        let dir = std::env::temp_dir().join(format!("aura_chat_par_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let ws = dir.to_string_lossy().into_owned();
        tauri::async_runtime::block_on(async {
            let tasks: Vec<_> = (0..30)
                .map(|i| tauri::async_runtime::spawn(save_chat_message(ws.clone(), mensaje(&i.to_string()))))
                .collect();
            for t in tasks {
                t.await.unwrap().unwrap();
            }
        });
        assert_eq!(historial(&dir).len(), 30);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn damaged_history_is_set_aside_not_erased() {
        let dir = std::env::temp_dir().join(format!("aura_chat_roto_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join(".fenix_chat.json"), "[{\"sender\":\"us").unwrap();
        let ws = dir.to_string_lossy().into_owned();
        tauri::async_runtime::block_on(save_chat_message(ws, mensaje("nuevo"))).unwrap();
        assert_eq!(historial(&dir).len(), 1);
        let kept = std::fs::read_to_string(dir.join(".fenix_chat.danado.json")).unwrap();
        assert_eq!(kept, "[{\"sender\":\"us");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn system_paths_are_refused() {
        assert!(is_system_path(Path::new("C:\\Windows\\System32\\drivers")));
        assert!(!is_system_path(Path::new("C:\\Users\\usuario\\Proyectos\\web")));
    }
}
