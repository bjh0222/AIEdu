use crate::{
    error::{ReaderError, ReaderResult},
    models::{ScreenAwakeState, SelectionKind},
};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
#[cfg(not(any(target_os = "android", target_os = "ios")))]
use std::marker::PhantomData;
use tauri::{
    plugin::{Builder, PluginHandle, TauriPlugin},
    Manager, Runtime,
};

#[cfg(target_os = "ios")]
tauri::ios_plugin_binding!(init_plugin_reader_mobile);

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PickFilesRequest {
    pub multiple: bool,
    pub staging_root: String,
    pub max_files: u64,
    pub max_file_bytes: u64,
    pub max_total_bytes: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PickFolderRequest {
    pub staging_root: String,
    pub max_files: u64,
    pub max_file_bytes: u64,
    pub max_total_bytes: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ExportRequest {
    pub staging_root: String,
    pub root_name: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PdfExportRequest {
    pub html_path: String,
    pub root_name: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ScreenAwakeRequest {
    pub enabled: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NativePickResult {
    pub cancelled: bool,
    pub ticket_id: Option<String>,
    pub root_path: Option<String>,
    pub display_name: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NativeExportResult {
    pub cancelled: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NativeScreenState {
    pub supported: bool,
    pub enabled: bool,
}

pub struct ReaderMobile<R: Runtime> {
    #[cfg(any(target_os = "android", target_os = "ios"))]
    handle: PluginHandle<R>,
    #[cfg(not(any(target_os = "android", target_os = "ios")))]
    _runtime: PhantomData<fn() -> R>,
}

pub fn init<R: Runtime>() -> TauriPlugin<R> {
    Builder::new("reader-mobile")
        .setup(|app, api| {
            #[cfg(target_os = "android")]
            let bridge = ReaderMobile::<R> {
                handle: api.register_android_plugin("ai.edu.reader.mobile", "ReaderMobilePlugin")?,
            };

            #[cfg(target_os = "ios")]
            let bridge = ReaderMobile::<R> {
                handle: api.register_ios_plugin(init_plugin_reader_mobile)?,
            };

            #[cfg(not(any(target_os = "android", target_os = "ios")))]
            let bridge = ReaderMobile::<R> {
                _runtime: PhantomData,
            };

            app.manage(bridge);
            Ok(())
        })
        .build()
}

impl<R: Runtime> ReaderMobile<R> {
    #[cfg(any(target_os = "android", target_os = "ios"))]
    async fn call<T: DeserializeOwned>(
        &self,
        command: &str,
        payload: impl Serialize,
    ) -> ReaderResult<T> {
        self.handle
            .run_mobile_plugin_async(command, payload)
            .await
            .map_err(|error| ReaderError::NativeBridge(error.to_string()))
    }

    pub async fn pick_files(&self, request: PickFilesRequest) -> ReaderResult<NativePickResult> {
        #[cfg(any(target_os = "android", target_os = "ios"))]
        {
            self.call("pickMarkdownFiles", request).await
        }
        #[cfg(not(any(target_os = "android", target_os = "ios")))]
        {
            let _ = request;
            Err(ReaderError::Unsupported)
        }
    }

    pub async fn pick_folder(&self, request: PickFolderRequest) -> ReaderResult<NativePickResult> {
        #[cfg(any(target_os = "android", target_os = "ios"))]
        {
            self.call("pickLibraryFolder", request).await
        }
        #[cfg(not(any(target_os = "android", target_os = "ios")))]
        {
            let _ = request;
            Err(ReaderError::Unsupported)
        }
    }

    pub async fn write_export(&self, request: ExportRequest) -> ReaderResult<NativeExportResult> {
        #[cfg(any(target_os = "android", target_os = "ios"))]
        {
            self.call("writeMarkdownExport", request).await
        }
        #[cfg(not(any(target_os = "android", target_os = "ios")))]
        {
            let _ = request;
            Err(ReaderError::Unsupported)
        }
    }

    pub async fn print_pdf(&self, request: PdfExportRequest) -> ReaderResult<NativeExportResult> {
        #[cfg(any(target_os = "android", target_os = "ios"))]
        {
            self.call("printPdfExport", request).await
        }
        #[cfg(not(any(target_os = "android", target_os = "ios")))]
        {
            let _ = request;
            Err(ReaderError::Unsupported)
        }
    }
    pub async fn set_screen_awake(&self, request: ScreenAwakeRequest) -> ReaderResult<NativeScreenState> {
        #[cfg(any(target_os = "android", target_os = "ios"))]
        {
            self.call("setScreenAwake", request).await
        }
        #[cfg(not(any(target_os = "android", target_os = "ios")))]
        {
            let _ = request;
            Ok(NativeScreenState {
                supported: false,
                enabled: false,
            })
        }
    }
}

pub fn native_pick_is_valid(result: &NativePickResult, kind: SelectionKind) -> ReaderResult<()> {
    if result.cancelled {
        return Ok(());
    }
    if result.ticket_id.as_deref().unwrap_or_default().is_empty()
        || result.root_path.as_deref().unwrap_or_default().is_empty()
    {
        return Err(ReaderError::NativeBridge(
            "native picker returned an incomplete staging ticket".to_string(),
        ));
    }
    let _ = kind;
    Ok(())
}

pub fn native_screen_state(state: NativeScreenState) -> ScreenAwakeState {
    ScreenAwakeState {
        supported: state.supported,
        enabled: state.enabled,
        restored: false,
    }
}
