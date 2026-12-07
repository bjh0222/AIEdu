use crate::{
    error::{CommandError, ReaderError, ReaderResult},
    export_service,
    import_service,
    mobile::{
        native_pick_is_valid, native_screen_state, ExportRequest, PdfExportRequest, PickFilesRequest,
        PickFolderRequest, ReaderMobile, ScreenAwakeRequest,
    },
    models::{
        BackContract, CommitResult, ExportBundle, ExportOutcome, FilePayload, ImportTree,
        PickOutcome, ScreenAwakeState, SelectionKind, StorageInfo,
    },
    state::AppState,
};
use std::{fs, io::Write};
use tauri::{AppHandle, Manager};
use uuid::Uuid;

async fn blocking<T, F>(work: F) -> ReaderResult<T>
where
    T: Send + 'static,
    F: FnOnce() -> ReaderResult<T> + Send + 'static,
{
    tauri::async_runtime::spawn_blocking(work)
        .await
        .map_err(|error| ReaderError::Internal(error.to_string()))?
}

#[cfg(desktop)]
fn file_path_to_path(path: tauri_plugin_dialog::FilePath) -> ReaderResult<std::path::PathBuf> {
    match path {
        tauri_plugin_dialog::FilePath::Path(path) => Ok(path),
        tauri_plugin_dialog::FilePath::Url(url) => url.to_file_path().map_err(|_| {
            ReaderError::InvalidPath {
                path: url.to_string(),
            }
        }),
    }
}

#[cfg(desktop)]
async fn desktop_pick_files(app: AppHandle, multiple: bool) -> ReaderResult<Option<Vec<std::path::PathBuf>>> {
    blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        let picked = if multiple {
            app.dialog()
                .file()
                .add_filter("Markdown", &["md"])
                .blocking_pick_files()
                .map(|paths| {
                    paths
                        .into_iter()
                        .map(file_path_to_path)
                        .collect::<ReaderResult<Vec<_>>>()
                })
                .transpose()?
        } else {
            app.dialog()
                .file()
                .add_filter("Markdown", &["md"])
                .blocking_pick_file()
                .map(|path| file_path_to_path(path).map(|path| vec![path]))
                .transpose()?
        };
        Ok(picked)
    })
    .await
}

#[cfg(desktop)]
async fn desktop_pick_folder(app: AppHandle) -> ReaderResult<Option<std::path::PathBuf>> {
    blocking(move || {
        use tauri_plugin_dialog::DialogExt;
        app.dialog()
            .file()
            .blocking_pick_folder()
            .map(file_path_to_path)
            .transpose()
    })
    .await
}

#[tauri::command]
pub async fn pick_markdown_files(app: AppHandle, multiple: bool) -> Result<PickOutcome, CommandError> {
    let state = app.state::<AppState>();
    let picker_guard = state.lock_picker().await.map_err(CommandError::from)?;
    let result = pick_markdown_files_inner(app.clone(), multiple).await;
    drop(picker_guard);
    result.map_err(CommandError::from)
}

async fn pick_markdown_files_inner(app: AppHandle, multiple: bool) -> ReaderResult<PickOutcome> {
    #[cfg(desktop)]
    {
        let picked = desktop_pick_files(app.clone(), multiple).await?;
        let Some(paths) = picked else {
            return Ok(PickOutcome::cancelled());
        };
        let app_for_copy = app.clone();
        return blocking(move || import_service::prepare_desktop_files(&app_for_copy, paths)).await;
    }

    #[cfg(any(target_os = "android", target_os = "ios"))]
    {
        let layout = import_service::storage_layout(&app)?;
        let bridge = app.state::<ReaderMobile<tauri::Wry>>();
        let native = bridge
            .pick_files(PickFilesRequest {
                multiple,
                staging_root: layout.staging.display().to_string(),
                max_files: crate::limits::MAX_SELECTED_FILES,
                max_file_bytes: crate::limits::MAX_MARKDOWN_BYTES,
                max_total_bytes: crate::limits::MAX_TOTAL_BYTES,
            })
            .await?;
        native_pick_is_valid(&native, SelectionKind::Files)?;
        if native.cancelled {
            return Ok(PickOutcome::cancelled());
        }
        let id = native.ticket_id.unwrap_or_default();
        let display_name = native.display_name.unwrap_or_else(|| "Markdown".to_string());
        let app_for_scan = app.clone();
        blocking(move || {
            import_service::register_mobile_import(
                &app_for_scan,
                id,
                SelectionKind::Files,
                display_name,
            )
        })
        .await
    }
}

