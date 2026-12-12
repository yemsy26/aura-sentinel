//! Conversaciones anteriores de cada proyecto. La actual sigue en `.fenix_chat.json`; las anteriores se
//! guardan en los datos de la aplicación, fuera del proyecto, para que una carpeta ajena no pueda sembrarlas.

use crate::workspace::{write_chat, ChatMessage, CHAT_LOCK};
use serde::Serialize;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager};

#[derive(Serialize, Debug)]
pub struct ChatInfo {
    pub id: String,
    pub title: String,
    pub messages: usize,
}

/// Lo que se ve en el panel (pasos, plan y notas) de la conversación actual; las anteriores, en `<id>.vista`.
const VIEW: &str = "vista.json";

fn current(workspace: &str) -> PathBuf {
    Path::new(workspace).join(".fenix_chat.json")
}

/// Una carpeta por proyecto (FNV-1a de la ruta: estable entre versiones).
fn folder(data: &Path, workspace: &str) -> PathBuf {
    let key = workspace.replace('/', "\\").trim_end_matches('\\').to_lowercase();
    let hash = key.bytes().fold(0xcbf2_9ce4_8422_2325_u64, |h, b| (h ^ u64::from(b)).wrapping_mul(0x100_0000_01b3));
    data.join("conversaciones").join(format!("{hash:016x}"))
}

fn read(path: &Path) -> Vec<ChatMessage> {
    std::fs::read_to_string(path).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default()
}

fn empty_current(workspace: &str) -> Result<(), String> {
    write_chat(&current(workspace), "[]").map_err(|e| e.to_string())
}

/// Copia la conversación actual a las anteriores. Vacía: no hace nada.
fn keep(dir: &Path, workspace: &str) -> Result<(), String> {
    let Ok(text) = std::fs::read_to_string(current(workspace)) else { return Ok(()) };
    if text.trim() == "[]" {
        return Ok(());
    }
    std::fs::create_dir_all(dir).map_err(|e| format!("No pude guardar la conversación: {e}"))?;
    let mut id = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or_default();
    while dir.join(format!("{id}.json")).exists() {
        id += 1;
    }
    std::fs::write(dir.join(format!("{id}.json")), text).map_err(|e| format!("No pude guardar la conversación: {e}"))?;
    let _ = std::fs::rename(dir.join(VIEW), dir.join(format!("{id}.vista")));
    Ok(())
}

fn start_new(dir: &Path, workspace: &str) -> Result<(), String> {
    keep(dir, workspace)?;
    let _ = std::fs::remove_file(dir.join(VIEW));
    empty_current(workspace)
}

fn save_view(dir: &Path, view: &str) -> Result<(), String> {
    std::fs::create_dir_all(dir)
        .and_then(|()| write_chat(&dir.join(VIEW), view))
        .map_err(|e| format!("No pude guardar el historial: {e}"))
}

fn list(dir: &Path) -> Vec<ChatInfo> {
    let mut ids: Vec<u128> = std::fs::read_dir(dir)
        .into_iter()
        .flatten()
        .filter_map(|e| e.ok()?.file_name().to_str()?.strip_suffix(".json")?.parse().ok())
        .collect();
    ids.sort_unstable_by(|a, b| b.cmp(a));
    ids.into_iter()
        .map(|id| {
            let messages = read(&dir.join(format!("{id}.json")));
            let first = messages.iter().find(|m| m.sender == "user").or_else(|| messages.first());
            let line = first.and_then(|m| m.text.lines().next()).unwrap_or("(sin título)");
            ChatInfo { id: id.to_string(), title: line.chars().take(80).collect(), messages: messages.len() }
        })
        .collect()
}

/// Deja `id` como conversación actual (guardando antes la que había) y devuelve sus mensajes.
fn reopen(dir: &Path, workspace: &str, id: &str) -> Result<Vec<ChatMessage>, String> {
    if id.is_empty() || !id.bytes().all(|b| b.is_ascii_digit()) {
        return Err("Conversación no válida.".into());
    }
    let saved = dir.join(format!("{id}.json"));
    let text = std::fs::read_to_string(&saved).map_err(|_| "Esa conversación ya no existe.".to_string())?;
    let messages: Vec<ChatMessage> =
        serde_json::from_str(&text).map_err(|_| "Esa conversación está dañada.".to_string())?;
    keep(dir, workspace)?;
    write_chat(&current(workspace), &text).map_err(|e| format!("No pude abrir la conversación: {e}"))?;
    let _ = std::fs::remove_file(saved); // ahora vive en el proyecto; al cambiar vuelve a guardarse
    let _ = std::fs::remove_file(dir.join(VIEW));
    let _ = std::fs::rename(dir.join(format!("{id}.vista")), dir.join(VIEW));
    Ok(messages)
}

fn dir_for(app: &AppHandle, workspace: &str) -> Result<PathBuf, String> {
    Ok(folder(&app.path().app_data_dir().map_err(|e| e.to_string())?, workspace))
}

