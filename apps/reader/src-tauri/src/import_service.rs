use crate::{
    error::{ReaderError, ReaderResult},
    limits::{
        MAX_FILES, MAX_FILE_BYTES, MAX_FOLDER_DEPTH, MAX_MARKDOWN_BYTES,
        MAX_SELECTED_FILES, MAX_TOTAL_BYTES, MAX_TREE_ENTRIES, STAGED_IMPORT_TTL_SECONDS,
    },
    models::{
        FilePayload, ImportLimits, ImportTree, PickOutcome, SelectionKind, StagedImport,
        StagedImportManifest, StorageInfo, TreeEntry, TreeEntryKind, IMPORT_SCHEMA, LIBRARY_SCHEMA,
    },
    path_guard::{
        image_mime, is_known_junk_file, is_markdown_path, is_skipped_directory, register_path,
        validate_image_header, validate_relative_path, validate_segment, PathNodeKind, SeenPath,
    },
    state::AppState,
};
use base64::{engine::general_purpose::STANDARD as BASE64, Engine as _};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    fs::{self, File, OpenOptions},
    io::{Read, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};
use tauri::{AppHandle, Manager};
use uuid::Uuid;

const HEADER_BYTES: usize = 16;

#[derive(Debug, Clone)]
pub struct StorageLayout {
    pub root: PathBuf,
    pub library: PathBuf,
    pub previous: PathBuf,
    pub staging: PathBuf,
    pub exports: PathBuf,
}

pub fn storage_layout(app: &AppHandle) -> ReaderResult<StorageLayout> {
    let data_dir = app.path().app_data_dir().map_err(ReaderError::io)?;
    let root = data_dir.join("reader");
    Ok(StorageLayout {
        library: root.join("library"),
        previous: root.join("previous"),
        staging: root.join("staging"),
        exports: root.join("exports"),
        root,
    })
}

pub fn initialize_storage(app: &AppHandle) -> ReaderResult<()> {
    let layout = storage_layout(app)?;
    ensure_directory(&layout.root)?;
    ensure_directory(&layout.staging)?;
    ensure_directory(&layout.exports)?;
    cleanup_stale_staging(&layout)?;
    Ok(())
}

pub(crate) fn ensure_directory_public(path: &Path) -> ReaderResult<()> {
    ensure_directory(path)
}

fn ensure_directory(path: &Path) -> ReaderResult<()> {
    match fs::symlink_metadata(path) {
        Ok(metadata) => {
            if metadata.file_type().is_symlink() {
                return Err(ReaderError::Symlink {
                    path: path.display().to_string(),
                });
            }
            if !metadata.is_dir() {
                return Err(ReaderError::Data(format!(
                    "expected a directory: {}",
                    path.display()
                )));
            }
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            fs::create_dir_all(path).map_err(ReaderError::io)?;
        }
        Err(error) => return Err(ReaderError::io(error)),
    }
    Ok(())
}

fn reject_symlink(path: &Path) -> ReaderResult<()> {
    let metadata = fs::symlink_metadata(path).map_err(ReaderError::io)?;
    if metadata.file_type().is_symlink() {
        return Err(ReaderError::Symlink {
            path: path.display().to_string(),
        });
    }
    Ok(())
}

fn cleanup_stale_staging(layout: &StorageLayout) -> ReaderResult<()> {
    let now = unix_time();
    let entries = match fs::read_dir(&layout.staging) {
        Ok(entries) => entries,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(ReaderError::io(error)),
    };
    for entry in entries {
        let entry = entry.map_err(ReaderError::io)?;
        let path = entry.path();
        let metadata = entry.metadata().map_err(ReaderError::io)?;
        if metadata.file_type().is_symlink() || !metadata.is_dir() {
            continue;
        }
        let modified = metadata
            .modified()
            .ok()
            .and_then(|value| value.duration_since(UNIX_EPOCH).ok())
            .map(|value| value.as_secs())
            .unwrap_or(0);
        if now.saturating_sub(modified) > STAGED_IMPORT_TTL_SECONDS {
            remove_tree_if_safe(&path, &layout.staging)?;
        }
    }
    Ok(())
}

fn remove_tree_if_safe(path: &Path, allowed_root: &Path) -> ReaderResult<()> {
    let root = allowed_root
        .canonicalize()
        .map_err(|error| ReaderError::io(format!("staging root: {error}")))?;
    let target = path
        .canonicalize()
        .map_err(|error| ReaderError::io(format!("staging target: {error}")))?;
    if !target.starts_with(&root) || target == root {
        return Err(ReaderError::InvalidPath {
            path: target.display().to_string(),
        });
    }
    fs::remove_dir_all(&target).map_err(ReaderError::io)
}

