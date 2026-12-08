//! Actualización de Aura desde las versiones publicadas en GitHub: se busca y descarga sola; instalar lo decide el usuario.
//! Sin `plugins.updater` (clave pública y dirección) en tauri.conf.json no hace nada.
use std::sync::Mutex;

use tauri::AppHandle;
use tauri_plugin_updater::{Update, UpdaterExt};

static READY: Mutex<Option<(Update, Vec<u8>)>> = Mutex::new(None);

pub fn configured(app: &AppHandle) -> bool {
    app.config().plugins.0.contains_key("updater")
}

/// Si hay una versión más nueva, la descarga (se comprueba su firma) y devuelve su número.
#[tauri::command]
pub async fn check_update(app: AppHandle) -> Result<Option<String>, String> {
    if !configured(&app) {
        return Ok(None);
    }
    let updater = app.updater().map_err(|e| e.to_string())?;
    let Some(update) = updater.check().await.map_err(|e| e.to_string())? else { return Ok(None) };
    let version = update.version.clone();
    let bytes = update.download(|_, _| {}, || {}).await.map_err(|e| e.to_string())?;
    *READY.lock().map_err(|e| e.to_string())? = Some((update, bytes));
    Ok(Some(version))
}

/// Instala lo descargado. En Windows la app se cierra, corre el instalador y vuelve a abrirse.
#[tauri::command]
pub async fn install_update() -> Result<(), String> {
    crate::agent::stop_idle_session().await?;
    let ready = READY.lock().map_err(|e| e.to_string())?;
    let (update, bytes) = ready.as_ref().ok_or("No hay ninguna actualización descargada.")?;
    update.install(bytes).map_err(|e| format!("No pude instalar la actualización: {e}"))
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_configuration_is_one_the_plugin_accepts() {
        // Una configuración que el plugin no entiende impide que la app arranque.
        let conf: serde_json::Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let updater = conf["plugins"]["updater"].clone();
        serde_json::from_value::<tauri_plugin_updater::Config>(updater).unwrap();
    }
}
