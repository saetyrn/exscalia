// Thin shell around the EXSCALIA web frontend: registers the storage
// plugins and exposes the OS keychain for the API bearer token, which must
// not live in webview storage.

const KEYCHAIN_ACCOUNT: &str = "api-token";

// The keychain service is the app's identifier ("art.exscalia.desktop" in
// every release). A build run with another identifier, to test against a
// scratch server, keeps its own token and never reads the real app's.
fn keychain_entry(app: &tauri::AppHandle) -> Result<keyring::Entry, String> {
    keyring::Entry::new(&app.config().identifier, KEYCHAIN_ACCOUNT).map_err(|e| e.to_string())
}

#[tauri::command]
fn secret_get(app: tauri::AppHandle) -> Result<Option<String>, String> {
    match keychain_entry(&app)?.get_password() {
        Ok(value) => Ok(Some(value)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

#[tauri::command]
fn secret_set(app: tauri::AppHandle, value: String) -> Result<(), String> {
    keychain_entry(&app)?.set_password(&value).map_err(|e| e.to_string())
}

#[tauri::command]
fn secret_delete(app: tauri::AppHandle) -> Result<(), String> {
    match keychain_entry(&app)?.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(e.to_string()),
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_store::Builder::new().build())
        .plugin(tauri_plugin_sql::Builder::new().build())
        .plugin(tauri_plugin_opener::init())
        // The offline music (MUSIC.md 6): songs kept on disk under the app's
        // own data folder; capabilities/default.json limits it to music/.
        .plugin(tauri_plugin_fs::init())
        // The webview must never leave the app. Rendered markdown marks
        // off-site links target="_blank" so the opener plugin above sends
        // them to the system browser, but any anchor that slips past would
        // otherwise replace EXSCALIA in its only window, which has no back
        // control. Allow the app's own origins and cancel the rest:
        // tauri://localhost (macOS), http://tauri.localhost (Windows) and the
        // dev server on localhost.
        .plugin(
            tauri::plugin::Builder::<tauri::Wry>::new("navguard")
                .on_navigation(|_webview, url| {
                    url.scheme() == "tauri"
                        || matches!(
                            url.host_str(),
                            Some("tauri.localhost") | Some("localhost") | Some("127.0.0.1")
                        )
                })
                .build(),
        )
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .invoke_handler(tauri::generate_handler![
            secret_get,
            secret_set,
            secret_delete
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
