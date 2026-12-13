//! Notificación de Windows cuando el agente termina o pregunta. Sale muda: el timbre propio lo pone la interfaz.

use tauri::{Manager, UserAttentionType, WebviewWindow};

/// Texto seguro para el XML: sin caracteres de control, corto y con los especiales escapados.
fn xml(text: &str) -> String {
    let mut out = String::new();
    for c in text.chars().filter(|c| !c.is_control()).take(200) {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            _ => out.push(c),
        }
    }
    out
}

fn content(title: &str, body: &str) -> String {
    format!(
        "<toast><visual><binding template=\"ToastGeneric\"><text>{}</text><text>{}</text></binding></visual>\
         <audio silent=\"true\"/></toast>",
        xml(title),
        xml(body)
    )
}

/// Windows solo la muestra si la app tiene acceso directo en Inicio con este identificador (lo crea el instalador).
#[cfg(windows)]
fn toast(window: WebviewWindow, title: &str, body: &str) -> windows::core::Result<()> {
    use windows::core::{IInspectable, HSTRING};
    use windows::Data::Xml::Dom::XmlDocument;
    use windows::Foundation::TypedEventHandler;
    use windows::UI::Notifications::{ToastNotification, ToastNotificationManager};

    let document = XmlDocument::new()?;
    document.LoadXml(&HSTRING::from(content(title, body)))?;
    let toast = ToastNotification::CreateToastNotification(&document)?;
    let id = HSTRING::from(window.app_handle().config().identifier.as_str());
    // Al pulsarla, Aura pasa al frente.
    toast.Activated(&TypedEventHandler::<ToastNotification, IInspectable>::new(move |_, _| {
        let _ = window.unminimize();
        let _ = window.set_focus();
        Ok(())
    }))?;
    ToastNotificationManager::CreateToastNotifierWithId(&id)?.Show(&toast)
}

#[tauri::command]
pub fn show_notice(window: WebviewWindow, title: String, body: String) -> Result<(), String> {
    let _ = window.request_user_attention(Some(UserAttentionType::Informational)); // parpadeo en la barra de tareas
    #[cfg(windows)]
    toast(window, &title, &body).map_err(|e| format!("No pude mostrar la notificación: {e}"))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_cannot_break_the_notification() {
        let out = content("Aura <terminó>", "a & b\u{0}\n</text>");
        assert!(out.contains("<text>Aura &lt;terminó&gt;</text><text>a &amp; b&lt;/text&gt;</text>"));
        assert!(out.contains("silent=\"true\""));
        assert_eq!(xml(&"x".repeat(500)).len(), 200);
    }
}