#[tauri::command]
pub async fn pick_library_folder(app: AppHandle) -> Result<PickOutcome, CommandError> {
    let state = app.state::<AppState>();
    let picker_guard = state.lock_picker().await.map_err(CommandError::from)?;
    let result = pick_library_folder_inner(app.clone()).await;
    drop(picker_guard);
    result.map_err(CommandError::from)
}

async fn pick_library_folder_inner(app: AppHandle) -> ReaderResult<PickOutcome> {
    #[cfg(desktop)]
    {
        let Some(folder) = desktop_pick_folder(app.clone()).await? else {
            return Ok(PickOutcome::cancelled());
        };
        let app_for_copy = app.clone();
        return blocking(move || import_service::prepare_desktop_folder(&app_for_copy, folder)).await;
    }

    #[cfg(any(target_os = "android", target_os = "ios"))]
    {
        let layout = import_service::storage_layout(&app)?;
        let bridge = app.state::<ReaderMobile<tauri::Wry>>();
        let native = bridge
            .pick_folder(PickFolderRequest {
                staging_root: layout.staging.display().to_string(),
                max_files: crate::limits::MAX_FILES,
                max_file_bytes: crate::limits::MAX_FILE_BYTES,
                max_total_bytes: crate::limits::MAX_TOTAL_BYTES,
            })
            .await?;
        native_pick_is_valid(&native, SelectionKind::LibraryFolder)?;
        if native.cancelled {
            return Ok(PickOutcome::cancelled());
        }
        let id = native.ticket_id.unwrap_or_default();
        let display_name = native.display_name.unwrap_or_else(|| "Markdown".to_string());
        let app_for_scan = app.clone();
        blocking(move || {
            import_service::register_mobile_import(
                &app_for_scan,
                id,
                SelectionKind::LibraryFolder,
                display_name,
            )
        })
        .await
    }
}

