mod commands;
mod error;
mod export_service;
mod import_service;
mod limits;
mod mobile;
mod models;
mod path_guard;
mod state;

use state::AppState;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let mut builder = tauri::Builder::default()
        .manage(AppState::default())
        .plugin(mobile::init());

    #[cfg(desktop)]
    {
        builder = builder.plugin(tauri_plugin_dialog::init());
    }

    builder
        .setup(|app| {
            import_service::initialize_storage(&app.handle())?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::pick_markdown_files,
            commands::pick_library_folder,
            commands::read_import_file_tree,
            commands::read_import_file,
            commands::commit_import,
            commands::storage_root,
            commands::library_tree,
            commands::read_library_file,
            commands::write_markdown_export,
            commands::set_screen_awake,
            commands::reset_screen_awake,
            commands::system_back_contract,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Reader");
}