fn unix_time() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

fn create_staging_root(
    layout: &StorageLayout,
    kind: SelectionKind,
    display_name: &str,
) -> ReaderResult<(String, PathBuf, PathBuf, PathBuf)> {
    let id = Uuid::new_v4().to_string();
    let root = layout.staging.join(format!("import-{id}"));
    let snapshot = root.join("snapshot");
    let source = snapshot.join("source");
    if root.exists() {
        return Err(ReaderError::AlreadyExists {
            path: "import staging".to_string(),
        });
    }
    fs::create_dir_all(&source).map_err(ReaderError::io)?;
    let _ = (kind, display_name);
    Ok((id, root, snapshot, source))
}

fn safe_display_name(value: &str) -> String {
    let candidate = value.trim();
    if !candidate.is_empty() && validate_segment(candidate).is_ok() {
        candidate.to_string()
    } else {
        "Markdown".to_string()
    }
}
fn copy_file_limited(
    source: &Path,
    destination: &Path,
    per_file_limit: u64,
    total: &mut u64,
) -> ReaderResult<()> {
    reject_symlink(source)?;
    let metadata = fs::metadata(source).map_err(ReaderError::io)?;
    if metadata.len() > per_file_limit {
        return Err(ReaderError::LimitExceeded {
            kind: "per-file bytes",
            limit: per_file_limit,
            actual: metadata.len(),
        });
    }
    let mut input = File::open(source).map_err(ReaderError::io)?;
    let mut output = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(destination)
        .map_err(ReaderError::io)?;
    let mut buffer = [0_u8; 64 * 1024];
    let mut copied = 0_u64;
    loop {
        let read = input.read(&mut buffer).map_err(ReaderError::io)?;
        if read == 0 {
            break;
        }
        copied = copied.saturating_add(read as u64);
        *total = total.saturating_add(read as u64);
        if copied > per_file_limit || *total > MAX_TOTAL_BYTES {
            let (kind, limit, actual): (&'static str, u64, u64) = if copied > per_file_limit {
                ("per-file bytes", per_file_limit, copied)
            } else {
                ("total bytes", MAX_TOTAL_BYTES, *total)
            };
            return Err(ReaderError::LimitExceeded { kind, limit, actual });
        }
        output.write_all(&buffer[..read]).map_err(ReaderError::io)?;
    }
    Ok(())
}

fn copy_desktop_folder(
    source_root: &Path,
    destination_root: &Path,
    relative_prefix: &str,
    depth: usize,
    seen: &mut HashMap<String, SeenPath>,
    total: &mut u64,
    file_count: &mut u64,
) -> ReaderResult<()> {
    if depth > MAX_FOLDER_DEPTH {
        return Err(ReaderError::LimitExceeded {
            kind: "folder depth",
            limit: MAX_FOLDER_DEPTH as u64,
            actual: depth as u64,
        });
    }
    let mut children = fs::read_dir(source_root)
        .map_err(ReaderError::io)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(ReaderError::io)?;
    children.sort_by_key(|entry| entry.file_name());

    for child in children {
        let name = child
            .file_name()
            .into_string()
            .map_err(|_| ReaderError::InvalidPath {
                path: format!("{relative_prefix}/<non-utf8>"),
            })?;
        let relative = if relative_prefix.is_empty() {
            name.clone()
        } else {
            format!("{relative_prefix}/{name}")
        };
        let path = child.path();
        let metadata = fs::symlink_metadata(&path).map_err(ReaderError::io)?;
        if metadata.file_type().is_symlink() {
            return Err(ReaderError::Symlink { path: relative });
        }
        if metadata.is_dir() {
            if is_skipped_directory(&name) {
                continue;
            }
            validate_relative_path(&relative)?;
            register_path(seen, &relative, PathNodeKind::Directory)?;
            fs::create_dir_all(destination_root.join(&relative)).map_err(ReaderError::io)?;
            copy_desktop_folder(
                &path,
                destination_root,
                &relative,
                depth + 1,
                seen,
                total,
                file_count,
            )?;
        } else if metadata.is_file() {
            if is_known_junk_file(&name) {
                continue;
            }
            let is_markdown = is_markdown_path(&relative);
            if !is_markdown && image_mime(&relative).is_none() {
                return Err(ReaderError::UnsupportedTreeEntry { path: relative });
            }
            validate_relative_path(&relative)?;
            register_path(seen, &relative, PathNodeKind::File)?;
            *file_count = file_count.saturating_add(1);
            if *file_count > MAX_FILES {
                return Err(ReaderError::LimitExceeded {
                    kind: "file count",
                    limit: MAX_FILES,
                    actual: *file_count,
                });
            }
            let destination = destination_root.join(&relative);
            let per_file_limit = if is_markdown { MAX_MARKDOWN_BYTES } else { MAX_FILE_BYTES };
            copy_file_limited(&path, &destination, per_file_limit, total)?;
        } else {
            return Err(ReaderError::UnsupportedTreeEntry { path: relative });
        }
    }
    Ok(())
}

