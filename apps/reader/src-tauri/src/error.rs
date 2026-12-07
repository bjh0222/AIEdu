use serde::Serialize;

pub type ReaderResult<T> = Result<T, ReaderError>;

#[derive(Debug, Clone, thiserror::Error)]
#[error("{message}")]
pub struct SyncFailure {
    pub code: String,
    pub stage: String,
    pub retryable: bool,
    pub message: String,
}

#[derive(Debug, thiserror::Error)]
pub enum ReaderError {
    #[error("The operation was cancelled.")]
    Cancelled,
    #[error("Invalid relative path: {path}")]
    InvalidPath { path: String },
    #[error("Unsupported file type: {path}")]
    UnsupportedFile { path: String },
    #[error("Case-insensitive path collision: {first} and {second}")]
    CaseCollision { first: String, second: String },
    #[error("Symbolic links are not allowed: {path}")]
    Symlink { path: String },
    #[error("Markdown is not valid UTF-8: {path}")]
    InvalidUtf8 { path: String },
    #[error("Markdown is empty: {path}")]
    EmptyMarkdown { path: String },
    #[error("The data exceeds the {kind} limit ({actual} > {limit}).")]
    LimitExceeded {
        kind: &'static str,
        limit: u64,
        actual: u64,
    },
    #[error("The staged import was not found.")]
    StagedImportNotFound,
    #[error("The staged import has expired.")]
    StagedImportExpired,
    #[error("The target already exists: {path}")]
    AlreadyExists { path: String },
    #[error("The selected folder contains an unsupported entry: {path}")]
    UnsupportedTreeEntry { path: String },
    #[error("The native mobile bridge failed: {0}")]
    NativeBridge(String),
    #[error("This command is not supported on this platform.")]
    Unsupported,
    #[error("I/O error: {0}")]
    Io(String),
    #[error("Data error: {0}")]
    Data(String),
    #[error("{0}")]
    Sync(SyncFailure),
    #[error("Internal error: {0}")]
    Internal(String),
}

impl ReaderError {
    pub fn code(&self) -> &'static str {
        match self {
            Self::Cancelled => "cancelled",
            Self::InvalidPath { .. } => "invalid_path",
            Self::UnsupportedFile { .. } => "unsupported_file",
            Self::CaseCollision { .. } => "case_collision",
            Self::Symlink { .. } => "symlink_rejected",
            Self::InvalidUtf8 { .. } => "invalid_utf8",
            Self::EmptyMarkdown { .. } => "empty_markdown",
            Self::LimitExceeded { .. } => "limit_exceeded",
            Self::StagedImportNotFound => "staged_import_not_found",
            Self::StagedImportExpired => "staged_import_expired",
            Self::AlreadyExists { .. } => "already_exists",
            Self::UnsupportedTreeEntry { .. } => "unsupported_tree_entry",
            Self::NativeBridge(_) => "native_bridge_error",
            Self::Unsupported => "unsupported",
            Self::Io(_) => "io_error",
            Self::Data(_) => "data_error",
            Self::Sync(_) => "sync_error",
            Self::Internal(_) => "internal_error",
        }
    }

    pub fn io(error: impl std::fmt::Display) -> Self {
        Self::Io(error.to_string())
    }

    pub fn data(error: impl std::fmt::Display) -> Self {
        Self::Data(error.to_string())
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CommandError {
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub stage: Option<String>,
    pub retryable: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub native_code: Option<String>,
}

impl From<ReaderError> for CommandError {
    fn from(error: ReaderError) -> Self {
        if let ReaderError::Sync(failure) = error {
            return Self {
                native_code: Some(failure.code.clone()),
                code: failure.code,
                message: failure.message,
                stage: Some(failure.stage),
                retryable: failure.retryable,
            };
        }
        Self {
            code: error.code().to_string(),
            message: error.to_string(),
            stage: None,
            retryable: false,
            native_code: None,
        }
    }
}

impl From<std::io::Error> for ReaderError {
    fn from(error: std::io::Error) -> Self {
        Self::Io(error.to_string())
    }
}

impl From<serde_json::Error> for ReaderError {
    fn from(error: serde_json::Error) -> Self {
        Self::Data(error.to_string())
    }
}

impl From<tauri::Error> for ReaderError {
    fn from(error: tauri::Error) -> Self {
        Self::Internal(error.to_string())
    }
}