#[tauri::command]
pub fn clear_chat_history(app: AppHandle, workspace_path: String) -> Result<(), String> {
    let _one = CHAT_LOCK.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    start_new(&dir_for(&app, &workspace_path)?, &workspace_path)
}

#[tauri::command]
pub fn list_chats(app: AppHandle, workspace_path: String) -> Result<Vec<ChatInfo>, String> {
    Ok(list(&dir_for(&app, &workspace_path)?))
}

#[tauri::command]
pub fn open_chat(app: AppHandle, workspace_path: String, id: String) -> Result<Vec<ChatMessage>, String> {
    let _one = CHAT_LOCK.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    reopen(&dir_for(&app, &workspace_path)?, &workspace_path, &id)
}

// Sin `async`: se ejecutan en orden, así un guardado viejo no pisa a uno nuevo.
#[tauri::command]
pub fn save_chat_view(app: AppHandle, workspace_path: String, view: String) -> Result<(), String> {
    let _one = CHAT_LOCK.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    save_view(&dir_for(&app, &workspace_path)?, &view)
}

#[tauri::command]
pub fn load_chat_view(app: AppHandle, workspace_path: String) -> Result<Option<String>, String> {
    Ok(std::fs::read_to_string(dir_for(&app, &workspace_path)?.join(VIEW)).ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn conversations_are_kept_and_reopened() {
        let root = std::env::temp_dir().join(format!("aura_chats_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let project = root.join("proyecto");
        std::fs::create_dir_all(&project).unwrap();
        let ws = project.to_string_lossy().into_owned();
        let dir = folder(&root, &ws);
        let write = |text: &str| {
            let m = vec![ChatMessage { sender: "user".into(), text: text.into(), timestamp: "10:00".into() }];
            std::fs::write(project.join("otro.json"), serde_json::to_string(&m).unwrap()).unwrap();
            std::fs::copy(project.join("otro.json"), current(&ws)).unwrap();
        };

        start_new(&dir, &ws).unwrap(); // vacía: nada que guardar
        assert!(list(&dir).is_empty());
        let _ = std::fs::remove_file(current(&ws));
        write("primera\nsegunda línea");
        start_new(&dir, &ws).unwrap();
        assert!(read(&current(&ws)).is_empty());
        assert_eq!(list(&dir)[0].title, "primera");

        let _ = std::fs::remove_file(current(&ws));
        write("actual");
        let old = list(&dir)[0].id.clone();
        assert_eq!(reopen(&dir, &ws, &old).unwrap()[0].text, "primera\nsegunda línea");
        let titles: Vec<String> = list(&dir).into_iter().map(|c| c.title).collect();
        assert_eq!(titles, ["actual"]); // sin perder ni duplicar
        assert!(reopen(&dir, &ws, "..\\..\\x").is_err());
        assert!(reopen(&dir, &ws, "1").is_err());
        assert_eq!(read(&current(&ws))[0].text, "primera\nsegunda línea");
        assert_eq!(folder(&root, "C:/A/b/"), folder(&root, "c:\\a\\B"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn the_view_follows_its_conversation() {
        let root = std::env::temp_dir().join(format!("aura_chats_vista_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let ws = root.to_string_lossy().into_owned();
        let dir = folder(&root, &ws);
        let say = |text: &str| {
            let m = vec![ChatMessage { sender: "user".into(), text: text.into(), timestamp: "1".into() }];
            write_chat(&current(&ws), &serde_json::to_string(&m).unwrap()).unwrap();
        };
        let view = || std::fs::read_to_string(dir.join(VIEW)).ok();

        say("uno");
        save_view(&dir, "pasos de uno").unwrap();
        start_new(&dir, &ws).unwrap();
        assert_eq!(view(), None);
        say("dos");
        save_view(&dir, "pasos de dos").unwrap();
        let first = list(&dir)[0].id.clone();
        reopen(&dir, &ws, &first).unwrap();
        assert_eq!(view().as_deref(), Some("pasos de uno"));
        assert_eq!(list(&dir).len(), 1);
        let second = list(&dir)[0].id.clone();
        reopen(&dir, &ws, &second).unwrap();
        assert_eq!(view().as_deref(), Some("pasos de dos"));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn nothing_is_erased_if_it_cannot_be_kept() {
        let root = std::env::temp_dir().join(format!("aura_chats_ro_{}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();
        let ws = root.to_string_lossy().into_owned();
        std::fs::write(current(&ws), "[{\"sender\":\"user\",\"text\":\"x\",\"timestamp\":\"1\"}]").unwrap();
        std::fs::write(root.join("estorbo"), "").unwrap();
        assert!(start_new(&root.join("estorbo").join("dir"), &ws).is_err());
        assert_eq!(read(&current(&ws)).len(), 1);
        let _ = std::fs::remove_dir_all(&root);
    }
}