pub fn prepare_desktop_files(app: &AppHandle, paths: Vec<PathBuf>) -> ReaderResult<PickOutcome> {
    if paths.is_empty() {
        return Ok(PickOutcome::cancelled());
    }
    if paths.len() as u64 > MAX_SELECTED_FILES {
        return Err(ReaderError::LimitExceeded {
            kind: "selected file count",
            limit: MAX_SELECTED_FILES,
            actual: paths.len() as u64,
        });
    }
    let layout = storage_layout(app)?;
    ensure_directory(&layout.root)?;
    ensure_directory(&layout.staging)?;
    let display_name = paths
        .first()
        .and_then(|path| path.file_name())
        .and_then(|name| name.to_str())
        .unwrap_or("Markdown");
    let (id, root, snapshot, source) =
        create_staging_root(&layout, SelectionKind::Files, display_name)?;
    let result = (|| {
        let mut seen = HashMap::new();
        let mut total = 0_u64;
        let mut file_count = 0_u64;
        for path in &paths {
            let name = path
                .file_name()
                .and_then(|value| value.to_str())
                .ok_or_else(|| ReaderError::InvalidPath {
                    path: path.display().to_string(),
                })?;
            if !is_markdown_path(name) {
                return Err(ReaderError::UnsupportedFile {
                    path: name.to_string(),
                });
            }
            validate_segment(name)?;
            register_path(&mut seen, name, PathNodeKind::File)?;
            file_count = file_count.saturating_add(1);
            copy_file_limited(
                path,
                &source.join(name),
                MAX_MARKDOWN_BYTES,
                &mut total,
            )?;
        }
        let _ = (file_count, total);
        let tree = scan_import_tree(&source, SelectionKind::Files, display_name)?;
        Ok((id.clone(), root.clone(), snapshot.clone(), source.clone(), tree))
    })();
    match result {
        Ok((id, root, snapshot, source, tree)) => {
            let staged = StagedImport {
                id: id.clone(),
                root,
                snapshot,
                source,
                selection_kind: SelectionKind::Files,
                display_name: tree.display_name.clone(),
                created_at: unix_time(),
                tree: tree.clone(),
            };
            app.state::<AppState>().insert_import(staged)?;
            Ok(PickOutcome::staged(id, tree))
        }
        Err(error) => {
            let _ = remove_tree_if_safe(&root, &layout.staging);
            Err(error)
        }
    }
}
pub fn prepare_desktop_folder(app: &AppHandle, folder: PathBuf) -> ReaderResult<PickOutcome> {
    reject_symlink(&folder)?;
    let metadata = fs::metadata(&folder).map_err(ReaderError::io)?;
    if !metadata.is_dir() {
        return Err(ReaderError::InvalidPath {
            path: folder.display().to_string(),
        });
    }
    let display_name = folder
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("Markdown");
    let layout = storage_layout(app)?;
    ensure_directory(&layout.root)?;
    ensure_directory(&layout.staging)?;
    let (id, root, snapshot, source) =
        create_staging_root(&layout, SelectionKind::LibraryFolder, display_name)?;
    let result = (|| {
        let mut seen = HashMap::new();
        let mut total = 0_u64;
        let mut file_count = 0_u64;
        copy_desktop_folder(
            &folder,
            &source,
            "",
            0,
            &mut seen,
            &mut total,
            &mut file_count,
        )?;
        scan_import_tree(&source, SelectionKind::LibraryFolder, display_name)
    })();
    match result {
        Ok(tree) => {
            let staged = StagedImport {
                id: id.clone(),
                root,
                snapshot,
                source,
                selection_kind: SelectionKind::LibraryFolder,
                display_name: tree.display_name.clone(),
                created_at: unix_time(),
                tree: tree.clone(),
            };
            app.state::<AppState>().insert_import(staged)?;
            Ok(PickOutcome::staged(id, tree))
        }
        Err(error) => {
            let _ = remove_tree_if_safe(&root, &layout.staging);
            Err(error)
        }
    }
}