#[tauri::command]
pub async fn read_import_file_tree(
    app: AppHandle,
    staged_import_id: String,
) -> Result<ImportTree, CommandError> {
    blocking(move || import_service::read_import_tree(&app, &staged_import_id))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn read_import_file(
    app: AppHandle,
    staged_import_id: String,
    relative_path: String,
) -> Result<FilePayload, CommandError> {
    blocking(move || {
        import_service::read_import_file(&app, &staged_import_id, &relative_path)
    })
    .await
    .map_err(CommandError::from)
}

#[tauri::command]
pub async fn commit_import(
    app: AppHandle,
    staged_import_id: String,
) -> Result<CommitResult, CommandError> {
    blocking(move || import_service::commit_staged_import(&app, &staged_import_id))
        .await
        .map_err(CommandError::from)
}
#[tauri::command]
pub async fn write_markdown_export(
    app: AppHandle,
    bundle: ExportBundle,
) -> Result<ExportOutcome, CommandError> {
    let state = app.state::<AppState>();
    let picker_guard = state.lock_picker().await.map_err(CommandError::from)?;
    let result = write_markdown_export_inner(app.clone(), bundle).await;
    drop(picker_guard);
    result.map_err(CommandError::from)
}

async fn write_markdown_export_inner(
    app: AppHandle,
    bundle: ExportBundle,
) -> ReaderResult<ExportOutcome> {
    #[cfg(desktop)]
    {
        let stage_app = app.clone();
        let staged = blocking(move || export_service::stage_export(&stage_app, bundle)).await?;
        let parent = desktop_pick_folder(app.clone()).await?;
        let Some(parent) = parent else {
            let _ = std::fs::remove_dir_all(&staged.stage_root);
            return Ok(ExportOutcome {
                cancelled: true,
                root_name: staged.root_name,
                file_count: 0,
                total_bytes: 0,
            });
        };
        return blocking(move || export_service::publish_to_parent(&staged, &parent)).await;
    }

    #[cfg(any(target_os = "android", target_os = "ios"))]
    {
        let stage_app = app.clone();
        let staged = blocking(move || export_service::stage_export(&stage_app, bundle)).await?;
        let bridge = app.state::<ReaderMobile<tauri::Wry>>();
        let native = match bridge
            .write_export(ExportRequest {
                staging_root: staged.source_root.display().to_string(),
                root_name: staged.root_name.clone(),
            })
            .await
        {
            Ok(result) => result,
            Err(error) => {
                let _ = std::fs::remove_dir_all(&staged.stage_root);
                return Err(error);
            }
        };
        let _ = std::fs::remove_dir_all(&staged.stage_root);
        Ok(ExportOutcome {
            cancelled: native.cancelled,
            root_name: staged.root_name,
            file_count: if native.cancelled { 0 } else { staged.file_count },
            total_bytes: if native.cancelled { 0 } else { staged.total_bytes },
        })
    }
}

#[tauri::command]
pub async fn print_pdf_export(
    app: AppHandle,
    html: String,
    title: String,
) -> Result<ExportOutcome, CommandError> {
    let state = app.state::<AppState>();
    let picker_guard = state.lock_picker().await.map_err(CommandError::from)?;
    let result = print_pdf_export_inner(app.clone(), html, title).await;
    drop(picker_guard);
    result.map_err(CommandError::from)
}

async fn print_pdf_export_inner(
    app: AppHandle,
    html: String,
    title: String,
) -> ReaderResult<ExportOutcome> {
    if html.is_empty() || html.len() > crate::limits::MAX_MARKDOWN_BYTES as usize {
        return Err(ReaderError::LimitExceeded {
            kind: "pdf html",
            limit: crate::limits::MAX_MARKDOWN_BYTES,
            actual: html.len() as u64,
        });
    }
    let stem: String = title
        .trim()
        .chars()
        .map(|character| if character.is_control() || matches!(character, '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|') { '-' } else { character })
        .take(120)
        .collect();
    let stem = stem.trim_matches(|character: char| character == ' ' || character == '.').to_string();
    let root_name = if stem.is_empty() { "Reader".to_string() } else { stem };

    #[cfg(desktop)]
    {
        let _ = (app, html, root_name);
        return Err(sync_pdf_unavailable());
    }

    #[cfg(any(target_os = "android", target_os = "ios"))]
    {
        let layout = import_service::storage_layout(&app)?;
        let stage_root = layout.exports.join(format!("pdf-{}", Uuid::new_v4()));
        fs::create_dir_all(&stage_root).map_err(ReaderError::io)?;
        let html_path = stage_root.join("index.html");
        let mut output = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&html_path)
            .map_err(ReaderError::io)?;
        output.write_all(html.as_bytes()).map_err(ReaderError::io)?;
        output.flush().map_err(ReaderError::io)?;
        let bridge = app.state::<ReaderMobile<tauri::Wry>>();
        let native = bridge
            .print_pdf(PdfExportRequest {
                html_path: html_path.display().to_string(),
                root_name: root_name.clone(),
            })
            .await;
        let _ = fs::remove_dir_all(&stage_root);
        let native = native?;
        Ok(ExportOutcome {
            cancelled: native.cancelled,
            root_name,
            file_count: if native.cancelled { 0 } else { 1 },
            total_bytes: if native.cancelled { 0 } else { html.len() as u64 },
        })
    }
}

fn sync_pdf_unavailable() -> ReaderError {
    ReaderError::Sync(crate::error::SyncFailure {
        code: "PDF_RENDER_UNAVAILABLE".to_string(),
        stage: "pdf".to_string(),
        retryable: false,
        message: "当前平台没有可用的文字型 PDF 渲染器".to_string(),
    })
}
#[tauri::command]
pub fn storage_root(app: AppHandle) -> Result<StorageInfo, CommandError> {
    import_service::storage_info(&app).map_err(CommandError::from)
}

