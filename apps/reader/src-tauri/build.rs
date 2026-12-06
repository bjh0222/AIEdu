const COMMANDS: &[&str] = &[
    "pick_markdown_files",
    "pick_library_folder",
    "read_import_file_tree",
    "read_import_file",
    "commit_import",
    "storage_root",
    "library_tree",
    "read_library_file",
    "write_markdown_export",
    "set_screen_awake",
    "reset_screen_awake",
    "system_back_contract",
    "reader_sync_logout",
    "reader_sync_asset",
    "reader_sync_material_text",
    "reader_sync_material_content",
    "reader_sync_snapshot",
    "reader_sync_login",
    "reader_sync_status",
    "reader_sync_forget",
];

fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(COMMANDS),
        ),
    )
    .expect("failed to run tauri-build");
}