fn make_import_tree(
    entries: Vec<TreeEntry>,
    selection_kind: SelectionKind,
    display_name: String,
    file_count: u64,
    markdown_count: u64,
    image_count: u64,
    total_bytes: u64,
) -> ImportTree {
    let limits = ImportLimits::default();
    let manifest = serde_json::json!({
        "schema": IMPORT_SCHEMA,
        "selection_kind": selection_kind,
        "display_name": display_name.clone(),
        "entries": entries.clone(),
        "file_count": file_count,
        "markdown_count": markdown_count,
        "image_count": image_count,
        "total_bytes": total_bytes,
        "limits": limits.clone(),
    });
    let manifest_sha256 = hex::encode(Sha256::digest(serde_json::to_vec(&manifest).unwrap_or_default()));
    ImportTree {
        schema: IMPORT_SCHEMA.to_string(),
        selection_kind,
        display_name,
        entries,
        file_count,
        markdown_count,
        image_count,
        total_bytes,
        manifest_sha256,
        limits,
    }
}

struct ScanState {
    entries: Vec<TreeEntry>,
    seen: HashMap<String, SeenPath>,
    files: u64,
    markdown: u64,
    images: u64,
    total_bytes: u64,
}

fn scan_import_tree(
    source_root: &Path,
    selection_kind: SelectionKind,
    display_name: &str,
) -> ReaderResult<ImportTree> {
    reject_symlink(source_root)?;
    if !fs::metadata(source_root).map_err(ReaderError::io)?.is_dir() {
        return Err(ReaderError::Data("import source is not a directory".to_string()));
    }
    let mut state = ScanState {
        entries: Vec::new(),
        seen: HashMap::new(),
        files: 0,
        markdown: 0,
        images: 0,
        total_bytes: 0,
    };
    scan_import_dir(source_root, "", 0, &mut state)?;
    if state.markdown == 0 {
        return Err(ReaderError::Data(
            "the import contains no Markdown files".to_string(),
        ));
    }
    Ok(make_import_tree(
        state.entries,
        selection_kind,
        safe_display_name(display_name),
        state.files,
        state.markdown,
        state.images,
        state.total_bytes,
    ))
}

fn scan_import_dir(
    source_root: &Path,
    relative_prefix: &str,
    depth: usize,
    state: &mut ScanState,
) -> ReaderResult<()> {
    if depth > MAX_FOLDER_DEPTH {
        return Err(ReaderError::LimitExceeded {
            kind: "folder depth",
            limit: MAX_FOLDER_DEPTH as u64,
            actual: depth as u64,
        });
    }
    let mut children = fs::read_dir(source_root)
        .map_err(ReaderError::io)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(ReaderError::io)?;
    children.sort_by_key(|entry| entry.file_name());

    for child in children {
        let name = child
            .file_name()
            .into_string()
            .map_err(|_| ReaderError::InvalidPath {
                path: format!("{relative_prefix}/<non-utf8>"),
            })?;
        let relative = if relative_prefix.is_empty() {
            name.clone()
        } else {
            format!("{relative_prefix}/{name}")
        };
        let path = child.path();
        let metadata = fs::symlink_metadata(&path).map_err(ReaderError::io)?;
        if metadata.file_type().is_symlink() {
            return Err(ReaderError::Symlink { path: relative });
        }
        if metadata.is_dir() {
            if is_skipped_directory(&name) {
                continue;
            }
            register_path(&mut state.seen, &relative, PathNodeKind::Directory)?;
            state.entries.push(TreeEntry {
                path: relative.clone(),
                kind: TreeEntryKind::Directory,
                bytes: None,
                sha256: None,
            });
            check_entry_limit(state.entries.len())?;
            scan_import_dir(&path, &relative, depth + 1, state)?;
        } else if metadata.is_file() {
            if is_known_junk_file(&name) {
                continue;
            }
            register_path(&mut state.seen, &relative, PathNodeKind::File)?;
            state.files = state.files.saturating_add(1);
            if state.files > MAX_FILES {
                return Err(ReaderError::LimitExceeded {
                    kind: "file count",
                    limit: MAX_FILES,
                    actual: state.files,
                });
            }
            let entry = if is_markdown_path(&relative) {
                state.markdown = state.markdown.saturating_add(1);
                scan_markdown(&path, &relative, &mut state.total_bytes)?
            } else if image_mime(&relative).is_some() {
                state.images = state.images.saturating_add(1);
                scan_image(&path, &relative, &mut state.total_bytes)?
            } else {
                return Err(ReaderError::UnsupportedTreeEntry { path: relative });
            };
            state.entries.push(entry);
            check_entry_limit(state.entries.len())?;
        } else {
            return Err(ReaderError::UnsupportedTreeEntry { path: relative });
        }
    }
    Ok(())
}