#[tauri::command]
pub async fn library_tree(app: AppHandle) -> Result<ImportTree, CommandError> {
    blocking(move || import_service::library_tree(&app))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn read_library_file(
    app: AppHandle,
    relative_path: String,
) -> Result<FilePayload, CommandError> {
    blocking(move || import_service::read_library_file(&app, &relative_path))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn set_screen_awake(
    app: AppHandle,
    enabled: bool,
) -> Result<ScreenAwakeState, CommandError> {
    #[cfg(any(target_os = "android", target_os = "ios"))]
    {
        let bridge = app.state::<ReaderMobile<tauri::Wry>>();
        let native = bridge
            .set_screen_awake(ScreenAwakeRequest { enabled })
            .await
            .map_err(CommandError::from)?;
        app.state::<AppState>().set_screen_awake_requested(native.enabled);
        return Ok(native_screen_state(native));
    }

    #[cfg(not(any(target_os = "android", target_os = "ios")))]
    {
        app.state::<AppState>().set_screen_awake_requested(enabled);
        let _ = app;
        Ok(ScreenAwakeState {
            supported: false,
            enabled,
            restored: false,
        })
    }
}

#[tauri::command]
pub async fn reset_screen_awake(app: AppHandle) -> Result<ScreenAwakeState, CommandError> {
    #[cfg(any(target_os = "android", target_os = "ios"))]
    {
        let bridge = app.state::<ReaderMobile<tauri::Wry>>();
        let native = bridge
            .set_screen_awake(ScreenAwakeRequest { enabled: false })
            .await
            .map_err(CommandError::from)?;
        app.state::<AppState>().set_screen_awake_requested(false);
        let mut state = native_screen_state(native);
        state.restored = true;
        return Ok(state);
    }

    #[cfg(not(any(target_os = "android", target_os = "ios")))]
    {
        app.state::<AppState>().set_screen_awake_requested(false);
        let _ = app;
        Ok(ScreenAwakeState {
            supported: false,
            enabled: false,
            restored: true,
        })
    }
}

#[tauri::command]
pub fn system_back_contract() -> BackContract {
    let platform = if cfg!(target_os = "android") {
        "android"
    } else if cfg!(target_os = "ios") {
        "ios"
    } else {
        "desktop"
    };
    BackContract {
        schema: "aiedu.reader.system-back.v1".to_string(),
        platform: platform.to_string(),
        api_import: "@tauri-apps/api/app".to_string(),
        api_method: "onBackButtonPress".to_string(),
        event: "app:back-button".to_string(),
        payload_fields: vec!["canGoBack".to_string()],
        precedence: vec![
            "close-overlay".to_string(),
            "close-sheet".to_string(),
            "reader-back".to_string(),
            "library-back".to_string(),
            "exit-app".to_string(),
        ],
        listener_takes_over_default: true,
    }
}

#[tauri::command]
pub async fn reader_sync_status(
    app: AppHandle,
) -> Result<crate::sync_service::SyncStatus, CommandError> {
    blocking(move || crate::sync_service::status(&app))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn reader_sync_login(
    app: AppHandle,
    server_url: String,
    code: String,
    device_name: String,
) -> Result<crate::sync_service::SyncStatus, CommandError> {
    blocking(move || crate::sync_service::login(&app, &server_url, &code, &device_name))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn reader_sync_snapshot(
    app: AppHandle,
    etag: Option<String>,
) -> Result<crate::sync_service::SnapshotResult, CommandError> {
    blocking(move || crate::sync_service::snapshot(&app, etag))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn reader_sync_material_text(
    app: AppHandle,
    material_id: String,
) -> Result<serde_json::Value, CommandError> {
    blocking(move || crate::sync_service::material_text(&app, &material_id))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn reader_sync_material_content(
    app: AppHandle,
    material_id: String,
) -> Result<crate::sync_service::MaterialContentPayload, CommandError> {
    blocking(move || crate::sync_service::material_content(&app, &material_id))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn reader_sync_asset(
    app: AppHandle,
    blob_hash: String,
) -> Result<crate::sync_service::AssetPayload, CommandError> {
    blocking(move || crate::sync_service::asset(&app, &blob_hash))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn reader_sync_logout(
    app: AppHandle,
) -> Result<crate::sync_service::SyncStatus, CommandError> {
    blocking(move || crate::sync_service::logout(&app))
        .await
        .map_err(CommandError::from)
}

#[tauri::command]
pub async fn reader_sync_forget(
    app: AppHandle,
) -> Result<crate::sync_service::SyncStatus, CommandError> {
    blocking(move || crate::sync_service::forget(&app))
        .await
        .map_err(CommandError::from)
}
