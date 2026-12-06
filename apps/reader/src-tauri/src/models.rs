use serde::{Deserialize, Serialize};
use std::path::PathBuf;

pub const IMPORT_SCHEMA: &str = "aiedu.reader.import.v1";
pub const EXPORT_SCHEMA: &str = "aiedu.reader.markdown.export.v1";
pub const LIBRARY_SCHEMA: &str = "aiedu.reader.library.v1";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SelectionKind {
    Files,
    LibraryFolder,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TreeEntryKind {
    Directory,
    Markdown,
    Image,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TreeEntry {
    pub path: String,
    pub kind: TreeEntryKind,
    pub bytes: Option<u64>,
    pub sha256: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ImportLimits {
    pub max_files: u64,
    pub max_file_bytes: u64,
    pub max_markdown_bytes: u64,
    pub max_total_bytes: u64,
}

impl Default for ImportLimits {
    fn default() -> Self {
        Self {
            max_files: crate::limits::MAX_FILES,
            max_file_bytes: crate::limits::MAX_FILE_BYTES,
            max_markdown_bytes: crate::limits::MAX_MARKDOWN_BYTES,
            max_total_bytes: crate::limits::MAX_TOTAL_BYTES,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ImportTree {
    pub schema: String,
    pub selection_kind: SelectionKind,
    pub display_name: String,
    pub entries: Vec<TreeEntry>,
    pub file_count: u64,
    pub markdown_count: u64,
    pub image_count: u64,
    pub total_bytes: u64,
    pub manifest_sha256: String,
    pub limits: ImportLimits,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PickOutcome {
    pub cancelled: bool,
    pub staged_import_id: Option<String>,
    pub tree: Option<ImportTree>,
}

impl PickOutcome {
    pub fn cancelled() -> Self {
        Self {
            cancelled: true,
            staged_import_id: None,
            tree: None,
        }
    }

    pub fn staged(id: String, tree: ImportTree) -> Self {
        Self {
            cancelled: false,
            staged_import_id: Some(id),
            tree: Some(tree),
        }
    }
}

#[derive(Debug, Clone)]
pub struct StagedImport {
    pub id: String,
    pub root: PathBuf,
    pub snapshot: PathBuf,
    pub source: PathBuf,
    pub selection_kind: SelectionKind,
    pub display_name: String,
    pub created_at: u64,
    pub tree: ImportTree,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct StagedImportManifest {
    pub schema: String,
    pub import_id: String,
    pub selection_kind: SelectionKind,
    pub display_name: String,
    pub created_at: u64,
    pub manifest_sha256: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CommitResult {
    pub committed: bool,
    pub library_root: String,
    pub previous_root: String,
    pub previous_available: bool,
    pub tree: ImportTree,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StorageInfo {
    pub schema: String,
    pub app_private: bool,
    pub network_enabled: bool,
    pub root: String,
    pub library_root: String,
    pub previous_root: String,
    pub staging_root: String,
    pub export_staging_root: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FilePayload {
    pub path: String,
    pub encoding: String,
    pub mime: String,
    pub bytes: u64,
    pub sha256: String,
    pub content: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ExportEncoding {
    Utf8,
    Base64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ExportEntry {
    pub path: String,
    pub encoding: ExportEncoding,
    pub content: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ExportBundle {
    pub schema: String,
    pub root_name: String,
    pub entries: Vec<ExportEntry>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ExportOutcome {
    pub cancelled: bool,
    pub root_name: String,
    pub file_count: u64,
    pub total_bytes: u64,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ScreenAwakeState {
    pub supported: bool,
    pub enabled: bool,
    pub restored: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BackContract {
    pub schema: String,
    pub platform: String,
    pub api_import: String,
    pub api_method: String,
    pub event: String,
    pub payload_fields: Vec<String>,
    pub precedence: Vec<String>,
    pub listener_takes_over_default: bool,
}