fn check_entry_limit(count: usize) -> ReaderResult<()> {
    if count > MAX_TREE_ENTRIES {
        return Err(ReaderError::LimitExceeded {
            kind: "tree entry count",
            limit: MAX_TREE_ENTRIES as u64,
            actual: count as u64,
        });
    }
    Ok(())
}

fn scan_markdown(path: &Path, relative: &str, total: &mut u64) -> ReaderResult<TreeEntry> {
    let metadata = fs::metadata(path).map_err(ReaderError::io)?;
    if metadata.len() > MAX_MARKDOWN_BYTES {
        return Err(ReaderError::LimitExceeded {
            kind: "Markdown bytes",
            limit: MAX_MARKDOWN_BYTES,
            actual: metadata.len(),
        });
    }
    let bytes = fs::read(path).map_err(ReaderError::io)?;
    if bytes.len() as u64 > MAX_MARKDOWN_BYTES {
        return Err(ReaderError::LimitExceeded {
            kind: "Markdown bytes",
            limit: MAX_MARKDOWN_BYTES,
            actual: bytes.len() as u64,
        });
    }
    let text = std::str::from_utf8(&bytes).map_err(|_| ReaderError::InvalidUtf8 {
        path: relative.to_string(),
    })?;
    if text.trim().is_empty() {
        return Err(ReaderError::EmptyMarkdown {
            path: relative.to_string(),
        });
    }
    validate_markdown_references(relative, text)?;
    *total = total.saturating_add(bytes.len() as u64);
    if *total > MAX_TOTAL_BYTES {
        return Err(ReaderError::LimitExceeded {
            kind: "total bytes",
            limit: MAX_TOTAL_BYTES,
            actual: *total,
        });
    }
    let digest = Sha256::digest(&bytes);
    Ok(TreeEntry {
        path: relative.to_string(),
        kind: TreeEntryKind::Markdown,
        bytes: Some(bytes.len() as u64),
        sha256: Some(hex::encode(digest)),
    })
}

fn validate_markdown_references(relative_markdown: &str, text: &str) -> ReaderResult<()> {
    let mut in_fence = false;
    for line in text.lines() {
        let trimmed = line.trim_start();
        if trimmed.starts_with("```") || trimmed.starts_with("~~~") {
            in_fence = !in_fence;
            continue;
        }
        if in_fence {
            continue;
        }
        let mut rest = line;
        while let Some(image_start) = rest.find("![") {
            rest = &rest[image_start + 2..];
            let Some(label_end) = rest.find("](") else { break };
            let target_start = label_end + 2;
            let Some(target_end) = rest[target_start..].find(')') else { break };
            let raw_target = rest[target_start..target_start + target_end].trim();
            validate_image_reference(relative_markdown, raw_target)?;
            rest = &rest[target_start + target_end + 1..];
        }
    }
    Ok(())
}

fn validate_image_reference(relative_markdown: &str, raw_target: &str) -> ReaderResult<()> {
    let target = raw_target
        .strip_prefix('<')
        .and_then(|value| value.strip_suffix('>'))
        .unwrap_or(raw_target)
        .split_whitespace()
        .next()
        .unwrap_or_default();
    let lower = target.to_ascii_lowercase();
    if target.is_empty()
        || lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("//")
        || lower.starts_with("data:")
        || target.starts_with('/')
        || target.contains('\\')
    {
        return Err(ReaderError::UnsupportedFile {
            path: format!("{relative_markdown}: {target}"),
        });
    }
    let without_fragment = target.split(|character| character == '?' || character == '#').next().unwrap_or_default();
    let decoded = percent_decode(without_fragment)?;
    validate_relative_path(&decoded)
}

