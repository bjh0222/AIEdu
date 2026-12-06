use crate::{
    error::{ReaderError, ReaderResult},
    limits::{MAX_EXPORT_ENTRIES, MAX_FILE_BYTES, MAX_MARKDOWN_BYTES, MAX_TOTAL_BYTES},
    models::{ExportBundle, ExportEncoding, ExportOutcome},
    path_guard::{
        image_mime, is_markdown_path, register_path, validate_image_header, validate_relative_path,
        validate_segment, PathNodeKind,
    },
};
use base64::{engine::general_purpose::STANDARD as BASE64, Engine as _};
use std::{
    collections::HashMap,
    fs::{self, File, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
};
use tauri::AppHandle;
use uuid::Uuid;

#[derive(Debug, Clone)]
pub struct StagedExport {
    pub root_name: String,
    pub stage_root: PathBuf,
    pub source_root: PathBuf,
    pub file_count: u64,
    pub total_bytes: u64,
}

pub fn stage_export(
    app: &AppHandle,
    bundle: ExportBundle,
) -> ReaderResult<StagedExport> {
    if bundle.schema != crate::models::EXPORT_SCHEMA {
        return Err(ReaderError::Data("unsupported export schema".to_string()));
    }
    validate_segment(&bundle.root_name)?;
    if bundle.entries.is_empty() || bundle.entries.len() as u64 > MAX_EXPORT_ENTRIES {
        return Err(ReaderError::LimitExceeded {
            kind: "export entry count",
            limit: MAX_EXPORT_ENTRIES,
            actual: bundle.entries.len() as u64,
        });
    }
    let root = crate::import_service::storage_layout(app)?.exports;
    crate::import_service::ensure_directory_public(&root)?;
    let stage_root = root.join(format!("export-{}", Uuid::new_v4()));
    let source_root = stage_root.join(&bundle.root_name);
    if source_root.exists() {
        return Err(ReaderError::AlreadyExists {
            path: bundle.root_name,
        });
    }
    fs::create_dir_all(&source_root).map_err(ReaderError::io)?;

    let result = (|| {
        let mut seen = HashMap::new();
        let mut total = 0_u64;
        let mut file_count = 0_u64;
        for entry in &bundle.entries {
            validate_relative_path(&entry.path)?;
            register_path(&mut seen, &entry.path, PathNodeKind::File)?;
            let is_markdown = is_markdown_path(&entry.path);
            if !is_markdown && image_mime(&entry.path).is_none() {
                return Err(ReaderError::UnsupportedFile {
                    path: entry.path.clone(),
                });
            }
            if is_markdown && entry.encoding != ExportEncoding::Utf8 {
                return Err(ReaderError::Data(format!(
                    "Markdown export must use utf8: {}",
                    entry.path
                )));
            }
            if !is_markdown && entry.encoding != ExportEncoding::Base64 {
                return Err(ReaderError::Data(format!(
                    "image export must use base64: {}",
                    entry.path
                )));
            }
            let bytes = if is_markdown {
                if entry.content.trim().is_empty() {
                    return Err(ReaderError::EmptyMarkdown {
                        path: entry.path.clone(),
                    });
                }
                entry.content.as_bytes().to_vec()
            } else {
                BASE64.decode(entry.content.as_bytes()).map_err(|_| {
                    ReaderError::Data(format!("invalid base64: {}", entry.path))
                })?
            };
            let limit = if is_markdown { MAX_MARKDOWN_BYTES } else { MAX_FILE_BYTES };
            if bytes.len() as u64 > limit {
                return Err(ReaderError::LimitExceeded {
                    kind: "export file bytes",
                    limit,
                    actual: bytes.len() as u64,
                });
            }
            total = total.saturating_add(bytes.len() as u64);
            if total > MAX_TOTAL_BYTES {
                return Err(ReaderError::LimitExceeded {
                    kind: "export total bytes",
                    limit: MAX_TOTAL_BYTES,
                    actual: total,
                });
            }
            if !is_markdown {
                validate_image_header(&entry.path, &bytes[..bytes.len().min(16)])?;
            }
            let destination = source_root.join(&entry.path);
            if let Some(parent) = destination.parent() {
                fs::create_dir_all(parent).map_err(ReaderError::io)?;
            }
            let mut output = OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(destination)
                .map_err(ReaderError::io)?;
            output.write_all(&bytes).map_err(ReaderError::io)?;
            file_count = file_count.saturating_add(1);
        }
        Ok(StagedExport {
            root_name: bundle.root_name.clone(),
            stage_root: stage_root.clone(),
            source_root: source_root.clone(),
            file_count,
            total_bytes: total,
        })
    })();

    if result.is_err() {
        let _ = fs::remove_dir_all(&stage_root);
    }
    result
}

pub fn publish_to_parent(staged: &StagedExport, parent: &Path) -> ReaderResult<ExportOutcome> {
    validate_parent(parent)?;
    let final_root = parent.join(&staged.root_name);
    match fs::symlink_metadata(&final_root) {
        Ok(_) => {
            return Err(ReaderError::AlreadyExists {
                path: staged.root_name.clone(),
            })
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(error) => return Err(ReaderError::io(error)),
    }
    let temporary = parent.join(format!(".reader-export-{}", Uuid::new_v4()));
    if temporary.exists() {
        return Err(ReaderError::AlreadyExists {
            path: temporary.display().to_string(),
        });
    }
    fs::create_dir_all(&temporary).map_err(ReaderError::io)?;
    let copy_result = copy_tree(&staged.source_root, &temporary);
    if let Err(error) = copy_result {
        let _ = fs::remove_dir_all(&temporary);
        return Err(error);
    }
    if let Err(error) = fs::rename(&temporary, &final_root) {
        let _ = fs::remove_dir_all(&temporary);
        return Err(ReaderError::io(error));
    }
    let _ = fs::remove_dir_all(&staged.stage_root);
    Ok(ExportOutcome {
        cancelled: false,
        root_name: staged.root_name.clone(),
        file_count: staged.file_count,
        total_bytes: staged.total_bytes,
    })
}

fn validate_parent(parent: &Path) -> ReaderResult<()> {
    let metadata = fs::symlink_metadata(parent).map_err(ReaderError::io)?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err(ReaderError::InvalidPath {
            path: parent.display().to_string(),
        });
    }
    Ok(())
}

fn copy_tree(source: &Path, destination: &Path) -> ReaderResult<()> {
    let metadata = fs::symlink_metadata(source).map_err(ReaderError::io)?;
    if metadata.file_type().is_symlink() {
        return Err(ReaderError::Symlink {
            path: source.display().to_string(),
        });
    }
    if metadata.is_file() {
        let mut input = File::open(source).map_err(ReaderError::io)?;
        let mut output = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(destination)
            .map_err(ReaderError::io)?;
        let mut buffer = [0_u8; 64 * 1024];
        loop {
            let read = input.read(&mut buffer).map_err(ReaderError::io)?;
            if read == 0 {
                break;
            }
            output.write_all(&buffer[..read]).map_err(ReaderError::io)?;
        }
        return Ok(());
    }
    if !metadata.is_dir() {
        return Err(ReaderError::UnsupportedTreeEntry {
            path: source.display().to_string(),
        });
    }
    fs::create_dir_all(destination).map_err(ReaderError::io)?;
    let mut children = fs::read_dir(source)
        .map_err(ReaderError::io)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(ReaderError::io)?;
    children.sort_by_key(|entry| entry.file_name());
    for child in children {
        let target = destination.join(child.file_name());
        copy_tree(&child.path(), &target)?;
    }
    Ok(())
}