fn percent_decode(value: &str) -> ReaderResult<String> {
    let bytes = value.as_bytes();
    let mut decoded = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%' {
            if index + 2 >= bytes.len() {
                return Err(ReaderError::InvalidPath { path: value.to_string() });
            }
            let hex = std::str::from_utf8(&bytes[index + 1..index + 3])
                .map_err(|_| ReaderError::InvalidPath { path: value.to_string() })?;
            let byte = u8::from_str_radix(hex, 16)
                .map_err(|_| ReaderError::InvalidPath { path: value.to_string() })?;
            decoded.push(byte);
            index += 3;
        } else {
            decoded.push(bytes[index]);
            index += 1;
        }
    }
    String::from_utf8(decoded).map_err(|_| ReaderError::InvalidPath {
        path: value.to_string(),
    })
}
fn scan_image(path: &Path, relative: &str, total: &mut u64) -> ReaderResult<TreeEntry> {
    let mut file = File::open(path).map_err(ReaderError::io)?;
    let metadata = file.metadata().map_err(ReaderError::io)?;
    if metadata.len() > MAX_FILE_BYTES {
        return Err(ReaderError::LimitExceeded {
            kind: "file bytes",
            limit: MAX_FILE_BYTES,
            actual: metadata.len(),
        });
    }
    let mut header = [0_u8; HEADER_BYTES];
    let read = file.read(&mut header).map_err(ReaderError::io)?;
    validate_image_header(relative, &header[..read])?;
    file.seek(SeekFrom::Start(0)).map_err(ReaderError::io)?;
    let mut digest = Sha256::new();
    let mut buffer = [0_u8; 64 * 1024];
    let mut bytes = 0_u64;
    loop {
        let read = file.read(&mut buffer).map_err(ReaderError::io)?;
        if read == 0 {
            break;
        }
        bytes = bytes.saturating_add(read as u64);
        if bytes > MAX_FILE_BYTES {
            return Err(ReaderError::LimitExceeded {
                kind: "file bytes",
                limit: MAX_FILE_BYTES,
                actual: bytes,
            });
        }
        digest.update(&buffer[..read]);
    }
    *total = total.saturating_add(bytes);
    if *total > MAX_TOTAL_BYTES {
        return Err(ReaderError::LimitExceeded {
            kind: "total bytes",
            limit: MAX_TOTAL_BYTES,
            actual: *total,
        });
    }
    Ok(TreeEntry {
        path: relative.to_string(),
        kind: TreeEntryKind::Image,
        bytes: Some(bytes),
        sha256: Some(hex::encode(digest.finalize())),
    })
}
pub fn register_mobile_import(
    app: &AppHandle,
    id: String,
    selection_kind: SelectionKind,
    display_name: String,
) -> ReaderResult<PickOutcome> {
    Uuid::parse_str(&id).map_err(|_| ReaderError::InvalidPath { path: id.clone() })?;
    let layout = storage_layout(app)?;
    ensure_directory(&layout.root)?;
    ensure_directory(&layout.staging)?;
    let root = layout.staging.join(format!("import-{id}"));
    let expected = layout.staging.join(format!("import-{id}"));
    let canonical_root = root
        .canonicalize()
        .map_err(|error| ReaderError::io(format!("mobile staging: {error}")))?;
    let canonical_expected = expected
        .canonicalize()
        .map_err(|error| ReaderError::io(format!("expected staging: {error}")))?;
    if canonical_root != canonical_expected {
        return Err(ReaderError::InvalidPath { path: id });
    }
    let snapshot = root.join("snapshot");
    let source = snapshot.join("source");
    reject_symlink(&root)?;
    reject_symlink(&snapshot)?;
    reject_symlink(&source)?;
    let tree = match scan_import_tree(&source, selection_kind, &display_name) {
        Ok(tree) => tree,
        Err(error) => {
            let _ = remove_tree_if_safe(&root, &layout.staging);
            return Err(error);
        }
    };
    let staged = StagedImport {
        id: id.clone(),
        root,
        snapshot,
        source,
        selection_kind,
        display_name: tree.display_name.clone(),
        created_at: unix_time(),
        tree: tree.clone(),
    };
    app.state::<AppState>().insert_import(staged)?;
    Ok(PickOutcome::staged(id, tree))
}

pub fn read_import_tree(app: &AppHandle, id: &str) -> ReaderResult<ImportTree> {
    let state = app.state::<AppState>();
    let staged = state.import(id)?;
    if unix_time().saturating_sub(staged.created_at) > STAGED_IMPORT_TTL_SECONDS {
        let _ = state.remove_import(id);
        return Err(ReaderError::StagedImportExpired);
    }
    scan_import_tree(&staged.source, staged.selection_kind, &staged.display_name)
}

pub fn read_import_file(
    app: &AppHandle,
    id: &str,
    relative_path: &str,
) -> ReaderResult<FilePayload> {
    let staged = app.state::<AppState>().import(id)?;
    ensure_not_expired(&staged)?;
    let path = checked_file_under(&staged.source, relative_path)?;
    file_payload(&path, relative_path)
}

pub fn commit_staged_import(app: &AppHandle, id: &str) -> ReaderResult<crate::models::CommitResult> {
    let state = app.state::<AppState>();
    let staged = state.import(id)?;
    ensure_not_expired(&staged)?;
    let tree = scan_import_tree(&staged.source, staged.selection_kind, &staged.display_name)?;
    let manifest = StagedImportManifest {
        schema: IMPORT_SCHEMA.to_string(),
        import_id: staged.id.clone(),
        selection_kind: staged.selection_kind,
        display_name: tree.display_name.clone(),
        created_at: staged.created_at,
        manifest_sha256: tree.manifest_sha256.clone(),
    };
    let manifest_path = staged.snapshot.join("meta.json");
    fs::write(
        &manifest_path,
        serde_json::to_vec_pretty(&manifest).map_err(ReaderError::data)?,
    )
    .map_err(ReaderError::io)?;

    let layout = storage_layout(app)?;
    ensure_directory(&layout.root)?;
    let _guard = state.lock_storage()?;
    let previous_available = swap_into_library(&layout, &staged)?;
    let _ = state.remove_import(id);
    let _ = remove_tree_if_safe(&staged.root, &layout.staging);
    Ok(crate::models::CommitResult {
        committed: true,
        library_root: layout.library.display().to_string(),
        previous_root: layout.previous.display().to_string(),
        previous_available,
        tree,
    })
}

fn ensure_not_expired(staged: &StagedImport) -> ReaderResult<()> {
    if unix_time().saturating_sub(staged.created_at) > STAGED_IMPORT_TTL_SECONDS {
        return Err(ReaderError::StagedImportExpired);
    }
    Ok(())
}

fn checked_file_under(root: &Path, relative_path: &str) -> ReaderResult<PathBuf> {
    validate_relative_path(relative_path)?;
    if !is_markdown_path(relative_path) && image_mime(relative_path).is_none() {
        return Err(ReaderError::UnsupportedFile {
            path: relative_path.to_string(),
        });
    }
    let root = root
        .canonicalize()
        .map_err(|error| ReaderError::io(format!("file root: {error}")))?;
    let mut current = root.clone();
    for component in relative_path.split('/') {
        current.push(component);
        reject_symlink(&current)?;
    }
    let candidate = root.join(relative_path);
    let canonical = candidate
        .canonicalize()
        .map_err(|error| ReaderError::io(format!("file target: {error}")))?;
    if !canonical.starts_with(&root) || !canonical.is_file() {
        return Err(ReaderError::InvalidPath {
            path: relative_path.to_string(),
        });
    }
    Ok(canonical)
}

fn file_payload(path: &Path, relative_path: &str) -> ReaderResult<FilePayload> {
    let metadata = fs::metadata(path).map_err(ReaderError::io)?;
    if !metadata.is_file() {
        return Err(ReaderError::InvalidPath {
            path: relative_path.to_string(),
        });
    }
    let is_markdown = is_markdown_path(relative_path);
    let limit = if is_markdown { MAX_MARKDOWN_BYTES } else { MAX_FILE_BYTES };
    if metadata.len() > limit {
        return Err(ReaderError::LimitExceeded {
            kind: "file bytes",
            limit,
            actual: metadata.len(),
        });
    }
    let bytes = fs::read(path).map_err(ReaderError::io)?;
    if bytes.len() as u64 > limit {
        return Err(ReaderError::LimitExceeded {
            kind: "file bytes",
            limit,
            actual: bytes.len() as u64,
        });
    }
    let digest = hex::encode(Sha256::digest(&bytes));
    let (mime, encoding, content) = if is_markdown {
        let text = std::str::from_utf8(&bytes).map_err(|_| ReaderError::InvalidUtf8 {
            path: relative_path.to_string(),
        })?;
        ("text/markdown", "utf8", text.to_string())
    } else {
        validate_image_header(relative_path, &bytes[..bytes.len().min(HEADER_BYTES)])?;
        let mime = image_mime(relative_path).unwrap_or("application/octet-stream");
        ("image", "base64", BASE64.encode(&bytes))
    };
    Ok(FilePayload {
        path: relative_path.to_string(),
        encoding: encoding.to_string(),
        mime: if mime == "image" {
            image_mime(relative_path)
                .unwrap_or("application/octet-stream")
                .to_string()
        } else {
            mime.to_string()
        },
        bytes: bytes.len() as u64,
        sha256: digest,
        content,
    })
}

fn swap_into_library(layout: &StorageLayout, staged: &StagedImport) -> ReaderResult<bool> {
    let next_previous = layout.root.join(".previous.next");
    let old_previous = layout.root.join(".previous.old");
    cleanup_swap_artifact(&next_previous)?;
    cleanup_swap_artifact(&old_previous)?;
    let had_library = path_is_directory(&layout.library)?;
    let had_previous = path_is_directory(&layout.previous)?;
    if had_library {
        fs::rename(&layout.library, &next_previous).map_err(ReaderError::io)?;
    }
    if had_previous {
        fs::rename(&layout.previous, &old_previous).map_err(ReaderError::io)?;
    }
    if had_library {
        if let Err(error) = fs::rename(&next_previous, &layout.previous) {
            let _ = fs::rename(&next_previous, &layout.library);
            if had_previous {
                let _ = fs::rename(&old_previous, &layout.previous);
            }
            return Err(ReaderError::io(error));
        }
    }
    match fs::rename(&staged.snapshot, &layout.library) {
        Ok(()) => {
            let _ = cleanup_swap_artifact(&old_previous);
            Ok(had_library)
        }
        Err(error) => {
            if had_library {
                let _ = fs::rename(&layout.previous, &next_previous);
                let _ = fs::rename(&next_previous, &layout.library);
            }
            if had_previous {
                let _ = fs::rename(&old_previous, &layout.previous);
            }
            Err(ReaderError::io(error))
        }
    }
}

fn path_is_directory(path: &Path) -> ReaderResult<bool> {
    match fs::symlink_metadata(path) {
        Ok(metadata) => {
            if metadata.file_type().is_symlink() || !metadata.is_dir() {
                return Err(ReaderError::Data(format!(
                    "library path is not a directory: {}",
                    path.display()
                )));
            }
            Ok(true)
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(ReaderError::io(error)),
    }
}

fn cleanup_swap_artifact(path: &Path) -> ReaderResult<()> {
    match fs::symlink_metadata(path) {
        Ok(metadata) => {
            if metadata.file_type().is_symlink() {
                return Err(ReaderError::Symlink {
                    path: path.display().to_string(),
                });
            }
            if metadata.is_dir() {
                fs::remove_dir_all(path).map_err(ReaderError::io)
            } else {
                fs::remove_file(path).map_err(ReaderError::io)
            }
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(ReaderError::io(error)),
    }
}

pub fn library_tree(app: &AppHandle) -> ReaderResult<ImportTree> {
    let layout = storage_layout(app)?;
    let source = layout.library.join("source");
    if !path_is_directory(&source)? {
        return Ok(make_import_tree(
            Vec::new(),
            SelectionKind::LibraryFolder,
            "Library".to_string(),
            0,
            0,
            0,
            0,
        ));
    }
    scan_import_tree(&source, SelectionKind::LibraryFolder, "Library")
}

pub fn read_library_file(app: &AppHandle, relative_path: &str) -> ReaderResult<FilePayload> {
    let layout = storage_layout(app)?;
    let source = layout.library.join("source");
    let path = checked_file_under(&source, relative_path)?;
    file_payload(&path, relative_path)
}

pub fn storage_info(app: &AppHandle) -> ReaderResult<StorageInfo> {
    let layout = storage_layout(app)?;
    ensure_directory(&layout.root)?;
    ensure_directory(&layout.staging)?;
    ensure_directory(&layout.exports)?;
    Ok(StorageInfo {
        schema: LIBRARY_SCHEMA.to_string(),
        app_private: true,
        network_enabled: false,
        root: layout.root.display().to_string(),
        library_root: layout.library.display().to_string(),
        previous_root: layout.previous.display().to_string(),
        staging_root: layout.staging.display().to_string(),
        export_staging_root: layout.exports.display().to_string(),
    })
}












#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_remote_and_traversing_image_references() {
        assert!(validate_image_reference("book/01.md", "https://example.com/a.png").is_err());
        assert!(validate_image_reference("book/01.md", "../a.png").is_err());
        assert!(validate_image_reference("book/01.md", "%2e%2e/a.png").is_err());
        assert!(validate_image_reference("book/01.md", "assets/a.png").is_ok());
    }

    #[test]
    fn ignores_image_syntax_inside_code_fences() {
        let text = "```md\n![x](https://example.com/a.png)\n```\n![x](assets/a.png)\n";
        assert!(validate_markdown_references("book.md", text).is_ok());
    }
}
